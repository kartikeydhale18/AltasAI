import pytest
from pydantic import ValidationError

from app.schemas.inspect import InspectRequest, InspectResponse, SliceOutline


def test_inspect_request_valid() -> None:
    req = InspectRequest(
        contract="agent-search/1",
        url="https://example.com/annual-report",
        query="total assets in the consolidated balance sheet",
    )
    assert req.url == "https://example.com/annual-report"


def test_inspect_request_rejects_non_http_url() -> None:
    with pytest.raises(ValidationError):
        InspectRequest(
            contract="agent-search/1",
            url="file:///etc/passwd",
            query="secret",
        )


def test_inspect_response_valid() -> None:
    resp = InspectResponse(
        outline=[
            SliceOutline(
                slice_id="s_annual_report_balance_sheet_001",
                kind="table",
                title="Consolidated Balance Sheets",
                tokens=420,
            )
        ],
        warnings=[],
    )
    assert resp.warnings == []
    assert resp.outline[0].kind == "table"


def test_inspect_response_rejects_negative_tokens() -> None:
    with pytest.raises(ValidationError):
        SliceOutline(
            slice_id="s_bad",
            kind="section",
            title="Bad",
            tokens=-1,
        )
