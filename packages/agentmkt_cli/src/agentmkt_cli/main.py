"""`agentmkt` CLI entry point (docs/plan/07 §5).

Exit codes: 0 success, 1 failure, 2 usage error (click's default for bad usage).
"""

import json
import os
import re
import socket
import sys
import time
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, Literal, NoReturn

import click
import httpx
from am_manifest import (
    ManifestError,
    parse_manifest,
    validate_bundle_files,
    validate_manifest,
)

from agentmkt_cli import __version__
from agentmkt_cli.bundle import BundleError, build_bundle, collect_files, sha256
from agentmkt_cli.config import (
    delete_credentials,
    load_catalog,
    load_credentials,
    resolve_api_url,
    save_credentials,
)
from agentmkt_cli.scenario_lint import lint_project
from agentmkt_cli.templates import TEMPLATES, write_project

SLUG = re.compile(r"^[a-z][a-z0-9-]{2,62}$")
POLL_INTERVAL_S = 3.0
POLL_TIMEOUT_S = 30 * 60
DONE_BUILD = frozenset({"built", "failed"})
DONE_CERT = frozenset({"passed", "failed", "not_required"})
HTTP_TIMEOUT_S = 60.0

sleep = time.sleep  # replaced in tests


class Ctx:
    def __init__(self, api_url: str | None, as_json: bool):
        self.api_url_option = api_url
        self.json = as_json

    @property
    def api_url(self) -> str:
        return resolve_api_url(self.api_url_option)

    def emit(self, data: Any, text: str) -> None:
        click.echo(json.dumps(data, indent=2, default=str) if self.json else text)


def fail(message: str, code: int = 1) -> NoReturn:
    click.echo(f"error: {message}", err=True)
    sys.exit(code)


@click.group()
@click.version_option(__version__, prog_name="agentmkt")
@click.option("--api-url", default=None, help="Platform URL (default: from credentials).")
@click.option("--json", "as_json", is_flag=True, help="Machine-readable output on stdout.")
@click.pass_context
def cli(ctx: click.Context, api_url: str | None, as_json: bool) -> None:
    """AgentMkt developer CLI."""
    ctx.obj = Ctx(api_url, as_json)


# --- init ----------------------------------------------------------------------------


@cli.command()
@click.argument("slug")
@click.option("--template", type=click.Choice(sorted(TEMPLATES)), default="basic")
@click.option("--dir", "directory", type=click.Path(path_type=Path), default=None)
@click.pass_obj
def init(obj: Ctx, slug: str, template: str, directory: Path | None) -> None:
    """Create a new agent project."""
    if not SLUG.match(slug):
        raise click.BadParameter("must match ^[a-z][a-z0-9-]{2,62}$", param_hint="SLUG")
    target = directory or Path(slug)
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        fail(f"{target} exists and is not empty")
    files = write_project(template, slug, target)
    obj.emit(
        {"path": str(target), "files": [str(f.relative_to(target)) for f in files]},
        f"Created {template} agent '{slug}' in {target}",
    )


# --- validate ---------------------------------------------------------------------------


def _validate(
    project: Path, phase: int
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], str | None]:
    """(normalised manifest, errors, warning)."""
    try:
        files = collect_files(project)
    except BundleError as exc:
        return None, [{"path": "", "code": "BUNDLE_INVALID", "message": str(exc)}], None
    catalog, _ = load_catalog(project)
    warning = None if catalog is not None else "tool catalog not found; tool names were not checked"
    errors: list[dict[str, Any]] = []
    manifest = None
    try:
        raw = parse_manifest(files["agent.yaml"].decode("utf-8", errors="replace"))
        manifest = validate_manifest(
            raw, catalog, bundle_files=set(files), platform_phase=phase
        ).model_dump(mode="json")
    except ManifestError as exc:
        errors += exc.errors
    try:
        validate_bundle_files(files)
    except ManifestError as exc:
        errors += exc.errors
    return manifest, errors, warning


def _print_errors(obj: Ctx, errors: list[dict[str, Any]]) -> None:
    if obj.json:
        click.echo(json.dumps({"valid": False, "errors": errors}, indent=2))
        return
    for e in errors:
        click.echo(f"{e['path'] or '/'}: {e['code']}: {e['message']}")


@cli.command()
@click.argument("path", type=click.Path(path_type=Path), default=Path("."))
@click.option("--phase", type=click.IntRange(1, 3), default=3, show_default=True)
@click.pass_obj
def validate(obj: Ctx, path: Path, phase: int) -> None:
    """Validate agent.yaml and the build configuration."""
    manifest, errors, warning = _validate(path, phase)
    if warning:
        click.echo(f"warning: {warning}", err=True)
    if errors:
        _print_errors(obj, errors)
        sys.exit(1)
    assert manifest is not None
    obj.emit(
        {"valid": True, "slug": manifest["slug"], "version": manifest["version"]},
        f"OK {manifest['slug']} {manifest['version']}",
    )


# --- test ---------------------------------------------------------------------------------


def _outcome_dict(outcome: Any) -> dict[str, Any]:
    if is_dataclass(outcome) and not isinstance(outcome, type):
        return asdict(outcome)
    if hasattr(outcome, "model_dump"):
        data: dict[str, Any] = outcome.model_dump(mode="json")
        return data
    keys = ("name", "passed", "failures", "run_state", "error_code", "duration_s")
    return {k: getattr(outcome, k, None) for k in keys}


@cli.command()
@click.argument("path", type=click.Path(path_type=Path), default=Path("."))
@click.option("--scenario", default="all", show_default=True)
@click.option("--llm", type=click.Choice(["mock", "live"]), default="mock", show_default=True)
@click.option("--llm-gateway-url", default="http://localhost:8300", show_default=True)
@click.option("--timeout", "timeout_s", type=float, default=120.0, show_default=True)
@click.option(
    "--extra",
    "extra_dirs",
    multiple=True,
    type=click.Path(path_type=Path),
    help="Additional scenario directory, e.g. evaluation/scenarios/<slug> (repeatable).",
)
@click.pass_obj
def test(
    obj: Ctx,
    path: Path,
    scenario: str,
    llm: str,
    llm_gateway_url: str,
    timeout_s: float,
    extra_dirs: tuple[Path, ...],
) -> None:
    """Run the project's scenarios against a local fake platform."""
    try:
        from agentmkt_testkit.runner import ProjectError, run_project
    except ImportError as exc:
        fail(f"the test kit is not available: {exc}")
    mode: Literal["mock", "live"] = "live" if llm == "live" else "mock"
    try:
        outcomes = run_project(
            path,
            scenario=scenario,
            llm=mode,
            gateway_url=llm_gateway_url if mode == "live" else None,
            timeout_s=timeout_s,
            extra_dirs=extra_dirs,
        )
    except ProjectError as exc:
        fail(str(exc))
    data = [_outcome_dict(o) for o in outcomes]
    if obj.json:
        click.echo(json.dumps(data, indent=2, default=str))
    else:
        for o in data:
            click.echo(f"{'PASS' if o['passed'] else 'FAIL'} {o['name']}")
            for failure in o.get("failures") or []:
                click.echo(f"    {failure}")
        passed = sum(1 for o in data if o["passed"])
        click.echo(f"{passed}/{len(data)} scenarios passed")
    if not data or not all(o["passed"] for o in data):
        sys.exit(1)


# --- package ----------------------------------------------------------------------------------


def _bundle_name(project: Path) -> str:
    try:
        raw = parse_manifest((project / "agent.yaml").read_text())
        return f"{raw['slug']}-{raw['version']}.tar.gz"
    except (OSError, ManifestError, KeyError, TypeError):
        return f"{project.resolve().name}.tar.gz"


@cli.command()
@click.argument("path", type=click.Path(path_type=Path), default=Path("."))
@click.option("--out", type=click.Path(path_type=Path), default=None, help="Default: PATH/dist")
@click.pass_obj
def package(obj: Ctx, path: Path, out: Path | None) -> None:
    """Build the deterministic source bundle."""
    try:
        data = build_bundle(path)
    except BundleError as exc:
        fail(str(exc))
    out_dir = out or path / "dist"
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / _bundle_name(path)
    target.write_bytes(data)
    digest = sha256(data)
    obj.emit(
        {"path": str(target), "size": len(data), "sha256": digest},
        f"{target}\n  size   {len(data)} bytes\n  sha256 {digest}",
    )


# --- login / logout ------------------------------------------------------------------------------


def _api_error(resp: httpx.Response) -> str:
    try:
        err = resp.json().get("error", {})
        return f"{err.get('code', resp.status_code)}: {err.get('message', '')}"
    except (ValueError, AttributeError):
        return f"HTTP {resp.status_code}"


@cli.command()
@click.option("--api-url", "login_api_url", default=None)
@click.option("--email", default=None)
@click.pass_obj
def login(obj: Ctx, login_api_url: str | None, email: str | None) -> None:
    """Create an API token for this machine and save it."""
    api_url = (login_api_url or obj.api_url).rstrip("/")
    email = email or click.prompt("Email")
    password = os.environ.get("AGENTMKT_PASSWORD") or click.prompt("Password", hide_input=True)
    body = {"email": email, "password": password, "token_name": f"cli-{socket.gethostname()}"[:60]}
    try:
        resp = httpx.post(f"{api_url}/api/v1/auth/cli-token", json=body, timeout=HTTP_TIMEOUT_S)
    except httpx.HTTPError as exc:
        fail(f"cannot reach {api_url}: {exc}")
    if resp.status_code != 201:
        fail(f"login failed: {_api_error(resp)}")
    path = save_credentials(api_url, resp.json()["token"])
    obj.emit({"api_url": api_url, "credentials": str(path)}, f"Logged in to {api_url}")


@cli.command()
@click.pass_obj
def logout(obj: Ctx) -> None:
    """Delete the saved credentials (the server-side token is not revoked)."""
    removed = delete_credentials()
    obj.emit({"removed": removed}, "Logged out" if removed else "Not logged in")


# --- publish / status -----------------------------------------------------------------


def _client(obj: Ctx) -> httpx.Client:
    creds = load_credentials()
    if not creds or not creds.get("token"):
        fail("not logged in; run `agentmkt login`")
    return httpx.Client(
        base_url=obj.api_url,
        headers={
            "Authorization": f"Bearer {creds['token']}",
            "User-Agent": f"agentmkt-cli/{__version__}",
        },
        timeout=HTTP_TIMEOUT_S,
    )


def _done(version: dict[str, Any]) -> bool:
    if version.get("build_state") == "failed":
        return True
    if version.get("build_state") not in DONE_BUILD:
        return False
    cert = version.get("cert_state")
    return cert is None or cert in DONE_CERT


def _summary(v: dict[str, Any]) -> str:
    lines = [
        f"{v.get('agent_slug')} {v.get('version')} ({v.get('id')})",
        f"  build  {v.get('build_state')}",
        f"  cert   {v.get('cert_state')}",
    ]
    if v.get("build_error"):
        lines.append(f"  error  {v['build_error']}")
    if v.get("build_state") == "failed" and v.get("build_log_tail"):
        tail = "\n".join(str(v["build_log_tail"]).splitlines()[-20:])
        lines.append("  log (tail):\n    " + tail.replace("\n", "\n    "))
    if v.get("image_digest"):
        lines.append(f"  image  {v['image_digest']}")
    return "\n".join(lines)


@cli.command()
@click.argument("path", type=click.Path(path_type=Path), default=Path("."))
@click.option("--no-wait", is_flag=True, help="Return after the upload.")
@click.pass_obj
def publish(obj: Ctx, path: Path, no_wait: bool) -> None:
    """Validate, package and upload a new version; wait for the build."""
    _, errors, warning = _validate(path, phase=3)
    if warning:
        click.echo(f"warning: {warning}", err=True)
    if errors:
        _print_errors(obj, errors)
        sys.exit(1)
    try:
        data = build_bundle(path)
    except BundleError as exc:
        fail(str(exc))
    with _client(obj) as http:
        try:
            resp = http.post(
                "/api/v1/developer/versions",
                files={"bundle": (_bundle_name(path), data, "application/gzip")},
            )
        except httpx.HTTPError as exc:
            fail(f"upload failed: {exc}")
        if resp.status_code not in (200, 201, 202):
            if not obj.json:
                click.echo(f"error: publish rejected: {_api_error(resp)}", err=True)
                details = (
                    (resp.json().get("error", {}).get("details") or {}) if resp.content else {}
                )
                for e in details.get("errors", []) if isinstance(details, dict) else []:
                    click.echo(
                        f"{e.get('path') or '/'}: {e.get('code')}: {e.get('message')}", err=True
                    )
            else:
                click.echo(resp.text)
            sys.exit(1)
        version: dict[str, Any] = resp.json()
        if not no_wait:
            deadline = time.monotonic() + POLL_TIMEOUT_S
            while not _done(version):
                if time.monotonic() > deadline:
                    fail("timed out waiting for the build")
                sleep(POLL_INTERVAL_S)
                try:
                    poll = http.get(f"/api/v1/developer/versions/{version['id']}")
                except httpx.HTTPError:
                    continue
                if poll.status_code == 200:
                    version = poll.json()
                elif poll.status_code not in (502, 503, 504):
                    fail(f"status check failed: {_api_error(poll)}")
    obj.emit(version, _summary(version))
    if version.get("build_state") == "failed" or version.get("cert_state") == "failed":
        sys.exit(1)


@cli.command()
@click.argument("slug")
@click.pass_obj
def status(obj: Ctx, slug: str) -> None:
    """Show an agent's versions with their build and certification state."""
    with _client(obj) as http:
        try:
            resp = http.get(f"/api/v1/developer/agents/{slug}")
        except httpx.HTTPError as exc:
            fail(f"cannot reach {obj.api_url}: {exc}")
    if resp.status_code != 200:
        fail(_api_error(resp))
    agent = resp.json()
    lines = [f"{agent['slug']} ({agent['name']}){'  listed' if agent.get('listed') else ''}"]
    for v in agent.get("versions", []):
        lines.append(f"  {v['version']:<12} build={v['build_state']:<9} cert={v['cert_state']}")
    if not agent.get("versions"):
        lines.append("  no versions")
    obj.emit(agent, "\n".join(lines))


# --- scenarios -------------------------------------------------------------------------


@cli.group()
def scenarios() -> None:
    """Work with scenario files."""


@scenarios.command("lint")
@click.argument("path", type=click.Path(path_type=Path), default=Path("."))
@click.option(
    "--extra",
    "extra",
    multiple=True,
    type=click.Path(path_type=Path),
    help="Another directory of <name>/scenario.yaml (e.g. evaluation/scenarios/<slug>).",
)
@click.option("--json", "as_json", is_flag=True, help="Machine-readable output on stdout.")
@click.pass_obj
def scenarios_lint(obj: Ctx, path: Path, extra: tuple[Path, ...], as_json: bool) -> None:
    """Check scenario files: schema, names, tool permissions and certification coverage."""
    problems = lint_project(path, list(extra))
    errors = [p for p in problems if p.severity == "error"]
    if obj.json or as_json:
        click.echo(json.dumps([p.as_dict() for p in problems], indent=2))
    else:
        for p in problems:
            click.echo(p.line())
        warnings = len(problems) - len(errors)
        click.echo(f"{len(errors)} error(s), {warnings} warning(s)")
    if errors:
        sys.exit(1)
