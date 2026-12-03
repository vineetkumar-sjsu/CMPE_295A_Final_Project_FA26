"""Builds on a fake Docker client and a mocked registry (docs/plan/06 §1.1)."""

import io
import json
import tarfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from am_runtime.app import create_app
from am_runtime.builds import BuildLog, BuildService, build_id_for, render_dockerfile
from am_runtime.settings import Settings
from am_runtime.testing import FakeDockerOps
from fastapi.testclient import TestClient

TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
DIGEST = "sha256:" + "b" * 64
PYPROJECT = (
    b'[project]\nname = "echo"\nversion = "0.1.0"\n'
    b'[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n'
    b'[tool.hatch.build.targets.wheel]\npackages = ["src/echo"]\n'
)


def make_bundle(files: dict[str, bytes] | None = None, *, symlink: bool = False) -> bytes:
    files = files or {
        "agent.yaml": b"slug: echo\n",
        "pyproject.toml": PYPROJECT,
        "src/echo/__init__.py": b"",
        "src/echo/__main__.py": b"print('hi')\n",
    }
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        if symlink:
            link = tarfile.TarInfo("evil")
            link.type = tarfile.SYMTYPE
            link.linkname = "/etc/passwd"
            tar.addfile(link)
    return buf.getvalue()


class Env:
    def __init__(self, tmp: Path) -> None:
        self.data = tmp / "data"
        self.wheels = tmp / "wheels"
        self.data.mkdir()
        self.wheels.mkdir()
        (self.wheels / "agentmkt_sdk-0.1.0-py3-none-any.whl").write_bytes(b"sdk")
        (self.wheels / "hatchling-1.33.0-py3-none-any.whl").write_bytes(b"h")
        self.ops = FakeDockerOps()
        self.registry_calls: list[httpx.Request] = []
        self.registry_status = 200

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.registry_calls.append(request)
        headers = {"Docker-Content-Digest": DIGEST} if self.registry_status == 200 else {}
        return httpx.Response(self.registry_status, headers=headers)

    def settings(self, **over: Any) -> Settings:
        base: dict[str, Any] = {
            "internal_token": TOKEN,
            "data_dir": self.data,
            "wheels_dir": self.wheels,
            "gc_interval_s": 3600,
            "registry_url": "http://registry:5000",
        }
        base.update(over)
        return Settings(**base)

    def bundle(self, data: bytes, name: str = "bundles/echo-0.1.0.tar.gz") -> str:
        path = self.data / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return name


@pytest.fixture
def env(tmp_path: Path) -> Env:
    return Env(tmp_path)


def _client(env: Env, **over: Any) -> TestClient:
    app = create_app(env.settings(**over), env.ops)
    builds: BuildService = app.state.builds
    builds.http_factory = lambda: httpx.Client(transport=httpx.MockTransport(env.handler))
    return TestClient(app)


@pytest.fixture
def client(env: Env) -> Iterator[TestClient]:
    with _client(env) as c:
        yield c


def request(env: Env, bundle: bytes | None = None, **over: Any) -> dict[str, Any]:
    body = {
        "version_id": str(uuid4()),
        "agent_slug": "echo",
        "version": "0.1.0",
        "bundle_path": env.bundle(bundle or make_bundle()),
        "entrypoint_module": "echo",
    }
    body.update(over)
    return body


def wait(client: TestClient, build_id: str, timeout: float = 5.0) -> dict[str, Any]:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        st = client.get(f"/internal/v1/builds/{build_id}", headers=AUTH).json()
        if st["state"] in ("succeeded", "failed"):
            return st
        time.sleep(0.02)
    raise AssertionError("build did not finish")


def test_successful_build(client: TestClient, env: Env) -> None:
    body = request(env)
    resp = client.post("/internal/v1/builds", json=body, headers=AUTH)
    assert resp.status_code == 202
    build_id = resp.json()["build_id"]
    assert build_id == build_id_for(body["version_id"])
    st = wait(client, build_id)
    assert st["state"] == "succeeded", st
    assert st["image_digest"] == DIGEST
    assert st["image_ref"] == f"localhost:5001/agents/echo@{DIGEST}"
    assert st["started_at"] and st["finished_at"] and st["error"] is None

    # the context sent to docker: rendered Dockerfile + wheels + app
    context, tag = env.ops.builds[0]
    assert tag == "localhost:5001/agents/echo:0.1.0"
    with tarfile.open(fileobj=io.BytesIO(context)) as tar:
        names = set(tar.getnames())
        dockerfile = tar.extractfile("Dockerfile").read().decode()  # type: ignore[union-attr]
    assert {"Dockerfile", "app/agent.yaml", "app/src/echo/__main__.py"} <= names
    assert "wheels/agentmkt_sdk-0.1.0-py3-none-any.whl" in names
    assert dockerfile.startswith("FROM python:3.13.18-slim-trixie@sha256:168d3a5d")
    assert 'ENTRYPOINT ["python", "-m", "echo"]' in dockerfile
    assert 'io.agentmkt.slug="echo"' in dockerfile and "{{" not in dockerfile
    assert env.ops.pushes == [("localhost:5001/agents/echo", "0.1.0")]

    # the digest comes from the registry, with the manifest Accept header
    call = env.registry_calls[0]
    assert call.method == "HEAD"
    assert str(call.url) == "http://registry:5000/v2/agents/echo/manifests/0.1.0"
    assert "application/vnd.oci.image.index.v1+json" in call.headers["Accept"]

    # persisted state + log, build context removed
    saved = json.loads((env.data / "builds" / f"{build_id}.json").read_text())
    assert saved["status"]["state"] == "succeeded"
    assert "pushed:" in (env.data / "builds" / f"{build_id}.log").read_text()
    assert not (env.data / "build-ctx" / build_id).exists()
    log = client.get(f"/internal/v1/builds/{build_id}/log", headers=AUTH)
    assert log.status_code == 200 and "docker build -t" in log.text


def test_idempotent_by_version_id(client: TestClient, env: Env) -> None:
    body = request(env)
    a = client.post("/internal/v1/builds", json=body, headers=AUTH).json()
    wait(client, a["build_id"])
    b = client.post("/internal/v1/builds", json=body, headers=AUTH).json()
    assert b == {"build_id": a["build_id"], "state": "succeeded"}
    assert len(env.ops.builds) == 1


def test_missing_bundle_file_is_bundle_invalid(client: TestClient, env: Env) -> None:
    body = request(env, bundle_path="bundles/nope.tar.gz")
    resp = client.post("/internal/v1/builds", json=body, headers=AUTH)
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "BUNDLE_INVALID"
    body = request(env, bundle_path="../../etc/passwd")
    resp = client.post("/internal/v1/builds", json=body, headers=AUTH)
    assert resp.json()["error"]["code"] == "BUNDLE_INVALID"


def test_unknown_build_is_not_found(client: TestClient) -> None:
    for path in ("/internal/v1/builds/nope", "/internal/v1/builds/nope/log"):
        assert client.get(path, headers=AUTH).status_code == 404


@pytest.mark.parametrize(
    ("bundle", "fragment"),
    [
        (make_bundle(symlink=True), "BUNDLE_INVALID: link not allowed"),
        (make_bundle({"agent.yaml": b"x", "pyproject.toml": b"[project]\n"}), "BUILD_CONFIG"),
        (
            make_bundle({"agent.yaml": b"x", "pyproject.toml": PYPROJECT, "setup.py": b""}),
            "BUILD_CONFIG_NOT_ALLOWED",
        ),
        (b"not a tarball", "BUNDLE_INVALID: not a gzip"),
    ],
)
def test_bad_bundles_fail_the_build(
    client: TestClient, env: Env, bundle: bytes, fragment: str
) -> None:
    resp = client.post("/internal/v1/builds", json=request(env, bundle), headers=AUTH)
    st = wait(client, resp.json()["build_id"])
    assert st["state"] == "failed"
    assert fragment in st["error"]
    assert env.ops.builds == []


def test_docker_build_error_and_missing_wheel(client: TestClient, env: Env) -> None:
    env.ops.build_chunks = [
        {"stream": "ERROR: Could not find a version that satisfies the requirement leftpad\n"},
        {"error": "The command '/bin/sh -c pip install' returned a non-zero code: 1"},
    ]
    st = wait(
        client,
        client.post("/internal/v1/builds", json=request(env), headers=AUTH).json()["build_id"],
    )
    assert st["state"] == "failed"
    assert st["error"] == (
        "dependency leftpad has no wheel; agents may only depend on packages with wheels"
    )
    assert "leftpad" in st["log_tail"]

    env.ops.build_chunks = [{"error": "boom\nreal reason"}]
    st = wait(
        client,
        client.post("/internal/v1/builds", json=request(env), headers=AUTH).json()["build_id"],
    )
    assert st["error"] == "real reason"


def test_push_and_registry_failures(client: TestClient, env: Env) -> None:
    env.ops.push_chunks = [{"error": "denied"}]
    st = wait(
        client,
        client.post("/internal/v1/builds", json=request(env), headers=AUTH).json()["build_id"],
    )
    assert st["state"] == "failed" and "push failed" in st["error"]

    env.ops.push_chunks = [{"status": "Pushed"}]
    env.registry_status = 404
    st = wait(
        client,
        client.post("/internal/v1/builds", json=request(env), headers=AUTH).json()["build_id"],
    )
    assert st["state"] == "failed" and "did not return a digest" in st["error"]


def test_missing_sdk_wheel(client: TestClient, env: Env) -> None:
    (env.wheels / "agentmkt_sdk-0.1.0-py3-none-any.whl").unlink()
    st = wait(
        client,
        client.post("/internal/v1/builds", json=request(env), headers=AUTH).json()["build_id"],
    )
    assert st["state"] == "failed" and "agentmkt_sdk wheel missing" in st["error"]


def test_restart_requeues_unfinished_builds(env: Env) -> None:
    body = request(env)
    build_id = build_id_for(body["version_id"])
    builds = env.data / "builds"
    builds.mkdir()
    (builds / f"{build_id}.json").write_text(
        json.dumps(
            {
                "status": {
                    "build_id": build_id,
                    "version_id": body["version_id"],
                    "state": "building",
                },
                "request": body,
            }
        )
    )
    (builds / "broken.json").write_text("{not json")
    with _client(env) as client:
        st = wait(client, build_id)
    assert st["state"] == "succeeded"
    assert "runtime restarted" in client_log(env, build_id)


def client_log(env: Env, build_id: str) -> str:
    return (env.data / "builds" / f"{build_id}.log").read_text()


def test_finished_builds_survive_restart(env: Env) -> None:
    body = request(env)
    with _client(env) as client:
        build_id = client.post("/internal/v1/builds", json=body, headers=AUTH).json()["build_id"]
        wait(client, build_id)
    with _client(env) as client:
        st = client.get(f"/internal/v1/builds/{build_id}", headers=AUTH).json()
        assert st["state"] == "succeeded" and "pushed:" in st["log_tail"]


def test_build_log_caps() -> None:
    log = BuildLog()
    for i in range(300):
        log.add(f"line {i}")
    assert log.tail_text().splitlines()[0] == "line 100"
    big = BuildLog()
    big.add(("y" * 1000 + "\n") * 1100)
    big.add("the end")
    assert len(big.text().encode()) <= 1024 * 1024 + 100
    assert "truncated" in big.text()
    assert big.tail_text().endswith("the end")


def test_render_dockerfile_substitutes_everything() -> None:
    out = render_dockerfile(
        "FROM {{AM_AGENT_BASE_IMAGE}} {{slug}} {{version}} {{entrypoint_module}}",
        base_image="img",
        slug="s",
        version="1.2.3",
        module="m",
    )
    assert out == "FROM img s 1.2.3 m"


def test_template_file_matches_the_plan() -> None:
    text = Settings().build_template_path.read_text()
    assert text.startswith("FROM {{AM_AGENT_BASE_IMAGE}}\n")
    assert "pip wheel --no-deps --no-build-isolation -w /opt/agent-wheel /opt/app" in text
    assert "pip install --only-binary=:all: /opt/wheels/agentmkt_sdk-*.whl" in text
    assert "USER 65532:65532" in text
