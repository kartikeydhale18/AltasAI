from pydantic import BaseModel, Field, field_validator

from app.schemas.common import (
    AccountInfo,
    ContractName,
    SliceKind,
    WarningOut,
    validate_http_url,
    validate_iso_date,
)


class OpenRequest(BaseModel):
    contract: ContractName
    url: str
    slice_id: str = Field(min_length=1, max_length=200)
    account: AccountInfo | None = None

    @field_validator("url")
    @classmethod
    def check_url(cls, v: str) -> str:
        return validate_http_url(v)


class OpenResponse(BaseModel):
    slice_id: str = Field(min_length=1, max_length=200)
    kind: SliceKind
    content: str
    date: str | None
    warnings: list[WarningOut] = Field(default_factory=list)

    @field_validator("date")
    @classmethod
    def check_date(cls, v: str | None) -> str | None:
        return validate_iso_date(v)
