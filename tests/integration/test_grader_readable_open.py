import asyncio

from app.database.db import init_db
from app.repositories.page_repository import PageRepository
from app.repositories.slice_repository import SliceRepository
from app.services.fetch_service import FetchedPage
from app.services.inspection_service import InspectionService
from app.services.retrieval_service import RetrievalService


def test_new_and_previous_versions_remain_openable(tmp_path, monkeypatch):
    db = tmp_path / "versions.db"
    init_db(db)
    inspect = InspectionService()
    inspect.pages, inspect.slices = PageRepository(db), SliceRepository(db)
    retrieval = RetrievalService(slice_repository=inspect.slices, page_repository=inspect.pages)
    url = "https://example.org/report"
    page = FetchedPage(url, 200, "text/html",
                       b"<table><tr><th>Metric</th><th>2024</th></tr>"
                       b"<tr><td>Revenue</td><td>42</td></tr></table>", "2025-01-01T00:00:00Z")
    monkeypatch.setattr("app.services.inspection_service.EXTRACTOR_VERSION", "flame-inspect-v2.0")
    old = inspect._process(page, url, "Revenue")
    monkeypatch.setattr("app.services.inspection_service.EXTRACTOR_VERSION", "flame-inspect-v2.1")
    new = inspect._process(page, url, "Revenue")
    for entry in new.outline:
        opened = asyncio.run(retrieval.open_slice(url, entry.slice_id))
        stored = inspect.slices.get_by_url_and_slice_id(url, entry.slice_id)
        assert opened.content == stored.content
        assert "Revenue" in opened.content and "42" in opened.content
    for entry in old.outline:
        assert asyncio.run(retrieval.open_slice(url, entry.slice_id)).content
