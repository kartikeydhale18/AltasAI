from app.schemas.inspect import InspectResponse


class InspectionService:
    """Coordinates cache lookup, fetch, extraction, slicing, ranking, and persistence (Owner: Member 2)."""

    async def inspect_page(self, url: str, query: str) -> InspectResponse:
        raise NotImplementedError("InspectionService.inspect_page is not implemented yet.")
