"""Command-line interface for private-ai-kit."""

from __future__ import annotations

import json
import platform
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.table import Table

from private_ai_deployment_kit import __version__
from private_ai_deployment_kit.backup import BackupManager
from private_ai_deployment_kit.config import load_deployment, resolve_config_path
from private_ai_deployment_kit.demo import run_demo
from private_ai_deployment_kit.deploy import DeployManager
from private_ai_deployment_kit.errors import ConfigError, KitError
from private_ai_deployment_kit.health import HealthChecker, HealthReport
from private_ai_deployment_kit.logging import configure_logging
from private_ai_deployment_kit.profiles import all_profiles, supported_profiles
from private_ai_deployment_kit.renderer import render_to
from private_ai_deployment_kit.status import StatusInspector, StatusReport
from private_ai_deployment_kit.upgrade import UpgradeManager

app = typer.Typer(
    name="private-ai-kit",
    help=(
        "Reproducible single-server deployment kit for private NVIDIA AI inference. "
        "Renders Docker Compose and Ansible, validates configuration, checks health, "
        "backs up, upgrades, and rolls back. Kubernetes is out of scope."
    ),
    no_args_is_help=True,
    add_completion=False,
    rich_markup_mode=None,
)
console = Console()
error_console = Console(stderr=True)


def _json_print(payload: Any) -> None:
    typer.echo(json.dumps(payload, indent=2, sort_keys=True))


def _json_error(exc: KitError) -> None:
    typer.echo(json.dumps(exc.as_dict(), indent=2, sort_keys=True))


def _validate_timeout(timeout: float) -> None:
    if timeout <= 0 or timeout > 120:
        raise ConfigError("--timeout must be greater than 0 and at most 120 seconds")


@contextmanager
def _guard(*, json_output: bool = False) -> Iterator[None]:
    try:
        yield
    except typer.Exit:
        raise
    except KitError as exc:
        if json_output:
            _json_error(exc)
        else:
            error_console.print(f"[red]error:[/red] {exc.message}")
            for detail in exc.details:
                error_console.print(f"  - {detail}")
        raise typer.Exit(exc.exit_code) from exc
    except Exception as exc:  # pragma: no cover - defensive CLI boundary
        if json_output:
            _json_print(
                {
                    "error": {
                        "type": "operation_error",
                        "code": "unexpected_failure",
                        "message": str(exc),
                    }
                }
            )
        else:
            error_console.print(f"[red]unexpected failure:[/red] {exc}")
        raise typer.Exit(1) from exc


@app.callback()
def _root() -> None:
    configure_logging()


def _load(config: Path | None, profile: str | None) -> Any:
    return load_deployment(resolve_config_path(config), profile_override=profile)


@app.command()
def profiles(
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """List supported deployment profiles and the documented roadmap entry."""

    with _guard(json_output=json_output):
        data = [profile.to_dict() for profile in all_profiles()]
        if json_output:
            _json_print(
                {
                    "profiles": data,
                    "supported": [profile.name for profile in supported_profiles()],
                }
            )
            return
        table = Table(title="Deployment profiles", show_lines=False)
        table.add_column("Profile", style="bold")
        table.add_column("Status")
        table.add_column("GPU requirement")
        table.add_column("Summary")
        for profile in all_profiles():
            table.add_row(
                profile.name,
                "[green]supported[/green]" if not profile.roadmap else "[yellow]roadmap[/yellow]",
                profile.gpu_requirement,
                profile.summary,
            )
        console.print(table)


@app.command()
def validate(
    config: Path | None = typer.Option(
        None, "--config", "-c", envvar="PAI_CONFIG_FILE", help="DeploymentConfig YAML path."
    ),
    profile: str | None = typer.Option(
        None, "--profile", envvar="DEPLOY_KIT_PROFILE", help="Override the configured profile."
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Validate a deployment configuration against the schema and profile rules."""

    with _guard(json_output=json_output):
        deployment = _load(config, profile)
        payload = {
            "valid": True,
            "config": deployment.config.metadata.name,
            "profile": deployment.profile.name,
            "config_sha256": deployment.config_sha256,
            "services": deployment.plan.service_names(),
            "warnings": list(deployment.warnings),
        }
        if json_output:
            _json_print(payload)
            return
        console.print(
            f"[green]valid[/green] {deployment.config.metadata.name} "
            f"({deployment.profile.name})"
        )
        console.print(
            f"services: {', '.join(deployment.plan.service_names()) or '(none)'}"
        )
        console.print(f"config sha256: {deployment.config_sha256}")
        for warning in deployment.warnings:
            console.print(f"[yellow]warning:[/yellow] {warning}")


@app.command()
def render(
    profile: str | None = typer.Option(
        None, "--profile", envvar="DEPLOY_KIT_PROFILE", help="Deployment profile name."
    ),
    config: Path | None = typer.Option(
        None, "--config", "-c", envvar="PAI_CONFIG_FILE", help="DeploymentConfig YAML path."
    ),
    output: Path = typer.Option(..., "--output", "-o", help="Output directory."),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Validate and plan without writing files."
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
) -> None:
    """Render Compose, Ansible, configuration, and a manifest for a profile."""

    with _guard(json_output=json_output):
        deployment = _load(config, profile)
        bundle, destination = render_to(deployment, output, dry_run=dry_run)
        summary = bundle.summary(destination or output, dry_run=dry_run)
        if json_output:
            _json_print({**summary, "manifest": bundle.manifest})
            return
        if dry_run:
            console.print(
                f"[yellow]dry run[/yellow] would render {len(bundle.files)} files for "
                f"{deployment.profile.name} to {output}"
            )
        else:
            console.print(
                f"[green]rendered[/green] {len(bundle.files)} files for "
                f"{deployment.profile.name} to {destination}"
            )
        console.print(f"manifest sha256: {bundle.manifest_sha256}")
        for warning in deployment.warnings:
            console.print(f"[yellow]warning:[/yellow] {warning}")


@app.command()
def deploy(
    profile: str | None = typer.Option(
        None, "--profile", envvar="DEPLOY_KIT_PROFILE", help="Deployment profile name."
    ),
    config: Path | None = typer.Option(
        None, "--config", "-c", envvar="PAI_CONFIG_FILE", help="DeploymentConfig YAML path."
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Render in memory and print the Ansible command."
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt."),
    inventory: Path | None = typer.Option(
        None, "--inventory", help="Inventory file; defaults to the generated inventory."
    ),
) -> None:
    """Deploy the rendered stack to the configured target with Ansible."""

    with _guard():
        deployment = _load(config, profile)
        console.print(
            f"target [bold]{deployment.config.spec.target.ssh_user}@"
            f"{deployment.config.spec.target.host}:"
            f"{deployment.config.spec.target.ssh_port}[/bold], "
            f"profile [bold]{deployment.profile.name}[/bold]"
        )
        console.print(f"services: {', '.join(deployment.plan.service_names())}")
        if not dry_run and not yes:
            typer.confirm("Deploy this stack and apply Ansible changes?", abort=True)
        manager = DeployManager(deployment)
        result = manager.run(dry_run=dry_run, inventory=inventory)
        if result.dry_run:
            console.print("[yellow]dry run[/yellow] no files written and Ansible not invoked")
            console.print("bundle would be: " + result.bundle_path)
            console.print("command: " + " ".join(result.command))
        else:
            console.print("[green]deployment completed[/green] " + result.message)
            console.print("bundle: " + result.bundle_path)


@app.command()
def health(
    config: Path | None = typer.Option(
        None, "--config", "-c", envvar="PAI_CONFIG_FILE", help="DeploymentConfig YAML path."
    ),
    profile: str | None = typer.Option(
        None, "--profile", envvar="DEPLOY_KIT_PROFILE", help="Override the configured profile."
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
    timeout: float = typer.Option(5.0, "--timeout", help="Per-check timeout in seconds."),
    tls: bool = typer.Option(
        False, "--tls", help="Include TLS certificate expiry for gateway.public_url."
    ),
) -> None:
    """Check gateway, runtime, observability, PostgreSQL, and Redis health."""

    with _guard(json_output=json_output):
        _validate_timeout(timeout)
        deployment = _load(config, profile)
        report = HealthChecker(deployment, timeout=timeout, check_tls=tls).run()
        if json_output:
            _json_print(report.to_dict())
        else:
            _print_health(report)
        raise typer.Exit(report.exit_code)


def _print_health(report: HealthReport) -> None:
    table = Table(title=f"Health — {report.config_name} ({report.profile})")
    table.add_column("Check")
    table.add_column("Status")
    table.add_column("Detail")
    table.add_column("ms", justify="right")
    colors = {"ok": "green", "warning": "yellow", "error": "red", "unknown": "dim"}
    for check in report.checks:
        table.add_row(
            check.name,
            f"[{colors[check.status]}]{check.status}[/{colors[check.status]}]",
            check.detail,
            str(check.latency_ms) if check.latency_ms is not None else "",
        )
    console.print(table)
    summary = report.summary()
    console.print(
        f"overall: [bold]{report.overall_status}[/bold] "
        f"({summary['ok']} ok, {summary['warning']} warning, "
        f"{summary['error']} error, {summary['unknown']} unknown)"
    )


@app.command()
def status(
    config: Path | None = typer.Option(
        None, "--config", "-c", envvar="PAI_CONFIG_FILE", help="DeploymentConfig YAML path."
    ),
    profile: str | None = typer.Option(
        None, "--profile", envvar="DEPLOY_KIT_PROFILE", help="Override the configured profile."
    ),
    json_output: bool = typer.Option(False, "--json", help="Emit machine-readable JSON."),
    timeout: float = typer.Option(
        5.0, "--timeout", help="Docker command timeout in seconds (maximum 120)."
    ),
) -> None:
    """Show recorded bundles, expected services, container state, and health.

    This command is read-only: it never starts, stops, pulls, or writes anything.
    """

    with _guard(json_output=json_output):
        _validate_timeout(timeout)
        deployment = _load(config, profile)
        report = StatusInspector(deployment, timeout=timeout).run()
        if json_output:
            _json_print(report.to_dict())
            return
        _print_status(report)


def _print_status(report: StatusReport) -> None:
    console.print(
        f"[bold]{report.config_name}[/bold] — profile [bold]{report.profile}[/bold] "
        f"(project {report.project_name})"
    )
    state = report.state
    if state.recorded:
        console.print(f"state: {state.root} (recorded)")
    else:
        console.print(f"state: not recorded ({state.root})")

    current = state.current
    if current is None:
        console.print("current release: none")
    else:
        console.print(f"current release: {current.path}")
        manifest = (current.manifest_sha256 or "unknown")[:12]
        console.print(
            f"  manifest: {manifest} · {current.file_count} files · "
            f"generated {current.generated_at or 'unknown'}"
        )
        if current.verified:
            console.print("  bundle: [green]verified[/green]")
        else:
            console.print(
                f"  bundle: [red]verification failed[/red] "
                f"({len(current.problems)} problem(s))"
            )
            for problem in current.problems[:5]:
                console.print(f"    - {problem}")
    if state.previous is not None:
        console.print(f"previous release: {state.previous}")
    console.print(
        f"compose: {state.compose_file or 'not found'} ({state.compose_source})"
    )
    console.print(
        f"expected services: {', '.join(report.expected_services) or '(none)'}"
    )

    if report.docker.available:
        console.print(f"docker: {report.docker.version}")
        if report.docker.compose_detail:
            console.print(f"[yellow]compose state:[/yellow] {report.docker.compose_detail}")
    else:
        console.print(f"[yellow]docker: unavailable[/yellow] {report.docker.detail}")

    if report.services:
        table = Table(title="Containers")
        table.add_column("Service", style="bold")
        table.add_column("Container")
        table.add_column("State")
        table.add_column("Health")
        table.add_column("Status")
        for service in report.services:
            table.add_row(
                service.service,
                service.container or "",
                service.state,
                service.health or "",
                service.status,
            )
        console.print(table)

    colors = {"ok": "green", "warning": "yellow", "error": "red", "unknown": "dim"}
    health = report.health
    console.print(
        f"health: [{colors[health.status]}]{health.status}[/{colors[health.status]}] — "
        f"{health.detail} ({health.running} running, {health.stopped} stopped, "
        f"{health.healthy} healthy, {health.unhealthy} unhealthy)"
    )
    for warning in report.warnings:
        console.print(f"[yellow]warning:[/yellow] {warning}")


@app.command()
def upgrade(
    profile: str | None = typer.Option(
        None, "--profile", envvar="DEPLOY_KIT_PROFILE", help="Deployment profile name."
    ),
    config: Path | None = typer.Option(
        None, "--config", "-c", envvar="PAI_CONFIG_FILE", help="DeploymentConfig YAML path."
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Plan without changing anything."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt."),
    backup_dir: Path | None = typer.Option(
        None, "--backup-dir", help="Parent directory for the pre-upgrade backup."
    ),
    skip_backup: bool = typer.Option(
        False, "--skip-backup", help="Do not take a pre-upgrade backup (not recommended)."
    ),
) -> None:
    """Render a new release, back up, pull, start, health-check, and roll back on failure."""

    with _guard():
        deployment = _load(config, profile)
        if not dry_run and not yes:
            typer.confirm("Upgrade the deployment and restart containers?", abort=True)
        manager = UpgradeManager(
            deployment,
            config_path=resolve_config_path(config),
        )
        result = manager.run(
            dry_run=dry_run,
            skip_backup=skip_backup,
            backup_dir=backup_dir,
        )
        if dry_run:
            console.print("[yellow]dry run[/yellow] upgrade plan")
            for step in result.steps:
                console.print(f"  - {step}")
            if not result.success:
                console.print("[yellow]warning:[/yellow] " + result.message)
            return
        console.print("[green]upgrade completed[/green]")
        for step in result.steps:
            console.print(f"  - {step}")
        if result.backup_path:
            console.print("backup: " + result.backup_path)


@app.command()
def backup(
    config: Path | None = typer.Option(
        None, "--config", "-c", envvar="PAI_CONFIG_FILE", help="DeploymentConfig YAML path."
    ),
    output: Path = typer.Option(..., "--output", "-o", help="New backup directory."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print the plan without writing."),
) -> None:
    """Dump PostgreSQL, archive rendered files, record volume metadata and checksums."""

    with _guard():
        deployment = _load(config, None)
        manager = BackupManager(
            deployment,
            config_path=resolve_config_path(config),
        )
        summary = manager.run(output, dry_run=dry_run)
        if dry_run:
            console.print("[yellow]dry run[/yellow] backup would be written to " + str(output))
            console.print("rendered source: " + (summary.rendered_source or "not found"))
            console.print(
                "database dump: "
                + ("yes" if summary.database_dumped else "no")
            )
            console.print("named volumes: recorded after deployment")
            return
        console.print(f"[green]backup written[/green] {summary.output}")
        console.print(
            f"files: {summary.file_count}, database dump: "
            f"{'yes' if summary.database_dumped else 'no'}, volumes recorded: "
            f"{summary.volume_count}"
        )
        console.print("checksums: " + (summary.checksums_path or "not written"))
        for note in summary.notes:
            console.print(f"  note: {note}")


@app.command()
def rollback(
    config: Path | None = typer.Option(
        None, "--config", "-c", envvar="PAI_CONFIG_FILE", help="DeploymentConfig YAML path."
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Print the plan without changing."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt."),
) -> None:
    """Restore the previous recorded release without deleting volumes."""

    with _guard():
        deployment = _load(config, None)
        manager = UpgradeManager(deployment, config_path=resolve_config_path(config))
        if not dry_run and not yes:
            typer.confirm("Roll back to the previous release?", abort=True)
        result = manager.rollback(dry_run=dry_run)
        if dry_run:
            console.print("[yellow]dry run[/yellow] rollback plan")
            for step in result.steps:
                console.print(f"  - {step}")
            return
        console.print("[green]rollback completed[/green]")
        for step in result.steps:
            console.print(f"  - {step}")


@app.command()
def demo(
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Keep rendered bundles under this directory."
    ),
) -> None:
    """Render minimal, single-server-production, and monitored profiles offline."""

    with _guard():
        result = run_demo(output)
        table = Table(title="private-ai-kit demo")
        table.add_column("Profile", style="bold")
        table.add_column("Services", justify="right")
        table.add_column("Files", justify="right")
        table.add_column("Manifest")
        table.add_column("docker compose config")
        for profile in result.profiles:
            table.add_row(
                profile.profile,
                str(profile.service_count),
                str(profile.file_count),
                profile.manifest_sha256[:12],
                profile.compose_validation,
            )
        console.print(table)
        console.print(f"output: {result.output}")
        if not result.compose_available:
            console.print(f"[yellow]{result.compose_message}[/yellow]")
        else:
            console.print("[green]docker compose config passed for all demo profiles[/green]")
        console.print("\nNext steps:")
        console.print("  1. Copy an example config and edit target, GPU, model, and secrets.")
        console.print("  2. private-ai-kit validate --config examples/minimal.yaml")
        console.print("  3. private-ai-kit render --profile minimal --config ... --output ./rendered")
        console.print("  4. Provision /etc/pai/pai.env and gateway keys, then run Ansible.")
        console.print("  5. Use health, backup, upgrade, and rollback for operations.")


@app.command()
def version() -> None:
    """Print version and runtime information."""

    console.print(f"private-ai-kit {__version__}")
    console.print("package: private_ai_deployment_kit")
    console.print(f"python: {platform.python_version()}")
    console.print("kubernetes: not supported in 0.1.0")


def main() -> None:
    app()


if __name__ == "__main__":  # pragma: no cover
    main()