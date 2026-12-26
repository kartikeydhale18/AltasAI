from fastapi import APIRouter, Depends

from app.api.dependencies import get_search_service
from app.schemas.find import FindRequest, FindResponse
from app.services.search_service import SearchService

router = APIRouter()


@router.post("/find", response_model=FindResponse)
async def find_endpoint(
    request: FindRequest,
    service: SearchService = Depends(get_search_service),
) -> FindResponse:
    results = await service.find_sources(
        query=request.query,
        role=request.role,
        freshness=request.freshness,
        source=request.source,
    )
    return FindResponse(results=results)
