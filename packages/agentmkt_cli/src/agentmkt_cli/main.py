"""`agentmkt` CLI entry point. Commands are specified in docs/plan/07 §5."""

import click

from agentmkt_cli import __version__


@click.group()
@click.version_option(__version__, prog_name="agentmkt")
def cli() -> None:
    """AgentMkt developer CLI."""
