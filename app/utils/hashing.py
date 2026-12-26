import hashlib


def sha256_hex(text: str) -> str:
    """Compute SHA-256 hex digest for UTF-8 text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def make_slice_id(
    canonical_url: str,
    page_content_hash: str,
    slice_kind: str,
    structural_path: str,
    ordinal: int,
) -> str:
    """Build a deterministic, stable slice ID for a stored page version."""
    raw = f"{canonical_url}|{page_content_hash}|{slice_kind}|{structural_path}|{ordinal}"
    return f"s_{sha256_hex(raw)[:16]}"
