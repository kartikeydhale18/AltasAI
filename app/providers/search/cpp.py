"""Resolve unambiguous std::vector comparisons to library reference topics."""
import re
from urllib.parse import urlsplit

DOMAINS = ("en.cppreference.com", "cplusplus.com")
MEMBERS = {"capacity", "reserve", "resize", "size", "max_size", "shrink_to_fit",
           "push_back", "emplace_back", "clear", "erase", "insert", "assign"}
ALGORITHMS = {"reverse", "sort", "rotate", "reverse_copy"}


def vector_topics(query: str) -> tuple[str, ...]:
    text = query.casefold()
    if not ("c++" in text or "std::vector" in text) or not re.search(r"\bvector\b", text):
        return ()
    if not re.search(r"\b(vs|versus|compare|comparison)\b", text):
        return ()
    names = [s for s in re.findall(r"\w+", text) if s in MEMBERS | ALGORITHMS]
    if len(set(names)) != 2 or not MEMBERS.intersection(names):
        return ()
    return tuple("std::vector::" + s if s in MEMBERS else "std::" + s
                 for s in dict.fromkeys(names))


def reference_topic(url: str) -> str | None:
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
    except ValueError:
        return None
    path = parsed.path.rstrip("/").removesuffix(".html")
    if host == "en.cppreference.com":
        path = path.removeprefix("/w")
        prefixes = {"/cpp/container/vector/": "std::vector::", "/cpp/algorithm/": "std::"}
    elif host in {"cplusplus.com", "www.cplusplus.com"}:
        prefixes = {"/reference/vector/vector/": "std::vector::", "/reference/algorithm/": "std::"}
    else:
        return None
    for prefix, namespace in prefixes.items():
        if path.startswith(prefix) and "/" not in path[len(prefix):]:
            return namespace + path[len(prefix):]
    return None
