"""Bounded HTTP fetching with destination checks on every redirect."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urljoin

import httpx
from app.services.benchmark_account import scoped, authenticate

from app.config import get_settings
from app.exceptions import AppError
from app.utils.security import validate_safe_fetch_url


@dataclass(slots=True)
class FetchedPage:
    final_url: str
    status_code: int
    content_type: str
    body: bytes
    fetched_at: str


class FetchService:
    """Fetch supported public documents with timeout, redirect, and size limits."""

    async def fetch(self, url: str, account=None) -> FetchedPage:
        settings = get_settings()
        current_url = url
        timeout = httpx.Timeout(settings.http_timeout_seconds)
        try:
            async with httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=False,
                headers={
                    "User-Agent": settings.user_agent,
                    "Accept": "text/html,application/xhtml+xml,application/pdf,text/plain,text/markdown,application/xml,text/xml,*/*;q=0.5",
                    "Accept-Language": "en-US,en;q=0.9",
                    "Sec-Fetch-Dest": "document",
                    "Sec-Fetch-Mode": "navigate",
                    "Sec-Fetch-Site": "none",
                    "Upgrade-Insecure-Requests": "1",
                },
            ) as client:
                auth = await authenticate(client, url, account)
                redirect_count = 0
                retried = False
                while True:
                    try:
                        await asyncio.to_thread(validate_safe_fetch_url, current_url)
                    except ValueError as exc:
                        raise AppError("blocked", str(exc), 403) from None
                    if account and (not scoped(current_url, account) or httpx.URL(current_url).host != httpx.URL(url).host):
                        raise AppError("blocked", "Authenticated redirect outside test site.", 403)
                    async with client.stream("GET", current_url, headers=auth) as response:
                        # One bounded retry for transient gateway errors. Never
                        # retry an access denial, rate limit or explicit backoff.
                        if (response.status_code in {502, 503, 504} and not retried
                                and "retry-after" not in response.headers):
                            retried = True
                            await asyncio.sleep(0.15)
                            continue
                        if response.status_code in {301, 302, 303, 307, 308}:
                            location = response.headers.get("location")
                            if not location or redirect_count >= settings.http_max_redirects:
                                raise AppError("blocked", "The page redirected too many times or had an invalid redirect.", 400)
                            redirect_count += 1
                            current_url = urljoin(str(response.url), location)
                            continue
                        if response.status_code in {401, 403}:
                            raise AppError("blocked", "The page requires access or blocked the request.", 403)
                        if response.status_code == 404:
                            raise AppError("not_found", "The requested page was not found.", 404)
                        if response.status_code >= 400:
                            raise AppError("blocked", f"The upstream page returned HTTP {response.status_code}.", 502)
                        content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                        supported_types = {
                            "text/html", "application/xhtml+xml", "application/pdf", "text/plain",
                            "text/markdown", "text/x-markdown", "application/xml", "text/xml",
                        }
                        if content_type not in supported_types:
                            raise AppError("unsupported", "The requested URL returned an unsupported document type.", 415)
                        max_bytes = min(settings.http_max_response_bytes, 2_000_000)
                        body = bytearray()
                        async for chunk in response.aiter_bytes():
                            remaining_cap = max_bytes - len(body)
                            if remaining_cap <= 0:
                                break
                            if len(chunk) > remaining_cap:
                                body.extend(chunk[:remaining_cap])
                                break
                            body.extend(chunk)
                        return FetchedPage(
                            final_url=str(response.url),
                            status_code=response.status_code,
                            content_type=response.headers["content-type"],
                            body=bytes(body),
                            fetched_at=datetime.now(timezone.utc).isoformat(),
                        )
        except AppError:
            raise
        except (httpx.TimeoutException, httpx.RequestError, UnicodeError):
            raise AppError("blocked", "The page could not be fetched safely.", 502) from None
