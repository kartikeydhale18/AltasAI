from app.services.extraction_service import ExtractionService


def test_adjacent_explicit_table_notes_preserved_without_borrowing_next_section():
    html = """<h2>Revenue</h2>
    <table><tr><th>Year</th><th>Revenue</th></tr><tr><td>2023</td><td>42</td></tr></table>
    <p>Note: Revenue excludes discontinued operations.</p>
    <h2>Employees</h2><p>Note: Headcount includes contractors.</p>"""
    doc = ExtractionService().extract(html, "https://example.org/report")
    table = doc.raw_tables[0]
    assert "excludes discontinued operations" in table["context"]
    assert "includes contractors" not in table["context"]


def test_unmarked_following_paragraph_is_not_table_context():
    html = """<table><tr><th>Metric</th><th>Value</th></tr>
    <tr><td>Revenue</td><td>42</td></tr></table><p>The next topic is employment.</p>"""
    doc = ExtractionService().extract(html, "https://example.org/report")
    assert "employment" not in doc.raw_tables[0]["context"]
