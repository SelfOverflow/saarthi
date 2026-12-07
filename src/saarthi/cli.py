import typer

app = typer.Typer(
    name="agent-harness",
    help="Tool-agnostic AI coding harness with guardrails, spec workflows, and observability.",
    no_args_is_help=True,
)


@app.command()
def version() -> None:
    """Print the installed agent-harness version."""
    typer.echo("saarthi 0.1.0")
