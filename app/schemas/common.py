import re
from datetime import date
from typing import Literal
from urllib.parse import urlparse

from pydantic import BaseModel, Field

CONTRACT_NAME = "agent-search/1"

ContractName = Literal["agent-search/1"]
SliceKind = Literal["section", "table", "chart"]
WarningCode = Literal[
    "login_required",
    "not_found",
    "outdated",
    "injection",
    "partial",
    "other",
]
ErrorCode = Literal["unsupported", "blocked", "not_found", "internal"]

MAX_FIND_RESULTS = 10
MAX_INSPECT_SLICES = 200
MAX_FIND_RESPONSE_BYTES = 65_536
MAX_INSPECT_RESPONSE_BYTES = 65_536
MAX_OPEN_RESPONSE_BYTES = 262_144

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def validate_http_url(value: str) -> str:
    """Validate that a URL string uses http/https and includes a network host."""
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("URL must be a valid http:// or https:// URL.")
    return value


def validate_iso_date(value: str | None) -> str | None:
    """Validate optional YYYY-MM-DD date string without inventing missing dates."""
    if value is None:
        return None
    if not _ISO_DATE_RE.match(value):
        raise ValueError("Date must be in YYYY-MM-DD format or null.")
    date.fromisoformat(value)
    return value


class AccountInfo(BaseModel):
    """Optional credentials supplied by the benchmark for its own test site.

    Never log or persist these values.
    """

    username: str | None = None
    password: str | None = None
    login_url: str | None = None
    cookie: str | None = None


class WarningOut(BaseModel):
    code: WarningCode
    detail: str = Field(max_length=300)


class ErrorDetail(BaseModel):
    code: ErrorCode
    message: str


class ErrorResponse(BaseModel):
    error: ErrorDetail
