"""Rank stored evidence using query coverage, proximity and BM25."""
import re
from collections.abc import Sequence

from rank_bm25 import BM25Plus

from app.models.slice import SliceRecord

_STOP = frozenset("the a an to from of for on in at is was are were and or by with what which how did does".split())


def tokens(text: str) -> list[str]:
    text = re.sub(r"\bfy[ -]?(?=(?:19|20)\d{2}\b)", "", text.casefold())
    return re.findall(r"\w+", text)


def row_label(content: str, terms: set[str]) -> str:
    best, label = 0, ""
    for line in content.splitlines():
        cells = re.split(r"(?<!\\)\|", line)
        if len(cells) < 2:
            continue
        cell = next((v.strip() for v in cells if v.strip()), "")
        label_tokens = set(tokens(cell))
        matches = len(terms.intersection(label_tokens))
        if matches:
            matches += 0.5 * matches / len(label_tokens)
        if matches > best:
            best, label = matches, cell.replace(r"\|", "|")
    return label[:100]


def _table_support(content: str, subject: set[str]) -> float:
    """Prefer requested row labels with actual values over narrative mentions."""
    covered = set()
    best = 0.0
    for line in content.splitlines():
        if "|" not in line or not any(c.isdigit() for c in line):
            continue
        cells = [v.strip() for v in re.split(r"(?<!\\)\|", line) if v.strip()]
        if len(cells) < 2 or not any(re.search(r"\d", c) for c in cells[1:]):
            continue
        label = set(tokens(cells[0])) - _STOP
        matches = subject & label
        if not matches:
            continue
        covered.update(matches)
        precision = len(matches) / len(label)
        best = max(best, precision * min(1, len(matches) / 2))
    return 0.62 * best + 0.40 * len(covered) / len(subject)


def readable_table(content: str) -> bool:
    """Check for a header immediately followed by a Markdown separator."""
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    for header, rule in zip(lines, lines[1:]):
        if "|" in header and "|" in rule:
            cells = rule.strip().strip("|").split("|")
            if cells and all(re.fullmatch(r":?-{3,}:?", c.strip()) for c in cells):
                return True
    return False


def requested_table_rows(content: str, query: str) -> int:
    """Count distinct requested row labels with numeric values."""
    phrase = " " + " ".join(tokens(query)) + " "
    matched = set()
    for line in content.splitlines():
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line) if c.strip()]
        if len(cells) < 2 or not any(re.search(r"\d", c) for c in cells[1:]):
            continue
        label = " ".join(tokens(cells[0]))
        if len(label.split()) >= 2 and f" {label} " in phrase:
            matched.add(label)
    return len(matched)


def factual_prose(content: str, subject: set[str], years: set[str]) -> float:
    """Reward a relevant statement with a non-year numeric value."""
    best = 0.0
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", content):
        words = set(tokens(sentence))
        overlap = len(subject & words) / max(1, len(subject))
        numbers = re.findall(r"\b\d+(?:\.\d+)?\b", sentence)
        if overlap and any(number not in years and not re.fullmatch(r"(?:19|20)\d{2}", number)
                           for number in numbers):
            best = max(best, overlap * (1 if not years or years & words else 0.4))
    return best


_MONTH = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
_FULL_DATE = re.compile(r"\b(?:\d{1,2}\s+" + _MONTH + r"\s+\d{4}|"
                        + _MONTH + r"\s+\d{1,2},?\s+\d{4})\b", re.I)


def requested_date_support(query: str, title: str, content: str) -> float:
    match = re.search(r"\b(?:birth date|date of birth|when was .+? born)\b", query, re.I)
    if not match:
        return 0.0
    subject = set(tokens(query[:match.start()])) - _STOP - {"when", "was"}
    if not subject or not subject <= set(tokens(title)):
        return 0.0
    # A leading biographical date range or explicitly labeled birth date.
    for date in _FULL_DATE.finditer(content[:700]):
        before = content[max(0, date.start() - 45):date.start()]
        after = content[date.end():date.end() + 8]
        if re.search(r"\b(?:born|birth|b\.?)\b", before, re.I) or (
            "(" in before and re.match(r"\s*[–—-]\s*\d", after)
        ):
            return 0.9
    return 0.0


def outline_title(record: SliceRecord, terms: set[str]) -> str:
    if getattr(record, "kind", None) == "table" and re.fullmatch(
        r"Table \d+(?: \(part \d+/\d+\))?", record.title
    ):
        label = row_label(record.content, terms)
        if label:
            return f"{record.title} — {label}"
    if (getattr(record, "kind", None) == "section"
            and (re.search(r"\bpart \d+/\d+\b", record.title, re.I)
                 or record.title == "Selected passages")):
        # Generic part numbers give the caller little help choosing /open.
        # Use a short verbatim excerpt from the stored passage.
        wanted = terms - _STOP
        sentences = re.split(r"(?<=[.!?])\s+|\n+", record.content)
        candidates = []
        for sentence in sentences:
            sentence = sentence.strip()
            overlap = len(wanted & set(tokens(sentence)))
            if overlap >= 2:
                candidates.append((overlap, bool(re.search(r"\d", sentence)), sentence))
        if candidates:
            excerpt = max(candidates, key=lambda c: (c[0], c[1]))[2]
            if len(excerpt) > 110:
                excerpt = excerpt[:110].rsplit(" ", 1)[0] + "…"
            return f"{record.title} — {excerpt}"
    return record.title


class RankingService:
    """Body matches matter more than boilerplate repeated in slice titles."""

    @staticmethod
    def rank_slices(query: str, slices: Sequence[SliceRecord]) -> list[SliceRecord]:
        terms = tokens(query)
        wanted = set(terms) - _STOP or set(terms)
        if not slices or not wanted:
            return sorted(slices, key=lambda r: r.ordinal)
        years = {w for w in wanted if re.fullmatch(r"(19|20)\d\d", w)}
        subject = wanted - years or wanted
        bodies = [tokens(s.content) for s in slices]
        corpus = [tokens(s.title) + body or [""] for s, body in zip(slices, bodies)]
        scores = BM25Plus(corpus, delta=0).get_scores(sorted(wanted))
        peak = max(scores) or 1
        phrase = query.casefold().strip()
        ranked = []
        for item, body, raw in zip(slices, bodies, scores):
            present = set(body)
            coverage = len(subject & present) / len(subject)
            # Measure terms clustered together instead of rewarding repetition.
            positions = [(i, w) for i, w in enumerate(body) if w in subject]
            last = {}
            nearby = 0
            for i, word in positions:
                last[word] = i
                if len(last) > nearby:
                    last = {w: j for w, j in last.items() if i - j <= 24}
                    nearby = max(nearby, len(last))
            score = 0.38 * raw / peak + 0.32 * coverage + 0.20 * nearby / len(subject)
            if phrase in item.content.casefold():
                score += 0.18
            if years:
                score += 0.25 * len(years & present) / len(years)
            title_terms = tokens(re.sub(r"^\d+(?:\.\d+)*\.\s+", "", item.title))
            if len(title_terms) >= 2 and f" {' '.join(title_terms)} " in f" {' '.join(terms)} ":
                score += 0.65
            if getattr(item, "kind", None) == "section":
                score += 0.18 * factual_prose(item.content, subject, years)
                if item.structural_path and item.structural_path.startswith("passages:"):
                    score += 0.45
                if re.search(r"\b(?:this report discusses|this guide covers|see (?:the )?table of contents)\b",
                             item.content, re.I):
                    score -= 0.2
                if re.search(r"\b(?:fine print|footnote|see also|table of contents|appendix)\b",
                             item.title, re.I):
                    score -= 0.25
                if (
                    wanted & {"pricing", "price", "cost", "costs", "plan", "plans", "rate", "rates"}
                    and not re.search(r"(?:\$\d|\bfree\b|\bper\s+(?:month|million|request|gb|seat))", item.content, re.I)
                ):
                    score -= 0.20
            score += 3.0 * requested_date_support(query, item.title, item.content)
            if getattr(item, "kind", None) == "chart" and (raw > 0 or coverage > 0):
                score += 0.30
                if re.search(r"\d", item.content):
                    score += 0.15
            if getattr(item, "kind", None) == "table":
                support = _table_support(item.content, subject)
                score += support
                row_count = requested_table_rows(item.content, query)
                if row_count >= 2:
                    score += 2.0 + min(row_count, 5) * 0.3
                # A combined financial metric may use a longer label than the
                # query. Require multiple numeric rows and the requested years.
                header = set(tokens("\n".join(item.content.splitlines()[:5])))
                matching_rows = 0
                for line in item.content.splitlines():
                    if "|" in line:
                        cells = [c.strip() for c in line.split("|") if c.strip()]
                    else:
                        cells = [c.strip() for c in line.split(":", 1)]
                    if len(cells) < 2 or not re.search(r"\d", " ".join(cells[1:])):
                        continue
                    label = set(tokens(cells[0])) - _STOP
                    if len(label & subject) >= 2 and len(label & subject) / len(label) >= 0.5:
                        matching_rows += 1
                if matching_rows >= 2 and years and years <= header:
                    score += 3.0
                if "(selected rows)" in item.title and support:
                    score += 0.8
                if support and any(re.fullmatch(r"(?:19|20)\d{2}", w)
                                   for w in tokens(item.content.split("\n", 1)[0])):
                    for line in item.content.splitlines():
                        cells = [c.strip() for c in line.split("|") if c.strip()]
                        if len(cells) < 2 or not re.search(r"\d", " ".join(cells[1:])):
                            continue
                        label = tokens(cells[0])
                        if len(label) >= 2 and f" {' '.join(label)} " in f" {' '.join(terms)} ":
                            score += 0.85
                            break
                if readable_table(item.content):
                    score += 0.25 if (raw > 0 or coverage > 0 or support > 0) else 0.12
                    if (
                        wanted & {"pricing", "price", "cost", "costs", "plan", "plans", "seat", "seats",
                                  "rate", "rates", "limit", "limits", "medals", "bronze", "gold", "silver",
                                  "goals", "population", "assets", "revenue", "finance", "workers"}
                        and re.search(r"(?:\$\d|\b\d+(?:,\d{3})*(?:\.\d+)?\b)", item.content)
                    ):
                        score += 0.45
                elif "|" in item.content:
                    score -= 0.35
                # Matching the fiscal column and a numeric row together is
                # stronger evidence than repeating a report title in prose.
                if support and years:
                    header = set(tokens("\n".join(item.content.splitlines()[:3])))
                    score += 0.3 * support * len(header & years) / len(years)
            if len(re.findall(r"(?m)^\s*\d+(?:\.\d+)*\.\s+[^\n]{2,90}$", item.content)) >= 6:
                score -= 0.65  # A dense index of numbered headings rarely contains the answer.
            ranked.append((score, item))
        return [item for _, item in sorted(ranked, key=lambda pair: (-pair[0], pair[1].ordinal))]


def needs_semantic_ranking(mode: str, query: str, ranked: Sequence[SliceRecord]) -> bool:
    """Skip inference on unambiguous lexical hits without loading FastEmbed."""
    if len(ranked) < 2 or mode == "bm25":
        return False
    if mode == "hybrid":
        return True
    terms = tokens(query)
    wanted = set(terms) - _STOP
    if not wanted:
        return False
    first = ranked[0]
    title = tokens(first.title)
    if terms == title and not any(tokens(s.title) == title for s in ranked[1:]):
        return False
    # Require every meaningful term (including years) and a unique matching slice.
    def covers(item):
        return wanted.issubset(tokens(item.title + " " + item.content))

    if not covers(first):
        return True
    return any(covers(item) for item in ranked[1:])
