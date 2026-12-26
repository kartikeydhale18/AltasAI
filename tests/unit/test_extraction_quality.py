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


def test_markdown_keeps_fenced_code_blocks_and_drops_hr_stubs() -> None:
    md = """# Setup Guide

---

## Install Dependencies

```bash
npm install tailwindcss
npx tailwindcss init
```

Run the dev server after installation to verify the build pipeline works properly.
"""
    doc = ExtractionService().extract(md, "https://example.com/setup.md", "text/markdown")
    assert all(s["content"].strip() != "---" for s in doc.raw_sections)
    assert all(s["content"].strip() != "```bash" for s in doc.raw_sections)
    joined = "\n\n".join(s["content"] for s in doc.raw_sections)
    assert "npm install tailwindcss\nnpx tailwindcss init" in joined


def test_format_pre_preserves_newlines_between_span_lines() -> None:
    html = """<html><body><main>
      <h2>Install</h2>
      <p>Install Tailwind and generate your configuration file in the project root directory.</p>
      <pre><code><span class="line">npm install -D tailwindcss@3</span><span class="line">npx tailwindcss init</span></code></pre>
    </main></body></html>"""
    doc = ExtractionService().extract(html, "https://example.com/tw")
    assert "npm install -D tailwindcss@3\nnpx tailwindcss init" in doc.raw_sections[0]["content"]


def test_table_expands_colspan_and_rowspan_preserving_column_alignment() -> None:
    html = """<html><body><main>
      <table>
        <caption>Plan Quotas</caption>
        <thead>
          <tr><th rowspan="2">Plan</th><th colspan="2">Limits</th></tr>
          <tr><th>Seats</th><th>Storage</th></tr>
        </thead>
        <tbody>
          <tr><td>Free</td><td>3</td><td>5 GB</td></tr>
          <tr><td>Team</td><td>25</td><td>100 GB</td></tr>
        </tbody>
      </table>
    </main></body></html>"""
    doc = ExtractionService().extract(html, "https://example.com/plans")
    lines = doc.raw_tables[0]["content"].splitlines()
    assert lines[0] == "| Plan | Limits |  |"
    assert lines[1] == "|  | Seats | Storage |"
    assert lines[2] == "| --- | --- | --- |"
    assert lines[3] == "| Free | 3 | 5 GB |"
    assert lines[4] == "| Team | 25 | 100 GB |"
