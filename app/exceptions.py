"""Application exceptions shared by services and API handlers."""

from app.schemas.common import ErrorCode


class AppError(Exception):
    """Structured application error mapped to the contract error JSON shape."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        status_code: int = 400,
        *,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.retry_after = retry_after
