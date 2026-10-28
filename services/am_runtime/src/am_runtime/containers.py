"""Hardened agent containers on the docker back end (docs/plan/06 §1.2-1.3)."""

import asyncio
import re
import time
from datetime import UTC, datetime
from typing import Any

import structlog
from am_common.errors import ApiError
from am_contracts.runtime import (
    ALLOWED_ENV_KEYS,
    CPU_MAX,
    CPU_MIN,
    IMAGE_REF_SUFFIX_PATTERN,
    MEMORY_MB_MAX,
    MEMORY_MB_MIN,
    PIDS_MAX,
    PIDS_MIN,
    Capacity,
    ContainerCreate,
    ContainerCreated,
    ContainerState,
    ContainerStatus,
    container_ref,
)

from am_runtime.docker_ops import DockerConflict, DockerError, DockerNotFound, DockerOps
from am_runtime.networks import PoolExhausted, RunNetworks, network_for_ref, network_name
from am_runtime.settings import Settings

log = structlog.get_logger()

AGENT_USER = "65532:65532"
LABEL_KIND = "io.agentmkt.kind"
LABEL_RUN_ID = "io.agentmkt.run-id"
LABEL_ATTEMPT = "io.agentmkt.attempt"
#: Unix time after which GC kills the container (the run's hard wall-clock limit).
LABEL_DEADLINE = "io.agentmkt.deadline"
TMPFS = "rw,noexec,nosuid,nodev,size=64m"
MAX_LOG_LINE = 4000


def validate_create(body: ContainerCreate, settings: Settings) -> None:
    """Raise the specific 422 codes of 06 §1.2 before touching Docker."""
    pattern = "^" + re.escape(settings.registry_prefix) + "/" + IMAGE_REF_SUFFIX_PATTERN
    if not re.match(pattern, body.image_ref):
        raise ApiError(
            422,
            "IMAGE_NOT_ALLOWED",
            f"image_ref must be digest-pinned under {settings.registry_prefix}/",
        )
    if set(body.env) != ALLOWED_ENV_KEYS:
        extra = sorted(set(body.env) - ALLOWED_ENV_KEYS)
        missing = sorted(ALLOWED_ENV_KEYS - set(body.env))
        raise ApiError(
            422,
            "ENV_NOT_ALLOWED",
            "env must contain exactly the PLATFORM_* keys",
            {"unexpected": extra, "missing": missing},
        )
    r = body.resources
    problems = []
    if not CPU_MIN <= r.cpu <= CPU_MAX:
        problems.append(f"cpu must be {CPU_MIN}-{CPU_MAX}")
    if not MEMORY_MB_MIN <= r.memory_mb <= MEMORY_MB_MAX:
        problems.append(f"memory_mb must be {MEMORY_MB_MIN}-{MEMORY_MB_MAX}")
    if not PIDS_MIN <= r.pids <= PIDS_MAX:
        problems.append(f"pids must be {PIDS_MIN}-{PIDS_MAX}")
    if problems:
        raise ApiError(422, "RESOURCE_LIMIT", "; ".join(problems), {"problems": problems})


def container_spec(
    body: ContainerCreate,
    settings: Settings,
    now: float,
    network: str | None = None,
    broker_ip: str | None = None,
) -> dict[str, Any]:
    """The full hardening contract of 06 §1.3 for one agent container.

    `network`: the per-run network (P2); None = the shared `AM_AGENT_NETWORK` (P1).
    `broker_ip`: the broker's address on that network, pinned as the host `broker` so the name
    resolves without Docker's embedded DNS (which gVisor's netstack cannot reach).
    """
    memory = body.resources.memory_mb * 1024 * 1024
    return {
        "name": container_ref(body.run_id, body.attempt),
        "image": body.image_ref,
        "user": AGENT_USER,
        "env": dict(body.env),
        "labels": {
            LABEL_KIND: "run",
            LABEL_RUN_ID: str(body.run_id),
            LABEL_ATTEMPT: str(body.attempt),
            LABEL_DEADLINE: str(int(now + body.deadline_s)),
        },
        "host_config": {
            "read_only": True,
            "tmpfs": {"/tmp": TMPFS},  # noqa: S108 (the agent's only writable path, by design)
            "cap_drop": ["ALL"],
            "privileged": False,
            "security_opt": ["no-new-privileges:true"],
            "nano_cpus": int(body.resources.cpu * 1e9),
            "mem_limit": memory,
            "memswap_limit": memory,
            "pids_limit": body.resources.pids,
            "network_mode": network or settings.agent_network,
            "ipc_mode": "private",
            "init": True,
            "restart_policy": {"Name": "no"},
            "runtime": settings.oci_runtime,
            "extra_hosts": {"broker": broker_ip} if broker_ip else None,
            "log_config": {"Type": "json-file", "Config": {"max-size": "10m", "max-file": "2"}},
        },
    }


def _time(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value or value.startswith("0001-01-01"):
        return None
    text = value.rstrip("Z")
    if "." in text:  # Docker returns nanoseconds; Python parses at most microseconds
        head, frac = text.split(".", 1)
        text = f"{head}.{frac[:6]}"
    try:
        return datetime.fromisoformat(text).replace(tzinfo=UTC)
    except ValueError:
        return None


def status_from_inspect(ref: str, data: dict[str, Any]) -> ContainerStatus:
    state = data.get("State") or {}
    raw = state.get("Status")
    mapped = {
        "created": ContainerState.created,
        "running": ContainerState.running,
        "paused": ContainerState.running,
        "restarting": ContainerState.running,
    }.get(str(raw), ContainerState.exited)
    exited = mapped is ContainerState.exited
    return ContainerStatus(
        container_ref=ref,
        state=mapped,
        exit_code=state.get("ExitCode") if exited else None,
        oom_killed=bool(state.get("OOMKilled")) if exited else None,
        started_at=_time(state.get("StartedAt")),
        finished_at=_time(state.get("FinishedAt")) if exited else None,
    )


class ContainerService:
    def __init__(self, settings: Settings, ops: DockerOps) -> None:
        self.settings = settings
        self.ops = ops
        self._stops: set[asyncio.Task[None]] = set()
        self.networks = RunNetworks(
            ops, pool=settings.run_net_pool, broker_container=settings.broker_container
        )

    def _broker_ip(self, network: str) -> str | None:
        """The broker container's IPv4 address on `network`, if it is attached there."""
        try:
            attrs = self.ops.inspect_container(self.settings.broker_container)
        except (DockerNotFound, DockerError):
            return None
        nets = (attrs.get("NetworkSettings") or {}).get("Networks") or {}
        ip = (nets.get(network) or {}).get("IPAddress")
        return str(ip) if ip else None

    async def create(self, body: ContainerCreate) -> tuple[ContainerCreated, bool]:
        """Returns (response, created). Idempotent by container name."""
        validate_create(body, self.settings)
        ref = container_ref(body.run_id, body.attempt)
        try:
            await asyncio.to_thread(self.ops.inspect_container, ref)
            return ContainerCreated(container_ref=ref, created=False), False
        except DockerNotFound:
            pass
        except DockerError as exc:
            raise ApiError(500, "RUNTIME_ERROR", f"docker error: {exc}") from exc

        try:
            if not await asyncio.to_thread(self.ops.image_present, body.image_ref):
                await asyncio.to_thread(self.ops.pull, body.image_ref)
        except (DockerNotFound, DockerError) as exc:
            raise ApiError(422, "IMAGE_NOT_FOUND", f"cannot pull {body.image_ref}: {exc}") from exc

        network = None
        if self.settings.per_run_networks:
            network = network_name(body.run_id, body.attempt)
            try:
                await asyncio.to_thread(self.networks.ensure, network)
            except PoolExhausted as exc:
                raise ApiError(500, "RUNTIME_ERROR", str(exc)) from exc
            except DockerNotFound as exc:
                await self._drop_network(network)
                raise ApiError(
                    500,
                    "RUNTIME_ERROR",
                    f"cannot attach the broker container {self.settings.broker_container!r} "
                    f"to {network}: {exc}",
                ) from exc
            except DockerError as exc:
                await self._drop_network(network)
                raise ApiError(500, "RUNTIME_ERROR", f"network setup failed: {exc}") from exc

        broker_ip = await asyncio.to_thread(self._broker_ip, network or self.settings.agent_network)
        spec = container_spec(body, self.settings, time.time(), network, broker_ip)
        try:
            await asyncio.to_thread(self.ops.create_container, spec)
        except DockerConflict:
            return ContainerCreated(container_ref=ref, created=False), False
        except (DockerNotFound, DockerError) as exc:
            if network:
                await self._drop_network(network)
            raise ApiError(500, "RUNTIME_ERROR", f"create failed: {exc}") from exc
        try:
            await asyncio.to_thread(self.ops.start, ref)
        except (DockerNotFound, DockerError) as exc:
            # leave nothing half-created behind, so a retried create starts cleanly
            try:
                await asyncio.to_thread(self.ops.remove_container, ref)
            except (DockerNotFound, DockerError):
                pass
            if network:
                await self._drop_network(network)
            raise ApiError(500, "RUNTIME_ERROR", f"start failed: {exc}") from exc
        log.info("container.started", container_ref=ref, run_id=str(body.run_id))
        return ContainerCreated(container_ref=ref, created=True), True

    async def status(self, ref: str) -> ContainerStatus:
        try:
            data = await asyncio.to_thread(self.ops.inspect_container, ref)
        except DockerNotFound:
            return ContainerStatus(container_ref=ref, state=ContainerState.missing)
        except DockerError as exc:
            raise ApiError(500, "RUNTIME_ERROR", f"docker error: {exc}") from exc
        return status_from_inspect(ref, data)

    async def logs(self, ref: str, tail: int) -> list[str]:
        try:
            raw = await asyncio.to_thread(self.ops.logs, ref, tail)
        except DockerNotFound:
            return []
        except DockerError as exc:
            raise ApiError(500, "RUNTIME_ERROR", f"docker error: {exc}") from exc
        lines = raw.decode("utf-8", errors="replace").splitlines()
        return [line[:MAX_LOG_LINE] for line in lines[-tail:]]

    def stop(self, ref: str, grace_s: int) -> None:
        """SIGTERM now, SIGKILL after `grace_s`; runs in the background (202)."""

        async def _stop() -> None:
            try:
                await asyncio.to_thread(self.ops.stop, ref, grace_s)
            except DockerNotFound:
                pass
            except DockerError as exc:
                log.warning("container.stop_failed", container_ref=ref, error=str(exc))

        task = asyncio.get_running_loop().create_task(_stop())
        self._stops.add(task)
        task.add_done_callback(self._stops.discard)

    async def _drop_network(self, name: str) -> bool:
        try:
            return await asyncio.to_thread(self.networks.remove, name)
        except DockerError as exc:
            log.warning("network.remove_failed", network=name, error=str(exc))
            return False

    async def delete(self, ref: str) -> None:
        """Force-remove the container and its per-run network (P2). Missing = success."""
        try:
            await asyncio.to_thread(self.ops.remove_container, ref)
        except DockerNotFound:
            pass
        except DockerError as exc:
            raise ApiError(500, "RUNTIME_ERROR", f"docker error: {exc}") from exc
        network = network_for_ref(ref)
        if network is not None:
            try:
                await asyncio.to_thread(self.networks.remove, network)
            except DockerError as exc:
                raise ApiError(500, "RUNTIME_ERROR", f"network removal failed: {exc}") from exc

    async def capacity(self) -> Capacity:
        try:
            running = await asyncio.to_thread(
                self.ops.list_containers, f"{LABEL_KIND}=run", all_states=False
            )
            internal = await asyncio.to_thread(
                self.ops.network_internal, self.settings.agent_network
            )
        except DockerError as exc:
            raise ApiError(500, "RUNTIME_ERROR", f"docker error: {exc}") from exc
        return Capacity(
            running_containers=len(running),
            oci_runtime=self.settings.oci_runtime,
            per_run_networks=self.settings.per_run_networks,
            agent_network_internal=bool(internal),
        )

    async def collect_garbage(self, now: float | None = None) -> dict[str, int]:
        """Remove run containers exited > 10 min ago, kill ones past their deadline, and remove
        orphaned per-run networks (P2: no agent attached, older than 2 min). Returns counters."""
        now = time.time() if now is None else now
        counts = {"removed": 0, "killed": 0, "networks_removed": 0}
        items = await asyncio.to_thread(
            self.ops.list_containers, f"{LABEL_KIND}=run", all_states=True
        )
        for item in items:
            name = (item.get("Names") or ["/"])[0].lstrip("/") or str(item.get("Id"))
            state = item.get("State")
            labels = item.get("Labels") or {}
            try:
                if state in ("exited", "dead", "created"):
                    data = await asyncio.to_thread(self.ops.inspect_container, name)
                    finished = _time((data.get("State") or {}).get("FinishedAt"))
                    created = _time(data.get("Created"))
                    ref_time = finished or created
                    if ref_time and now - ref_time.timestamp() > self.settings.gc_exited_after_s:
                        await asyncio.to_thread(self.ops.remove_container, name)
                        counts["removed"] += 1
                elif state == "running":
                    deadline = labels.get(LABEL_DEADLINE)
                    if deadline and deadline.isdigit() and now > int(deadline):
                        await asyncio.to_thread(self.ops.kill, name)
                        counts["killed"] += 1
            except DockerNotFound:
                continue
        for name in await asyncio.to_thread(self.networks.orphans, now):
            if await self._drop_network(name):
                counts["networks_removed"] += 1
        return counts


__all__ = [
    "AGENT_USER",
    "LABEL_DEADLINE",
    "TMPFS",
    "ContainerService",
    "container_spec",
    "status_from_inspect",
    "validate_create",
]
