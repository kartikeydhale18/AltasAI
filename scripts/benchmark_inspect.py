"""Run from repository root with python -m scripts.benchmark_inspect."""
import json
import os
import tempfile
from pathlib import Path
from time import perf_counter
from statistics import median

os.environ.setdefault("HF_HUB_OFFLINE", "1")
from app.config import get_settings
from app.database.db import init_db
from app.services import hybrid
from app.services.inspection_service import InspectionService
from app.services import inspection_service
from unittest.mock import patch
from app.services.fetch_service import FetchedPage

# Each row is a heading, evidence, paraphrased question and unique answer.
ROWS = [
    ("Refund window", "Returns are accepted within 31 days.", "How long can I get my money back?", "31 days"),
    ("Shipping", "Standard delivery takes 6 days.", "When will my package arrive?", "6 days"),
    ("Warranty", "Manufacturing defects are covered for 18 months.", "How long is a broken product protected?", "18 months"),
    ("Membership fee", "Annual subscriptions cost $89.", "What do I pay each year to join?", "$89"),
    ("Support hours", "The help desk closes at 17:30.", "Until when can I speak to customer service?", "17:30"),
    ("Storage capacity", "Each account includes 45 GB.", "How much space do I get for files?", "45 GB"),
    ("Headcount", "The workforce comprises 814 employees.", "How many people work here?", "814"),
    ("Net income", "Profit after tax reached $21 million.", "What did the business earn after expenses?", "$21 million"),
    ("Revenue", "Gross sales totaled $170 million.", "How much did customers spend in total?", "$170 million"),
    ("Electricity use", "Power consumption amounted to 732 MWh.", "How much energy did operations require?", "732 MWh"),
    ("Staff turnover", "The annual attrition rate was 13 percent.", "What share of workers left their jobs?", "13 percent"),
    ("Training", "Professional development averaged 36 hours per employee.", "How much time did workers spend learning skills?", "36 hours"),
]


def cases():
    for case in json.loads(Path("tests/fixtures/readable_evidence.json").read_text()):
        yield "fixture", case["html"], case["query"], case["facts"]
    for start, step in ((0, 1), (6, 1), (0, -1), (6, -1)):
        rows = ROWS[start:start + 6][::step]
        html = "".join(f"<h2>{h}</h2><p>{s} This figure applies to the current reporting period and is based on the standard terms published in the annual overview. Earlier editions may use different definitions.</p>" for h, s, _, _ in rows)
        for heading, _, question, fact in rows:
            yield "exact", html, heading, [fact]
            yield "paraphrase", html, question, [fact]


def run(mode, path):
    get_settings().ranking_mode = mode
    init_db(path)
    service = InspectionService()
    service.pages.db_path = service.slices.db_path = path
    results = []
    counter = inspection_service.rerank
    for i, (group, html, query, facts) in enumerate(cases()):
        url = f"https://example.org/report/{i}"
        source = FetchedPage(url, 200, "text/html", html.encode(), "2025-01-01T00:00:00Z")
        times = []
        for repeat in range(4):
            if not repeat and mode != "bm25":
                with hybrid.get_db(path) as db:
                    db.execute("DELETE FROM slice_embeddings")
            before = counter.call_count
            start = perf_counter()
            out = service._process(source, url, query)
            times.append(round(1000 * (perf_counter() - start), 2))
            ids = [item.slice_id for item in out.outline]
            if not repeat:
                original = ids
            assert ids == original
        contents = [service.slices.get_by_url_and_slice_id(url, sid).content for sid in ids]
        rank = next((j for j, text in enumerate(contents, 1) if all(f in text for f in facts)), None)
        results.append(dict(group=group, case=i, query=query, semantic=counter.call_count > before, slices=len(ids), rank=rank,
                            first_ms=times[0], warm_ms=median(times[1:])))
    return results


if __name__ == "__main__":
    start = perf_counter()
    if hybrid._load() is None:
        raise RuntimeError("Install FastEmbed and cache the BGE model first")
    print("Model load seconds", round(perf_counter() - start, 3))
    # Fail loudly if the production fallback would mask an inference error.
    def fail(*args):
        raise RuntimeError("Hybrid fallback during benchmark")
    hybrid._log.exception = fail
    with tempfile.TemporaryDirectory() as folder:
        for mode in ("bm25", "hybrid", "adaptive"):
            with patch.object(inspection_service, "rerank", wraps=hybrid.rerank):
                rows = run(mode, Path(folder) / (mode + ".db"))
            for group in ("fixture", "exact", "paraphrase"):
                sample = [r for r in rows if r["group"] == group]
                print(mode, group, "slices", [r["slices"] for r in sample],
                      "ranks", [r["rank"] for r in sample])
            active = [r for r in rows if r["slices"] > 1]
            print(mode, "multi-slice median ms first/warm",
                  *(median(r[k] for r in active) for k in ("first_ms", "warm_ms")))
            print("semantic calls per pass", sum(r["semantic"] for r in rows))
            Path(f"benchmark_inspect_{mode}.json").write_text(json.dumps(rows, indent=2) + "\n")
