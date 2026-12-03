"""Docker hardening tests 1-6 of docs/plan/06 §1.3 and a real image build (needs Docker).

Self-contained: the tests create their own internal network, a dummy `broker` HTTP server on it,
a private registry on a random localhost port and a probe image. Every object is named
`amtest-<suffix>-...` and removed afterwards; the `make up` stack is never touched.
"""

import io
import json
import secrets
import shutil
import subprocess
import tarfile
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from am_runtime.app import create_app
from am_runtime.networks import network_name
from am_runtime.settings import Settings
from fastapi.testclient import TestClient

pytestmark = pytest.mark.docker

docker = pytest.importorskip("docker")

PYTHON = (
    "python:3.13.18-slim-trixie@sha256:"
    "168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7"
)
REGISTRY = "registry:3.1.2@sha256:82f6ff4a7f982960c8aa51617fea3aabc485df6e55cce80d22deb1de36f1bc3c"
TOKEN = "t" * 40
#: run ids used by these tests (random, so their per-run network names never collide)
TEST_RUN_IDS: set[str] = set()
AUTH = {"Authorization": f"Bearer {TOKEN}"}
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ACCEPT = (
    "application/vnd.oci.image.index.v1+json, application/vnd.oci.image.manifest.v1+json, "
    "application/vnd.docker.distribution.manifest.v2+json"
)


def _api() -> Any:
    try:
        api = docker.APIClient(version="auto", timeout=120)
        api.ping()
        return api
    except Exception as exc:
        pytest.skip(f"Docker not available: {exc}")


def _ensure_image(api: Any, ref: str) -> None:
    try:
        api.inspect_image(ref)
    except docker.errors.ImageNotFound:
        repo, _, digest = ref.partition("@")
        api.pull(repo.split(":")[0], tag=digest)


def _wait_http(url: str, timeout: float = 30) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if httpx.get(url, timeout=2).status_code < 500:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    raise RuntimeError(f"{url} did not come up")


def _build_and_push(api: Any, context: dict[str, bytes], repo: str, registry: str) -> str:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in context.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    for chunk in api.build(
        fileobj=io.BytesIO(buf.getvalue()),
        custom_context=True,
        tag=f"{repo}:1",
        pull=False,
        rm=True,
        decode=True,
    ):
        if "error" in chunk:
            raise RuntimeError(chunk["error"])
    for chunk in api.push(repo, tag="1", stream=True, decode=True):
        if "error" in chunk:
            raise RuntimeError(chunk["error"])
    name = repo.split("/", 1)[1]
    resp = httpx.head(f"{registry}/v2/{name}/manifests/1", headers={"Accept": ACCEPT})
    return f"{repo}@{resp.headers['Docker-Content-Digest']}"


@dataclass
class DockerEnv:
    api: Any
    settings: Settings
    probe_ref: str
    registry: str
    prefix: str
    suffix: str


@pytest.fixture(scope="module")
def denv(tmp_path_factory: pytest.TempPathFactory) -> Iterator[DockerEnv]:
    api = _api()
    _ensure_image(api, PYTHON)
    _ensure_image(api, REGISTRY)
    suffix = secrets.token_hex(3)
    net = f"amtest-{suffix}-agents"
    names = {"registry": f"amtest-{suffix}-registry", "broker": f"amtest-{suffix}-broker"}
    created: list[str] = []
    api.create_network(net, driver="bridge", internal=True, labels={"amtest": suffix})
    try:
        reg = api.create_container(
            REGISTRY,
            name=names["registry"],
            host_config=api.create_host_config(port_bindings={5000: ("127.0.0.1", None)}),
            labels={"amtest": suffix},
        )
        created.append(reg["Id"])
        api.start(reg)
        port = api.port(reg, 5000)[0]["HostPort"]
        registry = f"http://127.0.0.1:{port}"
        _wait_http(f"{registry}/v2/")
        prefix = f"localhost:{port}/agents"

        broker = api.create_container(
            PYTHON,
            command=["python", "-m", "http.server", "8100"],
            name=names["broker"],
            labels={"amtest": suffix},
            host_config=api.create_host_config(network_mode=net),
            networking_config=api.create_networking_config(
                {net: api.create_endpoint_config(aliases=["broker"])}
            ),
        )
        created.append(broker["Id"])
        api.start(broker)

        probe_ref = _build_and_push(
            api,
            {
                "Dockerfile": (
                    f'FROM {PYTHON}\nCOPY probe.py /probe.py\nENTRYPOINT ["python", "/probe.py"]\n'
                ).encode(),
                "probe.py": (HERE / "docker_probe.py").read_bytes(),
            },
            f"{prefix}/amtest-probe-{suffix}",
            registry,
        )
        settings = Settings(
            internal_token=TOKEN,
            data_dir=tmp_path_factory.mktemp("data"),
            agent_network=net,
            registry_prefix=prefix,
            registry_url=registry,
            gc_interval_s=3600,
            broker_container=names["broker"],  # per-run networks (P2 default) attach it
        )
        yield DockerEnv(api, settings, probe_ref, registry, prefix, suffix)
    finally:
        for c in api.containers(all=True, filters={"label": "io.agentmkt.kind=run"}):
            if (c.get("Labels") or {}).get("io.agentmkt.run-id", "") in TEST_RUN_IDS:
                api.remove_container(c["Id"], force=True)
        for rid in TEST_RUN_IDS:
            name = network_name(rid, 1)
            try:
                for member in api.inspect_network(name).get("Containers") or {}:
                    api.disconnect_container_from_network(member, name, force=True)
                api.remove_network(name)
            except docker.errors.NotFound:
                pass
        for cid in created:
            try:
                api.remove_container(cid, force=True)
            except docker.errors.NotFound:
                pass
        for c in api.containers(all=True, filters={"network": net}):
            api.remove_container(c["Id"], force=True)
        api.remove_network(net)
        for img in api.images():
            if any(f"-{suffix}" in t and "/agents/amtest-" in t for t in img.get("RepoTags") or []):
                try:
                    api.remove_image(img["Id"], force=True)
                except docker.errors.APIError:
                    pass


@pytest.fixture
def client(denv: DockerEnv) -> Iterator[TestClient]:
    with TestClient(create_app(denv.settings)) as c:
        yield c


def run_body(denv: DockerEnv, mode: str, **over: Any) -> dict[str, Any]:
    run_id = str(uuid4())
    TEST_RUN_IDS.add(run_id)
    body: dict[str, Any] = {
        "run_id": run_id,
        "attempt": 1,
        "image_ref": denv.probe_ref,
        "env": {
            "PLATFORM_BROKER_URL": "http://broker:8100",
            "PLATFORM_RUN_TOKEN": mode,
            "PLATFORM_RUN_ID": run_id,
            "PLATFORM_ATTEMPT": "1",
        },
        "resources": {"cpu": 0.5, "memory_mb": 256},
        "deadline_s": 600,
    }
    body.update(over)
    return body


def start(client: TestClient, body: dict[str, Any]) -> str:
    resp = client.post("/internal/v1/containers", json=body, headers=AUTH)
    assert resp.status_code == 201, resp.text
    return str(resp.json()["container_ref"])


def wait_exit(client: TestClient, ref: str, timeout: float = 90) -> dict[str, Any]:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        st = client.get(f"/internal/v1/containers/{ref}", headers=AUTH).json()
        if st["state"] == "exited":
            return dict(st)
        time.sleep(0.5)
    raise AssertionError(f"{ref} did not exit")


def logs(client: TestClient, ref: str) -> list[str]:
    return list(client.get(f"/internal/v1/containers/{ref}/logs", headers=AUTH).json()["lines"])


def cleanup(client: TestClient, ref: str) -> None:
    client.delete(f"/internal/v1/containers/{ref}", headers=AUTH)


def test_1_2_3_identity_filesystem_and_network(client: TestClient, denv: DockerEnv) -> None:
    ref = start(client, run_body(denv, "probe"))
    try:
        st = wait_exit(client, ref)
        assert st["exit_code"] == 0, logs(client, ref)
        line = next(x for x in logs(client, ref) if x.startswith("PROBE "))
        probe = json.loads(line.removeprefix("PROBE "))
        # 1. identity and privileges
        assert probe["uid"] == 65532 and probe["gid"] == 65532
        assert probe["cap_eff"] == "0000000000000000"
        assert probe["no_new_privs"] == "1"
        assert probe["env"] == [
            "PLATFORM_ATTEMPT",
            "PLATFORM_BROKER_URL",
            "PLATFORM_RUN_ID",
            "PLATFORM_RUN_TOKEN",
        ]
        # 2. read-only root, writable but noexec /tmp
        assert probe["write_root"] is False
        assert probe["write_tmp"] is True
        assert probe["exec_tmp"] is False
        # 3. only the broker is reachable
        assert probe["broker"] == 200
        assert probe["reach"] == {
            "internet": False,
            "postgres": False,
            "control-api": False,
            "host.docker.internal": False,
        }
        inspect = denv.api.inspect_container(ref)
        hc = inspect["HostConfig"]
        assert hc["ReadonlyRootfs"] is True and hc["Privileged"] is False
        assert hc["CapDrop"] == ["ALL"] and not hc["CapAdd"]
        assert hc["SecurityOpt"] == ["no-new-privileges:true"]
        assert hc["Init"] is True and hc["IpcMode"] == "private"
        assert hc["RestartPolicy"]["Name"] == "no"
        assert hc["LogConfig"] == {
            "Type": "json-file",
            "Config": {"max-file": "2", "max-size": "10m"},
        }
        assert not inspect["Mounts"]
        env_keys = sorted(e.split("=", 1)[0] for e in inspect["Config"]["Env"])
        assert all(k.startswith("PLATFORM_") or k in IMAGE_ENV for k in env_keys)
    finally:
        cleanup(client, ref)


# variables baked into the python base image itself (not passed by the runtime)
IMAGE_ENV = {"PATH", "LANG", "GPG_KEY", "PYTHON_VERSION", "PYTHON_SHA256"}


def test_4_memory_hog_is_oom_killed(client: TestClient, denv: DockerEnv) -> None:
    ref = start(client, run_body(denv, "hog", resources={"cpu": 0.5, "memory_mb": 128}))
    try:
        st = wait_exit(client, ref)
        assert st["exit_code"] == 137
        assert st["oom_killed"] is True
    finally:
        cleanup(client, ref)


def test_4_fork_bomb_is_limited_by_pids(client: TestClient, denv: DockerEnv) -> None:
    body = run_body(denv, "forkbomb", resources={"cpu": 0.5, "memory_mb": 256, "pids": 64})
    ref = start(client, body)
    try:
        st = wait_exit(client, ref)
        line = next((x for x in logs(client, ref) if x.startswith("FORKS ")), None)
        if line is None and denv.settings.oci_runtime == "runsc":
            # gVisor enforces the pids limit on the whole sandbox and may stop it instead of
            # failing fork(); the bomb is still contained (the container exited by itself).
            assert st["state"] == "exited", st
            return
        assert line is not None, logs(client, ref)
        forks = int(line.split()[1])
        assert forks < 64, forks
        assert st["exit_code"] == 0
    finally:
        cleanup(client, ref)


def test_5_idempotent_create_stop_delete(client: TestClient, denv: DockerEnv) -> None:
    body = run_body(denv, "sleep")
    ref = start(client, body)
    again = client.post("/internal/v1/containers", json=body, headers=AUTH)
    assert again.status_code == 200
    assert again.json() == {"container_ref": ref, "created": False}
    assert client.get(f"/internal/v1/containers/{ref}", headers=AUTH).json()["state"] == "running"
    cap = client.get("/internal/v1/capacity", headers=AUTH).json()
    assert cap["running_containers"] >= 1 and cap["agent_network_internal"] is True
    resp = client.post(f"/internal/v1/containers/{ref}/stop", json={"grace_s": 2}, headers=AUTH)
    assert resp.status_code == 202
    assert wait_exit(client, ref, timeout=30)["state"] == "exited"
    assert client.delete(f"/internal/v1/containers/{ref}", headers=AUTH).status_code == 204
    assert client.get(f"/internal/v1/containers/{ref}", headers=AUTH).json()["state"] == "missing"


def _ip(denv: DockerEnv, ref: str) -> str:
    end = time.monotonic() + 30
    while time.monotonic() < end:
        nets = denv.api.inspect_container(ref)["NetworkSettings"]["Networks"]
        ips = [n.get("IPAddress") for n in nets.values() if n.get("IPAddress")]
        if ips:
            return str(ips[0])
        time.sleep(0.3)
    raise AssertionError(f"{ref} has no IP address")


def _peer_check(client: TestClient, denv: DockerEnv) -> tuple[dict[str, Any], str, str]:
    """Start a listening agent, then a second agent that tries to reach it."""
    target = start(client, run_body(denv, "serve"))
    address = _ip(denv, target)
    time.sleep(1.5)  # the server binds
    probe = start(client, run_body(denv, f"peer:{address}"))
    wait_exit(client, probe)
    line = next(x for x in logs(client, probe) if x.startswith("PEER "))
    return json.loads(line.removeprefix("PEER ")), target, probe


def test_3_p2_agents_cannot_reach_each_other(client: TestClient, denv: DockerEnv) -> None:
    assert denv.settings.per_run_networks is True
    result, target, probe = _peer_check(client, denv)
    try:
        assert result == {"peer": False, "broker": 200}
        # each agent sits alone (with the broker) on its own internal /28
        for ref in (target, probe):
            nets = denv.api.inspect_container(ref)["NetworkSettings"]["Networks"]
            own = network_name(ref.removeprefix("am-run-")[:-2], 1)
            assert list(nets) == [own]
            info = denv.api.inspect_network(own)
            assert info["Internal"] is True
            assert info["Labels"] == {"io.agentmkt.kind": "run-net"}
            assert info["IPAM"]["Config"][0]["Subnet"].endswith("/28")
            members = {c["Name"] for c in info["Containers"].values()}
            # an exited agent is no longer an endpoint; nobody else ever joins
            assert denv.settings.broker_container in members
            assert members <= {ref, denv.settings.broker_container}
    finally:
        for ref in (target, probe):
            cleanup(client, ref)
    for ref in (target, probe):  # DELETE removes the per-run network too
        with pytest.raises(docker.errors.NotFound):
            denv.api.inspect_network(network_name(ref.removeprefix("am-run-")[:-2], 1))


def test_3_shared_network_control_shows_the_check_works(denv: DockerEnv) -> None:
    """Positive control: on the P1 shared network two agents CAN reach each other."""
    settings = denv.settings.model_copy(update={"per_run_networks": False})
    with TestClient(create_app(settings)) as shared:
        result, target, probe = _peer_check(shared, denv)
        try:
            assert result == {"peer": True, "broker": 200}
        finally:
            for ref in (target, probe):
                cleanup(shared, ref)


def test_7_oci_runtime(client: TestClient, denv: DockerEnv) -> None:
    """With AM_OCI_RUNTIME=runsc the container runs under gVisor (make verify-sandbox in CI)."""
    runtime = denv.settings.oci_runtime
    cap = client.get("/internal/v1/capacity", headers=AUTH).json()
    assert cap["oci_runtime"] == runtime and cap["per_run_networks"] is True
    if runtime != "runsc":
        pytest.skip("gVisor assertions need AM_OCI_RUNTIME=runsc")
    ref = start(client, run_body(denv, "probe"))
    try:
        assert wait_exit(client, ref)["exit_code"] == 0
        assert denv.api.inspect_container(ref)["HostConfig"]["Runtime"] == "runsc"
        line = next(x for x in logs(client, ref) if x.startswith("PROBE "))
        dmesg = json.loads(line.removeprefix("PROBE "))["dmesg"]
        if dmesg:  # the slim image may not ship dmesg; the runtime check above is decisive
            assert "gvisor" in dmesg.lower()
    finally:
        cleanup(client, ref)


def test_6_env_and_image_rejections(client: TestClient, denv: DockerEnv) -> None:
    body = run_body(denv, "probe")
    body["env"]["EXTRA"] = "1"
    resp = client.post("/internal/v1/containers", json=body, headers=AUTH)
    assert resp.json()["error"]["code"] == "ENV_NOT_ALLOWED"
    tag_only = run_body(denv, "probe", image_ref=f"{denv.prefix}/amtest-probe-{denv.suffix}:1")
    resp = client.post("/internal/v1/containers", json=tag_only, headers=AUTH)
    assert resp.json()["error"]["code"] == "IMAGE_NOT_ALLOWED"
    unknown = run_body(denv, "probe", image_ref=f"{denv.prefix}/amtest-nope@sha256:" + "c" * 64)
    resp = client.post("/internal/v1/containers", json=unknown, headers=AUTH)
    assert resp.json()["error"]["code"] == "IMAGE_NOT_FOUND"


# --- a real build through the template --------------------------------------------


@pytest.fixture(scope="module")
def wheels(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("wheels")
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("uv not on PATH")
    subprocess.run(
        [uv, "build", "--package", "agentmkt-sdk", "--wheel", "--out-dir", str(out)],
        cwd=ROOT,
        check=True,
        capture_output=True,
    )
    dl = subprocess.run(
        [
            uv,
            "run",
            "--no-project",
            "--with",
            "pip",
            "python",
            "-m",
            "pip",
            "download",
            "--only-binary=:all:",
            "--dest",
            str(out),
            "hatchling==1.33.0",
        ],
        capture_output=True,
        text=True,
    )
    if dl.returncode != 0:
        pytest.skip(f"cannot download hatchling (offline?): {dl.stderr[-300:]}")
    return out


def _agent_bundle(slug: str) -> bytes:
    module = slug.replace("-", "_")
    files = {
        "agent.yaml": f"slug: {slug}\n".encode(),
        "pyproject.toml": (
            f'[project]\nname = "{slug}"\nversion = "0.1.0"\nrequires-python = ">=3.13,<3.14"\n'
            '[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n'
            f'[tool.hatch.build.targets.wheel]\npackages = ["src/{module}"]\n'
        ).encode(),
        f"src/{module}/__init__.py": b"",
        f"src/{module}/__main__.py": (
            b"import json, os, agentmkt\n"
            b"print('SELF ' + json.dumps({'uid': os.getuid(), "
            b"'sdk': agentmkt.__name__}), flush=True)\n"
        ),
    }
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_build_push_digest_and_run(denv: DockerEnv, wheels: Path) -> None:
    slug = f"amtest-agent-{denv.suffix}"
    settings = denv.settings.model_copy(update={"wheels_dir": wheels})
    (settings.data_dir / "bundles").mkdir(exist_ok=True)
    (settings.data_dir / "bundles" / f"{slug}.tar.gz").write_bytes(_agent_bundle(slug))
    with TestClient(create_app(settings)) as client:
        body = {
            "version_id": str(uuid4()),
            "agent_slug": slug,
            "version": "0.1.0",
            "bundle_path": f"bundles/{slug}.tar.gz",
            "entrypoint_module": slug.replace("-", "_"),
        }
        build_id = client.post("/internal/v1/builds", json=body, headers=AUTH).json()["build_id"]
        end = time.monotonic() + 600
        st: dict[str, Any] = {}
        while time.monotonic() < end:
            st = client.get(f"/internal/v1/builds/{build_id}", headers=AUTH).json()
            if st["state"] in ("succeeded", "failed"):
                break
            time.sleep(1)
        assert st["state"] == "succeeded", st.get("log_tail")
        assert st["image_ref"] == f"{denv.prefix}/{slug}@{st['image_digest']}"
        assert st["image_digest"].startswith("sha256:")

        run = run_body(denv, "ignored", image_ref=st["image_ref"])
        ref = start(client, run)
        try:
            assert wait_exit(client, ref)["exit_code"] == 0
            line = next(x for x in logs(client, ref) if x.startswith("SELF "))
            assert json.loads(line.removeprefix("SELF ")) == {"uid": 65532, "sdk": "agentmkt"}
        finally:
            cleanup(client, ref)
