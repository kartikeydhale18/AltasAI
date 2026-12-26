from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.schemas.common import ErrorCode, ErrorDetail, ErrorResponse


class AppError(Exception):
    """Structured application error mapped to the contract error JSON shape."""

    def __init__(self, code: ErrorCode, message: str, status_code: int = 400,
                 *, retry_after: int | None = None) -> None:
        self.retry_after = retry_after
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def _error_json(code: ErrorCode, message: str, status_code: int) -> JSONResponse:
    payload = ErrorResponse(error=ErrorDetail(code=code, message=message))
    return JSONResponse(status_code=status_code, content=payload.model_dump())


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        response = _error_json(exc.code, exc.message, exc.status_code)
        if exc.retry_after is not None:
            response.headers["Retry-After"] = str(exc.retry_after)
        return response

    @app.exception_handler(NotImplementedError)
    async def handle_not_implemented(_request: Request, exc: NotImplementedError) -> JSONResponse:
        message = str(exc) or "This endpoint is scaffolded but not implemented yet."
        return _error_json("unsupported", message, status_code=501)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        errors = exc.errors()
        is_contract_error = any("contract" in err.get("loc", ()) for err in errors)
        if is_contract_error:
            return _error_json("unsupported", "Invalid or missing contract version.", 400)
        return _error_json("unsupported", "Request validation failed.", 422)

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_request: Request, _exc: Exception) -> JSONResponse:
        # Never leak stack traces, credentials, or internal paths.
        return _error_json("internal", "An unexpected internal error occurred.", 500)
