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
