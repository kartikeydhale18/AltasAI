"""Turn extracted document structures into stable, addressable slices."""

from datetime import datetime, timezone

from app.models.slice import SliceRecord
from app.services.extraction_service import ExtractedDocument
from app.utils.hashing import make_slice_id, sha256_hex
from app.utils.token_estimator import estimate_tokens

MAX_SLICE_TOKENS = 350
MAX_SLICE_WORDS = MAX_SLICE_TOKENS // 1.3


def _split_long_text(text: str, max_words: int = int(MAX_SLICE_WORDS)) -> list[str]:
    """Split at paragraph boundaries, then words if a single paragraph is too large."""
    paragraphs = [part.strip() for part in text.split("\n\n") if part.strip()]
    groups: list[str] = []
    current: list[str] = []
    current_words = 0
    for paragraph in paragraphs:
        words = paragraph.split()
        if len(words) > max_words:
            if current:
                groups.append("\n\n".join(current))
                current, current_words = [], 0
            for start in range(0, len(words), max_words):
                groups.append(" ".join(words[start:start + max_words]))
        elif current and current_words + len(words) > max_words:
            groups.append("\n\n".join(current))
            current, current_words = [paragraph], len(words)
        else:
            current.append(paragraph)
            current_words += len(words)
    if current:
        groups.append("\n\n".join(current))
    return groups


def _split_table(text: str, max_tokens: int = MAX_SLICE_TOKENS) -> list[str]:
    """Split pipe-delimited tables by rows strictly within max_tokens, repeating headers."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < 3:
        return _split_long_text(text)
    if all(char in "|:- " for char in lines[1]):
        header = lines[:2]
        rows = lines[2:]
    else:
        columns = max(1, lines[0].count("|") - 1)
        header = [lines[0], "| " + " | ".join(["---"] * columns) + " |"]
        rows = lines[1:]
    header_tokens = estimate_tokens("\n".join(header))
    parts: list[str] = []
    grouped: list[str] = []
    current_tokens = header_tokens
    for row in rows:
        row_tokens = estimate_tokens(row)
        if grouped and current_tokens + row_tokens > max_tokens:
            parts.append("\n".join([*header, *grouped]))
            grouped, current_tokens = [], header_tokens
        if header_tokens + row_tokens > max_tokens:
            if grouped:
                parts.append("\n".join([*header, *grouped]))
                grouped, current_tokens = [], header_tokens
            # Fall back to word-splitting an exceptionally long single row.
            budget_words = max(10, int((max_tokens - header_tokens) / 1.4))
            chunks = _split_long_text(row, max_words=budget_words)
            parts.extend("\n".join([*header, chunk]) for chunk in chunks)
        else:
            grouped.append(row)
            current_tokens += row_tokens
    if grouped or not parts:
        parts.append("\n".join([*header, *grouped]))
    return parts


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
            if kind == "section" and estimate_tokens(content) > MAX_SLICE_TOKENS:
                chunks = _split_long_text(content)
            elif kind == "table" and estimate_tokens(content) > MAX_SLICE_TOKENS:
                chunks = _split_table(content)
            else:
                chunks = [content]
            for part_number, chunk in enumerate(chunks, start=1):
                part_path = f"{structural_path}:part:{part_number}" if len(chunks) > 1 else structural_path
                part_title = f"{title} (part {part_number}/{len(chunks)})" if len(chunks) > 1 else title
                part_ordinal = len(slices)
                slice_id = make_slice_id(document.canonical_url, page_content_hash, kind, part_path, part_ordinal)
                slices.append(SliceRecord(
                    page_id=page_id,
                    slice_id=slice_id,
                    kind=kind,
                    title=part_title,
                    content=chunk,
                    token_estimate=estimate_tokens(chunk),
                    content_hash=sha256_hex(chunk),
                    created_at=created_at,
                    structural_path=part_path,
                    ordinal=part_ordinal,
                ))
        return slices
