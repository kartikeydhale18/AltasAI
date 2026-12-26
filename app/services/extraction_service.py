"""Extract ordered sections, tables, and chart labels from HTML."""

from dataclasses import dataclass, field
from io import BytesIO
import re
from urllib.parse import urljoin
from urllib.parse import urlsplit

from bs4 import BeautifulSoup, Comment, Tag

from app.utils.dates import parse_iso_date
from app.utils.security import detect_injection_warning, strip_injection_blocks

_WHITE_COLOR_VALUES = {
    "white", "#fff", "#ffffff", "#fefefe", "#fdfdfd",
    "rgb(255,255,255)", "rgba(255,255,255,1)", "transparent",
}


def _parse_inline_style(style: str) -> dict[str, str]:
    props: dict[str, str] = {}
    for part in style.split(";"):
        if ":" not in part:
            continue
        key, val = part.split(":", 1)
        key = key.strip().lower()
        val = re.sub(r"\s+", "", val.strip().lower())
        if key:
            props[key] = val
    return props


def _is_visually_hidden(node: Tag) -> bool:
    """Detect common inline-CSS techniques used to hide prompt injections."""
    style = node.get("style")
    if not style or not isinstance(style, str):
        return False
    props = _parse_inline_style(style)
    if props.get("display") == "none":
        return True
    if props.get("visibility") == "hidden":
        return True
    opacity = props.get("opacity")
    if opacity is not None:
        try:
            if float(opacity) == 0.0:
                return True
        except ValueError:
            pass
    font_size = props.get("font-size", "")
    if re.fullmatch(r"0+(?:\.0+)?(?:px|pt|em|rem|%)?", font_size):
        return True
    color = props.get("color", "")
    bg = props.get("background-color") or props.get("background", "")
    if color in _WHITE_COLOR_VALUES and (not bg or bg in _WHITE_COLOR_VALUES):
        return True
    if color and bg and color == bg:
        return True
    for pos_prop in ("left", "top", "text-indent"):
        val = props.get(pos_prop, "")
        match = re.fullmatch(r"-(\d+)(?:px|em|rem)?", val)
        if match and int(match.group(1)) >= 999:
            return True
    return False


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


def _parse_span(value: str | None) -> int:
    try:
        span = int(value or 1)
    except (TypeError, ValueError):
        return 1
    return max(1, min(span, 32))


def _table_text(table: Tag) -> str:
    rows: list[list[str]] = []
    header_flags: list[bool] = []
    # col -> (remaining_rows, placeholder_text)
    pending_rowspans: dict[int, tuple[int, str]] = {}

    for tr in table.find_all("tr"):
        cell_nodes = tr.find_all(["th", "td"], recursive=False)
        if not cell_nodes and not pending_rowspans:
            continue

        row_cells: list[str] = []
        col = 0

        def consume_pending() -> None:
            nonlocal col
            while col in pending_rowspans:
                rem, placeholder = pending_rowspans[col]
                row_cells.append(placeholder)
                if rem <= 1:
                    del pending_rowspans[col]
                else:
                    pending_rowspans[col] = (rem - 1, placeholder)
                col += 1

        for cell in cell_nodes:
            consume_pending()
            cell_text = _clean_text(cell.get_text(" ", strip=True))
            colspan = _parse_span(cell.get("colspan"))
            rowspan = _parse_span(cell.get("rowspan"))
            for offset in range(colspan):
                val = cell_text if offset == 0 else ""
                row_cells.append(val)
                if rowspan > 1:
                    pending_rowspans[col] = (rowspan - 1, "")
                col += 1

        consume_pending()

        if any(row_cells):
            rows.append(row_cells)
            header_flags.append(bool(cell_nodes) and all(c.name == "th" for c in cell_nodes))

    if not rows:
        return ""
    width = max(map(len, rows))
    rows = [row + [""] * (width - len(row)) for row in rows]

    # Place the Markdown separator after the last contiguous leading header row.
    header_end: int | None = None
    if header_flags and header_flags[0]:
        header_end = 0
        while header_end + 1 < len(header_flags) and header_flags[header_end + 1]:
            header_end += 1
    else:
        first_header = next((i for i, is_h in enumerate(header_flags) if is_h), None)
        if first_header is not None:
            header_end = first_header

    def fmt(cells: list[str]) -> str:
        return "| " + " | ".join(cells) + " |"

    lines: list[str] = []
    if header_end is not None:
        for i in range(header_end + 1):
            lines.append(fmt(rows[i]))
        lines.append(fmt(["---" for _ in rows[header_end]]))
        for i in range(header_end + 1, len(rows)):
            lines.append(fmt(rows[i]))
    else:
        lines.extend(fmt(row) for row in rows)
    return "\n".join(lines)


def _format_pre(pre: Tag) -> str:
    clone = BeautifulSoup(str(pre), "lxml").find("pre") or pre
    for br in clone.find_all("br"):
        br.replace_with("\n")
    for line_el in clone.select("div, p, li, span.line, span.code-line, span.ec-line"):
        line_el.append("\n")
    raw = clone.get_text("", strip=False).replace("\r\n", "\n").strip("\n")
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


def _is_noise_stub(text: str) -> bool:
    """True for delimiter-only fragments like '---' or lone code fence openers."""
    stripped = text.strip()
    if not stripped:
        return True
    if stripped.startswith("```") and len(stripped.splitlines()) == 1:
        return True
    if re.fullmatch(r"[-*_=`~|•¶\s]+", stripped):
        return True
    return False


def _merge_tiny_sections(sections: list[dict], min_words: int = 12, intro_min_words: int = 20) -> list[dict]:
    """Merge tiny heading-only or breadcrumb fragments into adjacent real sections."""
    # Always drop pure delimiter/fence noise stubs even on large pages.
    sections = [s for s in sections if not _is_noise_stub(s["content"])]
    # Large heading collections are often changelogs, filings, or reference
    # indexes. Keep those addressable so query ranking can select entries near
    # the end of the source before applying the public slice cap.
    if len(sections) <= 1 or len(sections) > 50:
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
    """Extract HTML, XML, text, Markdown, and searchable PDF content."""

    def extract(self, html: str | bytes, url: str, content_type: str = "text/html") -> ExtractedDocument:
        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type == "application/pdf":
            return self._extract_pdf(html if isinstance(html, bytes) else html.encode("latin-1", errors="replace"), url)
        text = html.decode("utf-8", errors="replace") if isinstance(html, bytes) else html
        if media_type in {"text/plain", "text/markdown", "text/x-markdown"}:
            return self._extract_plain_text(text, url, markdown=media_type != "text/plain")

        # Explicit XML mode avoids BeautifulSoup's HTML/XML ambiguity warning.
        is_xml = media_type in {"application/xml", "text/xml"} or text.lstrip().startswith("<?xml")
        soup = BeautifulSoup(text, "xml" if is_xml else "lxml")
        hidden_text: list[str] = []
        # Capture and remove HTML comments before text extraction.
        for comment in soup.find_all(string=lambda s: isinstance(s, Comment)):
            hidden_text.append(str(comment))
            comment.extract()
        for node in soup.select("script, style, noscript, template"):
            node.decompose()
        for node in soup.select("nav, footer, header, aside, [role='tablist'], [role='navigation'], [aria-hidden='true'], [hidden]"):
            hidden_text.append(node.get_text(" ", strip=True))
            node.decompose()
        # Strip inline-CSS visually hidden elements (display:none, white-on-white, opacity:0, etc.).
        for node in list(soup.find_all(style=True)):
            if getattr(node, "attrs", None) is None:
                continue
            if _is_visually_hidden(node):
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
        # Check for real login gates inside main content BEFORE decomposing <form>.
        # Never treat a navbar "Sign in" button on a full article as a locked page.
        body_text = _clean_text(root.get_text(" ", strip=True)).lower()
        has_password_form = root.select_one(
            "input[type='password'], form[action*='login'], form[action*='signin']"
        ) is not None
        explicit_gate_phrases = (
            "sign in to continue",
            "log in to continue",
            "please sign in",
            "please log in",
            "login required",
            "sign-in required",
            "subscribers only",
            "members only",
            "subscribe to continue",
        )
        has_explicit_gate = any(phrase in body_text for phrase in explicit_gate_phrases)

        # Extract <figure> chart metadata BEFORE decomposing inline <svg> elements.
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

        # Accessible charts are sometimes rendered without a <figure> wrapper.
        for ordinal, graphic in enumerate(root.select("[role='img'][aria-label], canvas[aria-label]")):
            if graphic.find_parent("figure"):
                continue
            label = _clean_text(graphic.get("aria-label", ""))
            if label:
                charts.append({"title": label, "content": f"Chart or figure: {label}", "path": f"graphic:{ordinal + 1}"})

        for node in root.select("svg, form"):
            node.decompose()

        sections: list[dict] = []
        current: dict | None = None
        preamble: list[str] = []
        for element in root.find_all(["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "blockquote", "pre"], recursive=True):
            if element.find_parent(["table", "pre", "nav", "aside", "footer"]):
                continue
            if element.name == "pre":
                block_text = _format_pre(element)
            else:
                block_text = _clean_text(element.get_text(" ", strip=True))
            if not block_text:
                continue
            if element.name.startswith("h"):
                if current:
                    sections.append(current)
                level = int(element.name[1])
                current = {"title": block_text, "content": [], "path": f"h{level}:{block_text}", "level": level}
            elif current:
                current["content"].append(block_text)
            else:
                preamble.append(block_text)
        if current:
            sections.append(current)
        if preamble:
            sections.insert(0, {"title": title or "Introduction", "content": preamble, "path": "intro", "level": 1})
        normalized_sections = []
        removed_injection = False
        for section in sections:
            raw_content = "\n\n".join(section["content"]).strip()
            cleaned_content, stripped = strip_injection_blocks(raw_content)
            if stripped:
                removed_injection = True
            if cleaned_content:
                normalized_sections.append({**section, "content": cleaned_content})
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

        extracted_words = sum(len(s["content"].split()) for s in normalized_sections)
        login_page = (
            extracted_words < 120
            and not tables
            and not charts
            and (has_password_form or has_explicit_gate)
        )

        warnings: list[tuple[str, str]] = []
        if login_page:
            normalized_sections = []
            tables = []
            charts = []
            warnings = [("login_required", "This page appears to require sign-in; its protected content was not available.")]
        elif not normalized_sections and not tables and not charts:
            try:
                import trafilatura
                fallback = trafilatura.extract(text, include_comments=False, include_tables=False)
            except Exception:
                fallback = None
            if fallback:
                normalized_sections.append({"title": title or "Main content", "content": fallback.strip(), "path": "fallback:main", "level": 1})
                warnings.append(("partial", "Page content was recovered with the article text fallback."))
            else:
                warnings.append(("partial", "No readable page content could be extracted."))
        suspicious = detect_injection_warning("\n".join([*hidden_text, *(s["content"] for s in normalized_sections), *(t["content"] for t in tables)]))
        if suspicious or removed_injection:
            warnings.append((
                "injection",
                suspicious or "Suspicious instruction-like text aimed at an AI system was removed.",
            ))
        return ExtractedDocument(title, canonical_url, published, modified, normalized_sections, tables, charts, warnings)

    def _extract_plain_text(self, text: str, url: str, markdown: bool) -> ExtractedDocument:
        path_title = urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1]
        title = path_title or "Document"
        lines = text.splitlines()
        sections: list[dict] = []
        tables: list[dict] = []
        current_title = title
        current_path = "text:main"
        paragraph_lines: list[str] = []
        ordinal = 0

        def flush() -> None:
            content = "\n".join(paragraph_lines).strip()
            if content:
                sections.append({"title": current_title, "content": content, "path": current_path, "level": 1})
            paragraph_lines.clear()

        index = 0
        in_fence = False
        while index < len(lines):
            raw_line = lines[index]
            line = raw_line.strip()
            if markdown and line.startswith("```"):
                paragraph_lines.append(raw_line.rstrip())
                if in_fence:
                    in_fence = False
                    flush()
                else:
                    in_fence = True
                index += 1
                continue
            if in_fence:
                paragraph_lines.append(raw_line.rstrip())
                index += 1
                continue
            if markdown and re.fullmatch(r"[-*_]{3,}", line):
                flush()
                index += 1
                continue
            if markdown and line.startswith("#"):
                flush()
                current_title = line.lstrip("# ").strip() or title
                current_path = f"md:{ordinal}:{current_title}"
                ordinal += 1
                index += 1
                continue
            if markdown and "|" in line and index + 1 < len(lines) and set(lines[index + 1].strip()) <= set("|:- "):
                flush()
                table_lines = [line, lines[index + 1].strip()]
                index += 2
                while index < len(lines) and "|" in lines[index]:
                    table_lines.append(lines[index].strip())
                    index += 1
                tables.append({"title": current_title or f"Table {len(tables) + 1}", "content": "\n".join(table_lines), "path": f"md-table:{len(tables) + 1}"})
                continue
            if line:
                paragraph_lines.append(line)
            else:
                flush()
            index += 1
        flush()
        sections = _merge_tiny_sections(sections)
        warnings = [] if sections or tables else [("partial", "No readable document text could be extracted.")]
        return ExtractedDocument(title, url, raw_sections=sections, raw_tables=tables, warnings=warnings)

    def _extract_pdf(self, payload: bytes, url: str) -> ExtractedDocument:
        try:
            from pypdf import PdfReader

            reader = PdfReader(BytesIO(payload))
            metadata_title = str(reader.metadata.title).strip() if reader.metadata and reader.metadata.title else ""
            title = metadata_title or urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1] or "PDF document"
            sections = []
            for page_number, page in enumerate(reader.pages, start=1):
                content = (page.extract_text() or "").strip()
                if content:
                    sections.append({"title": f"{title} — page {page_number}", "content": content, "path": f"pdf:page:{page_number}", "level": 1})
            warnings = [] if sections else [("partial", "The PDF contains no extractable text; it may be scanned or image-only.")]
            return ExtractedDocument(title, url, raw_sections=sections, warnings=warnings)
        except Exception:
            return ExtractedDocument("PDF document", url, warnings=[("partial", "The PDF could not be parsed into searchable text.")])
