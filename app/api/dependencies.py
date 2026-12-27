from fastapi import Request

from app.repositories.page_repository import PageRepository
from app.repositories.slice_repository import SliceRepository
from app.services.inspection_service import InspectionService
from app.services.retrieval_service import RetrievalService
from app.services.search_service import SearchService


async def get_search_service(request: Request) -> SearchService:
    state = request.app.state
    if not hasattr(state, "search_service"):
        state.search_service = SearchService()
    state.search_service.wiki_client = getattr(state, "wiki_client", None)
    return state.search_service


def get_inspection_service() -> InspectionService:
    return InspectionService()


def get_retrieval_service() -> RetrievalService:
    return RetrievalService(
        slice_repository=SliceRepository(),
        page_repository=PageRepository(),
    )
