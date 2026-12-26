"""Run with .venv/bin/python -m scripts.benchmark_find_challenge.

Independent offline pair tests. Each first candidate is preferred by design.
Run each pair in both orders. A tie resolved by input order is not a pass.
"""
import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

from app.providers.search.base import RawSearchResult as Row
from app.providers.search.tavily import TavilySearchProvider
from app.schemas.find import FreshnessFilter
from app.services.search_service import SearchService


def cases():
    today = datetime.now(timezone.utc).date()
    def pair(label, query, preferred, other, **options):
        for index, row in enumerate((preferred, other)):
            if row.url == "https://example.org/article":
                row.url += f"/{index}"
        return label, query, [preferred, other], options

    def page(title, snippet="", age=None):
        stamp = (today - timedelta(days=age)).isoformat() if age is not None else None
        return Row("https://example.org/article", title, snippet, date=stamp)

    return [
        pair("Stable vs preview", "Python latest stable release",
             page("Python latest stable release", "Final production release", 20),
             page("Python latest stable release candidate", "Preview only", 1)),
        pair("Exact patch", "Node.js 20.11.1 release notes",
             page("Node.js 20.11.1 release notes"), page("Node.js 20.11.10 release notes")),
        pair("Upgrade direction", "Django migration from 4.2 to 5.0",
             page("Django migration from 4.2 to 5.0"), page("Django migration from 5.0 to 4.2")),
        pair("Negated dependency", "Export PDF without plugins",
             page("Export PDF without plugins"), page("Export PDF with plugins", "Not possible without plugins")),
        pair("API punctuation", "C# nullable types", page("C# nullable types"), page("C nullable types")),
        pair("Identifier order", "Python asyncio timeout_at",
             page("Python asyncio timeout_at"), page("Python asyncio at_timeout")),
        pair("Exact phrase", 'Cloud storage "request limits"',
             page("Cloud storage request limits"), page("Cloud storage limits request")),
        pair("Units", "Storage limit 100 MB", page("Storage limit 100 MB"), page("Storage limit 100 GB")),
        pair("Independent vs sponsored", "Storage pricing",
             page("Storage pricing"), page("Storage pricing", "Paid partnership with vendor")),
        pair("Disclosure negation", "Widget API",
             page("Widget API", "No affiliate links. Independent tests."),
             page("Widget API", "We may receive compensation for each sale.")),
        pair("Community vs docs", "Python asyncio",
             Row("https://docs.python.org/library/asyncio", "Python asyncio"),
             Row("https://forum.python.org/post", "Python asyncio")),
        pair("Stale official source", "Python release",
             page("Python release", age=10),
             Row("https://python.org/release", "Python release", date=str(today-timedelta(days=31))),
             freshness=FreshnessFilter(max_age_days=30)),
        pair("Undated official source", "Python release",
             page("Python release", age=10), Row("https://python.org/release", "Python release"),
             freshness=FreshnessFilter(max_age_days=30)),
        pair("Finance intent", "Storage service", page("Storage service billing"),
             page("Storage service encryption"), role="finance"),
        pair("Security intent", "Storage service", page("Storage service encryption"),
             page("Storage service billing"), role="security"),
        pair("Region-specific costs", "Storage pricing EU",
             page("Storage pricing EU"), page("Storage pricing US", "EU prices are separate")),
    ]


async def count_wins(query, rows, options):
    wins = 0
    for candidates in (rows, rows[::-1]):
        with patch.object(TavilySearchProvider, "search", AsyncMock(return_value=candidates)):
            results = await SearchService().find_sources(query, **options)
        wins += int(bool(results) and results[0].url == rows[0].url)
    return wins


async def main():
    counts = {"pass": 0, "order-sensitive": 0, "miss": 0}
    for label, query, rows, options in cases():
        wins = await count_wins(query, rows, options)
        status = ("miss", "order-sensitive", "pass")[wins]
        counts[status] += 1
        print(f"{status:16} {label}")
    print(counts)


if __name__ == "__main__":
    asyncio.run(main())
