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
    cache = None
    if cfg.cache_enabled and request.source is None and request.account is None:
        state = http_request.app.state
        if not hasattr(state, "find_cache"):
            state.find_cache = SearchCache()
        cache = state.find_cache
        # A new UTC day changes the age cutoff even before the TTL expires.
        key = (request.query, request.role, request.freshness.max_age_days if request.freshness else None,
               datetime.now(timezone.utc).date())
        cached = cache.get(key)
        if cached is not None:
            return cached

    results = await service.find_sources(
        query=request.query,
        role=request.role,
        freshness=request.freshness,
        source=request.source,
    )
    response = FindResponse(results=results)
    if cache is not None:
        cache.put(key, response, min(cfg.cache_ttl_seconds, 300))
    return response
