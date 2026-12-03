"""CLI entry point for the Kyckr BODS pipeline."""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path

import click

from bods_kyckr.config import PublisherConfig
from bods_kyckr.pipeline import BODSPipeline


@click.group()
@click.option("--verbose", "-v", is_flag=True, help="Enable verbose logging")
def main(verbose: bool):
    """Transform Kyckr data into BODS v0.4 format.

    Two inputs: UBO Verify V2 case hierarchies, and UBO Register Profiles
    (BOProfile_v2) from Kyckr's beneficial ownership register API.
    """
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )


@main.command()
@click.argument("input_path", type=click.Path(exists=True))
@click.option(
    "--output", "-o",
    default="output.json",
    help="Output file path (default: output.json)",
)
@click.option(
    "--format", "output_format",
    type=click.Choice(["json", "jsonl"]),
    default="json",
    help="Output format (default: json)",
)
@click.option(
    "--source",
    type=click.Choice(["auto", "uboverify", "boprofile"]),
    default="auto",
    help=(
        "Which Kyckr input the file holds: a UBO Verify V2 case hierarchy, "
        "or a UBO Register Profile (BOProfile_v2). 'auto' (the default) "
        "reads the file's _payloadType."
    ),
)
@click.option(
    "--publisher", "-p",
    default="Kyckr UBO Verify",
    help="Publisher name for BODS metadata",
)
@click.option(
    "--publication-date",
    default=None,
    help="Publication date (YYYY-MM-DD). Defaults to today.",
)
def transform(
    input_path: str,
    output: str,
    output_format: str,
    source: str,
    publisher: str,
    publication_date: str | None,
):
    """Transform Kyckr JSON response(s) into BODS v0.4 statements.

    INPUT_PATH can be a single JSON file, a JSON array, or a JSONL file
    with one response per line: case hierarchies or BO profiles.
    """
    config = PublisherConfig(
        publisher_name=publisher,
        output_path=output,
        output_format=output_format,
    )
    if publication_date:
        config.publication_date = publication_date

    pipeline = BODSPipeline(config)
    total = pipeline.process_file(input_path, source=source)
    pipeline.finalize()

    click.echo(f"Generated {total} BODS statements -> {output}")


@main.command()
@click.argument("input_dir", type=click.Path(exists=True))
@click.option(
    "--output", "-o",
    default="output.jsonl",
    help="Output file path (default: output.jsonl)",
)
@click.option(
    "--format", "output_format",
    type=click.Choice(["json", "jsonl"]),
    default="jsonl",
    help="Output format (default: jsonl)",
)
@click.option(
    "--source",
    type=click.Choice(["auto", "uboverify", "boprofile"]),
    default="auto",
    help=(
        "Which Kyckr input the file holds: a UBO Verify V2 case hierarchy, "
        "or a UBO Register Profile (BOProfile_v2). 'auto' (the default) "
        "reads the file's _payloadType."
    ),
)
@click.option(
    "--publisher", "-p",
    default="Kyckr UBO Verify",
    help="Publisher name for BODS metadata",
)
def batch(
    input_dir: str,
    output: str,
    output_format: str,
    source: str,
    publisher: str,
):
    """Process all JSON files in a directory.

    Reads every .json file in INPUT_DIR and transforms them into
    BODS statements.
    """
    config = PublisherConfig(
        publisher_name=publisher,
        output_path=output,
        output_format=output_format,
    )

    pipeline = BODSPipeline(config)
    input_path = Path(input_dir)

    json_files = sorted(input_path.glob("*.json"))
    if not json_files:
        click.echo(f"No JSON files found in {input_dir}", err=True)
        return

    for json_file in json_files:
        try:
            count = pipeline.process_file(json_file, source=source)
            click.echo(f"  {json_file.name}: {count} statements")
        except Exception as e:
            click.echo(f"  {json_file.name}: ERROR - {e}", err=True)

    pipeline.finalize()
    click.echo(f"\nTotal: {pipeline.statement_count} BODS statements -> {output}")


@main.command("fetch-bo-profile")
@click.argument("kyckr_id")
@click.option(
    "--output", "-o",
    default="bo-profile.json",
    help="Where to save the profile as downloaded (default: bo-profile.json)",
)
@click.option(
    "--customer-reference",
    default=None,
    help="Your reference for the order, to find it again if a call fails",
)
@click.option(
    "--order-id",
    default=None,
    help="Collect an order already placed instead of placing a new one",
)
@click.option(
    "--test", "use_test_env",
    is_flag=True,
    help="Use Kyckr's test environment (returns one anonymised profile)",
)
@click.option(
    "--max-wait",
    default=1800,
    show_default=True,
    help="Seconds to wait for the order before giving up",
)
def fetch_bo_profile(
    kyckr_id: str,
    output: str,
    customer_reference: str | None,
    order_id: str | None,
    use_test_env: bool,
    max_wait: int,
):
    """Order a UBO Register Profile for KYCKR_ID and save it.

    Every order is chargeable: without --order-id this places a new one.
    Reads the API key from the KYCKR_API_TOKEN environment variable.
    Transform the saved file with `bods-kyckr transform`.
    """
    from bods_kyckr.boprofile.client import (
        DEFAULT_BASE_URL,
        TEST_BASE_URL,
        BOProfileClient,
    )

    token = os.environ.get("KYCKR_API_TOKEN")
    if not token:
        raise click.UsageError("Set KYCKR_API_TOKEN to your Kyckr API key.")
    client = BOProfileClient(
        token, base_url=TEST_BASE_URL if use_test_env else DEFAULT_BASE_URL
    )
    if order_id is None:
        order_id = str(client.order_profile(kyckr_id, customer_reference))
        click.echo(f"Placed order {order_id}; polling every 30 seconds or more")
    profile = client.wait_for_profile(order_id, max_wait_s=max_wait)
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    with open(output, "w", encoding="utf-8") as f:
        json.dump(profile, f, indent=2, ensure_ascii=False)
    click.echo(f"Saved BO profile for order {order_id} -> {output}")


if __name__ == "__main__":
    main()
