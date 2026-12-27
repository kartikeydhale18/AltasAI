"""Summarize a private FLAME_TRACE log without printing raw identifiers."""
from collections import Counter
from pathlib import Path
from statistics import median
import json
import sys


def summarize(events):
    summary = {}
    for path in ("/find", "/inspect", "/open"):
        batch = [r for r in events if r["endpoint"] == path]
        times = sorted(r["ms"] for r in batch)
        if not times:
            continue
        part = dict(count=len(batch), statuses=Counter(r["status"] for r in batch),
                    median_ms=median(times), p95_ms=times[(95*len(times)-1)//100],
                    over_20s=sum(t >= 20000 for t in times),
                    errors=Counter(r["error"] for r in batch if r.get("error")))
        if path == "/find":
            part.update(providers=Counter(r.get("provider", "cached or unknown") for r in batch),
                        empty=sum(r.get("results") == [] for r in batch),
                        primary_errors=Counter(r["primary_status"] for r in batch if r.get("primary_status")))
        elif path == "/inspect":
            part.update(empty=sum(r.get("outline") == [] for r in batch),
                        semantic=Counter(r.get("semantic","unknown") for r in batch))
        else:
            part.update(empty=sum(r.get("content_chars") == 0 for r in batch),
                        kinds=Counter(r.get("kind","unknown") for r in batch))
        summary[path] = part
    return summary


if __name__ == "__main__":
    path = Path(sys.argv[1])
    print(json.dumps(summarize([json.loads(line) for line in path.read_text().splitlines()]), indent=2))
