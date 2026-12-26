from fastapi.testclient import TestClient

from app.main import create_app


def test_ui_route_serves_html_without_affecting_contract() -> None:
    client = TestClient(create_app())
    resp = client.get("/ui")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "agent-search/1" in resp.text
    assert "/find" in resp.text
    assert "/inspect" in resp.text
    assert "/open" in resp.text
