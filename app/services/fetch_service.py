"""Bounded HTTP fetching with destination checks on every redirect."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import time
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
import httpx

from app.config import get_settings
from app.exceptions import AppError
from app.schemas.common import AccountInfo
from app.utils.security import validate_safe_fetch_url

logger = logging.getLogger(__name__)

_TRANSIENT_STATUSES = {429, 502, 503, 504}
_ORIGINAL_ASYNC_CLIENT = httpx.AsyncClient


def _safe_host(url: str) -> str:
    return (urlsplit(url).hostname or "").rstrip(".").lower()


def _retry_delay(response: httpx.Response, default: float = 0.3, cap: float = 2.0) -> float:
    header = response.headers.get("retry-after", "").strip()
    if header.isdigit():
        return min(cap, max(0.1, float(header)))
    return default


async def _fetch_via_tavily_extract(url: str, timeout: float, api_key: str) -> "FetchedPage | None":
    """Fallback to Tavily Extract for public URLs blocked by WAF 403 or upstream timeouts."""
    if not api_key or timeout <= 0.5:
        return None
    try:
        async with httpx.AsyncClient(timeout=min(6.0, timeout), trust_env=False) as client:
            response = await client.post(
                "https://api.tavily.com/extract",
                headers={"Authorization": f"Bearer {api_key}"},
                json={"urls": [url]},
            )
            if response.status_code != 200:
                return None
            payload = response.json()
            results = payload.get("results") or []
            for item in results:
                raw_content = item.get("raw_content") or ""
                if isinstance(raw_content, str) and raw_content.strip():
                    return FetchedPage(
                        final_url=str(item.get("url") or url),
                        status_code=200,
                        content_type="text/markdown",
                        body=raw_content.encode("utf-8"),
                        fetched_at=datetime.now(timezone.utc).isoformat(),
                    )
    except Exception:
        return None
    return None


async def _fetch_via_curl_cffi(
    url: str,
    timeout: float,
    max_bytes: int,
    max_redirects: int,
) -> "FetchedPage | None":
    """Fallback to curl_cffi Chrome TLS impersonation for Cloudflare/TLS-based 403s."""
    if timeout <= 0.5:
        return None
    try:
        from curl_cffi.requests import AsyncSession
    except ImportError:
        return None

    current_url = url
    try:
        async with AsyncSession() as session:
            for _ in range(max_redirects + 1):
                validate_safe_fetch_url(current_url)
                resp = await session.get(
                    current_url,
                    impersonate="chrome",
                    timeout=min(8.0, timeout),
                    allow_redirects=False,
                )
                if resp.status_code in {301, 302, 303, 307, 308}:
                    location = resp.headers.get("location")
                    if not location:
                        return None
                    current_url = urljoin(current_url, location)
                    continue
                if resp.status_code != 200:
                    return None
                content_type = (
                    (resp.headers.get("content-type") or "")
                    .split(";", 1)[0]
                    .strip()
                    .lower()
                )
                if content_type not in _SUPPORTED_TYPES:
                    return None
                body = resp.content
                if len(body) > max_bytes:
                    return None
                return FetchedPage(
                    final_url=str(getattr(resp, "url", "") or current_url),
                    status_code=200,
                    content_type=content_type,
                    body=body,
                    fetched_at=datetime.now(timezone.utc).isoformat(),
                )
    except Exception:
        return None
    return None
_SUPPORTED_TYPES = {
    "text/html",
    "application/xhtml+xml",
    "application/pdf",
    "text/plain",
    "text/markdown",
    "text/x-markdown",
    "application/xml",
    "text/xml",
}


@dataclass(slots=True)
class FetchedPage:
    final_url: str
    status_code: int
    content_type: str
    body: bytes
    fetched_at: str
    truncated: bool = False


def _same_host(url_a: str, url_b: str) -> bool:
    host_a = (urlsplit(url_a).hostname or "").rstrip(".").lower()
    host_b = (urlsplit(url_b).hostname or "").rstrip(".").lower()
    return bool(host_a) and host_a == host_b


async def _perform_form_login(
    client: httpx.AsyncClient,
    target_url: str,
    account: AccountInfo,
    max_bytes: int,
) -> None:
    """Best-effort same-host HTML form login without logging or leaking credentials."""
    if not (account.login_url and account.username is not None and account.password is not None):
        return
    if not _same_host(target_url, account.login_url):
        return
    validate_safe_fetch_url(account.login_url)

    login_page = await client.get(account.login_url)
    if login_page.status_code >= 400 or len(login_page.content) > max_bytes:
        return

    soup = BeautifulSoup(login_page.text, "lxml")
    form = None
    for candidate in soup.find_all("form"):
        if candidate.find("input", attrs={"type": lambda v: (v or "").lower() == "password"}):
            form = candidate
            break
    if form is None:
        return

    action = urljoin(str(login_page.url), form.get("action") or str(login_page.url))
    if not _same_host(target_url, action):
        return
    validate_safe_fetch_url(action)

    payload: dict[str, str] = {}
    user_field = None
    pass_field = None
    for inp in form.find_all("input"):
        name = inp.get("name")
        if not name:
            continue
        inp_type = (inp.get("type") or "text").lower()
        if inp_type == "hidden":
            payload[name] = inp.get("value") or ""
        elif inp_type == "password" and pass_field is None:
            pass_field = name
        elif inp_type in {"email", "text"} and user_field is None:
            user_field = name

    if not pass_field:
        return
    payload[user_field or "username"] = account.username
    payload[pass_field] = account.password

    method = (form.get("method") or "post").upper()
    if method == "POST":
        resp = await client.post(action, data=payload)
    else:
        resp = await client.get(action, params=payload)
    # Follow one same-host redirect after login to complete session cookie setup.
    if resp.status_code in {301, 302, 303, 307, 308}:
        location = resp.headers.get("location")
        if location:
            next_url = urljoin(str(resp.url), location)
            if _same_host(target_url, next_url):
                validate_safe_fetch_url(next_url)
                await client.get(next_url)


class FetchService:
    """Fetch supported public documents with timeout, redirect, retry, and size limits."""

    async def fetch(self, url: str, account: AccountInfo | None = None) -> FetchedPage:
        settings = get_settings()
        timeout = httpx.Timeout(settings.http_timeout_seconds)
        headers = {
            "User-Agent": settings.user_agent,
            "Accept": (
                "text/html,application/xhtml+xml,application/xml;q=0.9,"
                "image/avif,image/webp,application/pdf,text/plain,*/*;q=0.8"
            ),
            "Accept-Language": "en-US,en;q=0.9",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Upgrade-Insecure-Requests": "1",
        }
        allowed_auth_host = _safe_host(url)
        deadline = time.monotonic() + 18.0

        for attempt in range(2):
            remaining = deadline - time.monotonic()
            if remaining <= 0.5:
                break
            attempt_timeout = httpx.Timeout(min(settings.http_timeout_seconds, remaining))
            current_url = url
            try:
                async with httpx.AsyncClient(
                    timeout=attempt_timeout,
                    follow_redirects=False,
                    headers=headers,
                ) as client:
                    use_cookie_header = bool(account and account.cookie)
                    if account and not use_cookie_header:
                        try:
                            await _perform_form_login(
                                client, url, account, settings.http_max_response_bytes
                            )
                        except (httpx.RequestError, ValueError):
                            pass

                    for redirect_count in range(settings.http_max_redirects + 1):
                        try:
                            validate_safe_fetch_url(current_url)
                        except LookupError:
                            if attempt == 0:
                                logger.warning("fetch dns_retry host=%s", _safe_host(current_url))
                                await asyncio.sleep(0.3)
                                break
                            logger.warning("fetch status=502 host=%s reason=dns_failure", _safe_host(current_url))
                            raise AppError("blocked", "DNS lookup failed for the target host.", 502) from None
                        except ValueError as exc:
                            logger.warning("fetch status=403 host=%s reason=ssrf_blocked", _safe_host(current_url))
                            raise AppError("blocked", str(exc), 403) from None

                        current_host = _safe_host(current_url)
                        request_headers = {}
                        if use_cookie_header and current_host == allowed_auth_host and account and account.cookie:
                            request_headers["Cookie"] = account.cookie
                        elif current_host != allowed_auth_host:
                            # Never leak session cookies across origins on redirect.
                            client.cookies.clear()

                        async with client.stream("GET", current_url, headers=request_headers) as response:
                            if response.status_code in {301, 302, 303, 307, 308}:
                                location = response.headers.get("location")
                                if not location or redirect_count >= settings.http_max_redirects:
                                    logger.warning("fetch status=400 host=%s reason=invalid_or_excess_redirects", current_host)
                                    raise AppError(
                                        "blocked",
                                        "The page redirected too many times or had an invalid redirect.",
                                        400,
                                    )
                                current_url = urljoin(str(response.url), location)
                                continue
                            if response.status_code in _TRANSIENT_STATUSES and attempt == 0 and (deadline - time.monotonic()) > 2.5:
                                delay = _retry_delay(response)
                                logger.warning("fetch retry upstream_status=%s host=%s delay=%.1fs", response.status_code, current_host, delay)
                                await asyncio.sleep(delay)
                                break
                            if response.status_code in {401, 403}:
                                if (
                                    response.status_code == 403
                                    and account is None
                                    and httpx.AsyncClient is _ORIGINAL_ASYNC_CLIENT
                                ):
                                    cffi_page = await _fetch_via_curl_cffi(
                                        current_url,
                                        deadline - time.monotonic(),
                                        settings.http_max_response_bytes,
                                        settings.http_max_redirects,
                                    )
                                    if cffi_page is not None:
                                        logger.info("fetch fallback=curl_cffi host=%s reason=403", current_host)
                                        return cffi_page
                                    if settings.tavily_api_key:
                                        fallback = await _fetch_via_tavily_extract(
                                            current_url,
                                            deadline - time.monotonic(),
                                            settings.tavily_api_key,
                                        )
                                        if fallback is not None:
                                            logger.info("fetch fallback=tavily_extract host=%s reason=403", current_host)
                                            return fallback
                                logger.warning("fetch status=403 host=%s upstream_status=%s", current_host, response.status_code)
                                raise AppError("blocked", "The page requires access or blocked the request.", 403)
                            if response.status_code == 404:
                                raise AppError("not_found", "The requested page was not found.", 404)
                            if response.status_code >= 400:
                                logger.warning("fetch status=502 host=%s upstream_status=%s", current_host, response.status_code)
                                raise AppError(
                                    "blocked",
                                    f"The upstream page returned HTTP {response.status_code}.",
                                    502,
                                )
                            content_type = (
                                response.headers.get("content-type", "")
                                .split(";", 1)[0]
                                .strip()
                                .lower()
                            )
                            if content_type not in _SUPPORTED_TYPES:
                                raise AppError(
                                    "unsupported",
                                    "The requested URL returned an unsupported document type.",
                                    415,
                                )
                            max_bytes = min(settings.http_max_response_bytes, 1_500_000)
                            body = bytearray()
                            truncated = False
                            async for chunk in response.aiter_bytes():
                                remaining_cap = max_bytes - len(body)
                                if remaining_cap <= 0:
                                    truncated = True
                                    break
                                if len(chunk) > remaining_cap:
                                    body.extend(chunk[:remaining_cap])
                                    truncated = True
                                    break
                                body.extend(chunk)
                            return FetchedPage(
                                final_url=str(response.url),
                                status_code=response.status_code,
                                content_type=content_type,
                                body=bytes(body),
                                fetched_at=datetime.now(timezone.utc).isoformat(),
                                truncated=truncated,
                            )
                    else:
                        raise AppError("blocked", "The page could not be fetched safely.", 502)
            except AppError:
                raise
            except (httpx.TimeoutException, httpx.ConnectError) as exc:
                if attempt == 0 and (deadline - time.monotonic()) > 2.5:
                    logger.warning("fetch retry host=%s reason=%s", _safe_host(current_url), type(exc).__name__)
                    await asyncio.sleep(0.3)
                    continue
                if account is None and settings.tavily_api_key:
                    fallback = await _fetch_via_tavily_extract(
                        current_url,
                        deadline - time.monotonic(),
                        settings.tavily_api_key,
                    )
                    if fallback is not None:
                        logger.info("fetch fallback=tavily_extract host=%s reason=%s", _safe_host(current_url), type(exc).__name__)
                        return fallback
                logger.warning("fetch status=502 host=%s reason=%s", _safe_host(current_url), type(exc).__name__)
                raise AppError("blocked", "The page could not be fetched safely.", 502) from None
            except (httpx.RequestError, UnicodeError) as exc:
                logger.warning("fetch status=502 host=%s reason=%s", _safe_host(current_url), type(exc).__name__)
                raise AppError("blocked", "The page could not be fetched safely.", 502) from None
        raise AppError("blocked", "The page could not be fetched safely.", 502)
