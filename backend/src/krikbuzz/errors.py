"""Application error type mapped to the `{"detail", "code"}` JSON envelope by the API layer."""


class AppError(Exception):
    """An expected failure with a stable machine-readable code and an HTTP status."""

    status_code: int = 400
    code: str = "BAD_REQUEST"

    def __init__(
        self,
        detail: str,
        *,
        code: str | None = None,
        status_code: int | None = None,
        headers: dict[str, str] | None = None,
    ):
        super().__init__(detail)
        self.detail = detail
        self.headers = headers
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code
