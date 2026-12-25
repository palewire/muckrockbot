A Fediverse robot account that posts the latest public records requests filed
at muckrock.com at [mastodon.palewi.re/@muckrockbot](https://mastodon.palewi.re/@muckrockbot).
It also saves completed-request snapshots, but does not post them.

## Development

This project uses Python 3.11 or newer and [uv](https://docs.astral.sh/uv/) for
dependencies.

```sh
make bootstrap
make check
make test
```

Use `make fix` to apply safe lint and formatting changes. Tests use fake API
responses and temporary data directories. They never call MuckRock or post to
social accounts.

## MuckRock API v2 login

MuckRock retired API v1, so the bot uses API v2 through
[python-muckrock](https://pypi.org/project/python-muckrock/) 2.3.0 or newer. v2 needs
a MuckRock account login (a username and password) instead of a legacy token. A
dedicated account for the bot is the safest choice. Save them as the
`MUCKROCK_USERNAME` and `MUCKROCK_PASSWORD` GitHub Actions secrets. Do not put them in
files, command arguments, logs or commits. The old `MUCKROCK_API_TOKEN` secret is no
longer used and can be deleted.

For local use, supply the same two environment variables through your secret manager.
Then check the login and both feeds without saving anything or posting:

```sh
uv run python -m muckrockbot.download --check
```

v2 has no sort option, so each feed asks for the last two days of public requests,
follows every page, and keeps the newest 50 by date. If the window ever holds more
than 10 pages the command fails rather than risk missing the newest requests.
Submitted requests must have a submission date. Completed requests must have a
completion date and status `done`. Both feeds are validated before any snapshots are
written; failed logins, HTTP errors and malformed responses fail the command rather
than replacing good data with an error.

Requests identify themselves as `palewire-muckrock-etl/1.0 (+https://palewi.re)`, as
MuckRock requires. Do not put the word `muckrockbot` in the user agent: Cloudflare
answers those requests with a 403 block page.

v2 does not return a request's web address or its author's name. After finding new
requests, `make enrich` builds each link from the request's agency and jurisdiction
(`/foi/<jurisdiction>-<id>/<slug>-<id>/`), and posts no longer name the author:
MuckRock only lets non-staff accounts look up users in their own organizations.
If any link lookup fails, nothing is posted.

### Public-record approval and restarting posts

Authentication changes which records the API can return. The bot explicitly
requests and checks `embargo_status=public` and excludes authenticated-only
account fields from snapshots. However, the API does not identify public records
marked `noindex`, which were excluded from the previous anonymous feed.
Logging in does **not** resolve that difference.

Until you approve including all records marked public, or MuckRock provides
a supported way to preserve the old exclusions, leave the repository variable
`MUCKROCK_PUBLIC_FEED_APPROVED` unset. Scheduled runs will only perform the
read-only check: no snapshots, commits, transformations or social posts.

If you explicitly approve the broader public feed, restart in this order:

1. Run the **Extract, transform and alert** workflow manually with `baseline`
   selected. This acknowledges the visibility difference, saves a current
   snapshot, and never sends posts. It avoids announcing the entire newest
   page after the bot's downtime. Wait for that run to finish successfully.
2. Set the GitHub Actions **repository variable** `MUCKROCK_PUBLIC_FEED_APPROVED`
   to the exact value `true`. Subsequent scheduled runs download, compare,
   post to Mastodon and commit snapshots. Twitter remains disabled.

Unset that variable to return to read-only checks. If preserving the old
`noindex` exclusions is required, do not select `baseline` or enable the
variable; resolve the API limitation with the maintainer first.

Local snapshot writing also requires explicit approval:

```sh
uv run python -m muckrockbot.download --allow-public-feed --data-dir /tmp/muckrockbot
```

This saves data but does not post. Use a fresh temporary directory for manual
experiments rather than changing the checked-in snapshots.
