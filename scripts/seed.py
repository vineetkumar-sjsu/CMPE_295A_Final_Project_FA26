"""`make seed` (docs/plan/02 §7): demo users, internal fixture agents, phase reference agents.

Works only through the public API, against AM_BASE_URL (default http://localhost:8080).
Idempotent: existing users log in, existing versions are skipped. Owner: VK.
"""

import os
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bundle import package  # type: ignore[import-not-found]

ROOT = Path(__file__).resolve().parent.parent
BASE = os.environ.get("AM_BASE_URL", "http://localhost:8080")
PHASE = int(os.environ.get("AM_PLATFORM_PHASE", "1"))
PASSWORD = "demo-password-1"  # noqa: S105 (documented demo password)
USERS = [
    ("dev@demo.local", ["developer"]),
    ("buyer@demo.local", ["buyer"]),
    ("buyer2@demo.local", ["buyer"]),
]


def say(msg: str) -> None:
    print(f"seed: {msg}", flush=True)


def session_for(email: str, password: str, roles: list[str] | None) -> httpx.Client:
    c = httpx.Client(base_url=BASE, timeout=60)
    r = c.post("/api/v1/auth/login", json={"email": email, "password": password})
    if r.status_code == 200:
        return c
    if roles is None:
        raise SystemExit(f"cannot log in as {email}: {r.text}")
    r = c.post(
        "/api/v1/auth/signup",
        json={
            "email": email,
            "password": password,
            "display_name": email.split("@")[0],
            "roles": roles,
        },
    )
    if r.status_code != 201:
        raise SystemExit(f"cannot sign up {email}: {r.text}")
    say(f"created {email}")
    return c


def token_for(email: str, password: str) -> dict[str, str]:
    r = httpx.post(
        f"{BASE}/api/v1/auth/cli-token",
        timeout=30,
        json={"email": email, "password": password, "token_name": "seed"},
    )
    r.raise_for_status()
    return {"Authorization": f"Bearer {r.json()['token']}"}


def publish(headers: dict[str, str], agent_dir: str) -> str | None:
    project = ROOT / "agents" / agent_dir
    if not (project / "agent.yaml").exists():
        say(f"skipped agents/{agent_dir}: not in the repository yet")
        return None
    r = httpx.post(
        f"{BASE}/api/v1/developer/versions",
        headers=headers,
        timeout=120,
        files={"bundle": ("bundle.tar.gz", package(project), "application/gzip")},
    )
    if r.status_code == 409 and r.json()["error"]["code"] == "VERSION_EXISTS":
        say(f"agents/{agent_dir}: version already published")
        return None
    if r.status_code != 202:
        raise SystemExit(f"publish {agent_dir} failed: {r.status_code} {r.text}")
    version_id = str(r.json()["id"])
    end = time.monotonic() + 900
    while time.monotonic() < end:
        v = httpx.get(
            f"{BASE}/api/v1/developer/versions/{version_id}", headers=headers, timeout=30
        ).json()
        if v["build_state"] == "failed":
            raise SystemExit(f"build of {agent_dir} failed: {v['build_error']}")
        if v["build_state"] == "built" and v["cert_state"] in ("not_required", "passed", "failed"):
            say(f"agents/{agent_dir}: built ({v['cert_state']})")
            return version_id
        time.sleep(3)
    raise SystemExit(f"timed out waiting for {agent_dir}")


def echo_capabilities(admin: dict[str, str]) -> list[str]:
    """Internal agents are not in the buyer catalog; the publisher sees their capabilities."""
    agent = httpx.get(f"{BASE}/api/v1/developer/agents/echo", headers=admin, timeout=30).json()
    latest = agent.get("latest_version") or {}
    v = httpx.get(
        f"{BASE}/api/v1/developer/versions/{latest['id']}", headers=admin, timeout=30
    ).json()
    return list(v["capabilities"])


def install_echo_for(buyer: httpx.Client, caps: list[str]) -> None:
    r = buyer.post(
        "/api/v1/installations",
        headers={"X-CSRF-Token": buyer.cookies["am_csrf"]},
        json={
            "agent_slug": "echo",
            "mode": "ready_to_use",
            "config": {},
            "approved_permissions": caps,
        },
    )
    if r.status_code == 201:
        say("installed echo (ready_to_use) for buyer2@demo.local")
    elif r.json()["error"]["code"] == "ALREADY_INSTALLED":
        say("echo already installed for buyer2@demo.local")
    else:
        raise SystemExit(f"install echo failed: {r.text}")


def main() -> int:
    say(f"target {BASE}, phase {PHASE}")
    for email, roles in USERS:
        session_for(email, PASSWORD, roles).close()
    admin_email = os.environ.get("AM_BOOTSTRAP_ADMIN_EMAIL", "admin@demo.local")
    admin_password = os.environ.get("AM_BOOTSTRAP_ADMIN_PASSWORD", "admin-password-1")
    admin = token_for(admin_email, admin_password)
    publish(admin, "echo")
    if (ROOT / "agents/echo/agent.yaml").exists():
        install_echo_for(session_for("buyer2@demo.local", PASSWORD, None), echo_capabilities(admin))
    if PHASE >= 2:
        publish(token_for("dev@demo.local", PASSWORD), "support_triage")
    say("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
