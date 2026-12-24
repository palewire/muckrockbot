# Working on MuckRock Bot

## Project layout

- `muckrockbot/` contains the Click commands that download, compare, and post
  public-records requests.
- `tests/` contains command-level tests.
- `data/` contains the bot's checked-in working data. Do not delete or rewrite
  historical data unless the change specifically requires it.
- `.github/workflows/etl.yaml` runs the scheduled bot workflow.

## Development

Use Python 3.11 or newer and uv. Install developer tools with:

```sh
make install-dev
```

Set up with `make bootstrap`. Run the fast, non-mutating checks with
`make check`, the test suite with `make test`, and everything with
`make verify` before you finish. Use `make fix` to apply Ruff's safe lint and formatting fixes.
Run individual bot commands with `make download`, `make transform`, `make tweet`,
or `make toot`.

Keep dependencies in `pyproject.toml` and refresh `uv.lock` with `uv lock` when
they change. Do not add Pipenv files.

## Safe changes

- Keep the existing package layout; this is an application, not a published
  library.
- Treat API credentials as GitHub Actions secrets or environment variables.
  Never add them to tracked files.
- Test changes to the scheduled workflow locally where possible. Do not create
  releases, tags, deployments, or external posts without explicit approval.
- Work only in the current worktree and preserve unrelated user changes.

## Lint and type suppressions

`make check` includes `make suppression-check`. It lists every `# noqa`,
`# ty: ignore[...]` and `# type: ignore` comment and compares the list with
`scripts/suppression_baseline.json`. It fails when a suppression is new, or when
the baseline lists one that is gone. Never add a suppression just to make a
check pass. Fix the code first. If one is truly needed, name the rule and give
the reason, for example `# noqa: S603 - fixed argument list`, and get a
reviewer to agree before running
`uv run python scripts/check_suppression_inventory.py --write-baseline --allow-growth`.

## Workflows and agent files

- `make workflow-check` audits the GitHub Actions workflows with zizmor.
- Agent skills live in `.github/skills/`. Run `make link-skills` so Claude Code
  finds them. `.github/copilot-instructions.md` points back to this file.
- Never change schedules, secrets, or the bot's posting behavior as part of
  tooling work. Ask a person before publishing, tagging, releasing or deploying.
