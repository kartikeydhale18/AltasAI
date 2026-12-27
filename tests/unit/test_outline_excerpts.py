from types import SimpleNamespace

from app.services.ranking_service import outline_title, tokens


def test_generic_section_outline_uses_verbatim_evidence():
    section = SimpleNamespace(kind="section", title="10-K (part 3/8)",
                              content="Background information. Revenue reached $42 million in 2023.")
    title = outline_title(section, set(tokens("revenue 2023")))
    assert "Revenue reached $42 million in 2023." in title


def test_descriptive_section_title_is_unchanged():
    section = SimpleNamespace(kind="section", title="Annual revenue", content="Revenue was $42.")
    assert outline_title(section, {"revenue"}) == "Annual revenue"
