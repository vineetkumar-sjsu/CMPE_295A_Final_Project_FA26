"""Deterministic agent bundles (docs/plan/07 §2)."""

import gzip
import hashlib
import io
import tarfile
from pathlib import Path

MAX_COMPRESSED = 10 * 1024 * 1024
MAX_UNCOMPRESSED = 50 * 1024 * 1024
MAX_FILES = 2000
TOP_FILES = ("agent.yaml", "pyproject.toml", "README.md")
TOP_DIRS = ("src", "scenarios")
EXCLUDED_DIRS = frozenset({"__pycache__", ".venv", ".git", "tests", "dist"})


class BundleError(Exception):
    """The project cannot be packaged (missing files or over a limit)."""


def _included(rel: Path) -> bool:
    parts = rel.parts
    if any(p.startswith(".") for p in parts):
        return False
    if any(p in EXCLUDED_DIRS for p in parts[:-1]):
        return False
    return rel.suffix != ".pyc"


def collect_files(project: Path) -> dict[str, bytes]:
    """Bundle-relative path → contents for every file that goes into the bundle (sorted)."""
    project = Path(project).resolve()
    if not (project / "agent.yaml").is_file():
        raise BundleError(f"{project / 'agent.yaml'} not found")
    files: dict[str, bytes] = {}
    for name in TOP_FILES:
        path = project / name
        if path.is_file():
            files[name] = path.read_bytes()
    for top in TOP_DIRS:
        root = project / top
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            rel = path.relative_to(project)
            if not _included(rel):
                continue
            if path.is_symlink():
                raise BundleError(f"{rel.as_posix()}: symbolic links are not allowed")
            if path.is_file():
                files[rel.as_posix()] = path.read_bytes()
    if len(files) > MAX_FILES:
        raise BundleError(f"the bundle has {len(files)} files; the limit is {MAX_FILES}")
    total = sum(len(v) for v in files.values())
    if total > MAX_UNCOMPRESSED:
        raise BundleError(f"the bundle is {total} bytes uncompressed; the limit is 50 MB")
    return dict(sorted(files.items()))


def _mode(project: Path, rel: str) -> int:
    return 0o755 if (project / rel).stat().st_mode & 0o111 else 0o644


def build_bundle(project: Path) -> bytes:
    """A `.tar.gz` of the project: sorted entries, mtime 0, uid/gid 0, mode 0644/0755.

    The same content always produces the same bytes (and sha256).
    """
    project = Path(project).resolve()
    files = collect_files(project)
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for rel, data in files.items():
            info = tarfile.TarInfo(rel)
            info.size = len(data)
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mode = _mode(project, rel)
            tar.addfile(info, io.BytesIO(data))
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", mtime=0, filename="") as gz:
        gz.write(raw.getvalue())
    data = out.getvalue()
    if len(data) > MAX_COMPRESSED:
        raise BundleError(f"the bundle is {len(data)} bytes compressed; the limit is 10 MB")
    return data


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
