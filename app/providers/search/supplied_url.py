import asyncio
import json
import socket

import httpx
from app.services.benchmark_account import authenticate, scoped
from bs4 import BeautifulSoup

from app.api.error_handlers import AppError
from app.config import get_settings
from app.providers.search.base import RawSearchResult
from app.providers.search.common import parse_results, public_ip, read_body


async def resolve(url: httpx.URL) -> str:
    blocked = AppError("blocked", "Search source is not permitted.", 403)
    if (url.scheme not in ("http", "https") or not url.host or url.userinfo
            or url.port is not None or "%" in url.host):
        raise blocked
    addresses = await asyncio.get_running_loop().getaddrinfo(
        url.host, None, type=socket.SOCK_STREAM
    )
    if not addresses or not all(public_ip(a[4][0]) for a in addresses):
        raise blocked
    return addresses[0][4][0]


class SuppliedSearchURLProvider:
    def __init__(self, search_url: str, timeout_seconds: float = 15.0) -> None:
        self.account = None
        self.search_url = search_url
        self.timeout_seconds = timeout_seconds

    async def search(self, query: str, role: str | None = None) -> list[RawSearchResult]:
        # The benchmark provides a complete URL, including its own query parameters.
        url = httpx.URL(self.search_url)
        async with httpx.AsyncClient(timeout=self.timeout_seconds, trust_env=False) as client:
            private = scoped(self.search_url, self.account)
            auth = await authenticate(client, self.search_url, self.account)
            if private and not auth:
                auth = {k: v for k, v in client.build_request("GET", url).headers.items() if k == "cookie"}
            for _ in range(get_settings().http_max_redirects + 1):
                if private and (not scoped(str(url), self.account) or url.host != httpx.URL(self.search_url).host):
                    raise AppError("blocked", "Test-site redirect outside account origin.", 403)
                address = await resolve(url)
                # Pin the validated address while preserving TLS and virtual hosting.
                client.cookies.clear()
                async with client.stream(
                    "GET", url.copy_with(host=address),
                    headers={**auth, "Host": url.netloc.decode(), "Accept-Encoding": "identity", "Connection": "close"},
                    extensions={"sni_hostname": url.raw_host.decode()},
                ) as response:
                    if response.has_redirect_location:
                        url = url.join(response.headers["location"])
                        continue
                    body = await read_body(response)
                    break
            else:
                raise AppError("blocked", "Too many search redirects.", 502)

        if body.lstrip().startswith(b"<"):
            soup = BeautifulSoup(body, "lxml")
            rows = []
            for link in soup.select("a[href]")[:200]:
                if link.find_parent(["nav", "footer", "header"]):
                    continue
                item = link.find_parent(["article", "li"]) or link.parent
                stamp = item.find("time")
                rows.append(dict(url=link["href"], title=link.get_text(" ", strip=True),
                                 snippet=item.get_text(" ", strip=True)[:1000],
                                 date=stamp.get("datetime") if stamp else None))
            return parse_results(rows, str(url))
        return parse_results(json.loads(body), str(url))
