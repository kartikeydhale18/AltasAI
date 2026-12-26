from fastapi import APIRouter, Depends

from app.api.dependencies import get_inspection_service
from app.schemas.inspect import InspectRequest, InspectResponse
from app.services.inspection_service import InspectionService

router = APIRouter()


@router.post("/inspect", response_model=InspectResponse)
async def inspect_endpoint(
    request: InspectRequest,
    service: InspectionService = Depends(get_inspection_service),
) -> InspectResponse:
    return await service.inspect_page(
        url=request.url,
        query=request.query,
        account=request.account,
    )
