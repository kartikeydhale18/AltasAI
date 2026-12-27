from app.services.table_evidence import comparison_tables, align_periods
from app.providers.search.cooldown import ProviderCooldown
from app.exceptions import AppError

import pytest


def test_short_table_keeps_requested_rows_and_periods():
    table = {
        "title": "Balance sheets",
        "context": "USD millions",
        "content": "| Metric | 2024 | 2023 |\n| --- | --- | --- |\n"
                   "| Inventory | 10 | 12 |\n| Cash | 9 | 8 |\n"
                   "| Total assets | 45 | 40 |",
    }
    selected = comparison_tables([table], "Inventory and total assets 2024 2023")
    assert len(selected) == 1
    assert "Inventory | 10 | 12" in selected[0]["content"]
    assert "Total assets | 45 | 40" in selected[0]["content"]
    assert "| Cash |" not in selected[0]["content"]
    assert selected[0]["context"] == "USD millions"


def test_backoff_is_shared_and_expires():
    now = 0
    cooldown = ProviderCooldown(clock=lambda: now)
    with pytest.raises(AppError):
        cooldown.check(60)
    with pytest.raises(AppError) as error:
        cooldown.check()
    assert error.value.retry_after == 60
    now = 60
    cooldown.check()
