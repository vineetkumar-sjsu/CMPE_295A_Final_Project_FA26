"""Agent image builds on the docker back end (docs/plan/06 §1.1).

One build at a time, FIFO. State is kept in memory and in `/data/builds/<build_id>.json`
(+ `<build_id>.log`), so a restarted runtime still reports final states; builds that were
queued or running when the process stopped are queued again on start.
"""

import asyncio
import collections
import io
import json
import re
import shutil
import tarfile
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import structlog
from am_common.errors import ApiError
from am_contracts.runtime import BuildAccepted, BuildCreate, BuildState, BuildStatus
from am_manifest import ManifestError, validate_bundle_files

from am_runtime.bundle import BundleInvalid, read_bundle, write_tree
from am_runtime.docker_ops import DockerError, DockerNotFound, DockerOps
from am_runtime.settings import Settings

log = structlog.get_logger()

BUILD_NAMESPACE = uuid.UUID("5f0c3b52-7d0e-4c1e-9a55-1f3c2b7c9e10")
LOG_TAIL_LINES = 200
MAX_LOG_BYTES = 1024 * 1024
MANIFEST_ACCEPT = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)
_NO_WHEEL = re.compile(
    r"(?:Could not find a version that satisfies the requirement|"
    r"No matching distribution found for)\s+([A-Za-z0-9_.\-\[\]]+)"
)


class BuildFailure(Exception):
    """A build step failed; the message becomes the build's `error`."""


class BuildLog:
    """Full log capped at 1 MB, plus an always-current tail of the last 200 lines."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.size = 0
        self.truncated = False
        self.tail: collections.deque[str] = collections.deque(maxlen=LOG_TAIL_LINES)

    def add(self, text: str) -> None:
        for line in text.splitlines():
            self.tail.append(line)
            encoded = len(line.encode()) + 1
            if self.size + encoded <= MAX_LOG_BYTES:
                self.parts.append(line)
                self.size += encoded
            elif not self.truncated:
                self.truncated = True

    def text(self) -> str:
        body = "\n".join(self.parts)
        if self.truncated:
            body += "\n[log truncated at 1 MB; see log_tail for the end]"
        return body + "\n" if body else ""

    def tail_text(self) -> str:
        return "\n".join(self.tail)


def build_id_for(version_id: uuid.UUID) -> str:
    return str(uuid.uuid5(BUILD_NAMESPACE, str(version_id)))


def render_dockerfile(
    template: str, *, base_image: str, slug: str, version: str, module: str
) -> str:
    return (
        template.replace("{{AM_AGENT_BASE_IMAGE}}", base_image)
        .replace("{{slug}}", slug)
        .replace("{{version}}", version)
        .replace("{{entrypoint_module}}", module)
    )


def tar_directory(path: Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for item in sorted(path.rglob("*")):
            tar.add(item, arcname=str(item.relative_to(path)), recursive=False)
    return buf.getvalue()


def _repository_path(prefix: str, slug: str) -> str:
    """`localhost:5001/agents` + `echo` → `agents/echo` (the registry's repository name)."""
    _, _, path = prefix.partition("/")
    return f"{path}/{slug}" if path else slug


class _Record:
    def __init__(self, status: BuildStatus, body: dict[str, Any]) -> None:
        self.status = status
        self.body = body  # the BuildCreate request (slug, version, bundle path, module)
        self.log = BuildLog()


class BuildService:
    def __init__(
        self,
        settings: Settings,
        ops: DockerOps,
        http_factory: Callable[[], httpx.Client] | None = None,
    ) -> None:
        self.settings = settings
        self.ops = ops
        self.http_factory = http_factory or (lambda: httpx.Client(timeout=30.0))
        self.records: dict[str, _Record] = {}
        self.queue: asyncio.Queue[str] | None = None
        self.builds_dir = settings.data_dir / "builds"
        self.ctx_root = settings.data_dir / "build-ctx"

    # --- persistence ---------------------------------------------------------

    def _save(self, rec: _Record) -> None:
        self.builds_dir.mkdir(parents=True, exist_ok=True)
        data = {"status": rec.status.model_dump(mode="json"), "request": rec.body}
        path = self.builds_dir / f"{rec.status.build_id}.json"
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(path)

    def _save_log(self, rec: _Record) -> None:
        self.builds_dir.mkdir(parents=True, exist_ok=True)
        (self.builds_dir / f"{rec.status.build_id}.log").write_text(rec.log.text())

    def load(self) -> list[str]:
        """Load persisted builds. Returns ids to (re)queue, oldest first."""
        pending: list[tuple[float, str]] = []
        if not self.builds_dir.is_dir():
            return []
        for path in self.builds_dir.glob("*.json"):
            try:
                data = json.loads(path.read_text())
                status = BuildStatus.model_validate(data["status"])
                body = dict(data["request"])
            except (OSError, ValueError, KeyError) as exc:
                log.warning("build.load_failed", path=str(path), error=str(exc))
                continue
            rec = _Record(status, body)
            log_path = self.builds_dir / f"{status.build_id}.log"
            if log_path.exists():
                rec.log.add(log_path.read_text())
            if status.state in (BuildState.queued, BuildState.building):
                rec.status = status.model_copy(
                    update={"state": BuildState.queued, "started_at": None, "error": None}
                )
                rec.log.add("runtime restarted: build queued again")
                pending.append((path.stat().st_mtime, status.build_id))
            self.records[status.build_id] = rec
        return [bid for _, bid in sorted(pending)]

    # --- API -----------------------------------------------------------------

    def _bundle_file(self, rel: str) -> Path:
        root = self.settings.data_dir.resolve()
        path = (root / rel).resolve()
        if root not in path.parents or not path.is_file():
            raise ApiError(422, "BUNDLE_INVALID", f"bundle file not found: {rel}")
        return path

    async def submit(self, body: BuildCreate) -> BuildAccepted:
        build_id = build_id_for(body.version_id)
        existing = self.records.get(build_id)
        if existing is not None:
            return BuildAccepted(build_id=build_id, state=existing.status.state)
        self._bundle_file(body.bundle_path)
        rec = _Record(
            BuildStatus(build_id=build_id, version_id=body.version_id, state=BuildState.queued),
            body.model_dump(mode="json"),
        )
        self.records[build_id] = rec
        self._save(rec)
        self._enqueue(build_id)
        log.info("build.queued", build_id=build_id, slug=body.agent_slug, version=body.version)
        return BuildAccepted(build_id=build_id, state=BuildState.queued)

    def _enqueue(self, build_id: str) -> None:
        if self.queue is None:
            self.queue = asyncio.Queue()
        self.queue.put_nowait(build_id)

    def get(self, build_id: str) -> BuildStatus:
        rec = self.records.get(build_id)
        if rec is None:
            raise ApiError(404, "NOT_FOUND", "Build not found")
        return rec.status.model_copy(update={"log_tail": rec.log.tail_text()})

    def full_log(self, build_id: str) -> str:
        rec = self.records.get(build_id)
        if rec is None:
            raise ApiError(404, "NOT_FOUND", "Build not found")
        return rec.log.text()

    # --- worker --------------------------------------------------------------

    def start(self) -> None:
        """Requeue persisted unfinished builds (call once, inside the event loop)."""
        if self.queue is None:
            self.queue = asyncio.Queue()
        for build_id in self.load():
            self.queue.put_nowait(build_id)

    async def worker(self) -> None:
        if self.queue is None:
            self.queue = asyncio.Queue()
        while True:
            build_id = await self.queue.get()
            try:
                await self.run_one(build_id)
            except Exception:  # never let one build kill the worker
                log.exception("build.worker_error", build_id=build_id)
            finally:
                self.queue.task_done()

    async def run_one(self, build_id: str) -> None:
        rec = self.records[build_id]
        if rec.status.state is not BuildState.queued:
            return
        rec.status = rec.status.model_copy(
            update={"state": BuildState.building, "started_at": datetime.now(UTC)}
        )
        self._save(rec)
        try:
            image_ref, digest = await asyncio.to_thread(self._build_sync, rec)
        except BuildFailure as exc:
            rec.log.add(f"ERROR: {exc}")
            rec.status = rec.status.model_copy(
                update={
                    "state": BuildState.failed,
                    "error": str(exc),
                    "finished_at": datetime.now(UTC),
                }
            )
            log.warning("build.failed", build_id=build_id, error=str(exc))
        except Exception as exc:
            rec.log.add(f"ERROR: internal error: {exc}")
            rec.status = rec.status.model_copy(
                update={
                    "state": BuildState.failed,
                    "error": f"internal error: {exc}",
                    "finished_at": datetime.now(UTC),
                }
            )
            log.exception("build.crashed", build_id=build_id)
        else:
            rec.status = rec.status.model_copy(
                update={
                    "state": BuildState.succeeded,
                    "image_ref": image_ref,
                    "image_digest": digest,
                    "finished_at": datetime.now(UTC),
                }
            )
            log.info("build.succeeded", build_id=build_id, image_ref=image_ref)
        rec.status = rec.status.model_copy(update={"log_tail": rec.log.tail_text()})
        self._save_log(rec)
        self._save(rec)

    # --- the build itself (blocking; runs in a worker thread) ---------------

    def _build_sync(self, rec: _Record) -> tuple[str, str]:
        body = rec.body
        slug, version = body["agent_slug"], body["version"]
        ctx = self.ctx_root / rec.status.build_id
        shutil.rmtree(ctx, ignore_errors=True)
        try:
            self._prepare_context(rec, ctx)
            tag = f"{self.settings.push_prefix}/{slug}:{version}"
            self._docker_build(rec, ctx, tag)
            return self._push_and_resolve(rec, slug, version)
        finally:
            shutil.rmtree(ctx, ignore_errors=True)

    def _prepare_context(self, rec: _Record, ctx: Path) -> None:
        body = rec.body
        rec.log.add(f"build {rec.status.build_id}: {body['agent_slug']} {body['version']}")
        try:
            data = self._bundle_file(body["bundle_path"]).read_bytes()
        except ApiError as exc:
            raise BuildFailure(f"BUNDLE_INVALID: {exc.message}") from exc
        try:
            files = read_bundle(data)
            validate_bundle_files(files)
            write_tree(files, ctx / "app")
        except BundleInvalid as exc:
            raise BuildFailure(f"BUNDLE_INVALID: {exc}") from exc
        except ManifestError as exc:
            first = exc.errors[0]
            for e in exc.errors:
                rec.log.add(f"{e['path']}: {e['code']}: {e['message']}")
            raise BuildFailure(f"{first['code']}: {first['message']}") from exc
        rec.log.add(f"bundle extracted: {len(files)} files")

        wheels = ctx / "wheels"
        wheels.mkdir(parents=True)
        sources = sorted(self.settings.wheels_dir.glob("*.whl"))
        if not any(p.name.startswith("agentmkt_sdk-") for p in sources):
            raise BuildFailure(f"agentmkt_sdk wheel missing in {self.settings.wheels_dir}")
        for wheel in sources:
            shutil.copy2(wheel, wheels / wheel.name)
        rec.log.add(f"platform wheels: {', '.join(p.name for p in sources)}")

        template = self.settings.build_template_path.read_text()
        (ctx / "Dockerfile").write_text(
            render_dockerfile(
                template,
                base_image=self.settings.agent_base_image,
                slug=body["agent_slug"],
                version=body["version"],
                module=body["entrypoint_module"],
            )
        )

    def _docker_build(self, rec: _Record, ctx: Path, tag: str) -> None:
        deadline = time.monotonic() + self.settings.build_timeout_s
        context = tar_directory(ctx)
        rec.log.add(f"docker build -t {tag}")
        missing_wheel: str | None = None
        try:
            for chunk in self.ops.build(context, tag, self.settings.build_timeout_s):
                if "stream" in chunk:
                    text = str(chunk["stream"])
                    rec.log.add(text)
                    match = _NO_WHEEL.search(text)
                    if match and missing_wheel is None:
                        missing_wheel = match.group(1)
                if "error" in chunk:
                    rec.log.add(str(chunk["error"]))
                    if missing_wheel:
                        msg = (
                            f"dependency {missing_wheel} has no wheel; "
                            "agents may only depend on packages with wheels"
                        )
                        rec.log.add(msg)
                        raise BuildFailure(msg)
                    raise BuildFailure(str(chunk["error"]).strip().splitlines()[-1])
                if time.monotonic() > deadline:
                    raise BuildFailure(f"build timed out after {self.settings.build_timeout_s} s")
        except (DockerError, DockerNotFound) as exc:
            if time.monotonic() > deadline:
                raise BuildFailure(
                    f"build timed out after {self.settings.build_timeout_s} s"
                ) from exc
            raise BuildFailure(f"docker build failed: {exc}") from exc

    def _push_and_resolve(self, rec: _Record, slug: str, version: str) -> tuple[str, str]:
        repository = f"{self.settings.push_prefix}/{slug}"
        rec.log.add(f"docker push {repository}:{version}")
        try:
            for chunk in self.ops.push(repository, version):
                if "error" in chunk:
                    raise BuildFailure(f"push failed: {chunk['error']}")
                if "status" in chunk and "id" not in chunk:
                    rec.log.add(str(chunk["status"]))
        except (DockerError, DockerNotFound) as exc:
            raise BuildFailure(f"push failed: {exc}") from exc

        url = (
            f"{self.settings.registry_url.rstrip('/')}/v2/"
            f"{_repository_path(self.settings.push_prefix, slug)}/manifests/{version}"
        )
        try:
            with self.http_factory() as client:
                resp = client.head(url, headers={"Accept": MANIFEST_ACCEPT})
        except httpx.HTTPError as exc:
            raise BuildFailure(f"registry unreachable at {url}: {exc}") from exc
        digest = resp.headers.get("Docker-Content-Digest")
        if resp.status_code != 200 or not digest:
            raise BuildFailure(f"registry did not return a digest for {url} ({resp.status_code})")
        image_ref = f"{self.settings.registry_prefix}/{slug}@{digest}"
        rec.log.add(f"pushed: {image_ref}")
        return image_ref, digest
