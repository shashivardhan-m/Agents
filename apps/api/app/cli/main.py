"""Main CLI entry point for Agent Reliability Platform."""

from __future__ import annotations

import json

import click
from rich.console import Console

from app.cli.commands.benchmark import benchmark_group
from app.cli.commands.dataset import dataset_group
from app.cli.commands.evaluate import evaluate_group
from app.cli.commands.experiment import experiment_group
from app.cli.commands.regression import regression_group
from app.cli.commands.test import test_group
from app.cli.config import CLIConfig, load_config

console = Console()


@click.group()
@click.option("--config", "-c", type=click.Path(exists=True), help="Path to CLI config file")
@click.option("--api-url", envvar="ARP_API_URL", help="API base URL")
@click.option("--api-key", envvar="ARP_API_KEY", help="API key or Bearer token")
@click.option("--token", envvar="ARP_ACCESS_TOKEN", help="JWT access token")
@click.option("--org-id", envvar="ARP_ORG_ID", help="Organization ID")
@click.option("--project-id", envvar="ARP_PROJECT_ID", help="Project ID")
@click.option("--output", "-o", type=click.Choice(["json", "yaml", "table"]), default="table")
@click.option("--verbose", "-v", is_flag=True, help="Verbose output")
@click.pass_context
def main(
    ctx: click.Context,
    config: str | None,
    api_url: str | None,
    api_key: str | None,
    token: str | None,
    org_id: str | None,
    project_id: str | None,
    output: str,
    verbose: bool,
) -> None:
    """Agent Reliability Platform CLI - Evaluate, experiment, and monitor AI agents."""
    ctx.ensure_object(dict)

    # Load config file if provided
    cli_config = CLIConfig()
    if config:
        cli_config = load_config(config)

    # Override with CLI args and env vars
    if api_url:
        cli_config.api_url = api_url
    if api_key:
        cli_config.api_key = api_key
    if token:
        cli_config.access_token = token
    if org_id:
        cli_config.org_id = org_id
    if project_id:
        cli_config.project_id = project_id
    cli_config.output_format = output
    cli_config.verbose = verbose

    ctx.obj["config"] = cli_config
    ctx.obj["console"] = console


@main.command()
@click.pass_context
def version(ctx: click.Context) -> None:
    """Show CLI version."""
    console.print("Agent Reliability Platform CLI v0.1.0")


@main.command()
@click.pass_context
def config_show(ctx: click.Context) -> None:
    """Show current CLI configuration."""
    config: CLIConfig = ctx.obj["config"]
    console.print_json(json.dumps(config.to_dict(), indent=2))


# Add command groups
main.add_command(evaluate_group)
main.add_command(experiment_group)
main.add_command(regression_group)
main.add_command(benchmark_group)
main.add_command(test_group)
main.add_command(dataset_group)


if __name__ == "__main__":
    main()
