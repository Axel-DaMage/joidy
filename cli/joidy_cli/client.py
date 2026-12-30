"""Thin HTTP client for the Joidy API.

Talks to ``JOIDY_API_URL`` (default ``http://localhost:8000``) with
``Authorization: Bearer <token>`` — identical behaviour against the local
dev stack, the Docker install, or a remote instance.
"""

from __future__ import annotations

import time
from typing import Any, BinaryIO
from urllib.parse import urlparse

import httpx

from . import config, output
from .output import EXIT_AUTH, EXIT_ERROR, EXIT_NOT_FOUND, EXIT_SERVER, EXIT_USAGE


class ApiError(Exception):
    """An API call failed. ``exit_code`` follows the documented convention."""

    def __init__(
        self,
        message: str,
        exit_code: int = EXIT_ERROR,
        status: int | None = None,
        hint: str | None = None,
    ):
        super().__init__(message)
        self.exit_code = exit_code
        self.status = status
        self.hint = hint


_STATUS_EXIT = {
    400: EXIT_USAGE,
    401: EXIT_AUTH,
    403: EXIT_AUTH,
    404: EXIT_NOT_FOUND,
    422: EXIT_USAGE,
}


_LOCALHOST_HOSTS = {"localhost", "127.0.0.1", "::1"}

# Transient-transport retry (#2358): only idempotent methods are retried — a
# POST/PUT/PATCH/DELETE may have been applied before the connection dropped,
# so replaying it is unsafe. ConnectError/ReadError/RemoteProtocolError cover
# "connection reset / api container restarted mid-request"; timeouts keep
# their dedicated error path and are not retried.
_IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_RETRYABLE_ERRORS = (httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError)
_RETRY_DELAYS = (0.2, 0.5)  # seconds; up to 3 attempts total


def _warn_plain_http_token(base_url: str, token: str | None) -> None:
    """Warn when a bearer token would travel to a remote host over plaintext HTTP."""
    if not token:
        return
    parsed = urlparse(base_url)
    if parsed.scheme != "http":
        return
    host = (parsed.hostname or "").lower()
    if host in _LOCALHOST_HOSTS or host.endswith(".localhost"):
        return
    output.warn(
        f"sending bearer token to {base_url} over plaintext HTTP — "
        "credentials are exposed on the wire; use an https:// --api-url"
    )


class ApiClient:
    def __init__(
        self,
        base_url: str,
        token: str | None = None,
        *,
        timeout: float = 15.0,
        verify: bool | str = True,
        transport: httpx.BaseTransport | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self._http = httpx.Client(base_url=self.base_url, timeout=timeout, verify=verify, transport=transport)
        if verify is False:
            output.warn("TLS certificate verification disabled — traffic is not authenticated")
        _warn_plain_http_token(self.base_url, self.token)

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        files: dict[str, tuple[str, bytes | BinaryIO, str]] | None = None,
        data: dict[str, str] | None = None,
        timeout: float | None = None,
        raw: bool = False,
    ) -> Any:
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        req_kwargs: dict[str, Any] = {"params": params, "headers": headers}
        if files is not None:
            # Multipart upload: form fields go in `data`, never `json` —
            # httpx derives the boundary and Content-Type itself.
            req_kwargs["files"] = files
            req_kwargs["data"] = data
        else:
            req_kwargs["json"] = body
        if timeout is not None:
            req_kwargs["timeout"] = timeout
        delays = _RETRY_DELAYS if method.upper() in _IDEMPOTENT_METHODS else ()
        try:
            attempt = 0
            while True:
                try:
                    response = self._http.request(method, path, **req_kwargs)
                    break
                except _RETRYABLE_ERRORS:
                    if attempt >= len(delays):
                        raise
                    time.sleep(delays[attempt])
                    attempt += 1
        except httpx.TimeoutException:
            raise ApiError(
                f"request to {self.base_url} timed out",
                EXIT_SERVER,
                hint="Check that the Joidy API is responsive (`joidy status`) or retry.",
            ) from None
        except httpx.HTTPError as exc:
            raise ApiError(
                f"cannot reach Joidy API at {self.base_url}: {exc}",
                EXIT_SERVER,
                hint="Start the stack with `joidy up` or verify --api-url / JOIDY_API_URL.",
            ) from None

        if response.status_code >= 400:
            self._raise_for_status(response)
        if raw:
            return response.content
        if response.status_code == 204 or not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            return response.text

    def _raise_for_status(self, response: httpx.Response) -> None:
        detail = _extract_detail(response)
        status = response.status_code
        code = _STATUS_EXIT.get(status, EXIT_SERVER if status >= 500 else EXIT_ERROR)
        message = f"API {status} on {response.request.method} {response.request.url.path}: {detail}"
        hint: str | None = None
        if code == EXIT_AUTH:
            hint = "run `joidy auth login` or set JOIDY_TOKEN"
        elif code == EXIT_NOT_FOUND:
            hint = "Verify the resource ID or path exists."
        elif code == EXIT_SERVER:
            hint = "Check API logs with `joidy logs api`."
        raise ApiError(message, code, status=status, hint=hint)


def _extract_detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return response.text[:300] or response.reason_phrase
    if isinstance(payload, dict):
        detail = payload.get("detail")
        if isinstance(detail, str):
            return detail
        if isinstance(detail, list):  # FastAPI validation errors
            return "; ".join(str(item.get("msg", item)) for item in detail[:5])
    return str(payload)[:300]


def create(api_url: str | None = None, token: str | None = None) -> ApiClient:
    """Build a client from flag > env > stored config resolution order."""
    url = config.get_api_url(api_url)
    resolved_token, _source = config.get_token(token)
    return ApiClient(
        url,
        resolved_token,
        timeout=config.get_timeout(),
        verify=config.get_tls_verify(),
    )


def call(client: ApiClient, method: str, path: str, **kwargs: Any) -> Any:
    """Perform a request or exit with the documented error code."""
    try:
        return client.request(method, path, **kwargs)
    except ApiError as exc:
        output.die(str(exc), exc.exit_code, hint=exc.hint, status=exc.status)
        raise  # unreachable; satisfies type-checkers
