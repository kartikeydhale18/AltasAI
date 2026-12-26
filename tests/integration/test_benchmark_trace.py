import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.benchmark_trace import BenchmarkTrace
from app.main import create_app


def test_trace_is_opt_in(monkeypatch):
    monkeypatch.delenv("FLAME_TRACE", raising=False)
    assert not any(m.cls is BenchmarkTrace for m in create_app().user_middleware)
    monkeypatch.setenv("FLAME_TRACE", "1")
    assert any(m.cls is BenchmarkTrace for m in create_app().user_middleware)


def test_trace_links_calls_without_raw_values(tmp_path):
    app = FastAPI()
    app.add_middleware(BenchmarkTrace, directory=tmp_path)
    url = "https://private.example/path?q=private"
    replies = {
        "/find": {"results": [{"url": url, "title": "private"}]},
        "/inspect": {"outline": [{"slice_id": "private-id"}],
                     "warnings": [{"code": "partial", "detail": "private"}]},
        "/open": {"content": "private", "kind": "table"},
    }

    @app.post("/{endpoint}")
    async def reply(endpoint: str, body: dict):
        return replies["/" + endpoint]

    client = TestClient(app)
    for path, body in zip(replies, [
        {"query": "private", "account": {"password": "private"}},
        {"url": url, "query": "private"},
        {"url": url, "slice_id": "private-id"},
    ], strict=True):
        assert client.post(path, json=body).json() == replies[path]
    assert client.post("/find", content=b"{").status_code == 422
    file, = tmp_path.glob("*.jsonl")
    assert file.stat().st_mode & 0o077 == 0
    text = file.read_text()
    assert "private" not in text
    find, inspect, opened, bad = map(json.loads, text.splitlines())
    assert find["query"] == inspect["query"]
    assert find["results"][0] == inspect["url"] == opened["url"]
    assert inspect["outline"][0] == opened["slice_id"]
    assert inspect["warnings"] == ["partial"]
    assert opened["content_chars"] == 7
    assert bad["status"] == 422 and bad["incomplete"]
