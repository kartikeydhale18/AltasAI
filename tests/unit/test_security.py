import ipaddress

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.utils.security import _is_public_address


def test_nat64_allows_public_ipv4_and_blocks_private_ipv4() -> None:
    # 64:ff9b::12a1:7d45 embeds public IPv4 18.161.125.69
    assert _is_public_address(ipaddress.ip_address("64:ff9b::12a1:7d45")) is True
    # 64:ff9b::7f00:1 embeds loopback 127.0.0.1
    assert _is_public_address(ipaddress.ip_address("64:ff9b::7f00:1")) is False
    # 64:ff9b::a9fe:a9fe embeds cloud metadata 169.254.169.254
    assert _is_public_address(ipaddress.ip_address("64:ff9b::a9fe:a9fe")) is False
    # Direct private / loopback still blocked
    assert _is_public_address(ipaddress.ip_address("127.0.0.1")) is False
    assert _is_public_address(ipaddress.ip_address("10.0.0.1")) is False


def test_inspect_blocks_localhost_with_403_not_500() -> None:
    client = TestClient(create_app())
    resp = client.post(
        "/inspect",
        json={
            "contract": "agent-search/1",
            "url": "http://127.0.0.1:8787/docs",
            "query": "test",
        },
    )
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "blocked"
