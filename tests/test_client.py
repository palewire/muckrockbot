from datetime import UTC, datetime

import pytest
from muckrock.exceptions import APIError, CredentialsFailedError

from muckrockbot import client as client_module
from muckrockbot.client import DownloadError, PublicFoiaClient
from tests.helpers import FakeApi, make_response, page, request_row

NOW = datetime(2026, 9, 3, 12, 0, tzinfo=UTC)


def build(routes: dict) -> tuple[PublicFoiaClient, FakeApi]:
    """Build a client over a fake API.

    Args:
        routes: Queued responses for the fake API.

    Returns:
        The client and its fake API.

    Example:
        ``build({"requests/": [make_response(page())]})``.
    """
    api = FakeApi(routes)
    return PublicFoiaClient(api, now=NOW), api


def test_submitted_asks_for_a_public_window_and_sorts_newest_first() -> None:
    """Send the v2 filters and order the records itself, since v2 has no ordering."""
    rows = [request_row(1), request_row(3), request_row(2)]
    client, api = build({"requests/": [make_response(page(*rows))]})

    result = client.submitted()

    assert [row["id"] for row in result] == [3, 2, 1]
    _, kwargs = api.calls[0]
    assert kwargs["params"] == {
        "datetime_submitted__gte": "2026-09-01T12:00:00+00:00",
        "embargo_status": "public",
        "page_size": 50,
    }


def test_completed_filters_on_done_status() -> None:
    """Ask only for finished requests and order by completion time."""
    rows = [request_row(1, completed=True), request_row(2, completed=True)]
    client, api = build({"requests/": [make_response(page(*rows))]})

    result = client.completed()

    assert [row["id"] for row in result] == [2, 1]
    assert api.calls[0][1]["params"]["status"] == "done"
    assert api.calls[0][1]["params"]["datetime_done__gte"] == (
        "2026-09-01T12:00:00+00:00"
    )


def test_pages_are_followed_and_trimmed_to_fifty() -> None:
    """Follow the next link, then keep only the newest 50."""
    first = [request_row(i) for i in range(1, 41)]
    second = [request_row(i) for i in range(41, 59)]
    client, api = build(
        {
            "requests/": [make_response(page(*first, next_url="https://x.test/p2"))],
            "https://x.test/p2": [make_response(page(*second))],
        }
    )

    result = client.submitted()

    assert len(result) == 50
    assert result[0]["id"] == 58
    assert api.calls[1][1] == {"full_url": True}


def test_too_many_pages_is_an_error_not_a_silent_gap() -> None:
    """Fail when the window holds more pages than the cap, since newest could be missed."""
    routes = {
        "requests/": [make_response(page(request_row(1), next_url="https://x.test/0"))]
    }
    for index in range(PublicFoiaClient.MAX_PAGES):
        routes[f"https://x.test/{index}"] = [
            make_response(
                page(
                    request_row(100 + index),
                    next_url=f"https://x.test/{index + 1}",
                )
            )
        ]
    client, _ = build(routes)

    with pytest.raises(DownloadError, match="more pages"):
        client.submitted()


def test_snapshot_drops_fields_outside_the_allowlist() -> None:
    """Keep private account fields out of the saved data."""
    row = request_row(1, edit_collaborators=[4], read_collaborators=[5], notes="x")
    client, _ = build({"requests/": [make_response(page(row))]})

    (record,) = client.submitted()

    assert "edit_collaborators" not in record
    assert "read_collaborators" not in record
    assert "notes" not in record
    assert record["slug"] == "request-title-1"


@pytest.mark.parametrize(
    "overrides",
    [
        {"embargo_status": "embargo"},
        {"id": 0},
        {"id": "1"},
        {"title": ""},
        {"slug": None},
        {"datetime_submitted": None},
        {"datetime_submitted": "yesterday"},
    ],
)
def test_invalid_submitted_records_fail(overrides: dict) -> None:
    """Reject malformed or non-public records so no bad snapshot is written."""
    client, _ = build({"requests/": [make_response(page(request_row(1, **overrides)))]})

    with pytest.raises(DownloadError):
        client.submitted()


def test_completed_record_must_have_status_done() -> None:
    """Reject a completed-feed record that is not done."""
    row = request_row(1, completed=True, status="rejected")
    client, _ = build({"requests/": [make_response(page(row))]})

    with pytest.raises(DownloadError, match="status done"):
        client.completed()


def test_duplicate_ids_fail() -> None:
    """Reject a feed that repeats a request."""
    client, _ = build(
        {"requests/": [make_response(page(request_row(1), request_row(1)))]}
    )

    with pytest.raises(DownloadError, match="duplicate"):
        client.submitted()


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (CredentialsFailedError(), "rejected access"),
        (APIError(), "Could not reach"),
        (OSError("boom"), "Could not reach"),
    ],
)
def test_errors_become_safe_messages(error: Exception, message: str) -> None:
    """Turn library and network errors into short messages without details."""
    client, _ = build({"requests/": [error]})

    with pytest.raises(DownloadError, match=message):
        client.submitted()


@pytest.mark.parametrize(
    "response",
    [
        make_response(None, raw_content=b"<html>"),
        make_response([]),
        make_response({"results": "nope", "next": None}),
    ],
)
def test_bad_responses_fail(response) -> None:
    """Reject non-JSON and wrongly shaped pages."""
    client, _ = build({"requests/": [response]})

    with pytest.raises(DownloadError):
        client.submitted()


def test_request_url_follows_agency_to_jurisdiction_and_caches() -> None:
    """Build the public link from the agency's jurisdiction, once per agency."""
    client, api = build(
        {
            "agencies/20/": [make_response({"id": 20, "jurisdiction": 7})],
            "jurisdictions/7/": [make_response({"id": 7, "slug": "new-york"})],
        }
    )

    first = client.request_url(request_row(5, slug="my-request"))
    second = client.request_url(request_row(6, slug="other"))

    assert first == "https://www.muckrock.com/foi/new-york-7/my-request-5/"
    assert second == "https://www.muckrock.com/foi/new-york-7/other-6/"
    assert len(api.calls) == 2


@pytest.mark.parametrize(
    "routes",
    [
        {"agencies/20/": [make_response({"jurisdiction": None})]},
        {
            "agencies/20/": [make_response({"jurisdiction": 7})],
            "jurisdictions/7/": [make_response({"slug": ""})],
        },
    ],
)
def test_request_url_fails_without_jurisdiction_data(routes: dict) -> None:
    """Fail rather than post a link with a missing piece."""
    client, _ = build(routes)

    with pytest.raises(DownloadError):
        client.request_url(request_row(5))


def test_request_url_needs_an_agency_id() -> None:
    """Fail when the request has no agency ID."""
    client, _ = build({})

    with pytest.raises(DownloadError, match="agency"):
        client.request_url(request_row(5, agency=None))


def test_login_requires_both_values() -> None:
    """Reject empty logins before any network call."""
    with pytest.raises(DownloadError, match="MUCKROCK_USERNAME"):
        PublicFoiaClient.login("", "")
    with pytest.raises(DownloadError, match="MUCKROCK_USERNAME"):
        PublicFoiaClient.login("user", "")


def test_login_sets_an_identifiable_user_agent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Replace the library's generic user agent with one that names the bot."""

    class FakeMuckRock:
        """Login stand-in with the one attribute the client sets."""

        def __init__(self, username: str, password: str) -> None:
            self.session = type("Session", (), {"headers": {}})()

    monkeypatch.setattr(client_module, "MuckRock", FakeMuckRock)

    client = PublicFoiaClient.login(" user ", "pw")

    agent = client.api.session.headers["User-Agent"]
    assert "palewi.re" in agent
    assert "muckrockbot" not in agent  # Cloudflare blocks agents with this word.


def test_login_failure_is_a_safe_message(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hide the password and server details when the login is rejected."""

    def reject(username: str, password: str) -> None:
        raise CredentialsFailedError()

    monkeypatch.setattr(client_module, "MuckRock", reject)

    with pytest.raises(DownloadError, match="rejected the username") as info:
        PublicFoiaClient.login("user", "secret-pw")

    assert "secret-pw" not in str(info.value)


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (
            '{"detail": "Authentication credentials were not provided."}',
            "HTTP 403: Authentication credentials were not provided.",
        ),
        ("<html><title>Just a moment...</title></html>", "HTTP 403: Just a moment."),
        ("", "HTTP 403."),
    ],
)
def test_http_errors_include_a_short_reason(body: str, expected: str) -> None:
    """Show why MuckRock refused, without dumping the whole page."""
    response = make_response(None, status_code=403, raw_content=body.encode())
    client, _ = build({"requests/": [APIError(response=response)]})

    with pytest.raises(DownloadError) as info:
        client.submitted()

    assert str(info.value) == f"MuckRock returned {expected}"
