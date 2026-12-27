"""Extract ordered sections, tables, and chart labels from HTML."""

from dataclasses import dataclass, field
from email.message import Message
from io import BytesIO
import re
from urllib.parse import urljoin
from urllib.parse import urlsplit

from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from bs4.dammit import EncodingDetector

from app.services.visibility import remove_hidden
from app.services.document_metadata import document_dates, structured_dates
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


def _decode_document(payload: bytes, content_type: str) -> str:
    if payload.startswith(b"\xef\xbb\xbf"):
        return payload.decode("utf-8-sig", errors="replace")
    if payload.startswith((b"\xff\xfe", b"\xfe\xff")):
        return payload.decode("utf-16", errors="replace")
    metadata = Message()
    metadata["Content-Type"] = content_type
    charset = metadata.get_content_charset()
    if not charset and metadata.get_content_type() in {"text/html", "application/xhtml+xml", "application/xml", "text/xml"}:
        charset = EncodingDetector.find_declared_encoding(payload, is_html=True)
    if charset:
        try:
            return payload.decode(charset, errors="replace")
        except (LookupError, ValueError):
            pass
    return payload.decode("utf-8", errors="replace")


def _clean_text(value: str) -> str:
    return " ".join(value.split())


def _span(cell: Tag, name: str) -> int:
    try:
        return min(256, max(1, int(cell.get(name, 1))))
    except (TypeError, ValueError):
        return 1


def _table_text(table: Tag) -> str:
    rows: list[list[str]] = []
    header_count = 0
    occupied_until: dict[int, int] = {}
    for index, row in enumerate(table.find_all("tr")):
        if row.find_parent("table") is not table:
            continue
        if row.find_parent("tfoot") is not None:
            continue
        nodes = row.find_all(["th", "td"], recursive=False)
        cells: list[str] = []
        for cell in nodes:
            # Reserve merged columns without repeating monetary amounts.
            while occupied_until.get(len(cells), 0) > index:
                cells.append("")
            start = len(cells)
            width = _span(cell, "colspan")
            height = _span(cell, "rowspan")
            cells.append(_block_text(cell).replace("|", r"\|"))
            cells.extend([""] * (width - 1))
            if height > 1:
                for column in range(start, start + width):
                    occupied_until[column] = index + height
        if not any(cells):
            continue
        if len(rows) == header_count and (
            row.find_parent("thead") is not None
            or all(cell.name == "th" and cell.get("scope") != "row" for cell in nodes)
        ):
            header_count += 1
        rows.append(cells)
    if not rows:
        return ""
    width = max(map(len, rows))
    lines = ["| " + " | ".join(row + [""] * (width - len(row))) + " |" for row in rows]
    if header_count:
        lines.insert(header_count, "| " + " | ".join(["---"] * width) + " |")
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


def _number_lists(soup: BeautifulSoup) -> None:
    def integer(value, default):
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    for listing in soup.find_all("ol"):
        items = listing.find_all("li", recursive=False)
        step = -1 if listing.has_attr("reversed") else 1
        number = integer(listing.get("start"), len(items) if step < 0 else 1)
        for item in items:
            number = integer(item.get("value"), number)
            item.insert(0, f"{number}. ")
            number += step


_SCALE = re.compile(r"\b(?:thousands?|millions?|billions?)\b", re.I)
_UNIT_NOTE = re.compile(
    r"\s*\(?(?:(?:all )?(?:amounts|figures|values|numbers|data) (?:are )?)?"
    r"(?:(?:stated |expressed )?in )?(?:(?:USD|EUR|GBP|JPY|US\$|[$€£¥])\s*)?"
    r"(?:thousands?|millions?|billions?)(?: of (?:dollars|euros|pounds))?"
    r"(?:,? except (?:for )?(?:per.share|share and per.share) (?:amounts|data))?\)?[.:]?",
    re.I,
)


def _section_blocks(root: Tag, *, include_direct: bool = False):
    """Read each text node once, flushing inline text at block boundaries."""
    blocks = {"div", "p", "li", "blockquote", "dt", "dd", "article", "section",
              "main", "summary", "details", "figcaption", "header", "footer"}
    headings = {"h1", "h2", "h3", "h4", "h5", "h6"}
    boundaries = blocks | headings | {"table", "pre", "br", "svg"}
    # An explicit stack also handles deeply nested layouts without recursion.
    stack = [(root, include_direct)]
    inline = []
    while stack:
        node, active = stack.pop()
        if isinstance(node, NavigableString):
            if active and not isinstance(node, Comment):
                inline.append(str(node))
            continue
        if node is None or node.name in boundaries:
            # Inline tags do not introduce whitespace (for example $49<sup>.99</sup>).
            text = _clean_text("".join(inline))
            inline.clear()
            if text:
                yield "text", text
        if node is None or node.name in {"table", "svg", "br"}:
            continue
        if (node.get("role") == "img" and node.get("aria-label")
                and not node.find_parent("figure")
                and _clean_text(node.get_text()) == _clean_text(node["aria-label"])):
            # The chart slice already includes this exact accessible label.
            continue
        # A media figure already supplies this caption in its chart slice.
        if node.name == "figcaption" and node is not root:
            figure = node.find_parent("figure")
            if figure and figure.find(["img", "svg", "canvas"]):
                continue
        if node.name in headings:
            yield node.name, _clean_text(node.get_text())
        elif node.name == "pre":
            yield "pre", _format_pre(node)
        else:
            if node.name in blocks:
                stack.append((None, False))
                active = True
            stack.extend((child, active) for child in reversed(node.contents))
    if inline:
        text = _clean_text("".join(inline))
        if text:
            yield "text", text


def _block_text(node: Tag) -> str:
    """Preserve inline punctuation while separating paragraphs and line breaks."""
    if node.string is not None and not isinstance(node.string, Comment):
        return _clean_text(str(node.string))
    return " ".join(text for _, text in _section_blocks(node, include_direct=True))


def _prepare_svg_labels(soup: BeautifulSoup) -> None:
    """Keep accessible names and descriptions, discarding drawing internals."""
    graphics = soup.find_all("svg")
    if not graphics:
        return
    by_id = {tag["id"]: tag for tag in soup.find_all(id=True)}
    for graphic in graphics:
        if graphic.find_parent("svg"):
            continue

        def referenced(attribute):
            return " ".join(by_id[key].get_text(" ", strip=True)
                            for key in graphic.get(attribute, "").split() if key in by_id)

        title = graphic.find("title", recursive=False)
        desc = graphic.find("desc", recursive=False)
        name = (referenced("aria-labelledby") or graphic.get("aria-label")
                or (title.get_text(" ", strip=True) if title else ""))
        description = referenced("aria-describedby") or (desc.get_text(" ", strip=True) if desc else "")
        labels = dict.fromkeys(_clean_text(value) for value in (name, description) if value)
        graphic.clear()
        if labels:
            graphic["aria-label"] = " — ".join(labels)


def section_evidence(section: dict) -> str:
    """Retain source headings when a section loses its separate title."""
    content = section["content"].strip()
    title = section["title"].strip()
    if section.get("heading") and title and title not in content.splitlines():
        return f"{title}\n\n{content}"
    return content


def _merge_tiny_sections(sections: list[dict], min_words: int = 12, intro_min_words: int = 20) -> list[dict]:
    """Merge tiny heading-only or breadcrumb fragments into adjacent real sections."""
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
                stub_text = section_evidence(stub)
                # Skip a stub that only repeats its own heading or the target heading.
                if stub_text and stub_text.casefold() != section["title"].casefold():
                    prefix_parts.append(stub_text)
            if prefix_parts:
                section["content"] = "\n\n".join([*prefix_parts, section_evidence(section)])
            pending.clear()
        merged.append(section)

    if pending:
        tail_text = "\n\n".join(section_evidence(s) for s in pending)
        if merged and tail_text:
            merged[-1]["content"] = f"{merged[-1]['content']}\n\n{tail_text}"
        elif tail_text:
            # All sections on the page were tiny; keep the first with combined content.
            first = pending[0]
            first["content"] = tail_text
            merged.append(first)

    return merged


def _markdown_separator(header: str, separator: str) -> bool:
    def cells(line):
        return re.split(r"(?<!\\)\|", line.strip().strip("|"))

    rules = cells(separator)
    return len(rules) == len(cells(header)) and all(
        re.fullmatch(r":?-{3,}:?", rule.strip()) for rule in rules
    )


class ExtractionService:
    """Extract HTML, XML, text, Markdown, and searchable PDF content."""

    def extract(self, html: str | bytes, url: str, content_type: str = "text/html") -> ExtractedDocument:
        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type == "application/pdf":
            return self._extract_pdf(html if isinstance(html, bytes) else html.encode("latin-1", errors="replace"), url)
        text = _decode_document(html, content_type) if isinstance(html, bytes) else html
        if media_type in {"text/plain", "text/markdown", "text/x-markdown"}:
            return self._extract_plain_text(text, url, markdown=media_type != "text/plain")

        is_xml = (media_type in {"application/xml", "text/xml"} or media_type.endswith("+xml")
                  or text.lstrip("\ufeff \t\r\n").startswith("<?xml "))
        soup = BeautifulSoup(text, "xml" if is_xml else "lxml")
        hidden_text: list[str] = []
        remove_hidden(soup, hidden_text)
        structured = structured_dates(soup)
        for node in soup.select("script, style, noscript, template"):
            node.decompose()
        for node in soup.select("nav, aside, [role='banner'], [role='complementary'], [role='tablist'], [role='navigation'], [aria-hidden='true'], [hidden]"):
            hidden_text.append(node.get_text(" ", strip=True))
            node.decompose()

        for footer in soup.find_all("footer"):
            if not footer.find_parent("article"):
                hidden_text.append(footer.get_text(" ", strip=True))
                footer.decompose()
        for header in soup.find_all("header"):
            if not header.find_parent(["article", "main", "section"]):
                hidden_text.append(header.get_text(" ", strip=True))
                header.decompose()
        # Preserve powers represented by inline superscripts in standards.
        for sup in soup.find_all("sup"):
            if (isinstance(sup.previous_sibling, NavigableString)
                    and re.search(r"\d$", str(sup.previous_sibling))
                    and re.fullmatch(r"[+-]?\d+", sup.get_text()) and not sup.find("a")):
                sup.replace_with("^" + sup.get_text())
        _prepare_svg_labels(soup)

        # Navigation links and generic buttons are common on public pages.
        main = soup.find(["main", "article"]) or soup.body or soup
        heading = main.find("h1") or soup.title
        label = _clean_text(heading.get_text(" ", strip=True)).lower() if heading else ""
        body = _clean_text(main.get_text(" ", strip=True)).lower()
        # A public FAQ may discuss login requirements without being gated.
        prompt = re.compile(
            r"^(?:please )?(?:sign in|log in|login|sign-in|subscribers only|members only|subscribe to continue)\b"
        )
        login_heading = bool(prompt.match(label)) and "?" not in label
        login_form = main.select_one("input[type='password'], form[action*='login'], form[action*='signin']")
        gate = re.match(
            r"^(?:please )?(?:(?:sign in|log in|subscribe) to continue|(?:login|sign-in) required|"
            r"(?:subscribers|members) only(?=$|[.!:]|\s+(?:please )?(?:sign in|log in|subscribe)\b))\b(?!\s*\?)", body
        )
        login_page = (login_heading and login_form is not None) or (
            bool(gate) and len(body.split()) < 80 and not main.find("table")
        )
        # Keep forms until login detection has checked for a password field.
        for node in soup.select("form"):
            hidden_text.append(node.get_text(" ", strip=True))
            node.decompose()

        title = _clean_text((soup.title.get_text(" ", strip=True) if soup.title else ""))
        canonical = soup.find("link", rel=lambda value: value and "canonical" in value)
        canonical_url = urljoin(url, canonical.get("href", "")) if canonical else url
        published, modified = document_dates(soup, structured)

        _number_lists(soup)
        # Restrict section extraction to the article when a clear content
        # container exists. Page-wide navigation can bury the lead facts.
        root = (soup.select_one("#mw-content-text > .mw-parser-output") or soup.find("main")
                or soup.find("article") or soup.body or soup)
        sections: list[dict] = []
        current: dict | None = None
        preamble: list[str] = []
        for kind, text in _section_blocks(root):
            if not text:
                continue
            if kind.startswith("h"):
                if current:
                    sections.append(current)
                level = int(kind[1])
                current = {"title": text, "heading": True, "content": [], "path": f"h{level}:{text}", "level": level}
            elif current:
                current["content"].append(text)
            else:
                preamble.append(text)
        if current:
            sections.append(current)
        if preamble:
            sections.insert(0, {"title": title or "Introduction", "content": preamble, "path": "intro", "level": 1})
        normalized_sections = []
        pending_headings = []
        for section in sections:
            content = "\n\n".join(section["content"]).strip()
            if not content:
                pending_headings.append(section["title"])
                continue
            if pending_headings:
                content = "\n\n".join([*pending_headings, section["title"], content])
                pending_headings.clear()
            normalized_sections.append({**section, "content": content})
        if pending_headings:
            normalized_sections.append({**sections[-1], "content": "\n\n".join(pending_headings)})
        normalized_sections = _merge_tiny_sections(normalized_sections)

        tables: list[dict] = []
        for ordinal, table in enumerate(root.find_all("table")):
            content = _table_text(table)
            if content:
                caption = table.find("caption")
                heading = _block_text(caption) if caption else ""
                if not heading:
                    prev_heading = table.find_previous(["h1", "h2", "h3", "h4"])
                    if prev_heading and not prev_heading.find_parent(["nav", "aside", "header", "footer"]):
                        heading = _clean_text(prev_heading.get_text(" ", strip=True))
                # Keep explicitly stated units adjacent to this table. Never
                # borrow a scale from an unrelated paragraph or earlier table.
                context = [heading] if heading else []
                for footer in table.find_all("tfoot", recursive=False):
                    note = _block_text(footer)
                    if note and note not in context:
                        context.append(note)
                # Preserve explicitly marked notes immediately following a
                # table. Stop at any unrelated sibling or new heading.
                following = table.find_next_sibling()
                for _ in range(3):
                    if not following or following.name not in {"p", "div", "span"} or following.find("table"):
                        break
                    note = _block_text(following)
                    if not re.match(r"^(?:notes?\s*:|source\s*:|\(\d{1,2}\)|\[\d{1,2}\])", note, re.I):
                        break
                    if len(note) > 500 or sum(map(len, context)) + len(note) > 900:
                        break
                    if note not in context:
                        context.append(note)
                    following = following.find_next_sibling()
                previous = table.find_previous_sibling()
                if previous and previous.name in {"p", "div", "h2", "h3", "h4"}:
                    note = _block_text(previous)
                    if (len(note) <= 180 and not _SCALE.search(heading)
                            and _UNIT_NOTE.fullmatch(note)):
                        context.append(note)
                if urlsplit(url).hostname in {"sec.gov", "www.sec.gov"}:
                    # SEC financial statements often put units above the table wrapper.
                    for parent in [table, table.parent]:
                        prev = parent.find_previous_sibling()
                        if not prev or prev.name not in {"p", "div", "span"} or prev.find("table"):
                            continue
                        note = _clean_text(prev.get_text(" ", strip=True))
                        if 0 < len(note) <= 180 and _SCALE.search(note) and note not in context:
                            context.append(note)
                            break
                tables.append({"title": heading or f"Table {ordinal + 1}", "context": " — ".join(context),
                               "content": content, "path": f"table:{ordinal + 1}"})

        charts: list[dict] = []
        for ordinal, figure in enumerate(root.find_all("figure")):
            media = figure.find_all(["img", "svg", "canvas"])
            if not media:
                continue
            caption = figure.find("figcaption")
            labels = [_block_text(caption)] if caption else []
            labels.extend(item.get("alt") or item.get("aria-label", "") for item in media)
            unique = list(dict.fromkeys(_clean_text(value) for value in labels if value.strip()))
            if unique:
                charts.append({"title": unique[0], "content": "Chart or figure: " + " — ".join(unique),
                               "path": f"figure:{ordinal + 1}"})

        # Accessible charts are sometimes rendered without a <figure> wrapper.
        for ordinal, graphic in enumerate(root.select("[role='img'][aria-label], canvas[aria-label], svg[aria-label], img[alt], img[aria-label]")):
            if graphic.find_parent("figure"):
                continue
            label = _clean_text(graphic.get("alt") or graphic.get("aria-label", ""))
            if label:
                charts.append({"title": label, "content": f"Chart or figure: {label}", "path": f"graphic:{ordinal + 1}"})

        warnings: list[tuple[str, str]] = []
        if not normalized_sections and not tables and not charts:
            try:
                import trafilatura
                fallback = trafilatura.extract(str(soup), include_comments=False, include_tables=False)
            except Exception:
                fallback = None
            if fallback:
                normalized_sections.append({"title": title or "Main content", "content": fallback.strip(), "path": "fallback:main", "level": 1})
                warnings.append(("partial", "Page content was recovered with the article text fallback."))
            else:
                warnings.append(("partial", "No readable page content could be extracted."))
        if login_page:
            normalized_sections = []
            tables = []
            charts = []
            warnings = [("login_required", "This page appears to require sign-in; its protected content was not available.")]
        suspicious = detect_injection_warning("\n".join([*hidden_text, *(s["content"] for s in normalized_sections), *(t["content"] for t in tables), *(c["content"] for c in charts)]))
        if suspicious:
            warnings.append(("injection", suspicious))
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
        pending_heading = False

        def flush(final=False) -> None:
            nonlocal pending_heading
            content = "\n".join(paragraph_lines).strip()
            if final and pending_heading and not content:
                content = current_title
            if content:
                sections.append({"title": current_title, "content": content, "path": current_path, "level": 1,
                                 "heading": current_path.startswith("md:")})
                pending_heading = False
            paragraph_lines.clear()

        index = 0
        while index < len(lines):
            line = lines[index].strip()
            if markdown and re.match(r"^#{1,6}\s+\S", line):
                flush(final=True)
                pending_heading = True
                current_title = line.lstrip("# ").strip() or title
                current_path = f"md:{ordinal}:{current_title}"
                ordinal += 1
                index += 1
                continue
            if (markdown and "|" in line and index + 1 < len(lines)
                    and _markdown_separator(line, lines[index + 1])):
                flush()
                table_lines = [line, lines[index + 1].strip()]
                index += 2
                while index < len(lines) and "|" in lines[index]:
                    table_lines.append(lines[index].strip())
                    index += 1
                pending_heading = False
                tables.append({"title": current_title, "context": current_title if current_path.startswith("md:") else "",
                               "content": "\n".join(table_lines), "path": f"md-table:{len(tables) + 1}"})
                continue
            if line:
                paragraph_lines.append(line)
            else:
                flush()
            index += 1
        flush(final=True)
        warnings = [] if sections or tables else [("partial", "No readable document text could be extracted.")]
        return ExtractedDocument(title, url, raw_sections=sections, raw_tables=tables, warnings=warnings)

    def _extract_pdf(self, payload: bytes, url: str) -> ExtractedDocument:
        try:
            from pypdf import PdfReader

            reader = PdfReader(BytesIO(payload))
            metadata_title = str(reader.metadata.title).strip() if reader.metadata and reader.metadata.title else ""
            title = metadata_title or urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1] or "PDF document"
            sections = []
            skipped = 0
            for number, page in enumerate(reader.pages, start=1):
                # A broken font or image-only page must not discard other pages.
                content = ""
                for options in ({"extraction_mode": "layout", "layout_mode_space_vertically": False}, {}):
                    try:
                        content = (page.extract_text(**options) or "").strip()
                    except Exception:
                        continue
                    if content:
                        break
                if not content:
                    skipped += 1
                    continue
                sections.append({"title": f"{title} — page {number}", "content": content,
                                 "path": f"pdf:page:{number}", "level": 1})
            warnings = []
            if not sections:
                warnings.append(("partial", "The PDF contains no extractable text; it may be scanned or image-only."))
            elif skipped:
                warnings.append(("partial", f"{skipped} PDF pages had no readable text."))
            return ExtractedDocument(title, url, raw_sections=sections, warnings=warnings)
        except Exception:
            return ExtractedDocument("PDF document", url, warnings=[("partial", "The PDF could not be parsed into searchable text.")])
