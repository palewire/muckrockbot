import json
import os
from pathlib import Path

import click
from rich import print

from muckrockbot.client import DownloadError, PublicFoiaClient

DATA_DIR = Path(__file__).parent.parent / "data" / "submitted"


@click.command()
@click.option(
    "--data-dir",
    type=click.Path(file_okay=False, exists=True, path_type=Path),
    help="Submitted-snapshot directory. Defaults to the project's data directory.",
)
def cli(data_dir: Path | None) -> None:
    """Add a MuckRock web address to each new request before posting.

    API v2 does not return request links, so this looks them up for the new
    requests only. If any lookup fails, ``additions.json`` is left unchanged so
    nothing is posted with a broken link.

    \f
    Args:
        data_dir: Directory holding ``additions.json``, or None for the default.

    Returns:
        None. ``additions.json`` gains an ``absolute_url`` on each request.

    Raises:
        click.ClickException: Login or a lookup fails.

    Example:
        Run ``python -m muckrockbot.enrich``.
    """
    path = (data_dir or DATA_DIR) / "additions.json"
    with path.open(encoding="utf-8") as file:
        additions = json.load(file)
    if not additions:
        print("🔗 No new requests need links")
        return
    try:
        client = PublicFoiaClient.login(
            os.environ.get("MUCKROCK_USERNAME", ""),
            os.environ.get("MUCKROCK_PASSWORD", ""),
        )
        for record in additions:
            record["absolute_url"] = client.request_url(record)
    except DownloadError as error:
        raise click.ClickException(str(error)) from error
    with path.open("w", encoding="utf-8") as file:
        json.dump(additions, file, indent=2)
    print(f"🔗 Added links to {len(additions)} requests")


if __name__ == "__main__":
    cli()
