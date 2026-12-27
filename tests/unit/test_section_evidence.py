from app.services.section_evidence import section_views


def test_separate_sections_keep_source_wording_and_order():
    sections = [
        {"title": "Liquidity", "content": "Operating cash flow was $42 million."},
        {"title": "Debt", "content": "Long-term debt was $19 million."},
        {"title": "Other", "content": "The office opened in June."},
    ]
    views = section_views(sections, "operating cash flow and long-term debt")
    assert len(views) == 1
    assert views[0]["content"] == (
        "Liquidity\n\nOperating cash flow was $42 million.\n\n"
        "Debt\n\nLong-term debt was $19 million."
    )


def test_no_view_when_single_section_covers_request():
    sections = [
        {"title": "Results", "content": "Revenue was 42 and operating income was 10."},
        {"title": "Other", "content": "The office opened in June."},
    ]
    assert section_views(sections, "revenue and operating income") == []


def test_does_not_invent_absent_facts():
    sections = [{"title": "Revenue", "content": "Revenue was 42."}]
    assert section_views(sections, "revenue and operating income") == []
