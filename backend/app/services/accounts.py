"""Dispatch account and saved-trip operations."""

from ..repositories.accounts import AccountError, AccountStore


def account_request(store: AccountStore, method, path, body, bearer_token=None):
    """Return (HTTP status, JSON object), or None when another router owns the path."""
    if body is None:
        body = {}
    if not isinstance(body, dict):
        raise AccountError(400, "Nội dung yêu cầu chưa hợp lệ.")
    public = {"/auth/register": (201, store.register), "/auth/login": (200, store.login),
              "/auth/forgot": (200, store.forgot), "/auth/reset": (200, store.reset)}
    if path in public:
        if method != "POST":
            raise AccountError(405, "Thao tác chưa được hỗ trợ.")
        status, action = public[path]
        return status, action(body)
    if path in {"/me", "/auth/logout", "/trips"} or path.startswith("/trips/"):
        return store.private_request(method, path, body, bearer_token)
    return None
