"""Build bounded, source-ordered views of related passages on one page."""
import re

from app.services.ranking_service import tokens
from app.utils.hashing import sha256_hex
from app.utils.token_estimator import estimate_tokens

_IGNORE = set("the a an and or of in on at for to from by with what which how is was were are did does".split())


def section_views(sections: list[dict], query: str) -> list[dict]:
    """Return a view only when separate sections add distinct query evidence."""
    wanted = set(tokens(query)) - _IGNORE
    wanted = {w for w in wanted if not re.fullmatch(r"(?:19|20)\d{2}", w)}
    if len(wanted) < 3:
        return []
    candidates = []
    for index, section in enumerate(sections):
        for position, paragraph in enumerate(re.split(r"\n\s*\n", section["content"])):
            paragraph = paragraph.strip()
            matches = wanted & set(tokens(paragraph))
            if len(matches) >= 2 and estimate_tokens(paragraph) <= 250:
                candidates.append((index, position, paragraph, matches))
    if not candidates:
        return []
    covered, chosen = set(), []
    while candidates and len(chosen) < 4:
        best = max(candidates, key=lambda c: (len(c[3] - covered), len(c[3]), -c[0], -c[1]))
        if not best[3] - covered:
            break
        candidates.remove(best)
        chosen.append(best)
        covered.update(best[3])
    if len({c[0] for c in chosen}) < 2:
        return []
    parts = []
    for index, _, paragraph, _ in sorted(chosen, key=lambda c: (c[0], c[1])):
        heading = sections[index].get("title", "")
        parts.append(f"{heading}\n\n{paragraph}" if heading else paragraph)
    content = "\n\n".join(parts)
    if estimate_tokens(content) > 650:
        return []
    return [{"title": "Selected passages", "content": content,
             "path": "passages:" + sha256_hex(content)}]
