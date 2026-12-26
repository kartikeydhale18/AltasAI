from pydantic import BaseModel, Field, field_validator

from app.schemas.common import (
    MAX_FIND_RESULTS,
    AccountInfo,
    ContractName,
    validate_http_url,
    validate_iso_date,
)


class FreshnessFilter(BaseModel):
    max_age_days: int = Field(gt=0)


class SearchSource(BaseModel):
    search_url: str

    @field_validator("search_url")
    @classmethod
    def check_search_url(cls, v: str) -> str:
        return validate_http_url(v)


class FindRequest(BaseModel):
    contract: ContractName
    query: str = Field(min_length=1)
    role: str | None = None
    freshness: FreshnessFilter | None = None
    source: SearchSource | None = None
    account: AccountInfo | None = None


class FindResult(BaseModel):
    url: str
    title: str
    date: str | None
    trust: float = Field(ge=0.0, le=1.0)
    why: str = Field(max_length=300)

    @field_validator("url")
    @classmethod
    def check_url(cls, v: str) -> str:
        return validate_http_url(v)

    @field_validator("date")
    @classmethod
    def check_date(cls, v: str | None) -> str | None:
        return validate_iso_date(v)


class FindResponse(BaseModel):
    results: list[FindResult] = Field(max_length=MAX_FIND_RESULTS)
