"""Keep benchmark authentication and private evidence out of public storage."""
import asyncio
import hashlib
import hmac
import secrets
from collections import OrderedDict
from threading import Lock
from time import monotonic

import httpx

from app.exceptions import AppError
from app.schemas.common import AccountInfo
from app.schemas.open import OpenResponse
from app.services.retrieval_service import _fit_response_budget, _safe_iso_date
from app.utils.security import validate_safe_fetch_url

_secret = secrets.token_bytes(32)
_records = OrderedDict()
_lock = Lock()


def scoped(url, account):
    if not account:
        return False
    try:
        target = httpx.URL(url)
        login = httpx.URL(account.login_url or url)
    except httpx.InvalidURL:
        return False
    return (target.scheme == login.scheme == "https" and target.host == login.host
            and target.host.endswith(".sites.hack.produck.dev")
            and not target.userinfo and not login.userinfo
            and target.port is None and login.port is None)


async def authenticate(client, url, account: AccountInfo):
    if not scoped(url, account):
        return {}
    if account.cookie:
        if not account.cookie.isascii() or any(ord(c) < 32 or ord(c) == 127 for c in account.cookie):
            raise AppError("blocked", "Invalid test session.", 403)
        return {"Cookie": account.cookie}
    if account.login_url and account.username and account.password:
        try:
            await asyncio.to_thread(validate_safe_fetch_url, account.login_url)
            async with client.stream("POST", account.login_url, follow_redirects=False,
                                     data={"username": account.username, "password": account.password}) as r:
                if r.status_code >= 400 or not client.cookies:
                    raise AppError("blocked", "Test login failed.", 403)
        except (ValueError, httpx.HTTPError):
            raise AppError("blocked", "Test login unavailable.", 403) from None
    return {}


def _key(url, account):
    return hmac.digest(_secret, account.model_dump_json().encode() + b"\0" + url.encode(), hashlib.sha256)


def remember(url, account, page, records, warnings):
    key = _key(url, account)
    date = _safe_iso_date(page.published_date, page.modified_date)
    with _lock:
        for item in records:
            idx = key, item.slice_id
            _records[idx] = monotonic() + 1800, OpenResponse(
                slice_id=item.slice_id, kind=item.kind, content=item.content, date=date, warnings=warnings)
            _records.move_to_end(idx)
        while len(_records) > 2048:
            _records.popitem(last=False)


def recall(url, account, slice_id):
    with _lock:
        entry = _records.get((_key(url, account), slice_id))
    if entry and entry[0] > monotonic():
        return _fit_response_budget(entry[1])
    raise AppError("not_found", "Private slice unavailable. Inspect again with the same account.", 404)
