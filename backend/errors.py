"""Application errors that map directly to HTTP responses."""


class AppError(Exception):
    """Base class: carries the HTTP status code and a safe, user-facing message."""

    status_code = 500

    def __init__(self, message: str, status_code: int | None = None, headers: dict | None = None):
        super().__init__(message)
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        self.headers = headers or {}


class BadRequestError(AppError):
    status_code = 400


class NotFoundError(AppError):
    status_code = 404


class PayloadTooLargeError(AppError):
    status_code = 413


class UnsupportedMediaError(AppError):
    status_code = 415


class UnprocessableError(AppError):
    status_code = 422
