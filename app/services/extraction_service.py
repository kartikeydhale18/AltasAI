from dataclasses import dataclass, field


@dataclass(slots=True)
class ExtractedDocument:
    title: str
    canonical_url: str
    published_date: str | None = None
    modified_date: str | None = None
    raw_sections: list[dict] = field(default_factory=list)
    raw_tables: list[dict] = field(default_factory=list)
    raw_charts: list[dict] = field(default_factory=list)
    warnings: list[tuple[str, str]] = field(default_factory=list)


class ExtractionService:
    """Parses HTML with BeautifulSoup/lxml and Trafilatura fallback (Owner: Member 2)."""

    def extract(self, html: str, url: str) -> ExtractedDocument:
        raise NotImplementedError("ExtractionService.extract is not implemented yet.")
