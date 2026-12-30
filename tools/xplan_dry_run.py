"""Propose one xPlan transition from read-only snapshots and delivery evidence."""
from __future__ import annotations

import json
from pathlib import Path

import click

from tools.xplan_planner import XPlanDryRunPlanner, plan_transition


@click.command()
@click.argument("input_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
def cli(input_file: Path) -> None:
    """Print a dry-run decision from a binding, observed issue, and event JSON."""
    try:
        data = json.loads(input_file.read_text())
        receipt = plan_transition(data["binding"], data["observed"], data["event"])
    except (KeyError, OSError, TypeError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    cli()
