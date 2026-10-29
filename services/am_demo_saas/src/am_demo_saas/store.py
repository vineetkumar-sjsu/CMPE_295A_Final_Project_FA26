"""Workspace store: lazy loading, per-workspace locks and atomic JSON persistence (06 §3.4).

Each workspace lives at `<data_dir>/demo-saas/<workspace_id>.json`, rewritten after every
mutation (temp file + rename). An `asyncio.Lock` per workspace serialises mutations, so
concurrent tool calls on one workspace never interleave.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from am_common.errors import ApiError
from demo_saas_core import Workspace

_ID_RE = re.compile(r"^ws_[0-9a-f]{16}$")


def _not_found(workspace_id: str) -> ApiError:
    return ApiError(
        404, "WORKSPACE_NOT_FOUND", "Workspace not found", {"workspace_id": workspace_id}
    )


class WorkspaceStore:
    def __init__(self, data_dir: str | Path) -> None:
        self.root = Path(data_dir) / "demo-saas"
        self._cache: dict[str, Workspace] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    # --- paths and locks ------------------------------------------------------------------

    def _path(self, workspace_id: str) -> Path:
        # Workspace ids come from URLs: only accept the canonical shape, so no path tricks.
        if not _ID_RE.match(workspace_id):
            raise _not_found(workspace_id)
        return self.root / f"{workspace_id}.json"

    def lock(self, workspace_id: str) -> asyncio.Lock:
        return self._locks.setdefault(workspace_id, asyncio.Lock())

    # --- load and save --------------------------------------------------------------------

    def _load(self, workspace_id: str) -> Workspace:
        ws = self._cache.get(workspace_id)
        if ws is not None:
            return ws
        path = self._path(workspace_id)
        if not path.exists():
            raise _not_found(workspace_id)
        ws = Workspace.from_state(json.loads(path.read_text()))
        self._cache[workspace_id] = ws
        return ws

    def _save(self, ws: Workspace) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        path = self._path(ws.workspace_id)
        tmp = path.with_suffix(f".json.tmp-{os.getpid()}")
        tmp.write_text(json.dumps(ws.state(), separators=(",", ":")))
        tmp.replace(path)
        self._cache[ws.workspace_id] = ws

    # --- operations -----------------------------------------------------------------------

    def exists(self, workspace_id: str) -> bool:
        try:
            return workspace_id in self._cache or self._path(workspace_id).exists()
        except ApiError:
            return False

    async def create(self, ws: Workspace) -> str:
        async with self.lock(ws.workspace_id):
            self._save(ws)
        return ws.workspace_id

    async def read(self, workspace_id: str) -> Workspace:
        """The current workspace (callers must not mutate it; use `mutate`)."""
        async with self.lock(workspace_id):
            return self._load(workspace_id)

    async def replace(self, workspace_id: str, ws: Workspace) -> None:
        async with self.lock(workspace_id):
            self._load(workspace_id)  # 404 if it does not exist
            self._save(ws)

    @asynccontextmanager
    async def mutate(self, workspace_id: str) -> AsyncIterator[Workspace]:
        """Hold the workspace lock; the state is saved only if the block finishes cleanly.

        The block works on a copy, so a failing call (e.g. a ToolError raised half-way)
        leaves the stored state untouched.
        """
        async with self.lock(workspace_id):
            current = self._load(workspace_id)
            work = Workspace.from_state(current.state())
            yield work
            self._save(work)

    async def call(self, workspace_id: str, fn: Callable[[Workspace], Any]) -> Any:
        async with self.mutate(workspace_id) as ws:
            return fn(ws)

    async def delete(self, workspace_id: str) -> None:
        async with self.lock(workspace_id):
            path = self._path(workspace_id)
            if workspace_id not in self._cache and not path.exists():
                raise _not_found(workspace_id)
            self._cache.pop(workspace_id, None)
            path.unlink(missing_ok=True)
        self._locks.pop(workspace_id, None)
