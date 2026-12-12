"""Custom exceptions for the application."""


class AppError(Exception):
    """Base application exception."""

    status_code: int = 400

    def __init__(self, message: str, status_code: int | None = None):
        self.message = message
        if status_code is not None:
            self.status_code = status_code
        super().__init__(self.message)


class NotFoundError(AppError):
    """Entity not found."""

    status_code = 404


class ConflictError(AppError):
    """Conflict - resource already exists."""

    status_code = 409


class ForbiddenError(AppError):
    """Access denied."""

    status_code = 403


class UnauthorizedError(AppError):
    """Authentication required."""

    status_code = 401


class ValidationError(AppError):
    """Validation failed."""

    status_code = 422


class InvalidCredentialsError(AppError):
    """Invalid username or password."""

    status_code = 401
