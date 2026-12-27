from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request

from app.api.dependencies import get_search_service
from app.config import get_settings
from app.schemas.find import FindRequest, FindResponse
from app.services.search_cache import SearchCache
from app.services.search_service import SearchService

router = APIRouter()


@router.post("/find", response_model=FindResponse)
async def find_endpoint(
    request: FindRequest,
    http_request: Request,
    service: SearchService = Depends(get_search_service),
) -> FindResponse:
    cfg = get_settings()

    async def search() -> FindResponse:
        results = await service.find_sources(
            query=request.query,
            role=request.role,
            freshness=request.freshness,
            source=request.source,
            account=request.account,
            public_lookup=request.account is None,
        )
        return FindResponse(results=results)

    if not cfg.cache_enabled or request.source is not None or request.account is not None:
        return await search()

    state = http_request.app.state
    if not hasattr(state, "find_cache"):
        state.find_cache = SearchCache(capacity=cfg.find_cache_capacity)
    # A new UTC day changes the age cutoff even before the TTL expires.
    key = (request.query, request.role,
           request.freshness.max_age_days if request.freshness else None,
           datetime.now(timezone.utc).date())
    return await state.find_cache.get_or_load(key, search, min(cfg.cache_ttl_seconds, 300))
