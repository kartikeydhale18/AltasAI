import asyncio

import pytest

from app.providers.search.base import RawSearchResult
from app.providers.search.wikipedia import reference_query, title_bonus
from app.services.search_service import SearchService


@pytest.mark.parametrize("query,subject", [
    ("Who wrote The Hobbit?", "The Hobbit"),
    ("Who wrote “The Left Hand of Darkness”?", "The Left Hand of Darkness"),
    ("Who wrote The Hobbit film series?", "The Hobbit film series"),
    ("When did Tower Bridge first open?", "Tower Bridge"),
    ("What is the atomic number of Neon?", "Neon"),
    ("Platinum atomic number", "Platinum"),
    ("C++ programming language creator", "C++ programming language"),
    ("How do I open a file?", "How do I open a file?"),
    ("Earth population 2020", "Earth population"),
])
def test_discovery_subject(query, subject):
    assert reference_query(query) == subject


def test_language_and_title_qualifiers():
    assert title_bonus("C++ programming language", "C++ (programming language)") > 0
    assert title_bonus("C++ programming language", "C (programming language)") == 0
    assert title_bonus("C#", "C++") == 0
    assert title_bonus("Dune", "Dune (novel)") > title_bonus("Dune", "Dune (film)")


@pytest.mark.parametrize("query,wrong,right", [
    ("Who wrote Brave New World?", "Captain America: Brave New World", "Brave New World"),
    ("Who wrote The Hobbit?", "The Hobbit (film series)", "The Hobbit"),
    ("Platinum atomic number", "Atomic Kitten discography", "Platinum"),
    ("Pascal programming language creator", "ABC (programming language)", "Pascal (programming language)"),
])
def test_reference_article_beats_related_result(monkeypatch, query, wrong, right):
    async def results(*args):
        return [RawSearchResult("https://en.wikipedia.org/wiki/" + slug,
                                title, source_name="Wikipedia")
                for slug, title in (("Related", wrong), ("Subject", right))]

    service = SearchService()
    monkeypatch.setattr(service, "_search_with_fallback", results)
    assert asyncio.run(service.find_sources(query))[0].title == right
