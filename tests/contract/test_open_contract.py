import pytest
from pydantic import ValidationError

from app.schemas.open import OpenRequest, OpenResponse


def test_open_request_valid() -> None:
    req = OpenRequest(
        contract="agent-search/1",
        url="https://example.com/annual-report",
        slice_id="s_annual_report_balance_sheet_001",
    )
    assert req.slice_id == "s_annual_report_balance_sheet_001"


def test_open_response_valid() -> None:
    resp = OpenResponse(
        slice_id="s_annual_report_balance_sheet_001",
        kind="table",
        content="Consolidated Balance Sheets (in USD millions)\nTotal assets: 4820 (2024)",
        date="2024-09-30",
        warnings=[],
    )
    assert resp.slice_id == "s_annual_report_balance_sheet_001"
    assert resp.warnings == []


def test_open_response_rejects_invalid_date() -> None:
    with pytest.raises(ValidationError):
        OpenResponse(
            slice_id="s_1",
            kind="section",
            content="Hello",
            date="2024/09/30",
            warnings=[],
        )
