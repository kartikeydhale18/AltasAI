"""Page-level structured metadata. Never execute scripts or infer dates from fetch time."""
import json

from app.utils.dates import parse_iso_date


def structured_dates(soup):
    dates = {}
    for tag in soup.select('script[type="application/ld+json"]'):
        raw = tag.string
        if not raw or len(raw) > 512_000:
            continue
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        nodes = data if isinstance(data, list) else [data]
        for node in nodes:
            if not isinstance(node, dict):
                continue
            graph = node.get("@graph")
            if isinstance(graph, list):
                nodes.extend(graph)
            kind = node.get("@type")
            if not isinstance(kind, str) or kind not in {
                "Article", "NewsArticle", "BlogPosting", "TechArticle", "Report", "WebPage", "ScholarlyArticle"
            }:
                continue
            for key in ("datePublished", "dateModified"):
                value = node.get(key)
                if isinstance(value, str) and (date := parse_iso_date(value)):
                    dates.setdefault(key, set()).add(date)
    return {k: next(iter(v)) for k, v in dates.items() if len(v) == 1}


def document_dates(soup, structured):
    dates = {}
    for tag in soup.select("meta[content], time[datetime]"):
        key = (tag.get("property") or tag.get("name") or tag.get("itemprop") or "").lower()
        stamp = tag.get("content") or tag.get("datetime")
        if not stamp:
            continue
        if key in {"article:published_time", "datepublished", "date"}:
            field = "datePublished"
        elif key in {"article:modified_time", "datemodified", "last-modified"}:
            field = "dateModified"
        else:
            continue
        if value := parse_iso_date(stamp):
            dates.setdefault(field, value)
    result = {**structured, **dates}
    return result.get("datePublished"), result.get("dateModified")
