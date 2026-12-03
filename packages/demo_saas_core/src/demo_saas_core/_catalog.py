"""Locate and cache the tool catalog (docs/plan/05 §6) for argument validation."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from am_contracts.tools import ToolCatalog, load_tool_catalog

_REL = Path("contracts") / "tools" / "tool-catalog.yaml"


def find_catalog_path() -> Path:
    """`AM_TOOL_CATALOG_PATH` if set, else the first `contracts/tools/tool-catalog.yaml` found
    walking up from the current directory, then from this file (repository checkout)."""
    env = os.environ.get("AM_TOOL_CATALOG_PATH")
    if env and Path(env).is_file():
        return Path(env)
    for start in (Path.cwd(), Path(__file__).resolve()):
        for parent in (start, *start.parents):
            candidate = parent / _REL
            if candidate.is_file():
                return candidate
    raise FileNotFoundError(
        "tool catalog not found: set AM_TOOL_CATALOG_PATH or run inside the repository"
    )


@lru_cache(maxsize=4)
def _load(path: str) -> ToolCatalog:
    return load_tool_catalog(path)


def get_catalog(path: str | Path | None = None) -> ToolCatalog:
    return _load(str(path or find_catalog_path()))
