import ipaddress
from urllib.parse import urljoin

import httpx

from app.api.error_handlers import AppError
from app.config import get_settings
from app.providers.search.base import RawSearchResult
from app.utils.security import _is_public_address


def public_ip(address: str) -> bool:
    return _is_public_address(ipaddress.ip_address(address))


async def read_body(response: httpx.Response) -> bytes:
    response.raise_for_status()
    body = bytearray()
    limit = get_settings().http_max_response_bytes
    async for chunk in response.aiter_bytes():
        if len(body) + len(chunk) > limit:
            raise AppError("blocked", "Search response too large.", 502)
        body.extend(chunk)
    return bytes(body)


def parse_results(payload, base: str = "", *, provider_scores: bool = False) -> list[RawSearchResult]:
    rows = payload.get("results") if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise AppError("internal", "Invalid search response.", 502)
    results = []
    for row in rows[:200]:
        if not isinstance(row, dict):
            continue
        fields = {k: v.strip() for k, v in row.items() if isinstance(v, str)}
        link = fields.get("url") or fields.get("link")
        if not link or link.startswith("#"):
            continue
        try:
            url = urljoin(base, link)
        except ValueError:
            continue
        score = row.get("score") if provider_scores else None
        if type(score) not in (int, float) or not 0 <= score <= 1:
            score = None
        results.append(RawSearchResult(
            raw_score=score,
            url=url, title=fields.get("title", ""),
            snippet=fields.get("snippet") or fields.get("content", ""),
            date=fields.get("date") or fields.get("published_date"),
        ))
    return results
