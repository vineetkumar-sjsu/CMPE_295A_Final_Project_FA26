"""Containers API on a fake Docker client (docs/plan/06 §1.2-1.3)."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from am_contracts.runtime import ContainerCreate
from am_runtime.app import create_app
from am_runtime.containers import ContainerService, container_spec, status_from_inspect
from am_runtime.settings import Settings
from am_runtime.testing import FakeDockerOps
from fastapi.testclient import TestClient

TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
DIGEST = "sha256:" + "a" * 64
IMAGE = f"localhost:5001/agents/echo@{DIGEST}"
ENV = {
    "PLATFORM_BROKER_URL": "http://broker:8100",
    "PLATFORM_RUN_TOKEN": "tok",
    "PLATFORM_RUN_ID": "rid",
    "PLATFORM_ATTEMPT": "1",
}


def body(**over: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "run_id": str(uuid4()),
        "attempt": 1,
        "image_ref": IMAGE,
        "env": dict(ENV),
        "resources": {"cpu": 0.5, "memory_mb": 512},
        "deadline_s": 3600,
    }
    data.update(over)
    return data


@pytest.fixture
def ops() -> FakeDockerOps:
    fake = FakeDockerOps()
    fake.pullable.add(IMAGE)
    return fake


@pytest.fixture
def client(ops: FakeDockerOps, tmp_path: Path) -> Iterator[TestClient]:
    settings = Settings(internal_token=TOKEN, data_dir=tmp_path, gc_interval_s=3600)
    with TestClient(create_app(settings, ops)) as c:
        yield c


def test_create_is_hardened_and_idempotent(client: TestClient, ops: FakeDockerOps) -> None:
    b = body()
    first = client.post("/internal/v1/containers", json=b, headers=AUTH)
    assert first.status_code == 201, first.text
    ref = f"am-run-{b['run_id']}-1"
    assert first.json() == {"container_ref": ref, "created": True}
    assert IMAGE in ops.images  # pulled because it was not present
    again = client.post("/internal/v1/containers", json=b, headers=AUTH)
    assert again.status_code == 200
    assert again.json() == {"container_ref": ref, "created": False}
    assert len(ops.created_specs) == 1


def test_hardening_contract() -> None:
    settings = Settings(oci_runtime="runsc")
    b = ContainerCreate.model_validate(body(resources={"cpu": 1.5, "memory_mb": 256, "pids": 128}))
    spec = container_spec(b, settings, now=1000.0)
    hc = spec["host_config"]
    assert spec["user"] == "65532:65532"
    assert spec["env"] == ENV
    assert hc["read_only"] is True
    assert hc["tmpfs"] == {"/tmp": "rw,noexec,nosuid,nodev,size=64m"}  # noqa: S108
    assert hc["cap_drop"] == ["ALL"] and "cap_add" not in hc
    assert hc["privileged"] is False
    assert hc["security_opt"] == ["no-new-privileges:true"]
    assert hc["nano_cpus"] == 1_500_000_000
    assert hc["mem_limit"] == hc["memswap_limit"] == 256 * 1024 * 1024
    assert hc["pids_limit"] == 128
    assert hc["network_mode"] == "am-agents"
    per_run = container_spec(b, settings, 0.0, "am-run-x-1")["host_config"]
    assert per_run["network_mode"] == "am-run-x-1"
    assert hc["ipc_mode"] == "private"
    assert hc["init"] is True
    assert hc["restart_policy"] == {"Name": "no"}
    assert hc["runtime"] == "runsc"
    assert hc["log_config"] == {
        "Type": "json-file",
        "Config": {"max-size": "10m", "max-file": "2"},
    }
    assert "binds" not in hc and "mounts" not in hc
    assert hc["extra_hosts"] is None  # no broker address known: Docker DNS only
    pinned = container_spec(b, settings, 0.0, "am-run-x-1", "10.89.0.2")["host_config"]
    assert pinned["extra_hosts"] == {"broker": "10.89.0.2"}  # resolves under gVisor too
    assert spec["labels"]["io.agentmkt.kind"] == "run"
    assert spec["labels"]["io.agentmkt.run-id"] == str(b.run_id)
    assert spec["labels"]["io.agentmkt.attempt"] == "1"
    assert spec["labels"]["io.agentmkt.deadline"] == str(1000 + 3600)


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"image_ref": "localhost:5001/agents/echo:1.0.0"}, "IMAGE_NOT_ALLOWED"),
        ({"image_ref": f"docker.io/library/echo@{DIGEST}"}, "IMAGE_NOT_ALLOWED"),
        ({"image_ref": f"localhost:5001/agents/Echo@{DIGEST}"}, "IMAGE_NOT_ALLOWED"),
        ({"env": {**ENV, "PATH": "/x"}}, "ENV_NOT_ALLOWED"),
        ({"env": {k: v for k, v in ENV.items() if k != "PLATFORM_ATTEMPT"}}, "ENV_NOT_ALLOWED"),
        ({"resources": {"cpu": 0.1, "memory_mb": 512}}, "RESOURCE_LIMIT"),
        ({"resources": {"cpu": 5, "memory_mb": 512}}, "RESOURCE_LIMIT"),
        ({"resources": {"cpu": 1, "memory_mb": 64}}, "RESOURCE_LIMIT"),
        ({"resources": {"cpu": 1, "memory_mb": 8192}}, "RESOURCE_LIMIT"),
        ({"resources": {"cpu": 1, "memory_mb": 512, "pids": 10}}, "RESOURCE_LIMIT"),
        ({"resources": {"cpu": 1, "memory_mb": 512, "pids": 5000}}, "RESOURCE_LIMIT"),
    ],
)
def test_create_rejections(client: TestClient, over: dict[str, Any], code: str) -> None:
    resp = client.post("/internal/v1/containers", json=body(**over), headers=AUTH)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == code


def test_image_not_found(client: TestClient, ops: FakeDockerOps) -> None:
    ops.pullable.clear()
    resp = client.post("/internal/v1/containers", json=body(), headers=AUTH)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "IMAGE_NOT_FOUND"


def test_start_failure_is_runtime_error_and_cleans_up(
    client: TestClient, ops: FakeDockerOps
) -> None:
    ops.fail_start = True
    resp = client.post("/internal/v1/containers", json=body(), headers=AUTH)
    assert resp.status_code == 500
    assert resp.json()["error"]["code"] == "RUNTIME_ERROR"
    assert ops.containers == {}


def test_inspect_failure_is_runtime_error(client: TestClient, ops: FakeDockerOps) -> None:
    ops.fail_inspect = True
    resp = client.post("/internal/v1/containers", json=body(), headers=AUTH)
    assert resp.json()["error"]["code"] == "RUNTIME_ERROR"
    resp = client.get("/internal/v1/containers/am-run-x-1", headers=AUTH)
    assert resp.status_code == 500


def test_status_logs_stop_delete(client: TestClient, ops: FakeDockerOps) -> None:
    b = body()
    ref = client.post("/internal/v1/containers", json=b, headers=AUTH).json()["container_ref"]
    st = client.get(f"/internal/v1/containers/{ref}", headers=AUTH).json()
    assert st["state"] == "running"
    assert st["started_at"].startswith("2026-12-03T10:00:01.5")
    assert st["exit_code"] is None and st["finished_at"] is None

    ops.container_logs[ref] = b"line one\n" + b"x" * 5000 + b"\nlast\n"
    lines = client.get(f"/internal/v1/containers/{ref}/logs?tail=2", headers=AUTH).json()
    assert lines["lines"] == ["x" * 4000, "last"]

    resp = client.post(f"/internal/v1/containers/{ref}/stop", json={"grace_s": 3}, headers=AUTH)
    assert resp.status_code == 202 and resp.json() == {}
    st = client.get(f"/internal/v1/containers/{ref}", headers=AUTH).json()
    assert ops.stopped == [(ref, 3)]
    assert st["state"] == "exited" and st["exit_code"] == 143 and st["oom_killed"] is False

    assert client.delete(f"/internal/v1/containers/{ref}", headers=AUTH).status_code == 204
    missing = client.get(f"/internal/v1/containers/{ref}", headers=AUTH)
    assert missing.status_code == 200
    assert missing.json()["state"] == "missing"
    assert client.delete(f"/internal/v1/containers/{ref}", headers=AUTH).status_code == 204
    assert client.get(f"/internal/v1/containers/{ref}/logs", headers=AUTH).json() == {"lines": []}
    stop = client.post(f"/internal/v1/containers/{ref}/stop", json={}, headers=AUTH)
    assert stop.status_code == 202


def test_capacity(client: TestClient, ops: FakeDockerOps) -> None:
    client.post("/internal/v1/containers", json=body(), headers=AUTH)
    cap = client.get("/internal/v1/capacity", headers=AUTH).json()
    assert cap == {
        "running_containers": 1,
        "oci_runtime": "runc",
        "per_run_networks": True,
        "agent_network_internal": True,
    }


def test_status_mapping_oom_and_times() -> None:
    st = status_from_inspect(
        "r",
        {
            "State": {
                "Status": "exited",
                "ExitCode": 137,
                "OOMKilled": True,
                "StartedAt": "2026-12-03T10:00:00.123456789Z",
                "FinishedAt": "0001-01-01T00:00:00Z",
            }
        },
    )
    assert (st.state.value, st.exit_code, st.oom_killed) == ("exited", 137, True)
    assert st.started_at is not None and st.started_at.microsecond == 123456
    assert st.finished_at is None
    assert status_from_inspect("r", {"State": {"Status": "created"}}).state.value == "created"
    assert status_from_inspect("r", {"State": {"Status": "dead"}}).state.value == "exited"


async def test_garbage_collection() -> None:
    ops = FakeDockerOps()
    ops.pullable.add(IMAGE)
    svc = ContainerService(Settings(), ops)
    old, fresh, overdue = (ContainerCreate.model_validate(body()) for _ in range(3))
    for b in (old, fresh, overdue):
        await svc.create(b)
    names = [f"am-run-{b.run_id}-1" for b in (old, fresh, overdue)]
    ops.containers[names[0]]["State"].update(Status="exited", FinishedAt="2026-12-03T10:00:00Z")
    ops.containers[names[1]]["State"].update(Status="exited", FinishedAt="2026-12-03T10:55:00Z")
    ops.containers[names[2]]["Labels"]["io.agentmkt.deadline"] = "1"
    ops.networks["am-run-abc-1"] = {"Labels": {"io.agentmkt.kind": "run-net"}, "Containers": {}}
    ops.networks["am-run-def-1"] = {
        "Labels": {"io.agentmkt.kind": "run-net"},
        "Containers": {"x": {}},
    }
    from datetime import UTC, datetime

    now = datetime(2026, 12, 3, 11, 0, tzinfo=UTC).timestamp()
    counts = await svc.collect_garbage(now=now)
    # the removed container's per-run network is orphaned too (only the broker is left on it)
    assert counts == {"removed": 1, "killed": 1, "networks_removed": 2}
    assert names[0] not in ops.containers and names[1] in ops.containers
    assert ops.killed == [names[2]]
    assert "am-run-abc-1" not in ops.networks and "am-run-def-1" in ops.networks
    assert f"am-run-{str(old.run_id)[:12]}-1" not in ops.networks
    assert f"am-run-{str(fresh.run_id)[:12]}-1" in ops.networks


def test_readyz_reflects_docker(client: TestClient, ops: FakeDockerOps) -> None:
    assert client.get("/readyz").status_code == 200
    ops.healthy = False
    assert client.get("/readyz").status_code == 503


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/internal/v1/containers"),
        ("GET", "/internal/v1/containers/x"),
        ("GET", "/internal/v1/containers/x/logs"),
        ("POST", "/internal/v1/containers/x/stop"),
        ("DELETE", "/internal/v1/containers/x"),
        ("GET", "/internal/v1/capacity"),
        ("POST", "/internal/v1/builds"),
        ("GET", "/internal/v1/builds/b"),
        ("GET", "/internal/v1/builds/b/log"),
    ],
)
def test_routes_require_internal_token(client: TestClient, method: str, path: str) -> None:
    resp = client.request(method, path, json={})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "UNAUTHENTICATED"


def test_logs_tail_out_of_range(client: TestClient) -> None:
    resp = client.get("/internal/v1/containers/x/logs?tail=5000", headers=AUTH)
    assert resp.status_code == 422
