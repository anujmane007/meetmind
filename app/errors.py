class ApiError(Exception):
    """An expected API failure, rendered as {"error": {"code", "message"}}."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.headers = headers


def not_found(resource: str) -> ApiError:
    return ApiError(404, "not_found", f"{resource} not found")
