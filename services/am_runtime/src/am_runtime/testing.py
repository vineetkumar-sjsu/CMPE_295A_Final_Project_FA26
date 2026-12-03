"""In-memory `DockerOps` for unit tests (no Docker daemon needed)."""

from collections.abc import Iterator
from typing import Any

from am_runtime.docker_ops import DockerConflict, DockerError, DockerNotFound


class FakeDockerOps:
    def __init__(self) -> None:
        self.images: set[str] = set()
        self.pullable: set[str] = set()
        self.containers: dict[str, dict[str, Any]] = {}
        self.networks: dict[str, dict[str, Any]] = {"am-agents": {"Internal": True}}
        self.created_specs: list[dict[str, Any]] = []
        self.stopped: list[tuple[str, int]] = []
        self.killed: list[str] = []
        self.container_logs: dict[str, bytes] = {}
        self.fail_start = False
        self.fail_inspect = False
        self.build_chunks: list[dict[str, Any]] = [{"stream": "Step 1/1 : FROM python\n"}]
        self.push_chunks: list[dict[str, Any]] = [{"status": "Pushed"}]
        self.builds: list[tuple[bytes, str]] = []
        self.pushes: list[tuple[str, str]] = []
        self.healthy = True
        #: containers that exist outside the fake's own list (the broker)
        self.external: set[str] = {"am-broker"}
        self.fail_network = False

    def ping(self) -> bool:
        return self.healthy

    def image_present(self, ref: str) -> bool:
        return ref in self.images

    def pull(self, ref: str) -> None:
        if ref not in self.pullable:
            raise DockerNotFound(f"manifest for {ref} not found")
        self.images.add(ref)

    def create_container(self, spec: dict[str, Any]) -> None:
        if spec["name"] in self.containers:
            raise DockerConflict("name in use")
        self.created_specs.append(spec)
        net = spec["host_config"].get("network_mode")
        if net in self.networks:
            self.networks[net].setdefault("Containers", {})[spec["name"]] = {"Name": spec["name"]}
        self.containers[spec["name"]] = {
            "State": {"Status": "created", "ExitCode": 0, "OOMKilled": False},
            "Created": "2026-12-03T10:00:00.123456789Z",
            "Labels": spec["labels"],
        }

    def start(self, name: str) -> None:
        if self.fail_start:
            raise DockerError("runtime runsc not found")
        state = self.containers[name]["State"]
        state.update(Status="running", StartedAt="2026-12-03T10:00:01.5Z")

    def inspect_container(self, name: str) -> dict[str, Any]:
        if self.fail_inspect:
            raise DockerError("daemon gone")
        if name not in self.containers:
            raise DockerNotFound(name)
        return self.containers[name]

    def logs(self, name: str, tail: int) -> bytes:
        if name not in self.containers:
            raise DockerNotFound(name)
        return self.container_logs.get(name, b"")

    def stop(self, name: str, grace_s: int) -> None:
        if name not in self.containers:
            raise DockerNotFound(name)
        self.stopped.append((name, grace_s))
        self.containers[name]["State"].update(
            Status="exited", ExitCode=143, FinishedAt="2026-12-03T10:05:00Z"
        )

    def kill(self, name: str) -> None:
        self.killed.append(name)
        self.containers[name]["State"].update(Status="exited", ExitCode=137)

    def remove_container(self, name: str) -> None:
        if name not in self.containers:
            raise DockerNotFound(name)
        del self.containers[name]
        for net in self.networks.values():
            (net.get("Containers") or {}).pop(name, None)

    def list_containers(self, label: str, *, all_states: bool) -> list[dict[str, Any]]:
        key, _, value = label.partition("=")
        out = []
        for name, data in self.containers.items():
            if (data.get("Labels") or {}).get(key) != value:
                continue
            state = data["State"]["Status"]
            if not all_states and state != "running":
                continue
            out.append({"Names": [f"/{name}"], "State": state, "Labels": data["Labels"]})
        return out

    def network_internal(self, name: str) -> bool | None:
        net = self.networks.get(name)
        return None if net is None else bool(net.get("Internal"))

    def list_networks(self, label: str) -> list[dict[str, Any]]:
        key, _, value = label.partition("=")
        return [
            {"Name": n, **d}
            for n, d in self.networks.items()
            if (d.get("Labels") or {}).get(key) == value
        ]

    def remove_network(self, name: str) -> None:
        if name not in self.networks:
            raise DockerNotFound(name)
        if self.networks[name].get("Containers"):
            raise DockerError(f"network {name} has active endpoints")
        del self.networks[name]

    def inspect_network(self, name: str) -> dict[str, Any] | None:
        net = self.networks.get(name)
        return None if net is None else {"Name": name, **net}

    def create_network(self, name: str, *, subnet: str, labels: dict[str, str]) -> None:
        if self.fail_network:
            raise DockerError("network create failed")
        if name in self.networks:
            raise DockerConflict(f"network {name} exists")
        self.networks[name] = {
            "Internal": True,
            "Labels": dict(labels),
            "IPAM": {"Config": [{"Subnet": subnet}]},
            "Containers": {},
            "Created": "2026-12-03T10:00:00.000000000Z",
        }

    def connect_network(self, network: str, container: str, *, aliases: list[str]) -> None:
        if network not in self.networks:
            raise DockerNotFound(network)
        if container not in self.containers and container not in self.external:
            raise DockerNotFound(container)
        members = self.networks[network].setdefault("Containers", {})
        members[container] = {"Name": container, "Aliases": list(aliases)}

    def disconnect_network(self, network: str, container: str) -> None:
        if network not in self.networks:
            raise DockerNotFound(network)
        members = self.networks[network].get("Containers") or {}
        for key in [k for k, v in members.items() if container in (k, v.get("Name"))]:
            del members[key]  # by id or by name, like the Engine API

    def build(self, context_tar: bytes, tag: str, timeout_s: int) -> Iterator[dict[str, Any]]:
        self.builds.append((context_tar, tag))
        yield from self.build_chunks

    def push(self, repository: str, tag: str) -> Iterator[dict[str, Any]]:
        self.pushes.append((repository, tag))
        yield from self.push_chunks
