from app.services.ranking_service import RankingService
from app.services.slicing_service import SlicingService
from app.services.extraction_service import ExtractionService
from app.services.table_evidence import align_periods, comparison_tables


def test_sec_unit_row_and_spacer_columns_preserve_periods_and_requested_facts():
    raw = "\n".join([
        "| (In millions) | | | | | | | | |",
        "| June 30, | | 2023 | | | | 2022 | | |",
        "| Assets | | | | | | | | |",
        "| Cash and cash equivalents | | $ | 34,704 | | | $ | 13,931 | |",
        "| Short-term investments | | | 76,558 | | | | 90,826 | |",
        "| Total assets | | $ | 411,976 | | | $ | 364,840 | |",
    ])
    aligned = align_periods(raw)
    assert "| (In millions) | June 30, 2023 | June 30, 2022 |" in aligned
    assert "| Cash and cash equivalents | $34,704 | $13,931 |" in aligned
    assert "| Short-term investments | 76,558 | 90,826 |" in aligned
    assert align_periods(aligned) == aligned


def test_microsoft_style_table_ranks_above_narrative():
    html = """<p>Cash, cash equivalents, and short-term investments totaled
    $111.3 billion and $104.8 billion as of June 30, 2023 and 2022.</p>"""
    doc = ExtractionService().extract(html, "https://example.org/report")
    doc.raw_tables.append({
        "title": "Table 27", "context": "", "path": "table:27",
        "content": align_periods("\n".join([
            "| (In millions) | | | | | | | | |",
            "| June 30, | | 2023 | | | | 2022 | | |",
            "| Cash and cash equivalents | | $ | 34,704 | | | $ | 13,931 | |",
            "| Short-term investments | | | 76,558 | | | | 90,826 | |",
            "| Total assets | | $ | 411,976 | | | $ | 364,840 | |",
        ])),
    })
    query = "Microsoft FY2023 balance sheets cash and cash equivalents and short-term investments FY2023 FY2022"
    doc.raw_tables.extend(comparison_tables(doc.raw_tables, query))
    ranked = RankingService.rank_slices(query, SlicingService().build_slices(0, "test", doc))
    assert ranked[0].kind == "table"
    assert all(value in ranked[0].content for value in
               ("June 30, 2023", "June 30, 2022", "34,704", "13,931", "76,558", "90,826"))
