"""Deterministic agent bundle packaging (docs/plan/07 §2), used by `make seed` and e2e tests.

The CLI's `agentmkt package` (NG) is the developer-facing tool; this script mirrors its rules so
platform scripts do not depend on the CLI. Owner: VK.
"""

import gzip
import io
import tarfile
from pathlib import Path

INCLUDE_TOP = {"agent.yaml", "pyproject.toml", "README.md"}
INCLUDE_DIRS = {"src", "scenarios"}
EXCLUDE_PARTS = {"__pycache__", ".venv", ".git", "tests", "dist"}


def _included(rel: Path) -> bool:
    parts = rel.parts
    if any(p in EXCLUDE_PARTS or p.startswith(".") for p in parts) or rel.suffix == ".pyc":
        return False
    if len(parts) == 1:
        return parts[0] in INCLUDE_TOP
    return parts[0] in INCLUDE_DIRS


def package(project: Path) -> bytes:
    files = sorted(
        p for p in project.rglob("*") if p.is_file() and _included(p.relative_to(project))
    )
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for path in files:
            data = path.read_bytes()
            info = tarfile.TarInfo(path.relative_to(project).as_posix())
            info.size, info.mtime, info.uid, info.gid = len(data), 0, 0, 0
            info.uname = info.gname = ""
            info.mode = 0o755 if path.stat().st_mode & 0o111 else 0o644
            tar.addfile(info, io.BytesIO(data))
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", mtime=0) as gz:
        gz.write(raw.getvalue())
    return out.getvalue()
