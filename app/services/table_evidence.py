"""Select verbatim rows from one table when a comparison spans multiple parts."""
import re

from app.services.ranking_service import tokens
from app.services.slicing_service import MAX_SLICE_TOKENS
from app.utils.hashing import sha256_hex
from app.utils.token_estimator import estimate_tokens


def comparison_tables(tables: list[dict], query: str) -> list[dict]:
    """Keep original tables; append bounded, source-ordered views with their own IDs."""
    phrase = " " + " ".join(tokens(query)) + " "
    views = []
    for index, table in enumerate(tables):
        text = table["content"]
        lines = text.splitlines()
        separator = next((n for n, line in enumerate(lines) if "---" in line
                          and not line.strip("|:- ")), None)
        if separator is None or separator == 0:
            continue
        selected = []
        labels = set()
        for row in lines[separator + 1:]:
            cells = [c.strip() for c in re.split(r"(?<!\\)\|", row) if c.strip()]
            if len(cells) < 2:
                continue
            label = " ".join(tokens(cells[0]))
            words = label.split()
            # Also retain labels with a qualifier absent from the query, such
            # as "Net cash provided by operating activities". Require a
            # contiguous multiword match to avoid selecting unrelated rows.
            qualified_match = any(
                len(words) >= 3 and f" {' '.join(words[i:i+3])} " in phrase
                for i in range(max(0, len(words) - 2))
            )
            if (len(label) < 3 or label.isnumeric()
                    or (f" {label} " not in phrase and not qualified_match)):
                continue
            labels.add(label)
            selected.append(row)
        # A compact view also helps when a short table contains many competing
        # rows. Avoid duplicating tables that already consist of the matches.
        if len(labels) < 2 or len(selected) >= len(lines[separator + 1:]):
            continue
        content = "\n".join([*lines[:separator + 1], *selected])
        if estimate_tokens(table.get("context", "") + "\n" + content) > MAX_SLICE_TOKENS:
            continue
        views.append({**table, "title": table["title"][:160] + " (selected rows)",
                      "content": content, "path": f"selection:{index}:{sha256_hex(content)}"})
    return views


def align_periods(content: str) -> str:
    """Join numeric cells to period headings in spacer-heavy financial tables."""
    lines = content.splitlines()
    if len(lines) < 2 or any("---" in line and not line.strip("|:- ") for line in lines):
        return content
    rows = [[c.strip() for c in re.split(r"(?<!\\)\|", line.strip()[1:-1])] for line in lines]
    # SEC filings often put the unit on a separate row above the dates.
    unit = ""
    if (len(rows) >= 3 and len([c for c in rows[0] if c]) == 1
            and re.search(r"\b(?:thousands?|millions?|billions?)\b", rows[0][0], re.I)
            and len(re.findall(r"\b(?:19|20)\d{2}\b", " ".join(rows[1]))) >= 2):
        unit = rows.pop(0)[0]
    header = rows[0]
    dates = [i for i, c in enumerate(header) if re.search(r"\b(?:19|20)\d{2}\b", c)]
    if len(dates) < 2 or dates[0] == 0 or any(c and i not in dates and i != 0 for i,c in enumerate(header)):
        return content
    if any(len(row) != len(header) for row in rows):
        return content
    # Collapse only empty layout columns and adjacent currency/parenthesis markers.
    # Colspan headers often start one column before the value.
    starts = [1] + dates[1:] + [len(header)]
    for j in range(1, len(dates)):
        while starts[j] > dates[j-1]+1 and all(
                row[starts[j]-1] in {"", "$", "€", "£", "("} for row in rows[1:]):
            starts[j] -= 1
    label = unit or header[0] or "Metric"
    periods = [header[i] for i in dates]
    if unit and header[0]:
        periods = [f"{header[0]} {period}" for period in periods]
    output = [[label, *periods], ["---"] * (1+len(dates))]
    for row in rows[1:]:
        out = [row[0]]
        for a,b in zip(starts, starts[1:]):
            cells = [c for c in row[a:b] if c]
            if sum(c not in {"$", "€", "£", "(", ")", "%"} for c in cells) > 1:
                return content
            out.append("".join(cells))
        output.append(out)
    return "\n".join("| " + " | ".join(row) + " |" for row in output)
