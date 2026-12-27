import re

import pytest

from app.services.extraction_service import ExtractionService
from app.services.ranking_service import RankingService, readable_table
from app.services.slicing_service import SlicingService


def slices(html):
    document = ExtractionService().extract(html, "https://example.org/report")
    return SlicingService().build_slices(0, "fixture", document)


@pytest.mark.parametrize(("html", "facts"), [
    ("<table><tr><th>Metric</th><th>2022</th><th>2023</th></tr>"
     "<tr><td>Revenue</td><td>420</td><td>510</td></tr></table>",
     ["Metric | 2022 | 2023", "Revenue | 420 | 510"]),
    ("<table><tr><td>Revenue</td><td>42</td></tr></table>", ["Revenue: 42."]),
    ("<table><tr><th>Name</th><th>Value</th></tr>"
     "<tr><td>A | B</td><td>8</td></tr></table>", [r"A \| B", "8"]),
    ("<p>Rainfall was 28 mm in 2024.</p>", ["Rainfall was 28 mm in 2024."]),
])
def test_source_facts_survive_in_readable_format(html, facts):
    records = slices(html)
    content = "\n".join(r.content for r in records)
    assert all(fact in content for fact in facts)
    for record in records:
        if "|" in record.content:
            assert readable_table(record.content)


def test_split_tables_repeat_header_and_units():
    rows = "".join(f"<tr><td>Expense {i}</td><td>{i}</td></tr>" for i in range(200))
    records = slices("<table><caption>USD millions</caption>"
                     "<tr><th>Metric</th><th>2024</th></tr>" + rows + "</table>")
    tables = [r for r in records if r.kind == "table"]
    assert len(tables) > 1
    assert all(readable_table(r.content) and "USD millions" in r.content
               and "Metric | 2024" in r.content for r in tables)


def test_footer_is_preserved_with_table():
    records = slices("<table><tr><th>Metric</th><th>Value</th></tr>"
                     "<tr><td>Revenue</td><td>42</td></tr>"
                     "<tfoot><tr><td colspan='2'>Amounts exclude tax.</td></tr></tfoot></table>")
    table = next(r for r in records if r.kind == "table")
    assert "Amounts exclude tax." in table.content
    assert readable_table(table.content)


def test_complete_table_ranks_above_generic_intro():
    records = slices("<p>Revenue in 2023 and 2024 is discussed in this report.</p>"
                     "<table><caption>USD millions</caption>"
                     "<tr><th>Metric</th><th>2023</th><th>2024</th></tr>"
                     "<tr><td>Revenue</td><td>42</td><td>51</td></tr></table>")
    top = RankingService.rank_slices("Revenue 2023 and 2024", records)[0]
    assert top.kind == "table"
    assert all(value in top.content for value in ("2023", "2024", "42", "51", "USD millions"))


def test_article_container_excludes_navigation_and_ranks_birth_date():
    records = slices("<html><body><nav>Birth date 1900</nav><main>"
                     "<h1>Orchid Rowan</h1><p>Orchid Rowan (12 May 1901 – 4 June 1970) was a writer.</p>"
                     "<h2>Commemoration</h2><p>The birth date was celebrated in 2001.</p>"
                     "</main></body></html>")
    top = RankingService.rank_slices("Orchid Rowan birth date", records)[0]
    assert "12 May 1901" in top.content
    assert all("Birth date 1900" not in r.content for r in records)
