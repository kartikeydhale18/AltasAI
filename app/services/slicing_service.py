"""Turn extracted document structures into stable, addressable slices."""

from datetime import datetime, timezone

from app.models.slice import SliceRecord
from app.services.extraction_service import ExtractedDocument
from app.utils.hashing import make_slice_id, sha256_hex
from app.utils.token_estimator import estimate_tokens


class SlicingService:
    """Build deterministic section, table, and chart slice records."""

    def build_slices(
        self,
        page_id: int,
        page_content_hash: str,
        document: ExtractedDocument,
    ) -> list[SliceRecord]:
        candidates: list[tuple[str, dict]] = []
        candidates.extend(("section", item) for item in document.raw_sections)
        candidates.extend(("table", item) for item in document.raw_tables)
        candidates.extend(("chart", item) for item in document.raw_charts)
        created_at = datetime.now(timezone.utc).isoformat()
        slices: list[SliceRecord] = []
        for ordinal, (kind, item) in enumerate(candidates):
            content = str(item.get("content", "")).strip()
            title = str(item.get("title", "")).strip() or "Untitled"
            if not content:
                continue
            structural_path = str(item.get("path", f"{kind}:{ordinal + 1}"))
            slice_id = make_slice_id(document.canonical_url, page_content_hash, kind, structural_path, ordinal)
            slices.append(SliceRecord(
                page_id=page_id,
                slice_id=slice_id,
                kind=kind,
                title=title,
                content=content,
                token_estimate=estimate_tokens(content),
                content_hash=sha256_hex(content),
                created_at=created_at,
                structural_path=structural_path,
                ordinal=ordinal,
            ))
        return slices
