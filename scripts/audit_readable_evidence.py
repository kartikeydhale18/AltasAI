"""Measure formatting and annotated fact retention on offline source fixtures."""
import json
from pathlib import Path
import re

from app.services.extraction_service import ExtractionService
from app.services.ranking_service import RankingService
from app.services.slicing_service import SlicingService


def main():
    cases = json.loads((Path(__file__).resolve().parents[1] /
                        "tests/fixtures/readable_evidence.json").read_text())
    malformed = tables = fact_hits = fact_total = first_hits = first_total = 0
    for case in cases:
        doc = ExtractionService().extract(case["html"], "https://example.org/report")
        records = SlicingService().build_slices(0, "audit", doc)
        ranked = RankingService.rank_slices(case["query"], records)
        for record in records:
            if record.kind != "table" or "|" not in record.content:
                continue
            tables += 1
            lines = [line.strip() for line in record.content.splitlines() if "|" in line]
            if len(lines) < 2 or not re.fullmatch(r"[|: -]+", lines[1]) or "---" not in lines[1]:
                malformed += 1
        content = "\n".join(r.content for r in records)
        first = ranked[0].content if ranked else ""
        for fact in case["facts"]:
            fact_total += 1
            fact_hits += fact in content
            first_total += 1
            first_hits += fact in first
    print(json.dumps({"cases": len(cases), "pipe_table_slices": tables,
                      "malformed_pipe_table_slices": malformed,
                      "all_slice_fact_hits": [fact_hits, fact_total],
                      "first_slice_fact_hits": [first_hits, first_total]}, indent=2))


if __name__ == "__main__":
    main()
