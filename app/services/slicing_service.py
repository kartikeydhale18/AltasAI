"""Turn extracted document structures into stable, addressable slices."""

from datetime import datetime, timezone
import re

from app.models.slice import SliceRecord
from app.services.extraction_service import ExtractedDocument, section_evidence
from app.utils.hashing import make_slice_id, sha256_hex
from app.utils.token_estimator import estimate_tokens, word_units

MAX_SLICE_TOKENS = 700
MAX_SLICE_WORDS = int(MAX_SLICE_TOKENS / 1.3)


def _split_long_text(text: str, max_words: int = MAX_SLICE_WORDS) -> list[str]:
    """Split at paragraph boundaries, then words if a single paragraph is too large."""
    paragraphs = [part.strip() for part in text.split("\n\n") if part.strip()]
    groups: list[str] = []
    current: list[str] = []
    current_words = 0
    for paragraph in paragraphs:
        units = word_units(paragraph)
        if current and current_words + units > max_words:
            groups.append("\n\n".join(current))
            current, current_words = [], 0
        if units <= max_words:
            current.append(paragraph)
            current_words += units
            continue

        # Split oversized words at Unicode character boundaries, never by
        # decoding a partial byte sequence or adding spaces within the word.
        pending = []
        used = 0
        for word in paragraph.split():
            cost = word_units(word)
            if pending and used + cost > max_words:
                groups.append(" ".join(pending))
                pending, used = [], 0
            if cost > max_words:
                encoded = word.encode("utf-8")
                start = 0
                while start < len(encoded):
                    end = min(start + 4 * max_words, len(encoded))
                    while end < len(encoded) and encoded[end] & 0xC0 == 0x80:
                        end -= 1
                    groups.append(encoded[start:end].decode("utf-8"))
                    start = end
            else:
                pending.append(word)
                used += cost
        if pending:
            groups.append(" ".join(pending))
    if current:
        groups.append("\n\n".join(current))
    return groups


def _split_table(text: str, max_words: int = MAX_SLICE_WORDS) -> list[str]:
    """Split pipe-delimited tables by rows and repeat their header in each part."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < 2:
        return _split_long_text(text, max_words)
    separator = next((i for i, line in enumerate(lines[1:], 1)
                      if "---" in line and all(char in "|:- " for char in line)), None)
    if separator is not None:
        header = lines[:separator + 1]
        rows = lines[separator + 1:]
        if not rows:
            return _split_long_text(text, max_words)
    else:
        columns = max(1, len(re.findall(r"(?<!\\)\|", lines[0])) - 1)
        header = [lines[0], " | ".join(["---"] * columns)]
        rows = lines[1:]
    header_words = sum(word_units(line) for line in header)
    # Avoid duplicating a huge header across many tiny fragments. Preserve
    # the original text once when the header alone uses most of the budget.
    if header_words > max_words // 2:
        return _split_long_text(text, max_words)

    capacity = max_words - header_words
    parts: list[str] = []
    grouped: list[str] = []
    used = 0
    for row in rows:
        row_words = word_units(row)
        if grouped and used + row_words > capacity:
            parts.append("\n".join([*header, *grouped]))
            grouped, used = [], 0
        if row_words > capacity:
            for chunk in _split_long_text(row, capacity):
                parts.append("\n".join([*header, chunk]))
        else:
            grouped.append(row)
            used += row_words
    if grouped:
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
            if kind == "section" and item.get("heading"):
                content = section_evidence(item)
            # Bound every outline label before adding part numbers. Full headings
            # and chart descriptions remain available in the stored chunks.
            if len(title) > 200:
                title = title[:199] + "…"
            if (kind == "section" and structural_path.startswith("md:") and item.get("heading")
                    and word_units(item["title"]) < MAX_SLICE_WORDS // 2
                    and estimate_tokens(content) > MAX_SLICE_TOKENS):
                heading = item["title"]
                body = content.removeprefix(heading + "\n\n")
                budget = MAX_SLICE_WORDS - word_units(heading)
                chunks = [f"{heading}\n\n{part}" for part in _split_long_text(body, budget)]
            elif kind in {"section", "chart"} and estimate_tokens(content) > MAX_SLICE_TOKENS:
                chunks = _split_long_text(content)
            elif kind == "table":
                context = item.get("context", "").strip()
                if context in content.splitlines():
                    context = ""
                budget = MAX_SLICE_WORDS - word_units(context)
                if budget < MAX_SLICE_WORDS // 2:
                    # Keep unusually long captions once rather than starving the rows.
                    chunks = _split_long_text(context) + _split_table(content)
                else:
                    chunks = _split_table(content, budget) if word_units(content) > budget else [content]
                    if context:
                        chunks = [f"{context}\n{part}" for part in chunks]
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
