"""Authenticated, public-only downloads through MuckRock's API v2."""

import json
import re
from datetime import UTC, datetime, timedelta
from typing import ClassVar, Protocol, cast

import requests
from muckrock import MuckRock
from muckrock.exceptions import APIError, CredentialsFailedError, MuckRockError

RequestRecord = dict[str, object]

# MuckRock asks for a user agent that identifies the automation and a contact.
# Cloudflare in front of muckrock.com returns 403 for any agent containing
# "muckrockbot", so the name avoids that word and the contact is Ben's site.
USER_AGENT = "palewire-muckrock-etl/1.0 (+https://palewi.re)"


class DownloadError(ValueError):
    """A download failed without producing a usable snapshot."""


class ApiTransport(Protocol):
    """The part of the MuckRock client that this bot uses."""

    def get(self, url: str, **kwargs: object) -> requests.Response:
        """Send a GET request and return an HTTP response.

        Args:
            url: Endpoint path, or a full URL when ``full_url=True`` is passed.
            **kwargs: Request options such as ``params`` and ``full_url``.

        Returns:
            A response object with ``json()``.
        """
        ...


class PublicFoiaClient:
    """Download public requests from API v2 and validate every record.

    API v2 has no ordering option for requests, so each feed asks for a recent
    time window, follows every page, then sorts and trims the result itself.

    Example:
        ``client = PublicFoiaClient.login("user", "password")``
    """

    SNAPSHOT_FIELDS: ClassVar[tuple[str, ...]] = (
        "id",
        "title",
        "slug",
        "status",
        "agency",
        "composer",
        "embargo_status",
        "user",
        "datetime_submitted",
        "datetime_updated",
        "datetime_done",
        "tracking_id",
        "price",
        "tags",
        "date_due",
    )
    FEED_SIZE: ClassVar[int] = 50
    PAGE_SIZE: ClassVar[int] = 50
    MAX_PAGES: ClassVar[int] = 10
    WINDOW: ClassVar[timedelta] = timedelta(days=2)
    SITE: ClassVar[str] = "https://www.muckrock.com"

    def __init__(self, api: ApiTransport, now: datetime | None = None) -> None:
        """Wrap an already logged-in API client.

        Args:
            api: Client whose ``get`` method talks to MuckRock API v2.
            now: Fixed current time, used by tests. Defaults to the real time.

        Returns:
            None.

        Example:
            ``PublicFoiaClient(api, now=datetime(2026, 1, 1, tzinfo=UTC))``
        """
        self.api = api
        self.now = now
        self._jurisdictions: dict[int, tuple[int, str]] = {}

    @classmethod
    def login(cls, username: str, password: str) -> "PublicFoiaClient":
        """Log in to MuckRock and return a client.

        Args:
            username: MuckRock account username.
            password: MuckRock account password.

        Returns:
            A client holding a logged-in session with an identifiable user agent.

        Raises:
            DownloadError: The login is empty, rejected or unreachable.

        Example:
            ``PublicFoiaClient.login(os.environ["MUCKROCK_USERNAME"], password)``
        """
        if not username.strip() or not password:
            raise DownloadError(
                "Set MUCKROCK_USERNAME and MUCKROCK_PASSWORD to a MuckRock login."
            )
        try:
            api = MuckRock(username=username.strip(), password=password)
        except CredentialsFailedError:
            raise DownloadError(
                "MuckRock rejected the username and password. Check "
                "MUCKROCK_USERNAME and MUCKROCK_PASSWORD."
            ) from None
        except (MuckRockError, OSError):
            raise DownloadError(
                "Could not log in to MuckRock. Try again later."
            ) from None
        api.session.headers["User-Agent"] = USER_AGENT
        return cls(cast(ApiTransport, api))

    def submitted(self) -> list[RequestRecord]:
        """Fetch the newest submitted public requests.

        Args:
            None.

        Returns:
            At most 50 requests, newest submission first.

        Raises:
            DownloadError: The download or response validation fails.

        Example:
            ``submitted = client.submitted()``
        """
        return self._feed(
            {"datetime_submitted__gte": self._cutoff()},
            date_field="datetime_submitted",
        )

    def completed(self) -> list[RequestRecord]:
        """Fetch the newest successfully completed public requests.

        Args:
            None.

        Returns:
            At most 50 requests with status ``done``, newest completion first.

        Raises:
            DownloadError: The download or response validation fails.

        Example:
            ``completed = client.completed()``
        """
        return self._feed(
            {"status": "done", "datetime_done__gte": self._cutoff()},
            date_field="datetime_done",
        )

    def request_url(self, record: RequestRecord) -> str:
        """Build the public web address of a request.

        MuckRock's addresses look like ``/foi/<jurisdiction>-<id>/<slug>-<id>/``.
        The jurisdiction comes from the request's agency, so this makes up to two
        extra API calls per new agency. Results are remembered.

        Args:
            record: A request from ``submitted()``.

        Returns:
            The request's address on muckrock.com.

        Raises:
            DownloadError: The agency or jurisdiction cannot be read.

        Example:
            ``client.request_url(record)``
        """
        agency_id = record.get("agency")
        if type(agency_id) is not int:
            raise DownloadError(f"Request {record.get('id')} has no agency ID.")
        if agency_id not in self._jurisdictions:
            agency = self._get_json(f"agencies/{agency_id}/")
            jurisdiction_id = agency.get("jurisdiction")
            if type(jurisdiction_id) is not int:
                raise DownloadError(f"Agency {agency_id} has no jurisdiction ID.")
            jurisdiction = self._get_json(f"jurisdictions/{jurisdiction_id}/")
            slug = jurisdiction.get("slug")
            if not isinstance(slug, str) or not slug:
                raise DownloadError(f"Jurisdiction {jurisdiction_id} has no slug.")
            self._jurisdictions[agency_id] = (jurisdiction_id, slug)
        jurisdiction_id, jurisdiction_slug = self._jurisdictions[agency_id]
        return (
            f"{self.SITE}/foi/{jurisdiction_slug}-{jurisdiction_id}/"
            f"{record['slug']}-{record['id']}/"
        )

    def _cutoff(self) -> str:
        """Return the start of the download window.

        Args:
            None.

        Returns:
            An ISO timestamp, two days before now.

        Example:
            ``client._cutoff()``
        """
        now = self.now or datetime.now(UTC)
        return (now - self.WINDOW).isoformat()

    def _feed(self, filters: dict[str, str], date_field: str) -> list[RequestRecord]:
        """Download, validate, sort and trim one feed.

        Args:
            filters: Extra query parameters that select the feed.
            date_field: Timestamp used to order and check the feed.

        Returns:
            At most ``FEED_SIZE`` validated records, newest first.

        Raises:
            DownloadError: A page fails, a record is invalid, or the window holds
                more pages than ``MAX_PAGES`` (the newest records could be missed).

        Example:
            ``client._feed({"status": "done"}, "datetime_done")``
        """
        params: dict[str, str | int] = {
            **filters,
            "embargo_status": "public",
            "page_size": self.PAGE_SIZE,
        }
        records: list[RequestRecord] = []
        payload = self._get_json("requests/", params=params)
        for page in range(1, self.MAX_PAGES + 1):
            results = payload.get("results")
            if not isinstance(results, list):
                raise DownloadError("MuckRock's response is missing a results list.")
            records.extend(self._validate_record(item, date_field) for item in results)
            next_url = payload.get("next")
            if not next_url:
                break
            if page == self.MAX_PAGES:
                raise DownloadError(
                    "MuckRock returned more pages than expected for the time window."
                )
            if not isinstance(next_url, str):
                raise DownloadError("MuckRock returned an invalid next page link.")
            payload = self._get_json(next_url, full_url=True)

        ids = [record["id"] for record in records]
        if len(set(ids)) != len(ids):
            raise DownloadError("MuckRock returned duplicate request IDs.")
        records.sort(key=lambda record: _parse_date(record[date_field]), reverse=True)
        return records[: self.FEED_SIZE]

    def _get_json(
        self,
        url: str,
        params: dict[str, str | int] | None = None,
        full_url: bool = False,
    ) -> dict[str, object]:
        """Send a GET request and decode a JSON object.

        Args:
            url: Endpoint path, or a full URL when ``full_url`` is true.
            params: Query parameters.
            full_url: Whether ``url`` already includes the API address.

        Returns:
            The decoded JSON object.

        Raises:
            DownloadError: HTTP, login or JSON problems, with no secrets in the text.

        Example:
            ``client._get_json("requests/", params={"page_size": 50})``
        """
        kwargs: dict[str, object] = {}
        if params:
            kwargs["params"] = params
        if full_url:
            kwargs["full_url"] = True
        try:
            response = self.api.get(url, **kwargs)
            payload = response.json()
        except CredentialsFailedError:
            raise DownloadError(
                "MuckRock rejected access. Check MUCKROCK_USERNAME and "
                "MUCKROCK_PASSWORD."
            ) from None
        except APIError as error:
            if error.status_code is None:
                raise DownloadError(
                    "Could not reach MuckRock. Try again later."
                ) from None
            raise DownloadError(
                f"MuckRock returned HTTP {error.status_code}"
                f"{_error_detail(error.error)}."
            ) from None
        except (MuckRockError, OSError):
            raise DownloadError("Could not reach MuckRock. Try again later.") from None
        except ValueError:
            raise DownloadError(
                "MuckRock returned invalid JSON, not a results page."
            ) from None
        if not isinstance(payload, dict):
            raise DownloadError("MuckRock returned something other than an object.")
        return payload

    def _validate_record(self, item: object, date_field: str) -> RequestRecord:
        """Validate a public request and keep only its snapshot fields.

        Args:
            item: A decoded JSON result.
            date_field: Timestamp required for the requested feed.

        Returns:
            The request's snapshot fields, without private account metadata.

        Raises:
            DownloadError: A required field, public status, or date is invalid.

        Example:
            ``client._validate_record(api_row, "datetime_submitted")``
        """
        if not isinstance(item, dict):
            raise DownloadError("MuckRock returned a request that is not an object.")
        if type(item.get("id")) is not int or item["id"] <= 0:
            raise DownloadError(
                "MuckRock returned a request without a valid integer ID."
            )
        for field in ("title", "slug", "status", date_field):
            value = item.get(field)
            if not isinstance(value, str) or not value.strip():
                raise DownloadError(
                    f"MuckRock returned a request without a valid {field}."
                )
        if item.get("embargo_status") != "public":
            raise DownloadError(
                "MuckRock returned a non-public request. No files were written."
            )
        if date_field == "datetime_done" and item["status"] != "done":
            raise DownloadError(
                "MuckRock returned a completed request without status done."
            )
        _parse_date(item[date_field])

        # Owner responses can contain fields that must never reach git.
        return {field: item[field] for field in self.SNAPSHOT_FIELDS if field in item}


def _parse_date(value: object) -> datetime:
    """Parse an ISO timestamp from the API.

    Args:
        value: Timestamp text from a record.

    Returns:
        A timezone-aware datetime. Times without a zone are read as UTC.

    Raises:
        DownloadError: The value is not an ISO timestamp.

    Example:
        ``_parse_date("2026-12-25T09:00:00-05:00")``
    """
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        raise DownloadError("MuckRock returned an invalid request date.") from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _error_detail(body: str | None) -> str:
    """Summarize an error response so the cause is visible in logs.

    Args:
        body: Raw response text, which may be JSON, an HTML page, or empty.

    Returns:
        ``": <short reason>"``, or an empty string when there is nothing useful.
        Uses the JSON ``detail`` field or an HTML title when present, and never
        returns more than 120 characters.

    Example:
        ``_error_detail('{"detail": "Not allowed"}')`` returns ``": Not allowed"``.
    """
    if not body:
        return ""
    text = ""
    try:
        parsed = json.loads(body)
    except ValueError:
        match = re.search(r"<title>(.*?)</title>", body, re.IGNORECASE | re.DOTALL)
        text = match.group(1) if match else body
    else:
        if isinstance(parsed, dict) and parsed.get("detail"):
            text = str(parsed["detail"])
        elif isinstance(parsed, dict):
            text = json.dumps(parsed)
    text = " ".join(text.split())[:120].rstrip(".")
    return f": {text}" if text else ""
