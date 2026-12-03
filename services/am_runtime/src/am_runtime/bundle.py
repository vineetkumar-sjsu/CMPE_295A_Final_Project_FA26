"""Safe bundle extraction for builds (control-api's publish rules, docs/plan/07 §2)."""

import io
import tarfile
from pathlib import Path

MAX_COMPRESSED = 10 * 1024 * 1024
MAX_UNCOMPRESSED = 50 * 1024 * 1024
MAX_ENTRIES = 2000


class BundleInvalid(Exception):
    """The bundle breaks a structure, size or path rule."""


def read_bundle(data: bytes) -> dict[str, bytes]:
    """Return `{relative path: content}` for every regular file, enforcing every safety rule.

    Rejected: absolute paths, `..` segments, symlinks and hard links, device files and FIFOs,
    more than 2000 entries, > 10 MB compressed or > 50 MB uncompressed.
    """
    if len(data) > MAX_COMPRESSED:
        raise BundleInvalid("bundle exceeds 10 MB compressed")
    try:
        tar = tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise BundleInvalid("not a gzip-compressed tar archive") from exc
    files: dict[str, bytes] = {}
    total = 0
    with tar:
        try:
            members = tar.getmembers()
        except (tarfile.TarError, OSError, EOFError) as exc:
            raise BundleInvalid("corrupt archive") from exc
        if len(members) > MAX_ENTRIES:
            raise BundleInvalid(f"more than {MAX_ENTRIES} entries")
        for member in members:
            name = member.name
            if name.startswith(("/", "\\")) or (len(name) > 1 and name[1] == ":"):
                raise BundleInvalid(f"absolute path: {name}")
            parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".")]
            if ".." in parts:
                raise BundleInvalid(f"path traversal: {name}")
            if member.issym() or member.islnk():
                raise BundleInvalid(f"link not allowed: {name}")
            if member.isdev() or member.isfifo() or member.ischr() or member.isblk():
                raise BundleInvalid(f"device file not allowed: {name}")
            if member.isdir():
                continue
            if not member.isfile():
                raise BundleInvalid(f"unsupported entry type: {name}")
            total += member.size
            if total > MAX_UNCOMPRESSED:
                raise BundleInvalid("bundle exceeds 50 MB uncompressed")
            fobj = tar.extractfile(member)
            files["/".join(parts)] = fobj.read() if fobj else b""
    if "agent.yaml" not in files:
        raise BundleInvalid("agent.yaml missing at the bundle root")
    return files


def write_tree(files: dict[str, bytes], dest: Path) -> None:
    """Write files under `dest` (0644 files, 0755 directories). Paths were checked by
    `read_bundle`; the resolved-path check is a second line of defence."""
    root = dest.resolve()
    root.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        target = (root / rel).resolve()
        if root not in target.parents:
            raise BundleInvalid(f"path escapes the build context: {rel}")
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
        target.write_bytes(content)
        target.chmod(0o644)
