import json
from datetime import UTC, datetime, tzinfo
from pathlib import Path

import pytest
from click.testing import CliRunner

from muckrockbot import download, enrich, transform
from muckrockbot.client import DownloadError, PublicFoiaClient
from tests.helpers import request_row


class StubClient:
    """Stand-in for a logged-in client that returns fixed feeds.

    Example:
        ``StubClient(submitted=[request_row(1)], completed=[])``.
    """

    def __init__(
        self,
        submitted: list | None = None,
        completed: list | None = None,
        fail_completed: bool = False,
    ) -> None:
        """Store the feeds to return.

        Args:
            submitted: Records for the submitted feed.
            completed: Records for the completed feed.
            fail_completed: Whether the completed feed raises a download error.

        Returns:
            None.

        Example:
            ``StubClient(fail_completed=True)``.
        """
        self._submitted = submitted or []
        self._completed = completed or []
        self._fail_completed = fail_completed

    def submitted(self) -> list:
        """Return the submitted feed.

        Args:
            None.

        Returns:
            The stored submitted records.

        Example:
            ``StubClient([{"id": 1}]).submitted()``.
        """
        return self._submitted

    def completed(self) -> list:
        """Return the completed feed or fail.

        Args:
            None.

        Returns:
            The stored completed records.

        Raises:
            DownloadError: If the stub was told to fail.

        Example:
            ``StubClient().completed()``.
        """
        if self._fail_completed:
            raise DownloadError("MuckRock returned HTTP 500.")
        return self._completed

    def request_url(self, record: dict) -> str:
        """Return a made-up link, or fail for request 99.

        Args:
            record: A request record.

        Returns:
            A link built from the request ID.

        Raises:
            DownloadError: When the request ID is 99.

        Example:
            ``StubClient().request_url({"id": 1})``.
        """
        if record["id"] == 99:
            raise DownloadError("Agency 1 has no jurisdiction ID.")
        return f"https://www.muckrock.com/foi/place-1/r-{record['id']}/"


def use_client(monkeypatch: pytest.MonkeyPatch, client: StubClient) -> list[tuple]:
    """Make logins return a stub client and record the credentials used.

    Args:
        monkeypatch: Pytest helper for replacing the login.
        client: Client to return.

    Returns:
        A list that collects the ``(username, password)`` pairs passed to login.

    Example:
        ``use_client(monkeypatch, StubClient())``.
    """
    logins: list[tuple] = []

    def login(username: str, password: str) -> StubClient:
        logins.append((username, password))
        return client

    monkeypatch.setattr(PublicFoiaClient, "login", staticmethod(login))
    return logins


def set_login(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set synthetic MuckRock credentials.

    Args:
        monkeypatch: Pytest helper for environment changes.

    Returns:
        None.

    Example:
        ``set_login(monkeypatch)``.
    """
    monkeypatch.setenv("MUCKROCK_USERNAME", "bot-user")
    monkeypatch.setenv("MUCKROCK_PASSWORD", "fake-password")


@pytest.mark.parametrize("approval_source", ["flag", "environment"])
def test_download_cli_writes_four_consistent_json_snapshots(
    approval_source: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Write both feeds with one frozen timestamp.

    Args:
        approval_source: Mechanism used to approve snapshot writing.
        tmp_path: Temporary directory supplied by pytest.
        monkeypatch: Pytest helper for replacing dependencies.

    Returns:
        None. Assertions confirm the four files and the login used.

    Example:
        Run with ``pytest tests/test_cli.py``.
    """
    submitted = [request_row(1)]
    completed = [request_row(2, completed=True)]
    logins = use_client(monkeypatch, StubClient(submitted, completed))
    set_login(monkeypatch)

    class FrozenDatetime(datetime):
        """Datetime with a fixed current time."""

        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:
            """Return the frozen time.

            Args:
                tz: Optional time zone.

            Returns:
                The fixed instant.

            Example:
                ``FrozenDatetime.now(UTC)``.
            """
            instant = datetime(2026, 9, 6, 16, 12, tzinfo=UTC)
            return instant if tz is None else instant.astimezone(tz)

    monkeypatch.setattr(download, "datetime", FrozenDatetime)
    command = ["--data-dir", str(tmp_path)]
    if approval_source == "flag":
        command.insert(0, "--allow-public-feed")
    else:
        monkeypatch.setenv("MUCKROCK_PUBLIC_FEED_APPROVED", "true")

    result = CliRunner().invoke(download.cli, command)

    assert result.exit_code == 0
    assert logins == [("bot-user", "fake-password")]
    for feed in ("submitted", "completed"):
        names = sorted(path.name for path in (tmp_path / feed).glob("*.json"))
        assert names == ["2026-09-06 09:12:00-07:00.json", "latest.json"]
    assert json.loads((tmp_path / "submitted" / "latest.json").read_text()) == submitted
    assert json.loads((tmp_path / "completed" / "latest.json").read_text()) == completed


def test_check_download_does_not_create_the_requested_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Check access without writing anything.

    Args:
        tmp_path: Temporary directory supplied by pytest.
        monkeypatch: Pytest helper for replacing dependencies.

    Returns:
        None.

    Example:
        Run with ``pytest tests/test_cli.py``.
    """
    use_client(monkeypatch, StubClient([request_row(1)], []))
    set_login(monkeypatch)
    target = tmp_path / "not-created"

    result = CliRunner().invoke(download.cli, ["--check", "--data-dir", str(target)])

    assert result.exit_code == 0
    assert "No files were written" in result.output
    assert not target.exists()


def test_failure_in_second_feed_preserves_existing_snapshots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Leave good data alone when the second feed fails.

    Args:
        tmp_path: Temporary directory supplied by pytest.
        monkeypatch: Pytest helper for replacing dependencies.

    Returns:
        None.

    Example:
        Run with ``pytest tests/test_cli.py``.
    """
    latest = tmp_path / "submitted" / "latest.json"
    latest.parent.mkdir()
    latest.write_text('[{"id": 100}]')
    use_client(monkeypatch, StubClient([request_row(1)], fail_completed=True))
    set_login(monkeypatch)

    result = CliRunner().invoke(
        download.cli, ["--allow-public-feed", "--data-dir", str(tmp_path)]
    )

    assert result.exit_code == 1
    assert "HTTP 500" in result.output
    assert latest.read_text() == '[{"id": 100}]'
    assert [path.name for path in tmp_path.rglob("*.json")] == ["latest.json"]


def test_writing_requires_explicit_public_feed_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refuse to save without approval.

    Args:
        tmp_path: Temporary directory supplied by pytest.
        monkeypatch: Pytest helper for replacing dependencies.

    Returns:
        None.

    Example:
        Run with ``pytest tests/test_cli.py``.
    """
    logins = use_client(monkeypatch, StubClient())
    set_login(monkeypatch)

    result = CliRunner().invoke(download.cli, ["--data-dir", str(tmp_path)])

    assert result.exit_code == 1
    assert "requires approval" in result.output
    assert logins == []
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("username", "password"),
    [(None, None), ("", "pw"), ("user", ""), (None, "pw")],
)
def test_download_requires_a_login(
    username: str | None, password: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Explain how to set the login when it is missing.

    Args:
        username: Username value, or None to leave it unset.
        password: Password value, or None to leave it unset.
        monkeypatch: Pytest helper for environment changes.

    Returns:
        None.

    Example:
        Run with ``pytest tests/test_cli.py``.
    """
    if username is not None:
        monkeypatch.setenv("MUCKROCK_USERNAME", username)
    if password is not None:
        monkeypatch.setenv("MUCKROCK_PASSWORD", password)

    result = CliRunner().invoke(download.cli, ["--check"])

    assert result.exit_code == 1
    assert "MUCKROCK_USERNAME" in result.output


def test_transform_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Write only requests that are missing from the previous snapshot.

    Args:
        tmp_path: Temporary directory supplied by pytest.
        monkeypatch: Pytest helper for replacing module data paths.

    Returns:
        None. Assertions confirm only the new request is saved.

    Example:
        Run with ``pytest tests/test_cli.py::test_transform_cli``.
    """
    data_dir = tmp_path / "submitted"
    data_dir.mkdir()
    (data_dir / "2025-01-01T00:00:00+00:00.json").write_text('[{"id": 1}]')
    (data_dir / "2025-01-02T00:00:00+00:00.json").write_text('[{"id": 1}, {"id": 2}]')
    monkeypatch.setattr(transform, "DATA_DIR", data_dir)

    result = CliRunner().invoke(transform.cli, [])

    assert result.exit_code == 0
    assert json.loads((data_dir / "additions.json").read_text()) == [{"id": 2}]


def test_enrich_adds_links_to_additions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Add a web address to each new request.

    Args:
        tmp_path: Temporary directory supplied by pytest.
        monkeypatch: Pytest helper for replacing dependencies.

    Returns:
        None.

    Example:
        Run with ``pytest tests/test_cli.py``.
    """
    (tmp_path / "additions.json").write_text('[{"id": 1}, {"id": 2}]')
    use_client(monkeypatch, StubClient())
    set_login(monkeypatch)

    result = CliRunner().invoke(enrich.cli, ["--data-dir", str(tmp_path)])

    assert result.exit_code == 0
    assert json.loads((tmp_path / "additions.json").read_text()) == [
        {"id": 1, "absolute_url": "https://www.muckrock.com/foi/place-1/r-1/"},
        {"id": 2, "absolute_url": "https://www.muckrock.com/foi/place-1/r-2/"},
    ]


def test_enrich_failure_leaves_additions_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Never post a half-linked list: a failed lookup changes nothing.

    Args:
        tmp_path: Temporary directory supplied by pytest.
        monkeypatch: Pytest helper for replacing dependencies.

    Returns:
        None.

    Example:
        Run with ``pytest tests/test_cli.py``.
    """
    original = '[{"id": 1}, {"id": 99}]'
    (tmp_path / "additions.json").write_text(original)
    use_client(monkeypatch, StubClient())
    set_login(monkeypatch)

    result = CliRunner().invoke(enrich.cli, ["--data-dir", str(tmp_path)])

    assert result.exit_code == 1
    assert "jurisdiction" in result.output
    assert (tmp_path / "additions.json").read_text() == original


def test_enrich_skips_login_when_nothing_is_new(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Do not log in when there are no additions.

    Args:
        tmp_path: Temporary directory supplied by pytest.
        monkeypatch: Pytest helper for replacing dependencies.

    Returns:
        None.

    Example:
        Run with ``pytest tests/test_cli.py``.
    """
    (tmp_path / "additions.json").write_text("[]")
    logins = use_client(monkeypatch, StubClient())

    result = CliRunner().invoke(enrich.cli, ["--data-dir", str(tmp_path)])

    assert result.exit_code == 0
    assert logins == []
