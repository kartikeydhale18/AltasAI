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
        if estimate_tokens(text) <= MAX_SLICE_TOKENS:
            continue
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
            if len(label) < 3 or label.isnumeric() or f" {label} " not in phrase:
                continue
            labels.add(label)
            selected.append(row)
        if len(labels) < 2:
            continue
        content = "\n".join([*lines[:separator + 1], *selected])
        if estimate_tokens(table.get("context", "") + "\n" + content) > MAX_SLICE_TOKENS:
            continue
        views.append({**table, "title": table["title"][:160] + " (selected rows)",
                      "content": content, "path": f"selection:{index}:{sha256_hex(content)}"})
    return views
