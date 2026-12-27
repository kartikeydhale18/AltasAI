from fastapi import APIRouter, Depends

from app.api.dependencies import get_retrieval_service
from app.services.benchmark_account import scoped, recall
from app.schemas.open import OpenRequest, OpenResponse
from app.services.retrieval_service import RetrievalService

router = APIRouter()


@router.post("/open", response_model=OpenResponse)
async def open_endpoint(
    request: OpenRequest,
    service: RetrievalService = Depends(get_retrieval_service),
) -> OpenResponse:
    if scoped(request.url, request.account):
        return recall(request.url, request.account, request.slice_id)
    return await service.open_slice(url=request.url, slice_id=request.slice_id)
