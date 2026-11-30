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


def require_agent(name: str) -> Path:
    path = AGENTS / name
    if not (path / "agent.yaml").exists():
        pytest.skip(f"agents/{name} is not in the repository yet (owner NG)")
    return path
