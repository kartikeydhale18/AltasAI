import pytest

from app.services.extraction_service import ExtractionService
from app.services.slicing_service import SlicingService


def slices(text, mime="text/html"):
    doc = ExtractionService().extract(text, "https://example.com/report", mime)
    return SlicingService().build_slices(1, "version", doc)


def test_continuous_text_round_trips_without_oversized_slices():
    text = "数据" * 46000 + "金额42"
    parts = slices(text, "text/plain")
    assert 1 < len(parts) <= 200
    assert all(1 <= part.token_estimate <= 700 for part in parts)
    assert "".join(part.content for part in parts) == text


@pytest.mark.parametrize("prefix", ["<caption>USD millions</caption>", "<h2>Assets (USD millions)</h2>",
                                     "<p>Amounts in USD millions.</p>"])
def test_table_units_stay_with_every_part(prefix):
    rows = "".join(f"<tr><td>Revenue {i}</td><td>42</td></tr>" for i in range(150))
    tag = "<table>" + prefix if prefix.startswith("<caption") else prefix + "<table>"
    tables = [s for s in slices(tag + "<tr><th>Metric</th><th>Value</th></tr>" + rows + "</table>")
              if s.kind == "table"]
    assert len(tables) > 1
    assert all("USD millions" in s.content and s.token_estimate <= 700 for s in tables)


def test_markdown_preserves_consecutive_and_final_headings():
    text = "# Price £42\n## Terms\nPay today.\n# Delivery tomorrow"
    parts = slices(text, "text/markdown")
    assert " ".join(" ".join(p.content for p in parts).split()) == "Price £42 Terms Pay today. Delivery tomorrow"


@pytest.mark.parametrize("phrase", ["Members only benefits", "Subscribers only discounts"])
def test_public_membership_information(phrase):
    parts = slices(f"<main><h1>{phrase}</h1><p>Read our public FAQ.</p></main>")
    assert any("public FAQ" in p.content for p in parts)


def test_markdown_pipe_is_not_a_table_without_separator():
    parts = slices("A | B\n\nordinary text", "text/markdown")
    assert all(s.kind == "section" for s in parts)
    assert "A | B" in parts[0].content


def test_article_footer_kept_without_site_footer():
    parts = slices("<article><p>News</p><footer>Updated June 12</footer></article>"
                   "<footer>Site navigation</footer>")
    text = " ".join(s.content for s in parts)
    assert "Updated June 12" in text and "Site navigation" not in text


def test_hidden_css_and_overrides():
    html = """<style>.obsolete { display: none } #visible { display: block }</style>
    <main><p>Current $30</p><div style="DISPLAY: none !important; display: block">$400</div>
    <div style="visibility: hidden">old price</div><p class="obsolete">Expired</p>
    <p class="obsolete" id="visible">Current offer</p>
    <p style="display:none;display:block">New offer</p></main>"""
    text = " ".join(s.content for s in slices(html))
    assert all(s in text for s in ("$30", "Current offer", "New offer"))
    assert all(s not in text for s in ("$400", "old price", "Expired"))


@pytest.mark.parametrize("caption", ["Costs (USD thousands)", "Costs"])
def test_sales_volume_is_not_a_table_unit(caption):
    html = f"""<p>Last year we sold 3 million units.</p><table><caption>{caption}</caption>
    <tr><td>Freight</td><td>42</td></tr></table>"""
    table = next(item for item in slices(html) if item.kind == "table")
    assert caption in table.content and "3 million" not in table.content


def test_markdown_preserves_heading_for_each_openable_part():
    parts = slices("# Price £42\n\nBackground.\n\n" + "details " * 1300, "text/markdown")
    assert len(parts) >= 3
    assert all(p.content.startswith("Price £42\n") and p.token_estimate <= 700 for p in parts)
    assert sum(p.content.count("details") for p in parts) == 1300


def test_ordered_list_start_reset_and_nested_reverse():
    html = """<ol start="5"><li>First</li><li value="9">Second
    <ol reversed><li>Red</li><li>Blue</li></ol></li><li>Last</li></ol>"""
    text = " ".join(" ".join(s.content for s in slices(html)).split())
    assert text == "5. First 9. Second 2. Red 1. Blue 10. Last"
