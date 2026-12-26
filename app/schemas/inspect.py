from pydantic import BaseModel, Field, field_validator

from app.schemas.common import (
    MAX_INSPECT_SLICES,
    AccountInfo,
    ContractName,
    SliceKind,
    WarningOut,
    validate_http_url,
)


class InspectRequest(BaseModel):
    contract: ContractName
    url: str
    query: str = Field(min_length=1)
    account: AccountInfo | None = None

    @field_validator("url")
    @classmethod
    def check_url(cls, v: str) -> str:
        return validate_http_url(v)


class SliceOutline(BaseModel):
    slice_id: str = Field(min_length=1, max_length=200)
    kind: SliceKind
    title: str
    tokens: int = Field(ge=0)


class InspectResponse(BaseModel):
    outline: list[SliceOutline] = Field(max_length=MAX_INSPECT_SLICES)
    warnings: list[WarningOut] = Field(default_factory=list)
