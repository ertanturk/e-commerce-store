from src.utils.exceptions.status_codes import (
    HTTP_401_UNAUTHORIZED,
    HTTP_403_FORBIDDEN,
    HTTP_404_NOT_FOUND,
    HTTP_409_CONFLICT,
    HTTP_500_INTERNAL_SERVER_ERROR,
)


class AppException(Exception):
    status_code: int = HTTP_500_INTERNAL_SERVER_ERROR
    default_detail: str = "Internal Server Error"

    def __init__(self, detail: str | None = None) -> None:
        self.detail = detail or self.default_detail
        super().__init__(self.detail)


class UnauthorizedException(AppException):
    status_code = HTTP_401_UNAUTHORIZED
    default_detail = "Unauthorized"


class ConflictException(AppException):
    status_code = HTTP_409_CONFLICT
    default_detail = "Conflict"


class ForbiddenException(AppException):
    status_code = HTTP_403_FORBIDDEN
    default_detail = "Forbidden"


class NotFoundException(AppException):
    status_code = HTTP_404_NOT_FOUND
    default_detail = "Not found"


class InternalServerException(AppException):
    status_code = HTTP_500_INTERNAL_SERVER_ERROR
    default_detail = "Internal Server Error"
