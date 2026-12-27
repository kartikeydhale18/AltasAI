from pathlib import Path

from app.services.extraction_service import ExtractionService


def test_preserves_pre_code_blocks_and_merges_tiny_fragments() -> None:
    html = """
    <html>
      <head><title>Install Guide - Example</title></head>
      <body>
        <p>Getting Started</p>
        <p>Installation</p>
        <h2>Installation</h2>
        <p>Overview</p>
        <h2>Installing Example CLI</h2>
        <p>Install the package with npm and initialize your configuration file in the project root.</p>
        <pre><code>npm install -D example-cli
npx example-cli init</code></pre>
      </body>
    </html>
    """
    doc = ExtractionService().extract(html, "https://example.com/docs")
    assert len(doc.raw_sections) == 1
    sec = doc.raw_sections[0]
    assert sec["title"] == "Installing Example CLI"
    assert "```" in sec["content"]
    assert "npm install -D example-cli" in sec["content"]
    assert "npx example-cli init" in sec["content"]


def test_table_uses_preceding_heading_and_keeps_blank_leading_header_cell() -> None:
    html = """
    <html>
      <body>
        <h3>SQLite storage backend</h3>
        <table>
          <thead>
            <tr><th></th><th>Free</th><th>Paid</th></tr>
          </thead>
          <tbody>
            <tr><td>Rows read</td><td>5 million</td><td>25 billion</td></tr>
          </tbody>
        </table>
      </body>
    </html>
    """
    doc = ExtractionService().extract(html, "https://example.com/pricing")
    assert len(doc.raw_tables) == 1
    table = doc.raw_tables[0]
    assert table["title"] == "SQLite storage backend"
    lines = table["content"].split("\n")
    assert lines[0] == "|  | Free | Paid |"
    assert lines[1] == "| --- | --- | --- |"
    assert lines[2] == "| Rows read | 5 million | 25 billion |"


def test_sample_fixture_preserves_sections_caption_and_injection_warning() -> None:
    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "sample_page.html"
    doc = ExtractionService().extract(fixture.read_text(encoding="utf-8"), "https://example.com/report")
    assert [s["title"] for s in doc.raw_sections] == [
        "Financial Summary",
        "Consolidated Balance Sheets",
    ]
    assert len(doc.raw_tables) == 1
    assert doc.raw_tables[0]["title"] == "Consolidated Balance Sheets (in USD millions)"
    assert any(code == "injection" for code, _ in doc.warnings)


def _evidence(fragment):
    html = f"<main><h1>Policy</h1><p>General terms.</p>{fragment}</main>"
    doc = ExtractionService().extract(html, "https://example.com")
    return "\n".join(item["content"] for item in doc.raw_sections + doc.raw_charts)


def test_div_keeps_inline_text_around_nested_blocks_once():
    text = _evidence("<div>Before <strong>Monday</strong><div>June 30</div>"
                     "<p>Apply now</p>After noon<!-- secret --></div>")
    assert text.split() == "General terms. Before Monday June 30 Apply now After noon".split()


def test_definition_terms_and_multiple_values_stay_in_order():
    text = _evidence("<dl><dt>Deadline</dt><dd>June <b>30</b></dd>"
                     "<dd>At noon</dd><dt>Fee</dt><dd><p>Free</p></dd></dl>")
    assert text.split() == "General terms. Deadline June 30 At noon Fee Free".split()


def test_svg_labels_are_preserved_without_hidden_or_script_content():
    text = _evidence('<svg role="img" aria-label="Revenue 42"><script>secret</script></svg>'
                     '<figure><svg><title>Sales</title><desc>Up 12%</desc></svg>'
                     '<figcaption>Quarterly</figcaption></figure>'
                     '<svg aria-hidden="true" aria-label="secret"></svg>')
    for term in ("Revenue 42", "Sales", "Up 12%", "Quarterly"):
        assert text.count(term) == 1
    assert "secret" not in text


def test_nested_lists_do_not_duplicate_or_remove_repeated_siblings():
    text = _evidence("<ol><li>First<ul><li><p>Child</p></li><li>Child</li></ul>"
                     "End</li><li>Second</li></ol>")
    assert text.split() == "General terms. 1. First Child Child End 2. Second".split()


def test_semantic_containers_keep_direct_and_nested_text():
    text = _evidence("<article>Before<section>Deadline: June 30</section>After</article>")
    assert text.split() == "General terms. Before Deadline: June 30 After".split()


def test_collapsed_faq_keeps_question_and_answer():
    text = _evidence("<details><summary>When?</summary>June <b>30</b></details>")
    assert text.split() == "General terms. When? June 30".split()


def test_inline_values_preserve_decimal_and_percent_spacing():
    text = _evidence("<p>Price: $<span>49</span><sup>.99</sup> at <strong>12</strong>% off</p>")
    assert "Price: $49.99 at 12% off" in text


def test_standalone_images_keep_only_visible_descriptions():
    text = _evidence('<img alt="Revenue 42"><img alt=""><img hidden alt="secret">')
    assert text.count("Revenue 42") == 1
    assert "secret" not in text


def test_chart_splits_without_losing_values():
    from app.services.slicing_service import SlicingService

    label = " ".join(f"point{i}" for i in range(1200))
    doc = ExtractionService().extract(f'<svg aria-label="{label}"></svg>', "https://example.com")
    parts = SlicingService().build_slices(1, "hash", doc)
    assert len(parts) > 1
    assert all(p.kind == "chart" and p.token_estimate <= 700 for p in parts)
    assert " ".join(p.content for p in parts) == "Chart or figure: " + label


def test_figure_caption_in_paragraph_appears_only_once():
    text = _evidence('<figure><img alt="Revenue 42"><figcaption><p>Sales chart</p></figcaption></figure>')
    assert text.count("Sales chart") == text.count("Revenue 42") == 1


def test_table_and_caption_preserve_numbers_and_block_boundaries():
    html = """<table><caption>Tax <b>12</b>%</caption>
    <tr><td>Retail<br>price</td><td>$<span>49</span><sup>.99</sup></td></tr></table>
    <figure><img alt="Trend"><figcaption><p>Sales <b>13</b>%</p><p>Higher</p></figcaption></figure>"""
    doc = ExtractionService().extract(html, "https://example.com")
    assert doc.raw_tables[0]["title"] == "Tax 12%"
    assert doc.raw_tables[0]["content"] == "| Retail price | $49.99 |"
    assert doc.raw_charts[0]["title"] == "Sales 13% Higher"


def test_public_login_faq_is_not_a_gate():
    html = "<main><h1>FAQ</h1><details><summary>Is login required?</summary>No, access is free.</details></main>"
    doc = ExtractionService().extract(html, "https://example.com")
    assert not doc.warnings
    assert "No, access is free." in doc.raw_sections[0]["content"]


def test_article_header_survives_but_site_navigation_does_not():
    text = _evidence("<article><header>Deadline: June 30<nav>Menu</nav></header><p>Apply now</p></article>")
    assert "Deadline: June 30" in text and "Menu" not in text


def test_consecutive_and_trailing_headings_keep_facts():
    html = "<h1>Hours: 9 AM</h1><h2>Phone: 555</h2><p>Call us</p><h2>Closed Sundays</h2>"
    doc = ExtractionService().extract(html, "https://example.com")
    text = " ".join(s["title"] + " " + s["content"] for s in doc.raw_sections)
    assert all(fact in text for fact in ("Hours: 9 AM", "Phone: 555", "Closed Sundays"))


def test_declared_html_encoding():
    payload = '<meta charset="windows-1252"><p>Prix: 42 € — café.</p>'.encode("cp1252")
    doc = ExtractionService().extract(payload, "https://example.com")
    assert doc.raw_sections[0]["content"] == "Prix: 42 € — café."


def test_literal_pipe_is_escaped_inside_a_table_cell():
    doc = ExtractionService().extract("<table><tr><td>Range</td><td>10 | 12</td><td>15</td></tr></table>",
                                      "https://example.com")
    assert doc.raw_tables[0]["content"] == r"| Range | 10 \| 12 | 15 |"


def test_chart_echo_removed_only_within_same_element():
    text = _evidence('<div role="img" aria-label="Count: 123">Count: 123</div>'
                     '<div role="img" aria-label="Trend">Additional text</div>')
    assert text.count("Count: 123") == 1
    assert "Additional text" in text
