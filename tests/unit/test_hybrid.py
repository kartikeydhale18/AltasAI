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


def test_adaptive_batches_preserve_order_and_cache(tmp_path, monkeypatch):
    calls = []

    def embed(texts, *, batch_size=None):
        calls.append((len(texts), batch_size))
        for text in texts:
            yield np.eye(1, 384, int("other" in text))[0]

    model = SimpleNamespace(embed=embed)
    monkeypatch.setattr(hybrid, "_load", lambda: model)
    items = [SimpleNamespace(title=str(i), content="other" if i == 0 else "answer " * i)
             for i in range(20)]
    full, adaptive = tmp_path / "full.db", tmp_path / "adaptive.db"
    init_db(full)
    init_db(adaptive)
    expected = hybrid.rerank("question", items, full)
    assert expected[0] is items[1]
    assert hybrid.rerank("question", items, adaptive, adaptive=True) == expected
    assert hybrid.rerank("question", items, adaptive, adaptive=True) == expected
    assert calls == [(17, None), (17, 2), (1, None)]
    assert expected[16:] == items[16:]
