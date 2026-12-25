"""Synthetic MuckRock API v2 responses shared by offline tests."""

import json
from collections.abc import Callable

import requests


def make_response(
    payload: object, status_code: int = 200, raw_content: bytes | None = None
) -> requests.Response:
    """Build an in-memory HTTP response.

    Args:
        payload: JSON value used when no raw content is supplied.
        status_code: HTTP status attached to the response.
        raw_content: Optional raw response bytes, such as invalid JSON.

    Returns:
        A response that supports normal Requests status and JSON handling.

    Example:
        ``make_response({"results": []})``.
    """
    response = requests.Response()
    response.status_code = status_code
    response.url = "https://www.muckrock.com/api_v2/requests/"
    response.headers["Content-Type"] = "application/json"
    response._content = (
        raw_content if raw_content is not None else json.dumps(payload).encode()
    )
    return response


def request_row(
    request_id: int, *, completed: bool = False, **overrides: object
) -> dict[str, object]:
    """Build a public API v2 request fixture.

    Args:
        request_id: Positive request identifier.
        completed: Whether to create a completed request.
        **overrides: Values that replace standard fixture fields.

    Returns:
        A JSON-compatible public request record.

    Example:
        ``request_row(7, completed=True)``.
    """
    row: dict[str, object] = {
        "id": request_id,
        "title": "Request title",
        "slug": f"request-title-{request_id}",
        "status": "done" if completed else "submitted",
        "agency": 20,
        "composer": request_id,
        "embargo_status": "public",
        "user": 30,
        "datetime_submitted": f"2026-09-01T12:{request_id % 60:02d}:00+00:00",
        "datetime_updated": "2026-09-01T13:00:00+00:00",
        "datetime_done": None,
    }
    if completed:
        row["datetime_done"] = f"2026-09-02T12:{request_id % 60:02d}:00+00:00"
    row.update(overrides)
    return row


def page(*rows: object, next_url: str | None = None) -> dict[str, object]:
    """Build one cursor-paginated v2 page.

    Args:
        *rows: Records on the page.
        next_url: Link to the following page, if any.

    Returns:
        A decoded page payload.

    Example:
        ``page(request_row(1), next_url="https://example.test/?cursor=a")``.
    """
    return {"next": next_url, "previous": None, "results": list(rows)}


class FakeApi:
    """Stand-in for the logged-in MuckRock client that records every call.

    Example:
        ``FakeApi({"requests/": [make_response(page())]})``.
    """

    def __init__(
        self,
        routes: dict[str, list[requests.Response | Exception]],
        on_call: Callable[[str, dict[str, object]], None] | None = None,
    ) -> None:
        """Queue responses by URL.

        Args:
            routes: Queued responses or errors for each URL, used in order.
            on_call: Optional hook called with each URL and its keyword arguments.

        Returns:
            None.

        Example:
            ``FakeApi({"agencies/20/": [make_response({"jurisdiction": 5})]})``.
        """
        self.routes = routes
        self.calls: list[tuple[str, dict[str, object]]] = []
        self.on_call = on_call

    def get(self, url: str, **kwargs: object) -> requests.Response:
        """Return the next queued response for a URL.

        Args:
            url: Endpoint path or full URL.
            **kwargs: Request options such as ``params``.

        Returns:
            The next queued response.

        Raises:
            AssertionError: No response is queued for the URL.

        Example:
            ``api.get("requests/", params={})``.
        """
        self.calls.append((url, kwargs))
        if self.on_call:
            self.on_call(url, kwargs)
        queue = self.routes.get(url)
        if not queue:
            raise AssertionError(f"Unexpected request to {url}")
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
