from app.services.inspection_service import InspectionService
from app.services.retrieval_service import RetrievalService
from app.services.search_service import SearchService


def get_search_service() -> SearchService:
    return SearchService()


def get_inspection_service() -> InspectionService:
    return InspectionService()


def get_retrieval_service() -> RetrievalService:
    return RetrievalService()
