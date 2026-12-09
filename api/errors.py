class ApiError(Exception):
    """An expected error. The bot reads `code` and shows its own translated message,
    so the message here is English and only for developers/logs. `extra` is merged into the response."""

    def __init__(self, code: str, message: str, status: int = 400, extra: dict | None = None):
        super().__init__(message)
        self.code, self.message, self.status, self.extra = code, message, status, extra or {}
