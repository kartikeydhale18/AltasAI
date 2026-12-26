from app.models.slice import SliceRecord
from app.services.extraction_service import ExtractedDocument


class SlicingService:
    """Builds addressable section/table/chart slices with stable IDs (Owner: Member 2)."""

    def build_slices(
        self,
        page_id: int,
        page_content_hash: str,
        document: ExtractedDocument,
    ) -> list[SliceRecord]:
        raise NotImplementedError("SlicingService.build_slices is not implemented yet.")
