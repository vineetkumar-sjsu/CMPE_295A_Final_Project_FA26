"""End-to-end test helpers (owner: VK), imported by conftest.py and the tests.

Helpers sign up / log in through the proxy (keeping the CSRF cookie), run the CLI, publish
bundles and wait for run states.
"""

import os
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest

BASE_URL = os.environ.get("AM_BASE_URL", "http://localhost:8080")
ROOT = Path(__file__).resolve().parents[2]
AGENTS = ROOT / "agents"
TERMINAL = {"succeeded", "failed", "cancelled"}


class Session:
    """A browser-like session: cookies + the X-CSRF-Token header on mutating calls."""

    def __init__(self, base_url: str = BASE_URL) -> None:
        self.http = httpx.Client(base_url=base_url, timeout=30)

    def _headers(self) -> dict[str, str]:
        csrf = self.http.cookies.get("am_csrf")
        return {"X-CSRF-Token": csrf} if csrf else {}

    def get(self, path: str, **kw: Any) -> httpx.Response:
        return self.http.get(path, **kw)

    def post(self, path: str, **kw: Any) -> httpx.Response:
        return self.http.post(path, headers={**self._headers(), **kw.pop("headers", {})}, **kw)

    def patch(self, path: str, **kw: Any) -> httpx.Response:
        return self.http.patch(path, headers=self._headers(), **kw)

    def put(self, path: str, **kw: Any) -> httpx.Response:
        return self.http.put(path, headers=self._headers(), **kw)

    def delete(self, path: str, **kw: Any) -> httpx.Response:
        return self.http.delete(path, headers=self._headers(), **kw)

    def signup(
        self, email: str, roles: list[str], password: str = "e2e-password-1"
    ) -> dict[str, Any]:
        r = self.http.post(
            "/api/v1/auth/signup",
            json={
                "email": email,
                "password": password,
                "display_name": email.split("@")[0],
                "roles": roles,
            },
        )
        assert r.status_code == 201, r.text
        return dict(r.json()["user"])

    def login(self, email: str, password: str) -> dict[str, Any]:
        r = self.http.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        return dict(r.json()["user"])

    def wait_for_run_state(
        self, run_id: str, states: set[str] | str, timeout: float = 120
    ) -> dict[str, Any]:
        wanted = {states} if isinstance(states, str) else set(states)
        end = time.monotonic() + timeout
        run: dict[str, Any] = {}
        while time.monotonic() < end:
            run = self.get(f"/api/v1/runs/{run_id}").json()
            if run.get("state") in wanted:
                return run
            if run.get("state") in TERMINAL and not wanted & TERMINAL:
                break
            time.sleep(0.5)
        raise AssertionError(f"run {run_id} not in {wanted}: {run.get('state')} {run}")

    def wait_open_request(self, run_id: str, timeout: float = 60) -> dict[str, Any]:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            items = self.get("/api/v1/input-requests", params={"run_id": run_id}).json()["items"]
            if items:
                return dict(items[0])
            time.sleep(0.5)
        raise AssertionError(f"no open input request for run {run_id}")


def unique_email(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}@e2e.local"


def cli(
    *args: str, env: dict[str, str] | None = None, timeout: float = 600
) -> subprocess.CompletedProcess[str]:
    """Runs the `agentmkt` CLI (NG) from the workspace venv."""
    return subprocess.run(
        ["uv", "run", "agentmkt", "--api-url", BASE_URL, *args],
        cwd=ROOT,
        env={**os.environ, **(env or {})},
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def wait_version(
    http: httpx.Client,
    headers: dict[str, str],
    version_id: str,
    timeout: float = 900,
    cert: bool = False,
) -> dict[str, Any]:
    end = time.monotonic() + timeout
    v: dict[str, Any] = {}
    while time.monotonic() < end:
        v = http.get(f"/api/v1/developer/versions/{version_id}", headers=headers).json()
        build_done = v.get("build_state") in ("built", "failed")
        cert_done = v.get("cert_state") in ("passed", "failed", "not_required")
        if build_done and (not cert or cert_done or v.get("build_state") == "failed"):
            return v
        time.sleep(3)
    raise AssertionError(f"version {version_id} did not finish: {v}")


_BROKER_PROBE = """
import json, os, sys, urllib.error, urllib.request, uuid
ids = {k: str(uuid.uuid4()) for k in ("run_id", "tenant_id", "installation_id", "agent_version_id")}
body = {**ids, "attempt": 1, "agent_slug": "probe", "mode": "ready_to_use",
        "capabilities": [], "ttl_s": 60}
req = urllib.request.Request(
    "http://localhost:8101/internal/v1/run-tokens", data=json.dumps(body).encode(), method="POST",
    headers={"Content-Type": "application/json",
             "Authorization": "Bearer " + os.environ.get("AM_INTERNAL_TOKEN", "")})
try:
    urllib.request.urlopen(req, timeout=10)
except urllib.error.HTTPError as exc:
    sys.exit(1 if exc.code in (404, 405, 501) else 0)
"""
_broker_ready: bool | None = None


def require_broker() -> None:
    """Skip runs that need the real broker (SP, P1-SP-04) until it can mint run tokens.

    Probes `POST /internal/v1/run-tokens` inside the broker container with a valid body: an
    implemented route answers 200 (or a validation/auth error), the scaffold 404 and contract
    stubs 501.
    """
    global _broker_ready
    if _broker_ready is None:
        probe = subprocess.run(
            ["docker", "compose", "exec", "-T", "broker", "python", "-c", _BROKER_PROBE],
            cwd=ROOT,
            capture_output=True,
            timeout=60,
            check=False,
        )
        _broker_ready = probe.returncode == 0
    if not _broker_ready:
        pytest.skip("the broker cannot mint run tokens yet (owner SP, P1-SP-04)")


def platform_phase() -> int:
    """The stack's AM_PLATFORM_PHASE: the environment, else the repo's .env (what `make up`
    started the stack with), else 1."""
    value = os.environ.get("AM_PLATFORM_PHASE")
    env_file = ROOT / ".env"
    if value is None and env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.strip().startswith("AM_PLATFORM_PHASE="):
                value = line.split("=", 1)[1].strip()
    return int(value or 1)


def require_phase(phase: int) -> None:
    """Each phase demo runs against a stack started for that phase (docs/plan/10, 11 §6):
    phase 1 lists uncertified versions, phase 2 requires certification and P2 tools."""
    current = platform_phase()
    if current != phase:
        pytest.skip(f"needs AM_PLATFORM_PHASE={phase} (the stack runs phase {current})")


def require_agent(name: str) -> Path:
    path = AGENTS / name
    if not (path / "agent.yaml").exists():
        pytest.skip(f"agents/{name} is not in the repository yet (owner NG)")
    return path
