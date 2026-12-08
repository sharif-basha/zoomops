class ZoomError(Exception):
    """Base class for all Zoom integration errors."""

    def __init__(self, message, status=None, code=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


class ZoomAuthError(ZoomError):
    """Credentials are wrong, revoked or the account is disabled."""


class ZoomTransientError(ZoomError):
    """Network failure, timeout or 5xx: safe to retry later."""


class ZoomRateLimited(ZoomTransientError):
    def __init__(self, retry_after=60):
        super().__init__(f"Zoom rate limit reached; retry after {retry_after} seconds", status=429)
        self.retry_after = retry_after


class ZoomAPIError(ZoomError):
    """Zoom rejected the request (4xx). Retrying will not help."""

    # Zoom error codes meaning "this meeting / webinar does not exist (any more)"
    NOT_FOUND_CODES = {"3001"}

    @property
    def not_found(self):
        return self.status == 404 or str(self.code) in self.NOT_FOUND_CODES
