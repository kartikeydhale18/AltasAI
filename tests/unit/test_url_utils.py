import pytest

from app.utils.url_utils import canonicalize_url


def test_canonicalize_normalizes_scheme_host_port_fragment_and_slash() -> None:
    assert (
        canonicalize_url("  HTTPS://Example.COM:443/report/annual/#balance-sheet  ")
        == "https://example.com/report/annual"
    )
    assert canonicalize_url("http://EXAMPLE.com:80") == "http://example.com/"
    assert canonicalize_url("http://example.com:8080/a/") == "http://example.com:8080/a"


def test_canonicalize_sorts_query_parameters() -> None:
    url_a = "https://example.com/search?b=2&a=1&empty="
    url_b = "https://example.com/search?empty=&a=1&b=2"
    assert canonicalize_url(url_a) == canonicalize_url(url_b) == (
        "https://example.com/search?a=1&b=2&empty="
    )


def test_canonicalize_rejects_non_http_schemes() -> None:
    with pytest.raises(ValueError):
        canonicalize_url("file:///etc/passwd")
    with pytest.raises(ValueError):
        canonicalize_url("javascript:alert(1)")
    with pytest.raises(ValueError):
        canonicalize_url("https://")
