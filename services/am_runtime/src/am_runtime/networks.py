"""Per-run agent networks (docs/plan/06 §1.3, P2 network row).

With `AM_PER_RUN_NETWORKS=true` every attempt gets its own internal bridge network
`am-run-<run_id[:12]>-<attempt>` with an explicit /28 subnet from `AM_RUN_NET_POOL`. The broker
container joins it under the alias `broker`; the agent joins only that network, so agents can never
reach each other. Explicit subnets avoid Docker's default address pools, which run out after
about 30 bridge networks.

All methods block (Docker API calls); callers run them with `asyncio.to_thread`.
"""

import ipaddress
import re
import threading
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from am_runtime.docker_ops import DockerNotFound, DockerOps

LABEL_KIND = "io.agentmkt.kind"
RUN_NET = "run-net"
NET_FILTER = f"{LABEL_KIND}={RUN_NET}"
SUBNET_PREFIX = 28
#: networks younger than this are never garbage-collected (the agent may not be attached yet)
ORPHAN_GRACE_S = 120
_REF = re.compile(r"^am-run-(?P<run_id>[0-9a-fA-F-]{36})-(?P<attempt>\d+)$")

#: process-wide: concurrent creates must never pick the same /28
_ALLOC_LOCK = threading.Lock()


class PoolExhausted(Exception):
    """Every /28 of the pool is in use."""


def network_name(run_id: UUID | str, attempt: int) -> str:
    return f"am-run-{str(run_id)[:12]}-{attempt}"


def network_for_ref(container_ref: str) -> str | None:
    """The run network of a container ref `am-run-<run_id>-<attempt>` (None if not a run ref)."""
    m = _REF.match(container_ref)
    return network_name(m.group("run_id"), int(m.group("attempt"))) if m else None


def allocate_subnet(pool: str, used: Iterable[str], prefix: int = SUBNET_PREFIX) -> str:
    """The lowest /`prefix` of `pool` that overlaps none of the `used` subnets."""
    taken = []
    for s in used:
        try:
            taken.append(ipaddress.ip_network(s, strict=False))
        except ValueError:
            continue
    for candidate in ipaddress.ip_network(pool).subnets(new_prefix=prefix):
        if not any(candidate.overlaps(t) for t in taken):
            return str(candidate)
    raise PoolExhausted(f"no free /{prefix} left in {pool}")


def _subnets(net: dict[str, Any]) -> list[str]:
    configs = ((net.get("IPAM") or {}).get("Config")) or []
    return [str(c["Subnet"]) for c in configs if isinstance(c, dict) and c.get("Subnet")]


def _member_names(net: dict[str, Any]) -> set[str]:
    return {str(c.get("Name", "")) for c in (net.get("Containers") or {}).values()}


def _created(net: dict[str, Any]) -> float | None:
    value = net.get("Created")
    if not isinstance(value, str) or not value:
        return None
    text = value.rstrip("Z")
    tz = ""
    m = re.match(r"^(.*?)([+-]\d{2}:\d{2})$", text)
    if m:
        text, tz = m.group(1), m.group(2)
    if "." in text:
        head, frac = text.split(".", 1)
        text = f"{head}.{frac[:6]}"
    try:
        dt = datetime.fromisoformat(text + tz)
    except ValueError:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=UTC)).timestamp()


class RunNetworks:
    def __init__(self, ops: DockerOps, *, pool: str, broker_container: str) -> None:
        self.ops = ops
        self.pool = pool
        self.broker = broker_container

    def ensure(self, name: str) -> str:
        """Create the network (idempotent) and connect the broker to it as `broker`."""
        with _ALLOC_LOCK:
            net = self.ops.inspect_network(name)
            if net is None:
                used = [s for n in self.ops.list_networks(NET_FILTER) for s in _subnets(n)]
                subnet = allocate_subnet(self.pool, used)
                self.ops.create_network(name, subnet=subnet, labels={LABEL_KIND: RUN_NET})
                net = self.ops.inspect_network(name) or {}
        if self.broker not in _member_names(net):
            self.ops.connect_network(name, self.broker, aliases=["broker"])
        return name

    def remove(self, name: str) -> bool:
        """Disconnect the broker and remove the network. Missing network → False."""
        net = self.ops.inspect_network(name)
        if net is None:
            return False
        for member in _member_names(net):
            try:
                self.ops.disconnect_network(name, member)
            except DockerNotFound:
                pass
        try:
            self.ops.remove_network(name)
        except DockerNotFound:
            return False
        return True

    def orphans(self, now: float | None = None) -> list[str]:
        """Run networks with no agent attached (the broker alone does not count)."""
        now = time.time() if now is None else now
        out = []
        for net in self.ops.list_networks(NET_FILTER):
            if _member_names(net) - {self.broker}:
                continue
            created = _created(net)
            if created is not None and now - created < ORPHAN_GRACE_S:
                continue
            out.append(str(net.get("Name")))
        return out


__all__ = [
    "NET_FILTER",
    "ORPHAN_GRACE_S",
    "PoolExhausted",
    "RunNetworks",
    "allocate_subnet",
    "network_for_ref",
    "network_name",
]
