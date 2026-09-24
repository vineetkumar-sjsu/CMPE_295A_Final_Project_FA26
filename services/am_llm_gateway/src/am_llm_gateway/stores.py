"""File-backed state under `AM_DATA_DIR/llm-gateway` (docs/plan/06 §2.5, §2.6)."""

import asyncio
import json
import os
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from am_contracts.llm import LlmRule

RULES_TTL_S = 24 * 3600


def atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def current_month(now: datetime | None = None) -> str:
    return (now or datetime.now(UTC)).strftime("%Y-%m")


class BudgetStore:
    """Monthly spend in `spend-YYYY-MM.json` (`{"spent_micros": n}`), updated atomically."""

    def __init__(self, directory: Path, budget_micros: int) -> None:
        self.directory = directory
        self.budget_micros = budget_micros
        self._lock = asyncio.Lock()

    def _path(self, month: str) -> Path:
        return self.directory / f"spend-{month}.json"

    def spent(self, month: str | None = None) -> int:
        path = self._path(month or current_month())
        try:
            return int(json.loads(path.read_text(encoding="utf-8")).get("spent_micros", 0))
        except (FileNotFoundError, ValueError, AttributeError):
            return 0

    def exceeded(self) -> bool:
        return self.spent() >= self.budget_micros

    async def add(self, micros: int) -> None:
        if micros <= 0:
            return
        async with self._lock:
            month = current_month()
            atomic_write_json(self._path(month), {"spent_micros": self.spent(month) + micros})


class RunRulesStore:
    """Per-run mock rules in `mock-rules/<run_id>.json`, expiring 24 h after the last use.

    The file's modification time is the "last use"; reading the rules touches it.
    """

    def __init__(self, directory: Path, ttl_s: float = RULES_TTL_S) -> None:
        self.directory = directory
        self.ttl_s = ttl_s

    def _path(self, run_id: UUID) -> Path:
        return self.directory / f"{run_id}.json"

    def put(self, run_id: UUID, rules: list[LlmRule]) -> None:
        self.purge_expired()
        atomic_write_json(
            self._path(run_id),
            {
                "rules": [
                    r.model_dump(mode="json", by_alias=True, exclude_unset=True) for r in rules
                ]
            },
        )

    def get(self, run_id: UUID) -> list[LlmRule] | None:
        path = self._path(run_id)
        try:
            age = time.time() - path.stat().st_mtime
        except FileNotFoundError:
            return None
        if age > self.ttl_s:
            path.unlink(missing_ok=True)
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return None
        os.utime(path)
        return [LlmRule.model_validate(r) for r in data.get("rules", [])]

    def purge_expired(self) -> int:
        if not self.directory.is_dir():
            return 0
        removed = 0
        cutoff = time.time() - self.ttl_s
        for path in self.directory.glob("*.json"):
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink(missing_ok=True)
                    removed += 1
            except FileNotFoundError:
                continue
        return removed
