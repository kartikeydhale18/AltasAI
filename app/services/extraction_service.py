"""Extract ordered sections, tables, and chart labels from HTML."""

from dataclasses import dataclass, field
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from app.utils.dates import parse_iso_date
from app.utils.security import detect_injection_warning


@dataclass(slots=True)
class ExtractedDocument:
    title: str
    canonical_url: str
    published_date: str | None = None
    modified_date: str | None = None
    raw_sections: list[dict] = field(default_factory=list)
    raw_tables: list[dict] = field(default_factory=list)
    raw_charts: list[dict] = field(default_factory=list)
    warnings: list[tuple[str, str]] = field(default_factory=list)


def _clean_text(value: str) -> str:
    return " ".join(value.split())


def _table_text(table: Tag) -> str:
    rows: list[list[str]] = []
    header_flags: list[bool] = []
    for row in table.find_all("tr"):
        cell_nodes = row.find_all(["th", "td"], recursive=False)
        cells = [_clean_text(cell.get_text(" ", strip=True)) for cell in cell_nodes]
        if any(cells):
            rows.append(cells)
            header_flags.append(bool(cell_nodes) and all(cell.name == "th" for cell in cell_nodes))
    if not rows:
        return ""
    width = max(map(len, rows))
    rows = [row + [""] * (width - len(row)) for row in rows]
    header_index = next((i for i, is_header in enumerate(header_flags) if is_header), None)

    def fmt(cells: list[str]) -> str:
        return "| " + " | ".join(cells) + " |"

    lines: list[str] = []
    if header_index is not None:
        header = rows[header_index]
        lines.extend([fmt(header), fmt(["---" for _ in header])])
        data_rows = rows[:header_index] + rows[header_index + 1:]
    else:
        data_rows = rows
    lines.extend(fmt(row) for row in data_rows)
    return "\n".join(lines)


def _format_pre(pre: Tag) -> str:
    raw = pre.get_text("", strip=False).replace("\r\n", "\n").strip("\n")
    lines = [line.rstrip() for line in raw.split("\n")]
    # Collapse runs of multiple blank lines while preserving code indentation.
    compact: list[str] = []
    blank_run = 0
    for line in lines:
        if not line.strip():
            blank_run += 1
            if blank_run <= 1:
                compact.append("")
        else:
            blank_run = 0
            compact.append(line)
    body = "\n".join(compact).strip("\n")
    return f"```\n{body}\n```" if body else ""


def _merge_tiny_sections(sections: list[dict], min_words: int = 12, intro_min_words: int = 20) -> list[dict]:
    """Merge tiny heading-only or breadcrumb fragments into adjacent real sections."""
    if len(sections) <= 1:
        return sections

    working = [dict(s) for s in sections]
    merged: list[dict] = []
    pending: list[dict] = []

    for section in working:
        word_count = len(section["content"].split())
        threshold = intro_min_words if section.get("path") == "intro" else min_words
        if word_count < threshold:
            pending.append(section)
            continue

        if pending:
            prefix_parts: list[str] = []
            for stub in pending:
                stub_text = stub["content"].strip()
                # Skip a stub that only repeats its own heading or the target heading.
                if stub_text and stub_text.casefold() != section["title"].casefold():
                    prefix_parts.append(stub_text)
            if prefix_parts:
                section["content"] = "\n\n".join([*prefix_parts, section["content"]])
            pending.clear()
        merged.append(section)

    if pending:
        tail_text = "\n\n".join(s["content"].strip() for s in pending if s["content"].strip())
        if merged and tail_text:
            merged[-1]["content"] = f"{merged[-1]['content']}\n\n{tail_text}"
        elif tail_text:
            # All sections on the page were tiny; keep the first with combined content.
            first = pending[0]
            first["content"] = tail_text
            merged.append(first)

    return merged


class ExtractionService:
    """Extract semantic page content, using Trafilatura when DOM text is sparse."""

    def extract(self, html: str, url: str) -> ExtractedDocument:
        soup = BeautifulSoup(html, "lxml")
        hidden_text: list[str] = []
        for node in soup.select("script, style, noscript, template, svg"):
            node.decompose()
        for node in soup.select("nav, footer, header, aside, form, [role='tablist'], [role='navigation'], [aria-hidden='true'], [hidden]"):
            hidden_text.append(node.get_text(" ", strip=True))
            node.decompose()

        title = _clean_text((soup.title.get_text(" ", strip=True) if soup.title else ""))
        canonical = soup.find("link", rel=lambda value: value and "canonical" in value)
        canonical_url = urljoin(url, canonical.get("href", "")) if canonical else url
        published = None
        modified = None
        for meta in soup.find_all("meta"):
            key = (meta.get("property") or meta.get("name") or "").lower()
            value = meta.get("content")
            if not value:
                continue
            if key in {"article:published_time", "datepublished", "date"} and published is None:
                published = parse_iso_date(value)
            if key in {"article:modified_time", "datemodified", "last-modified"} and modified is None:
                modified = parse_iso_date(value)

        root = soup.body or soup
        sections: list[dict] = []
        current: dict | None = None
        preamble: list[str] = []
        for element in root.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "blockquote", "pre"], recursive=True):
            if element.find_parent(["table", "pre", "nav", "aside", "footer"]):
                continue
            if element.name == "pre":
                text = _format_pre(element)
            else:
                text = _clean_text(element.get_text(" ", strip=True))
            if not text:
                continue
            if element.name.startswith("h"):
                if current:
                    sections.append(current)
                level = int(element.name[1])
                current = {"title": text, "content": [], "path": f"h{level}:{text}", "level": level}
            elif current:
                current["content"].append(text)
            else:
                preamble.append(text)
        if current:
            sections.append(current)
        if preamble:
            sections.insert(0, {"title": title or "Introduction", "content": preamble, "path": "intro", "level": 1})
        normalized_sections = []
        for section in sections:
            content = "\n\n".join(section["content"]).strip()
            if content:
                normalized_sections.append({**section, "content": content})
        normalized_sections = _merge_tiny_sections(normalized_sections)

        tables: list[dict] = []
        for ordinal, table in enumerate(root.find_all("table")):
            content = _table_text(table)
            if content:
                caption = table.find("caption")
                heading = _clean_text(caption.get_text(" ", strip=True)) if caption else ""
                if not heading:
                    prev_heading = table.find_previous(["h1", "h2", "h3", "h4"])
                    if prev_heading and not prev_heading.find_parent(["nav", "aside", "header", "footer"]):
                        heading = _clean_text(prev_heading.get_text(" ", strip=True))
                tables.append({"title": heading or f"Table {ordinal + 1}", "content": content, "path": f"table:{ordinal + 1}"})

        charts: list[dict] = []
        for ordinal, figure in enumerate(root.find_all("figure")):
            media = figure.find(["img", "svg", "canvas"])
            if not media:
                continue
            caption_tag = figure.find("figcaption")
            caption = _clean_text(caption_tag.get_text(" ", strip=True)) if caption_tag else ""
            label = _clean_text(media.get("alt", "") or media.get("aria-label", ""))
            if caption or label:
                charts.append({"title": caption or label or f"Figure {ordinal + 1}", "content": "Chart or figure: " + " — ".join(x for x in (caption, label) if x), "path": f"figure:{ordinal + 1}"})

        warnings: list[tuple[str, str]] = []
        if not normalized_sections and not tables and not charts:
            try:
                import trafilatura
                fallback = trafilatura.extract(html, include_comments=False, include_tables=False)
            except Exception:
                fallback = None
            if fallback:
                normalized_sections.append({"title": title or "Main content", "content": fallback.strip(), "path": "fallback:main", "level": 1})
                warnings.append(("partial", "Page content was recovered with the article text fallback."))
            else:
                warnings.append(("partial", "No readable page content could be extracted."))
        suspicious = detect_injection_warning("\n".join([*hidden_text, *(s["content"] for s in normalized_sections), *(t["content"] for t in tables)]))
        if suspicious:
            warnings.append(("injection", suspicious))
        return ExtractedDocument(title, canonical_url, published, modified, normalized_sections, tables, charts, warnings)
