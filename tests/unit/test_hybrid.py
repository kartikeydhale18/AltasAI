from types import SimpleNamespace

import numpy as np

from app.database.db import init_db
from app.services import hybrid


def test_fusion_and_cache(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    init_db(db)
    calls = []

    def embed(texts):
        calls.append(texts)
        for text in texts:
            yield np.eye(1, 384, int(text.endswith("other")))[0]

    monkeypatch.setattr(hybrid, "_load", lambda: SimpleNamespace(embed=embed))
    items = [SimpleNamespace(title=str(i), content=body)
             for i, body in enumerate(["other", "answer", "similar"])]
    assert hybrid.rerank("question", items, db)[0] == items[1]
    hybrid.rerank("second", items, db)
    assert calls[1] == ["second"]
    items[0].content = "changed"
    hybrid.rerank("third", items, db)
    assert calls[2] == ["third", "0\nchanged"]


def test_failure_keeps_v2_order(tmp_path, monkeypatch):
    db = tmp_path / "test.db"
    init_db(db)
    items = [SimpleNamespace(title=t, content=t) for t in ("a", "b")]
    monkeypatch.setattr(hybrid, "_load", lambda: None)
    assert hybrid.rerank("query", items, db) is items
    monkeypatch.setattr(hybrid, "_load", lambda: SimpleNamespace(embed=lambda texts: []))
    assert hybrid.rerank("query", items, db) is items
