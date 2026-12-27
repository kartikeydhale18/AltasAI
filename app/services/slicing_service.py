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


def _cells(line: str) -> list[str]:
    """Split Markdown cells without treating escaped pipes as delimiters."""
    parts = re.split(r"(?<!\\)\|", line.strip())
    if parts and not parts[0].strip():
        parts.pop(0)
    if parts and not parts[-1].strip():
        parts.pop()
    return [part.strip() for part in parts]


def _plain_table(lines: list[str], max_words: int) -> list[str]:
    """Retain source cell order when no reliable Markdown header exists."""
    statements = []
    for line in lines:
        if not line.strip("|:- "):
            continue
        cells = [" ".join(c.replace(r"\|", " vertical bar ").replace("|", " vertical bar ").split())
                 for c in _cells(line)]
        if cells:
            text = ": ".join([cells[0], ", ".join(cells[1:])]) if len(cells) > 1 else cells[0]
            statements.append(text.rstrip(".") + ".")
    return _split_long_text("\n\n".join(statements), max_words)


def _split_table(text: str, max_words: int = MAX_SLICE_WORDS) -> list[str]:
    """Emit complete Markdown tables, or plain source-ordered rows without headers."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    separator = next((i for i, line in enumerate(lines) if i > 0
                      and "---" in line and not line.strip("|:- ")), None)
    if separator is None and len(lines) > 1:
        labels = _cells(lines[0])
        explicit = re.compile(r"\b(?:metric|value|name|year|date|region|amount|unit|status)\b|^(?:19|20)\d{2}$", re.I)
        if len(labels) > 1 and all(explicit.search(label) for label in labels):
            separator = 1
            lines.insert(1, "| " + " | ".join(["---"] * len(labels)) + " |")
    if separator is None or not _cells(lines[0]):
        return _plain_table(lines, max_words)

    width = len(_cells(lines[0]))
    if width < 1:
        return _plain_table(lines, max_words)
    # Markdown permits one header row. Keep any additional source header rows
    # immediately after the separator and repeat them with each part.
    header = [lines[0], "| " + " | ".join(["---"] * width) + " |",
              *lines[1:separator]]
    rows = lines[separator + 1:]
    header_words = sum(word_units(line) for line in header)
    if header_words > max_words // 2:
        return _plain_table([*lines[:separator], *rows], max_words)
    capacity = max_words - header_words
    parts, grouped, used = [], [], 0
    for row in rows:
        cells = _cells(row)
        if len(cells) != width:
            if grouped:
                parts.append("\n".join([*header, *grouped]))
                grouped, used = [], 0
            parts.extend(_plain_table([row], capacity))
            continue
        cost = word_units(row)
        if grouped and used + cost > capacity:
            parts.append("\n".join([*header, *grouped]))
            grouped, used = [], 0
        if cost > capacity:
            # Split cell text, preserving column positions and the header.
            per_cell = max(1, capacity // width - 2)
            fragments = [_split_long_text(cell, per_cell) if cell else [""] for cell in cells]
            for n in range(max(map(len, fragments))):
                values = [" ".join(parts_[n].split()) if n < len(parts_) else "" for parts_ in fragments]
                parts.append("\n".join([*header, "| " + " | ".join(values) + " |"]))
        else:
            grouped.append(row)
            used += cost
    if grouped:
        parts.append("\n".join([*header, *grouped]))
    return parts or ["\n".join(header)]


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
                    chunks = _split_table(content, budget)
                    if context:
                        chunks = [f"{context}\n\n{part}" for part in chunks]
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
