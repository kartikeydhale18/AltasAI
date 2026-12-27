from concurrent.futures import ThreadPoolExecutor
from threading import Event

from app.database.db import get_db, init_db
from app.services.table_evidence import comparison_tables


def test_wal_readers_do_not_wait_for_uncommitted_writer(tmp_path):
    db = tmp_path / "parallel.db"
    init_db(db)
    started, release = Event(), Event()

    def writer():
        with get_db(db) as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("INSERT INTO slice_embeddings VALUES (?, ?)", ("a", b"x"))
            started.set()
            assert release.wait(5)

    with ThreadPoolExecutor(2) as pool:
        future = pool.submit(writer)
        assert started.wait(5)
        try:
            def reader():
                with get_db(db) as conn:
                    return conn.execute("SELECT count(*) FROM slice_embeddings").fetchone()[0]
            assert pool.submit(reader).result(timeout=2) == 0
        finally:
            release.set()
        future.result(timeout=5)
    with get_db(db) as conn:
        assert conn.execute("SELECT count(*) FROM slice_embeddings").fetchone()[0] == 1


def test_selected_rows_include_qualified_financial_labels():
    table = {"title": "Table 1", "path": "1", "context": "",
             "content": "| Metric | 2023 | 2022 |\n| --- | --- | --- |\n"
                        "| Net cash provided by operating activities | 42 | 35 |\n"
                        "| Short-term investments | 19 | 17 |\n"
                        "| Other assets | 8 | 9 |"}
    selected = comparison_tables([table], "cash provided by operating activities and short-term investments")
    assert len(selected) == 1
    assert "42 | 35" in selected[0]["content"]
    assert "19 | 17" in selected[0]["content"]
    assert "Other assets" not in selected[0]["content"]
