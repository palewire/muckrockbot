# Contributing

Clone the repository, move into the directory, and install the tools.

```sh
make bootstrap
```

Install the git hooks to run quick automatic fixes against your work.

```sh
make hooks
```

Run the fast, non-mutating checks.

```sh
make check
```

Run everything, including the tests, before opening a pull request.

```sh
make verify
```

Never commit API credentials. The bot reads them from GitHub Actions secrets.
