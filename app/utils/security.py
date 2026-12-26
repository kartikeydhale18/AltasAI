"""SSRF protection and prompt-injection warning heuristics (Owner: Member 2)."""


def validate_safe_fetch_url(url: str) -> str:
    """Validate scheme, host, and resolved IP addresses before upstream HTTP fetch."""
    raise NotImplementedError("validate_safe_fetch_url is not implemented yet.")


def detect_injection_warning(text: str) -> str | None:
    """Return a short warning detail if suspicious instruction-like text is found."""
    raise NotImplementedError("detect_injection_warning is not implemented yet.")
