"""Check the social posting commands and date parsing without real services."""

import json
from datetime import timedelta
from unittest.mock import MagicMock

from click.testing import CliRunner
from dateutil.parser import parse as dateparse

from muckrockbot import toot, tweet

ADDITIONS = [
    {
        "title": "Police reports",
        "username": "reporter",
        "absolute_url": "https://www.muckrock.com/foi/example-1/",
    }
]
EXPECTED_TEXT = (
    "Police reports by reporter \n\n https://www.muckrock.com/foi/example-1/"
)


def _write_additions(tmp_path, monkeypatch, module):
    """Point a posting module at a temporary additions file.

    Args:
        tmp_path: Temporary directory supplied by pytest.
        monkeypatch: Pytest helper for replacing module data paths.
        module: The ``toot`` or ``tweet`` module to configure.

    Returns:
        None. The module reads one synthetic addition.

    Example:
        ``_write_additions(tmp_path, monkeypatch, toot)``
    """
    (tmp_path / "additions.json").write_text(json.dumps(ADDITIONS))
    monkeypatch.setattr(module, "DATA_DIR", tmp_path)
    monkeypatch.setattr(module.time, "sleep", lambda seconds: None)


def test_toot_cli_posts_each_addition(tmp_path, monkeypatch):
    """Send each addition to the Mastodon client built from fake credentials.

    Args:
        tmp_path: Temporary directory supplied by pytest.
        monkeypatch: Pytest helper for replacing the client and environment.

    Returns:
        None. Assertions confirm the client settings and posted text.

    Example:
        Run with ``pytest tests/test_posting.py::test_toot_cli_posts_each_addition``.
    """
    _write_additions(tmp_path, monkeypatch, toot)
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "fake-token")
    client = MagicMock()
    mastodon_class = MagicMock(return_value=client)
    monkeypatch.setattr(toot, "Mastodon", mastodon_class)

    result = CliRunner().invoke(toot.cli, [])

    assert result.exit_code == 0
    assert mastodon_class.call_args.kwargs["access_token"] == "fake-token"
    assert mastodon_class.call_args.kwargs["api_base_url"] == (
        "https://mastodon.palewi.re"
    )
    client.status_post.assert_called_once_with(EXPECTED_TEXT)


def test_tweet_cli_posts_each_addition(tmp_path, monkeypatch):
    """Send each addition to the Twitter client built from fake credentials.

    Args:
        tmp_path: Temporary directory supplied by pytest.
        monkeypatch: Pytest helper for replacing the client and environment.

    Returns:
        None. Assertions confirm the client settings and posted text.

    Example:
        Run with ``pytest tests/test_posting.py::test_tweet_cli_posts_each_addition``.
    """
    _write_additions(tmp_path, monkeypatch, tweet)
    monkeypatch.setenv("TWITTER_CONSUMER_KEY", "fake-key")
    api = MagicMock()
    api_class = MagicMock(return_value=api)
    monkeypatch.setattr(tweet.twitter, "Api", api_class)

    result = CliRunner().invoke(tweet.cli, [])

    assert result.exit_code == 0
    assert api_class.call_args.kwargs["consumer_key"] == "fake-key"
    api.PostUpdate.assert_called_once_with(EXPECTED_TEXT)


def test_twitter_client_signs_requests_with_oauthlib():
    """Build an OAuth1 signature through python-twitter, requests-oauthlib and oauthlib.

    Args:
        None.

    Returns:
        None. Assertions confirm a signed header is created without any network call.

    Example:
        Run with ``pytest tests/test_posting.py::test_twitter_client_signs_requests_with_oauthlib``.
    """
    import requests
    from requests_oauthlib import OAuth1

    request = requests.Request(
        "POST",
        "https://api.twitter.com/1.1/statuses/update.json",
        data={"status": "hello"},
        auth=OAuth1("key", "secret", "token", "token-secret"),
    ).prepare()

    header = request.headers["Authorization"]
    header = header.decode() if isinstance(header, bytes) else header
    assert header.startswith("OAuth ")
    assert "oauth_signature=" in header


def test_dateutil_parses_the_formats_the_bot_reads():
    """Parse ISO timestamps with offsets and plain dates the way transform does.

    Args:
        None.

    Returns:
        None. Assertions confirm values and ordering.

    Example:
        Run with ``pytest tests/test_posting.py::test_dateutil_parses_the_formats_the_bot_reads``.
    """
    stamp = dateparse("2025-01-02T03:04:05+00:00")
    assert (stamp.year, stamp.month, stamp.day, stamp.hour) == (2025, 1, 2, 3)
    assert stamp.utcoffset() == timedelta(0)
    assert dateparse("2025-01-02") < dateparse("2025-01-03")
    assert dateparse("2025-01-02T00:00:00+00:00") < dateparse(
        "2025-01-03T00:00:00-05:00"
    )
