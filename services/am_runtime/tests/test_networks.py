"""P2-NG-02: per-run networks on a fake Docker client (docs/plan/06 §1.3, P2 network row)."""

import asyncio
import ipaddress
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from am_contracts.runtime import ContainerCreate
from am_runtime.app import create_app
from am_runtime.containers import ContainerService
from am_runtime.networks import (
    NET_FILTER,
    PoolExhausted,
    RunNetworks,
    allocate_subnet,
    network_for_ref,
    network_name,
)
from am_runtime.settings import Settings
from am_runtime.testing import FakeDockerOps
from fastapi.testclient import TestClient

TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}
IMAGE = "localhost:5001/agents/echo@sha256:" + "a" * 64
ENV = {
    "PLATFORM_BROKER_URL": "http://broker:8100",
    "PLATFORM_RUN_TOKEN": "tok",
    "PLATFORM_RUN_ID": "rid",
    "PLATFORM_ATTEMPT": "1",
}
RUN_NET = {"io.agentmkt.kind": "run-net"}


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


def subnet_of(ops: FakeDockerOps, name: str) -> str:
    return str(ops.networks[name]["IPAM"]["Config"][0]["Subnet"])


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


# --- names and the allocator ---------------------------------------------------------


def test_network_names() -> None:
    rid = "0123abcd-4567-4890-8abc-def012345678"
    assert network_name(rid, 2) == "am-run-0123abcd-456-2"
    assert network_for_ref(f"am-run-{rid}-2") == "am-run-0123abcd-456-2"
    assert network_for_ref("something-else") is None


def test_allocator_picks_the_lowest_free_28() -> None:
    pool = "10.89.0.0/16"
    assert allocate_subnet(pool, []) == "10.89.0.0/28"
    assert allocate_subnet(pool, ["10.89.0.0/28", "10.89.0.32/28"]) == "10.89.0.16/28"
    assert allocate_subnet(pool, ["10.89.0.0/27"]) == "10.89.0.32/28"  # overlap, not equality
    assert allocate_subnet(pool, ["not-a-subnet", "172.17.0.0/16"]) == "10.89.0.0/28"
    with pytest.raises(PoolExhausted):
        allocate_subnet("10.89.0.0/27", ["10.89.0.0/28", "10.89.0.16/28"])


def test_concurrent_creates_never_collide(ops: FakeDockerOps) -> None:
    nets = RunNetworks(ops, pool="10.89.0.0/16", broker_container="am-broker")
    names = [f"am-run-{i:012d}-1" for i in range(40)]
    threads = [threading.Thread(target=nets.ensure, args=(n,)) for n in names]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    subnets = {ipaddress.ip_network(subnet_of(ops, n)) for n in names}
    assert len(subnets) == 40
    # exactly the 40 lowest /28s of the pool
    expected = set(list(ipaddress.ip_network("10.89.0.0/16").subnets(new_prefix=28))[:40])
    assert subnets == expected


# --- lifecycle through the API ----------------------------------------------------------


def test_create_attaches_agent_and_broker_to_a_private_network(
    client: TestClient, ops: FakeDockerOps
) -> None:
    b = body()
    assert client.post("/internal/v1/containers", json=b, headers=AUTH).status_code == 201
    net = network_name(b["run_id"], 1)
    ref = f"am-run-{b['run_id']}-1"
    data = ops.networks[net]
    assert data["Internal"] is True
    assert data["Labels"] == RUN_NET
    assert subnet_of(ops, net) == "10.89.0.0/28"
    assert data["Containers"]["am-broker"]["Aliases"] == ["broker"]
    assert ref in data["Containers"]
    assert ops.created_specs[0]["host_config"]["network_mode"] == net  # the agent: this net only
    b2 = body()
    client.post("/internal/v1/containers", json=b2, headers=AUTH)
    assert subnet_of(ops, network_name(b2["run_id"], 1)) == "10.89.0.16/28"


def test_create_twice_reuses_the_network(client: TestClient, ops: FakeDockerOps) -> None:
    b = body()
    client.post("/internal/v1/containers", json=b, headers=AUTH)
    again = client.post("/internal/v1/containers", json=b, headers=AUTH)
    assert again.json()["created"] is False
    assert len(ops.list_networks(NET_FILTER)) == 1


async def test_network_ensure_is_idempotent(ops: FakeDockerOps) -> None:
    nets = RunNetworks(ops, pool="10.89.0.0/16", broker_container="am-broker")
    await asyncio.to_thread(nets.ensure, "am-run-x-1")
    await asyncio.to_thread(nets.ensure, "am-run-x-1")
    assert len(ops.networks["am-run-x-1"]["Containers"]) == 1
    assert nets.remove("am-run-x-1") is True
    assert nets.remove("am-run-x-1") is False


def test_delete_removes_container_and_network(client: TestClient, ops: FakeDockerOps) -> None:
    b = body()
    client.post("/internal/v1/containers", json=b, headers=AUTH)
    ref = f"am-run-{b['run_id']}-1"
    assert client.delete(f"/internal/v1/containers/{ref}", headers=AUTH).status_code == 204
    assert ref not in ops.containers
    assert network_name(b["run_id"], 1) not in ops.networks
    assert client.delete(f"/internal/v1/containers/{ref}", headers=AUTH).status_code == 204


def test_missing_broker_container_is_runtime_error_and_cleans_up(
    client: TestClient, ops: FakeDockerOps
) -> None:
    ops.external.clear()
    b = body()
    resp = client.post("/internal/v1/containers", json=b, headers=AUTH)
    assert resp.status_code == 500 and resp.json()["error"]["code"] == "RUNTIME_ERROR"
    assert "am-broker" in resp.json()["error"]["message"]
    assert network_name(b["run_id"], 1) not in ops.networks and not ops.containers


def test_network_failure_and_start_failure_clean_up(client: TestClient, ops: FakeDockerOps) -> None:
    ops.fail_network = True
    resp = client.post("/internal/v1/containers", json=body(), headers=AUTH)
    assert resp.status_code == 500 and resp.json()["error"]["code"] == "RUNTIME_ERROR"
    ops.fail_network = False
    ops.fail_start = True
    b = body()
    resp = client.post("/internal/v1/containers", json=b, headers=AUTH)
    assert resp.status_code == 500
    assert network_name(b["run_id"], 1) not in ops.networks and not ops.containers


def test_pool_exhausted_is_runtime_error(ops: FakeDockerOps, tmp_path: Path) -> None:
    settings = Settings(
        internal_token=TOKEN, data_dir=tmp_path, gc_interval_s=3600, run_net_pool="10.89.0.0/28"
    )
    with TestClient(create_app(settings, ops)) as c:
        assert c.post("/internal/v1/containers", json=body(), headers=AUTH).status_code == 201
        resp = c.post("/internal/v1/containers", json=body(), headers=AUTH)
    assert resp.status_code == 500 and "no free /28" in resp.json()["error"]["message"]


def test_shared_network_mode_still_works(ops: FakeDockerOps, tmp_path: Path) -> None:
    settings = Settings(
        internal_token=TOKEN, data_dir=tmp_path, gc_interval_s=3600, per_run_networks=False
    )
    with TestClient(create_app(settings, ops)) as c:
        assert c.post("/internal/v1/containers", json=body(), headers=AUTH).status_code == 201
        cap = c.get("/internal/v1/capacity", headers=AUTH).json()
    assert ops.created_specs[0]["host_config"]["network_mode"] == "am-agents"
    assert not ops.list_networks(NET_FILTER) and cap["per_run_networks"] is False


async def test_gc_removes_only_old_orphans(ops: FakeDockerOps) -> None:
    svc = ContainerService(Settings(), ops)
    b = ContainerCreate.model_validate(body())
    await svc.create(b)
    live = network_name(b.run_id, 1)
    broker_only = {"bid": {"Name": "am-broker"}}
    ops.networks["am-run-orphan-1"] = {
        "Labels": RUN_NET,
        "Containers": dict(broker_only),
        "Created": "2026-12-03T10:00:00Z",
    }
    ops.networks["am-run-young-1"] = {
        "Labels": RUN_NET,
        "Containers": dict(broker_only),
        "Created": "2026-12-03T10:59:30.123456789+00:00",
    }
    now = datetime(2026, 12, 3, 11, 0, tzinfo=UTC).timestamp()
    counts = await svc.collect_garbage(now=now)
    assert counts["networks_removed"] == 1
    assert "am-run-orphan-1" not in ops.networks
    assert "am-run-young-1" in ops.networks  # within the 2-minute grace
    assert live in ops.networks  # still has its agent
