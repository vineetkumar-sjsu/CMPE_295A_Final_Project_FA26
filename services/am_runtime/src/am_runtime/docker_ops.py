"""Thin, synchronous wrapper around the Docker Engine API (docker SDK low-level `APIClient`).

Everything the runtime does with Docker goes through `DockerOps`, so the service logic can be
tested with an in-memory fake (`tests/fakes.py`). All methods block; callers run them with
`asyncio.to_thread`.
"""

import io
from collections.abc import Iterator
from typing import Any, Protocol

import docker
from docker.errors import APIError, ImageNotFound, NotFound
from docker.types import IPAMConfig, IPAMPool, LogConfig


class DockerNotFound(Exception):
    """The container, image or network does not exist."""


class DockerConflict(Exception):
    """The object already exists (e.g. a container name is taken)."""


class DockerError(Exception):
    """Any other Docker Engine error."""


class DockerOps(Protocol):
    def ping(self) -> bool: ...
    def image_present(self, ref: str) -> bool: ...
    def pull(self, ref: str) -> None: ...
    def create_container(self, spec: dict[str, Any]) -> None: ...
    def start(self, name: str) -> None: ...
    def inspect_container(self, name: str) -> dict[str, Any]: ...
    def logs(self, name: str, tail: int) -> bytes: ...
    def stop(self, name: str, grace_s: int) -> None: ...
    def kill(self, name: str) -> None: ...
    def remove_container(self, name: str) -> None: ...
    def list_containers(self, label: str, *, all_states: bool) -> list[dict[str, Any]]: ...
    def network_internal(self, name: str) -> bool | None: ...
    def list_networks(self, label: str) -> list[dict[str, Any]]: ...
    def remove_network(self, name: str) -> None: ...
    def inspect_network(self, name: str) -> dict[str, Any] | None: ...
    def create_network(self, name: str, *, subnet: str, labels: dict[str, str]) -> None: ...
    def connect_network(self, network: str, container: str, *, aliases: list[str]) -> None: ...
    def disconnect_network(self, network: str, container: str) -> None: ...
    def build(self, context_tar: bytes, tag: str, timeout_s: int) -> Iterator[dict[str, Any]]: ...
    def push(self, repository: str, tag: str) -> Iterator[dict[str, Any]]: ...


def _wrap(exc: Exception) -> Exception:
    if isinstance(exc, NotFound | ImageNotFound):
        return DockerNotFound(str(exc))
    if isinstance(exc, APIError) and exc.status_code == 409:
        return DockerConflict(str(exc))
    return DockerError(str(exc))


class EngineDockerOps:
    """`DockerOps` backed by the real daemon (`AM_DOCKER_HOST`). The client is created lazily."""

    def __init__(self, base_url: str) -> None:
        self._base_url = base_url
        self._client: docker.APIClient | None = None

    @property
    def api(self) -> docker.APIClient:
        if self._client is None:
            self._client = docker.APIClient(base_url=self._base_url, version="auto", timeout=60)
        return self._client

    def ping(self) -> bool:
        try:
            return bool(self.api.ping())
        except Exception:
            return False

    def image_present(self, ref: str) -> bool:
        try:
            self.api.inspect_image(ref)
            return True
        except (NotFound, ImageNotFound):
            return False
        except Exception as exc:
            raise _wrap(exc) from exc

    def pull(self, ref: str) -> None:
        try:
            repository, _, digest = ref.partition("@")
            for _ in self.api.pull(repository, tag=digest or None, stream=True, decode=True):
                pass
            if not self.image_present(ref):
                raise DockerNotFound(f"image {ref} not available after pull")
        except (DockerNotFound, DockerError):
            raise
        except Exception as exc:
            raise _wrap(exc) from exc

    def create_container(self, spec: dict[str, Any]) -> None:
        host = dict(spec["host_config"])
        log_config = host.pop("log_config", None)
        try:
            host_config = self.api.create_host_config(
                **host,
                log_config=LogConfig(type=log_config["Type"], config=log_config["Config"])
                if log_config
                else None,
            )
            self.api.create_container(
                spec["image"],
                name=spec["name"],
                user=spec["user"],
                environment=spec["env"],
                labels=spec["labels"],
                host_config=host_config,
                use_config_proxy=False,  # never inject the host's proxy settings into agents
            )
        except Exception as exc:
            raise _wrap(exc) from exc

    def start(self, name: str) -> None:
        try:
            self.api.start(name)
        except Exception as exc:
            raise _wrap(exc) from exc

    def inspect_container(self, name: str) -> dict[str, Any]:
        try:
            data: dict[str, Any] = self.api.inspect_container(name)
            return data
        except Exception as exc:
            raise _wrap(exc) from exc

    def logs(self, name: str, tail: int) -> bytes:
        try:
            data: bytes = self.api.logs(name, stdout=True, stderr=True, tail=tail)
            return data
        except Exception as exc:
            raise _wrap(exc) from exc

    def stop(self, name: str, grace_s: int) -> None:
        try:
            self.api.stop(name, timeout=grace_s)
        except Exception as exc:
            raise _wrap(exc) from exc

    def kill(self, name: str) -> None:
        try:
            self.api.kill(name)
        except Exception as exc:
            raise _wrap(exc) from exc

    def remove_container(self, name: str) -> None:
        try:
            self.api.remove_container(name, force=True)
        except Exception as exc:
            raise _wrap(exc) from exc

    def list_containers(self, label: str, *, all_states: bool) -> list[dict[str, Any]]:
        try:
            items: list[dict[str, Any]] = self.api.containers(
                all=all_states, filters={"label": label}
            )
            return items
        except Exception as exc:
            raise _wrap(exc) from exc

    def network_internal(self, name: str) -> bool | None:
        try:
            return bool(self.api.inspect_network(name).get("Internal"))
        except (NotFound, ImageNotFound):
            return None
        except Exception as exc:
            raise _wrap(exc) from exc

    def list_networks(self, label: str) -> list[dict[str, Any]]:
        try:
            # the list endpoint leaves `Containers` empty; inspect each network for it
            return [
                self.api.inspect_network(n["Id"])
                for n in self.api.networks(filters={"label": label})
            ]
        except Exception as exc:
            raise _wrap(exc) from exc

    def remove_network(self, name: str) -> None:
        try:
            self.api.remove_network(name)
        except Exception as exc:
            raise _wrap(exc) from exc

    def inspect_network(self, name: str) -> dict[str, Any] | None:
        try:
            data: dict[str, Any] = self.api.inspect_network(name)
            return data
        except (NotFound, ImageNotFound):
            return None
        except Exception as exc:
            raise _wrap(exc) from exc

    def create_network(self, name: str, *, subnet: str, labels: dict[str, str]) -> None:
        """An internal bridge network with an explicit subnet (06 §1.3, P2)."""
        try:
            self.api.create_network(
                name,
                driver="bridge",
                internal=True,
                labels=labels,
                ipam=IPAMConfig(pool_configs=[IPAMPool(subnet=subnet)]),
            )
        except Exception as exc:
            raise _wrap(exc) from exc

    def connect_network(self, network: str, container: str, *, aliases: list[str]) -> None:
        try:
            self.api.connect_container_to_network(container, network, aliases=aliases)
        except Exception as exc:
            raise _wrap(exc) from exc

    def disconnect_network(self, network: str, container: str) -> None:
        try:
            self.api.disconnect_container_from_network(container, network, force=True)
        except Exception as exc:
            raise _wrap(exc) from exc

    def build(self, context_tar: bytes, tag: str, timeout_s: int) -> Iterator[dict[str, Any]]:
        try:
            yield from self.api.build(
                fileobj=io.BytesIO(context_tar),
                custom_context=True,
                tag=tag,
                pull=False,
                rm=True,
                forcerm=True,
                network_mode="bridge",
                decode=True,
                timeout=timeout_s,
            )
        except Exception as exc:
            raise _wrap(exc) from exc

    def push(self, repository: str, tag: str) -> Iterator[dict[str, Any]]:
        try:
            yield from self.api.push(repository, tag=tag, stream=True, decode=True)
        except Exception as exc:
            raise _wrap(exc) from exc
