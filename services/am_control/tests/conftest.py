"""Shared fixtures: one PostgreSQL (pgvector) container per session, migrations applied once,
tables truncated per test, and respx mocks for broker / runtime / demo-saas / llm-gateway."""

import io
import os
import tarfile
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
import yaml
from sqlalchemy import create_engine, text

FIXTURES = Path(__file__).parent / "fixtures"
PG_IMAGE = (
    "pgvector/pgvector:0.8.7-pg16-trixie@sha256:"
    "c28c0b700f3f1b5eec14082b31ad6e7c8a566d14386323609c615315e7c0ffc8"
)
INTERNAL_TOKEN = "test-internal-token-0123456789abcdef"
TABLES = (
    "certification_trials, certification_reports, knowledge_chunks, knowledge_documents, "
    "webhook_endpoints, schedules, connections, secrets, audit_events, tool_calls, llm_usage, "
    "jobs, idempotency_actions, input_requests, run_events, run_attempts, runs, installations, "
    "agent_versions, agents, api_tokens, sessions, users, tenants"
)


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    url = os.environ.get("AM_TEST_DATABASE_URL")
    if url:
        yield url
        return
    from testcontainers.postgres import PostgresContainer

    with PostgresContainer(
        PG_IMAGE, username="am", password="am", dbname="am", driver="psycopg"
    ) as pg:
        yield pg.get_connection_url()


@pytest.fixture(scope="session")
def migrated(database_url: str) -> str:
    from am_control.migrate import upgrade_head

    upgrade_head(database_url)
    return database_url


@pytest.fixture
def clean_db(migrated: str) -> str:
    engine = create_engine(migrated)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    engine.dispose()
    return migrated


@pytest.fixture
def settings(clean_db: str, tmp_path: Path) -> Any:
    from am_control.settings import Settings

    return Settings(
        env="test",
        database_url=clean_db,
        data_dir=str(tmp_path / "data"),
        internal_token=INTERNAL_TOKEN,
        tool_catalog_path=str(FIXTURES / "tool-catalog.yaml"),
        evaluation_dir=str(tmp_path / "evaluation"),
        db_pool_size=5,
        db_max_overflow=5,
        build_poll_s=0.01,
        stream_poll_s=0.05,
        stream_close_after_terminal_s=0.2,
        exit_grace_s=0,
        platform_phase=1,
    )


@pytest.fixture
def mock_services() -> Iterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False, assert_all_mocked=True) as router:
        yield router


@pytest.fixture
async def app(settings: Any, mock_services: respx.MockRouter) -> AsyncIterator[Any]:
    from am_control.app import create_app
    from am_control.seed import seed

    application = create_app(settings)
    await seed(application.state.ctx.sessionmaker, settings)
    yield application
    await application.state.ctx.clients.aclose()
    await application.state.ctx.sessionmaker.kw["bind"].dispose()


@pytest.fixture
def ctx(app: Any) -> Any:
    return app.state.ctx


@pytest.fixture
async def client(app: Any) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        yield c


INTERNAL = {"Authorization": f"Bearer {INTERNAL_TOKEN}"}


# ---------------------------------------------------------------- bundles


def echo_manifest(**overrides: Any) -> dict[str, Any]:
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "slug": "echo",
        "name": "Echo",
        "version": "0.1.0",
        "summary": "Echoes its config; test fixture with every failure mode.",
        "description": "Test fixture agent for the platform.",
        "category": "other",
        "entrypoint_module": "echo",
        "modes": ["ready_to_use", "configurable"],
        "triggers": ["manual"],
        "permissions": {
            "llm_profiles": ["mock"],
            "tools": ["helpdesk.list_tickets"],
            "input": True,
        },
        "configuration_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {"message": {"type": "string", "default": "hello"}},
        },
        "ready_to_use": {"defaults": {}},
        "input_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "behaviour": {
                    "enum": [
                        "ok",
                        "ask",
                        "exception",
                        "crash",
                        "oom",
                        "hang",
                        "sleep",
                        "llm",
                        "tool",
                        "fail_retryable",
                    ],
                    "default": "ok",
                },
                "sleep_s": {"type": "integer", "minimum": 0, "maximum": 600, "default": 0},
            },
        },
        "resources": {
            "cpu": 0.5,
            "memory_mb": 256,
            "active_timeout_s": 600,
            "max_input_wait_s": 3600,
        },
    }
    manifest.update(overrides)
    return manifest


def make_bundle(
    manifest: dict[str, Any] | None = None,
    *,
    extra: dict[str, bytes] | None = None,
    entry: str | None = None,
) -> bytes:
    manifest = manifest if manifest is not None else echo_manifest()
    module = entry or manifest.get("entrypoint_module", "echo")
    files = {
        "agent.yaml": yaml.safe_dump(manifest).encode(),
        "pyproject.toml": (
            b'[project]\nname="x"\nversion="0.1.0"\n'
            b'[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n'
        ),
        f"src/{module}/__init__.py": b"",
        f"src/{module}/__main__.py": b"print('hi')\n",
    }
    files.update(extra or {})
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in sorted(files.items()):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


# ---------------------------------------------------------------- helpers (fixture `h`)


class Helpers:
    """Common API flows. Each `signup` returns headers carrying the CSRF token."""

    make_bundle = staticmethod(make_bundle)
    echo_manifest = staticmethod(echo_manifest)
    INTERNAL = INTERNAL

    def __init__(self, client: httpx.AsyncClient, ctx: Any, mock: respx.MockRouter) -> None:
        self.client = client
        self.ctx = ctx
        self.mock = mock
        self.workspaces = 0

    async def signup(
        self, email: str, roles: list[str] | None = None, password: str = "password-123"
    ) -> tuple[httpx.AsyncClient, dict[str, str]]:
        c = httpx.AsyncClient(transport=self.client._transport, base_url="http://testserver")
        r = await c.post(
            "/api/v1/auth/signup",
            json={
                "email": email,
                "password": password,
                "display_name": email.split("@")[0],
                "roles": roles or ["buyer"],
            },
        )
        assert r.status_code == 201, r.text
        return c, {"X-CSRF-Token": c.cookies["am_csrf"]}

    async def login(self, email: str, password: str) -> tuple[httpx.AsyncClient, dict[str, str]]:
        c = httpx.AsyncClient(transport=self.client._transport, base_url="http://testserver")
        r = await c.post("/api/v1/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        return c, {"X-CSRF-Token": c.cookies["am_csrf"]}

    async def token(self, email: str, password: str = "password-123") -> dict[str, str]:
        r = await self.client.post(
            "/api/v1/auth/cli-token",
            json={"email": email, "password": password, "token_name": "cli"},
        )
        assert r.status_code == 201, r.text
        return {"Authorization": f"Bearer {r.json()['token']}"}

    def mock_demo_saas(self) -> None:
        def _create(request: httpx.Request) -> httpx.Response:
            self.workspaces += 1
            return httpx.Response(201, json={"workspace_id": f"ws_{self.workspaces:016x}"})

        self.mock.post("http://demo-saas:8400/admin/v1/workspaces").mock(side_effect=_create)
        self.mock.delete(url__regex=r"http://demo-saas:8400/admin/v1/workspaces/.*").mock(
            return_value=httpx.Response(204)
        )

    def mock_build(self, state: str = "succeeded") -> None:
        digest = "sha256:" + "a" * 64
        self.mock.post("http://runtime:8200/internal/v1/builds").mock(
            return_value=httpx.Response(202, json={"build_id": "b-1", "state": "queued"})
        )
        self.mock.get("http://runtime:8200/internal/v1/builds/b-1").mock(
            return_value=httpx.Response(
                200,
                json={
                    "build_id": "b-1",
                    "state": state,
                    "image_ref": f"localhost:5001/agents/echo@{digest}"
                    if state == "succeeded"
                    else None,
                    "image_digest": digest if state == "succeeded" else None,
                    "log_tail": "step 1\nstep 2",
                    "error": None if state == "succeeded" else "pip failed",
                },
            )
        )

    async def run_jobs(self, types: list[str] | None = None) -> int:
        from am_control.work.handlers import build_handlers
        from am_control.work.runner import JobRunner

        runner = JobRunner(self.ctx.sessionmaker, build_handlers(self.ctx), types=types)
        return await runner.drain()

    async def publish(
        self, dev: dict[str, str], bundle: bytes | None = None, build: bool = True
    ) -> dict[str, Any]:
        r = await self.client.post(
            "/api/v1/developer/versions",
            headers=dev,
            files={"bundle": ("b.tar.gz", bundle or make_bundle(), "application/gzip")},
        )
        assert r.status_code == 202, r.text
        if build:
            self.mock_build()
            await self.run_jobs(["build_version"])
        return dict(r.json())

    async def install(
        self,
        buyer: tuple[httpx.AsyncClient, dict[str, str]],
        slug: str = "echo",
        mode: str = "ready_to_use",
        config: dict[str, Any] | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        c, csrf = buyer
        detail = await c.get(f"/api/v1/catalog/agents/{slug}")
        caps = (
            [p["capability"] for p in detail.json()["manifest"]["permissions"]]
            if detail.status_code == 200
            else extra.pop("caps")
        )
        r = await c.post(
            "/api/v1/installations",
            headers=csrf,
            json={
                "agent_slug": slug,
                "mode": mode,
                "config": config or {},
                "approved_permissions": caps,
                **extra,
            },
        )
        assert r.status_code == 201, r.text
        return dict(r.json())


@pytest.fixture
def h(client: httpx.AsyncClient, ctx: Any, mock_services: respx.MockRouter) -> Helpers:
    return Helpers(client, ctx, mock_services)
