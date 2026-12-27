from types import SimpleNamespace

from app.config import get_settings
from app.services.inspection_service import _plan


def test_outline_keeps_evidence_beyond_24(monkeypatch):
    monkeypatch.setattr(get_settings(), "max_inspect_slices", 200)
    records = [
        SimpleNamespace(slice_id=f"slice-{i}", kind="section", title=f"Section {i}",
                        content=f"Evidence for item {i}.", token_estimate=10)
        for i in range(40)
    ]
    result = _plan(records, "evidence for item 39", [])
    assert len(result.outline) == 40
    assert result.outline[39].slice_id == "slice-39"
