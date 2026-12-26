"""Run once per evaluation with .venv/bin/python -m scripts.benchmark_find_holdout.

30 live /find queries. A hit requires an expected domain AND a topic pattern
in the title or URL path. No body verification. Provider fallbacks may cost extra.
"""
import asyncio
import json
import re
from pathlib import Path
from time import perf_counter
from urllib.parse import unquote, urlsplit

import httpx

from app.config import get_settings
from app.main import create_app
from app.schemas.common import CONTRACT_NAME, MAX_FIND_RESPONSE_BYTES
from app.schemas.find import FindResponse

# query | expected host suffix | topic pattern | optional role
CASES = [
    ("How do I get the last day of a month in Excel?", "support.microsoft.com", "eomonth", ""),
    ("How do I freeze two rows in Google Sheets?", "support.google.com", "freez", ""),
    ("How do I export a Notion workspace?", "notion.com", "export", ""),
    ("Where can I find Slack message retention settings?", "slack.com", "retention", ""),
    ("How do I recover a deleted Dropbox folder?", "dropbox.com", "recover|restor", ""),
    ("How to undo a sent message in Gmail", "support.google.com", "undo|send", ""),
    ("What is the US consumer price index for all urban consumers?", "bls.gov", "cpi|consumer.price", "finance"),
    ("Euro foreign exchange reference rates for Japanese yen", "ecb.europa.eu", "yen|jpy", "finance"),
    ("Where can I download World Bank GDP per capita data?", "worldbank.org", "gdp.per.capita|gdp.pcap", "finance"),
    ("How do I look up a public company's annual filings in EDGAR?", "sec.gov", "edgar|filings", "finance"),
    ("How much does Backblaze B2 object storage cost?", "backblaze.com", "pricing|cost", "finance"),
    ("What are the transaction fees for Square in person payments?", "squareup.com", "fees|pricing", "finance"),
    ("SQLite window functions ROW_NUMBER examples", "sqlite.org", "window", "engineering"),
    ("How can I join tables without duplicate keys in pandas?", "pandas.pydata.org", "merge|join", "engineering"),
    ("Rust ownership borrowing mutable references", "rust-lang.org", "borrow|reference", "engineering"),
    ("Go context.WithTimeout function", "go.dev", "context|timeout", "engineering"),
    ("How do I configure an Nginx reverse proxy?", "nginx.org", "proxy", "engineering"),
    ("HTTP 429 Too Many Requests specification RFC", "rfc-editor.org", "6585|429", "engineering"),
    ("How do I turn on two step verification in Outlook?", "support.microsoft.com", "two.step|verification", "security"),
    ("How do I review signed in devices on my Google account?", "support.google.com", "devices|signed.in", "security"),
    ("Bitwarden emergency access setup", "bitwarden.com", "emergency", "security"),
    ("Mozilla Firefox enhanced tracking protection settings", "mozilla.org", "tracking.protection", "security"),
    ("How do I enable FileVault on a Mac?", "support.apple.com", "filevault", "security"),
    ("Signal disappearing messages timer settings", "signal.org", "disappearing|timer", "security"),
    ("NASA Europa Clipper science objectives", "nasa.gov", "europa", ""),
    ("USGS earthquake catalog bulk download", "usgs.gov", "catalog|search|earthquake.data", ""),
    ("NOAA Mauna Loa atmospheric carbon dioxide monthly measurements", "noaa.gov", "co2|carbon.dioxide|mauna.loa", ""),
    ("Where can I download the Gaia DR3 star catalogue?", "esa.int", "gaia|dr3", ""),
    ("What is the definition of a kilogram in SI units?", "bipm.org", "kilogram|si.base", ""),
    ("How can I get a DOI's metadata via Crossref?", "crossref.org", "api|metadata", ""),
]


def matches(url, title, domain, topic):
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    return (host == domain or host.endswith("." + domain)) and bool(
        re.search(topic, unquote(parsed.path) + " " + title, re.I)
    )


async def main():
    if not get_settings().tavily_api_key:
        raise SystemExit("TAVILY_API_KEY is required")
    output = Path("data/find-holdout.json")
    output.parent.mkdir(exist_ok=True)
    rows = []
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()),
                                 base_url="http://benchmark") as client:
        for query, domain, topic, role in CASES:
            start = perf_counter()
            resp = await client.post("/find", json=dict(contract=CONTRACT_NAME, query=query,
                                                        role=role or None))
            ms = round(1000 * (perf_counter() - start))
            if "Retry-After" in resp.headers:
                raise SystemExit("Rate limited. Partial results saved.")
            results = FindResponse.model_validate_json(resp.content).results if resp.is_success else []
            rank = next((i for i, r in enumerate(results, 1)
                         if matches(r.url, r.title, domain, topic)), None)
            rows.append(dict(query=query, role=role, expected=domain, rank=rank, ms=ms,
                             status=resp.status_code, bytes=len(resp.content),
                             within_budget=len(resp.content) <= MAX_FIND_RESPONSE_BYTES,
                             top5=[(r.title, r.url) for r in results[:5]]))
            output.write_text(json.dumps(rows, indent=2))
            print(len(rows), rank, ms, flush=True)


if __name__ == "__main__":
    asyncio.run(main())
