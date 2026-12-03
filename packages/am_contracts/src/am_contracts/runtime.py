"""Runtime service API models (owner NG; docs/plan/06 §1).

Caller: the worker (VK). Base path `/internal/v1`, internal service token.

Note on validation: the env allow-list, the image reference and the resource ranges are
checked by the runtime itself so that it can answer with the specific error codes
`ENV_NOT_ALLOWED`, `IMAGE_NOT_ALLOWED` and `RESOURCE_LIMIT` (02 §5.1) instead of a generic
`VALIDATION_ERROR`. The limits are published here as constants so both sides agree.
"""

from datetime import datetime
from enum import StrEnum
from typing import Final
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Response(BaseModel):
    model_config = ConfigDict(extra="ignore")


# ---------------------------------------------------------------------------
# Constants shared by the runtime (enforcement) and the worker (callers)
# ---------------------------------------------------------------------------

#: The only environment keys an agent container may receive (06 §1.2, §1.3).
ALLOWED_ENV_KEYS: Final[frozenset[str]] = frozenset(
    {"PLATFORM_BROKER_URL", "PLATFORM_RUN_TOKEN", "PLATFORM_RUN_ID", "PLATFORM_ATTEMPT"}
)
CPU_MIN: Final[float] = 0.25
CPU_MAX: Final[float] = 4.0
MEMORY_MB_MIN: Final[int] = 128
MEMORY_MB_MAX: Final[int] = 4096
PIDS_MIN: Final[int] = 64
PIDS_MAX: Final[int] = 1024
PIDS_DEFAULT: Final[int] = 256
#: `image_ref` must match `^{AM_REGISTRY_PREFIX}/` + this suffix (06 §1.2).
IMAGE_REF_SUFFIX_PATTERN: Final[str] = r"[a-z][a-z0-9-]{2,62}@sha256:[a-f0-9]{64}$"


def container_ref(run_id: UUID | str, attempt: int) -> str:
    """`am-run-<run_id>-<attempt>`: the container (or Pod) name, which makes create idempotent."""
    return f"am-run-{run_id}-{attempt}"


# ---------------------------------------------------------------------------
# Builds (06 §1.1)
# ---------------------------------------------------------------------------


class BuildState(StrEnum):
    queued = "queued"
    building = "building"
    succeeded = "succeeded"
    failed = "failed"


class BuildCreate(_Request):
    """`POST /internal/v1/builds`. Idempotent by `version_id`."""

    version_id: UUID
    agent_slug: str = Field(pattern=r"^[a-z][a-z0-9-]{2,62}$")
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$")
    bundle_path: str = Field(min_length=1, max_length=1024, description="Relative to AM_DATA_DIR")
    entrypoint_module: str = Field(pattern=r"^[a-z_][a-z0-9_]{0,62}$")


class BuildAccepted(_Response):
    """`202` response of `POST /internal/v1/builds`."""

    build_id: str
    state: BuildState


class BuildStatus(_Response):
    """`GET /internal/v1/builds/{build_id}`."""

    build_id: str
    version_id: UUID
    state: BuildState
    image_ref: str | None = None
    image_digest: str | None = None
    log_tail: str = Field(default="", description="Last 200 lines of the build log")
    error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


# ---------------------------------------------------------------------------
# Containers (06 §1.2)
# ---------------------------------------------------------------------------


class ContainerResources(_Request):
    """Ranges, checked by the runtime (`RESOURCE_LIMIT`).

    cpu 0.25-4, memory_mb 128-4096, pids 64-1024.
    """

    cpu: float
    memory_mb: int
    pids: int = PIDS_DEFAULT


class ContainerCreate(_Request):
    """`POST /internal/v1/containers`.

    `env` must contain exactly the keys in `ALLOWED_ENV_KEYS` (else `ENV_NOT_ALLOWED`).
    `image_ref` must be digest-pinned under `AM_REGISTRY_PREFIX` (else `IMAGE_NOT_ALLOWED`).
    """

    run_id: UUID
    attempt: int = Field(ge=1, le=10)
    image_ref: str = Field(min_length=1, max_length=512)
    env: dict[str, str]
    resources: ContainerResources
    deadline_s: int = Field(
        ge=60, le=172800, description="AM_RUN_MAX_WALL_S minus the run's age (04 §4.1)"
    )


class ContainerCreated(_Response):
    """`201` (created) or `200` (already existed) response of `POST /internal/v1/containers`."""

    container_ref: str
    created: bool


class ContainerState(StrEnum):
    created = "created"
    running = "running"
    exited = "exited"
    missing = "missing"


class ContainerStatus(_Response):
    """`GET /internal/v1/containers/{ref}`.

    Unknown refs return `state=missing` with 200, never 404.
    """

    container_ref: str
    state: ContainerState
    exit_code: int | None = None
    oom_killed: bool | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None


class ContainerLogs(_Response):
    """`GET /internal/v1/containers/{ref}/logs?tail=1..2000` (each line ≤ 4000 chars)."""

    lines: list[str]


class ContainerStop(_Request):
    """`POST /internal/v1/containers/{ref}/stop`: SIGTERM, then SIGKILL after `grace_s`."""

    grace_s: int = Field(default=10, ge=0, le=60)


class Capacity(_Response):
    """`GET /internal/v1/capacity`."""

    running_containers: int
    oci_runtime: str
    per_run_networks: bool
    agent_network_internal: bool


__all__ = [
    "ALLOWED_ENV_KEYS",
    "CPU_MAX",
    "CPU_MIN",
    "IMAGE_REF_SUFFIX_PATTERN",
    "MEMORY_MB_MAX",
    "MEMORY_MB_MIN",
    "PIDS_DEFAULT",
    "PIDS_MAX",
    "PIDS_MIN",
    "BuildAccepted",
    "BuildCreate",
    "BuildState",
    "BuildStatus",
    "Capacity",
    "ContainerCreate",
    "ContainerCreated",
    "ContainerLogs",
    "ContainerResources",
    "ContainerState",
    "ContainerStatus",
    "ContainerStop",
    "container_ref",
]
