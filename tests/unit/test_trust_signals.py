from urllib.parse import urlsplit

from app.services.search_trust import assess_source


def signals(path, title="Widget API", snippet="", dated=False):
    return assess_source(urlsplit("https://example.org" + path), {"widget", "api"},
                         title, snippet, dated, False)


def test_specific_result_with_attribution_and_references_scores_higher():
    bare = signals("/article")
    supported = signals("/article", snippet="Widget API, written by Jane. References included.")
    assert supported.trust > bare.trust
    assert "attribution in snippet" in supported.reasons
    assert "references in snippet" in supported.reasons


def test_listing_and_commentary_are_distinguished_from_specific_pages():
    article = signals("/article")
    assert signals("/category/widgets").trust < article.trust
    assert signals("/blog/widgets").trust < article.trust
    assert signals("/").trust < article.trust


def test_partial_corroboration_and_missing_evidence():
    bare = signals("/article")
    partial = signals("/article", snippet="Widget examples")
    full = signals("/article", snippet="Widget API examples")
    assert bare.trust < partial.trust < full.trust
    assert signals("/article", snippet="Unrelated references by Jane").trust == bare.trust


def test_scores_are_bounded_and_reasons_explain_metadata():
    result = signals("/docs/widget-api", snippet="Widget API written by Jane. References.", dated=True)
    assert 0 <= result.trust <= 1
    assert {"HTTPS", "dated result"} <= set(result.reasons)
