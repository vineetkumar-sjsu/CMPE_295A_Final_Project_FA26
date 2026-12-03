"""Control-plane e2e through the proxy (VK). Needs only the stack itself, not the agents."""

import io
import sys
import tarfile
import time
from pathlib import Path

import httpx
import pytest
import yaml
from helpers import BASE_URL, Session, unique_email

pytestmark = pytest.mark.e2e
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
INTERNAL = "http://localhost:8000/internal/v1"


def _bundle(slug: str) -> bytes:
    manifest = {
        "schema_version": 1,
        "slug": slug,
        "name": "E2E Probe",
        "version": "0.0.1",
        "summary": "e2e probe",
        "description": "e2e probe agent",
        "category": "other",
        "entrypoint_module": "probe",
        "modes": ["configurable"],
        "permissions": {"llm_profiles": ["mock"]},
        "configuration_schema": {"type": "object", "additionalProperties": False},
    }
    files = {
        "agent.yaml": yaml.safe_dump(manifest).encode(),
        "pyproject.toml": (
            b'[project]\nname="probe"\nversion="0.0.1"\n'
            b'[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n'
        ),
        "src/probe/__init__.py": b"",
        "src/probe/__main__.py": b"",
    }
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_auth_flow_with_csrf(session: Session) -> None:
    email = unique_email("buyer")
    user = session.signup(email, ["buyer"])
    assert session.get("/api/v1/auth/me").json()["user"]["id"] == user["id"]
    no_csrf = session.http.post("/api/v1/auth/logout")
    assert no_csrf.status_code == 403 and no_csrf.json()["error"]["code"] == "CSRF_FAILED"
    assert session.post("/api/v1/auth/logout").status_code == 204
    assert session.get("/api/v1/auth/me").status_code == 401
    session.login(email, "e2e-password-1")
    assert session.get("/api/v1/catalog/categories").status_code == 200
    assert session.get("/api/v1/developer/agents").json()["error"]["code"] == "FORBIDDEN"


def test_cli_token_publish_and_build_job(client: httpx.Client) -> None:
    s = Session()
    email = unique_email("dev")
    s.signup(email, ["developer"])
    r = client.post(
        "/api/v1/auth/cli-token",
        json={"email": email, "password": "e2e-password-1", "token_name": "e2e"},
    )
    assert r.status_code == 201
    bearer = {"Authorization": f"Bearer {r.json()['token']}"}
    bad = client.post(
        "/api/v1/developer/versions",
        headers=bearer,
        files={"bundle": ("b.tar.gz", b"junk", "application/gzip")},
    )
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "BUNDLE_INVALID"
    slug = f"probe-{int(time.time() * 1000) % 10**9}"
    ok = client.post(
        "/api/v1/developer/versions",
        headers=bearer,
        files={"bundle": ("b.tar.gz", _bundle(slug), "application/gzip")},
    )
    assert ok.status_code == 202, ok.text
    vid = ok.json()["id"]
    dup = client.post(
        "/api/v1/developer/versions",
        headers=bearer,
        files={"bundle": ("b.tar.gz", _bundle(slug), "application/gzip")},
    )
    assert dup.json()["error"]["code"] == "VERSION_EXISTS"
    # the worker picks the build job up and records the runtime's verdict
    end = time.monotonic() + 60
    state = "pending"
    while time.monotonic() < end and state in ("pending", "building"):
        state = client.get(f"/api/v1/developer/versions/{vid}", headers=bearer).json()[
            "build_state"
        ]
        time.sleep(1)
    assert state in ("built", "failed")


def test_catalog_tools_and_internal_auth(session: Session) -> None:
    session.signup(unique_email("b"), ["buyer"])
    page = session.get("/api/v1/catalog/agents", params={"q": "support"}).json()
    assert "items" in page and "next_cursor" in page
    assert isinstance(session.get("/api/v1/tools").json()["items"], list)
    r = httpx.get(f"{INTERNAL}/runs/00000000-0000-4000-8000-000000000000/status", timeout=5)
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHENTICATED"
    # /internal is never routed through the proxy
    assert httpx.get(f"{BASE_URL}/internal/v1/tool-calls", timeout=5).status_code != 401


def test_openapi_served_and_ready(client: httpx.Client) -> None:
    assert httpx.get("http://localhost:8000/readyz", timeout=5).json() == {"status": "ok"}
    spec = httpx.get("http://localhost:8000/openapi.json", timeout=5).json()
    assert "/api/v1/installations" in spec["paths"]
    assert "/internal/v1/policy/evaluate" in spec["paths"]
