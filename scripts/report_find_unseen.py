"""Compare the stored original run and repeat evaluations without making API calls."""
import json
from pathlib import Path
from statistics import median
from urllib.parse import urlsplit

from scripts.benchmark_find_unseen import CASES, FRESH


def load(name, cases):
    rows = json.loads(Path(f"data/find-{name}.json").read_text())
    if [(r["query"], r["expected"], r["role"]) for r in rows] != [
            (q, host, role) for q, host, _, role in cases]:
        raise ValueError(f"{name}: missing or mismatched cases")
    return rows


def summary(rows, key="rank"):
    hits = [sum((r[key] or 999) <= k for r in rows) for k in (1, 5, 10)]
    return " | ".join(f"{h}/{len(rows)} ({h / len(rows):.1%})" for h in hits)


def main():
    old = load("holdout", CASES)
    repeat = load("original-reranked", CASES)
    fresh = load("fresh-reranked", FRESH)
    lines = [
        "# FLAME search evaluation", "",
        "A hit requires the expected domain or subdomain and a topic match in the title or URL path. "
        "This checks source discovery only. Other sources can be useful, and a hit does not verify page contents.",
        "", "| Run | First | Top 5 | Top 10 |", "|---|---:|---:|---:|",
        f"| Original baseline | {summary(old)} |",
        f"| Repeat, provider order | {summary(repeat, 'provider_rank')} |",
        f"| Repeat, ranked | {summary(repeat)} |",
        f"| Fresh, provider order | {summary(fresh, 'provider_rank')} |",
        f"| Fresh, ranked | {summary(fresh)} |", "",
        "Provider order uses the same candidates as the corresponding ranked run, after query reformulation. "
        "The original baseline came from a different live run. The repeat set informed development. "
        "The 15 fresh cases were frozen before implementation and evaluated once.",
    ]
    for name, rows in [("Repeat", repeat), ("Fresh", fresh)]:
        absent = sum(r["provider_rank"] is None for r in rows)
        lost = sum(r["provider_rank"] is not None and r["rank"] is None for r in rows)
        ok = sum(r["status"] == 200 and r["within_budget"] for r in rows)
        lines.extend(["", f"## {name}", "",
                      f"{ok}/{len(rows)} responses returned HTTP 200 within 64 KiB. "
                      f"Median latency was {median(r['ms'] for r in rows):g} ms. "
                      f"{absent} targets were absent from provider candidates. "
                      f"{lost} appeared in candidates but missed the final top ten.", "",
                      "Ranks show the first matching result. A dash means no match.", "",
                      "| Query | Expected host | Baseline | Provider | Ranked | Top host |",
                      "|---|---|---:|---:|---:|---|"])
        for i, r in enumerate(rows):
            top = urlsplit(r["top5"][0][1]).hostname if r["top5"] else "—"
            before = (old[i]["rank"] or "—") if name == "Repeat" else "n/a"
            lines.append(f"| {r['query']} | {r['expected']} | {before} | "
                         f"{r['provider_rank'] or '—'} | {r['rank'] or '—'} | {top} |")
    Path("data/find-unseen-report.md").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
