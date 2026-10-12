"""Safe bundle inspection (docs/plan/04 §2.3 publish steps 1-2, 07 §2 limits)."""

import io
import tarfile
from dataclasses import dataclass

from am_common.errors import ApiError

MAX_COMPRESSED = 10 * 1024 * 1024
MAX_UNCOMPRESSED = 50 * 1024 * 1024
MAX_ENTRIES = 2000


@dataclass
class BundleContents:
    files: dict[str, bytes]  # path -> content (regular files only)

    @property
    def paths(self) -> set[str]:
        return set(self.files)


def _bad(reason: str) -> ApiError:
    return ApiError(422, "BUNDLE_INVALID", f"Bundle rejected: {reason}", {"reason": reason})


def inspect_bundle(data: bytes) -> BundleContents:
    if len(data) > MAX_COMPRESSED:
        raise ApiError(413, "PAYLOAD_TOO_LARGE", "Bundle exceeds 10 MB")
    try:
        tar = tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise _bad("not a gzip-compressed tar archive") from exc
    files: dict[str, bytes] = {}
    total = 0
    with tar:
        try:
            members = tar.getmembers()
        except (tarfile.TarError, OSError, EOFError) as exc:
            raise _bad("corrupt archive") from exc
        if len(members) > MAX_ENTRIES:
            raise _bad(f"more than {MAX_ENTRIES} entries")
        for member in members:
            name = member.name
            if name.startswith("/") or name.startswith("\\") or (len(name) > 1 and name[1] == ":"):
                raise _bad(f"absolute path: {name}")
            parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".")]
            if ".." in parts:
                raise _bad(f"path traversal: {name}")
            if member.issym() or member.islnk():
                raise _bad(f"link not allowed: {name}")
            if member.isdev() or member.isfifo() or member.ischr() or member.isblk():
                raise _bad(f"device file not allowed: {name}")
            if member.isdir():
                continue
            if not member.isfile():
                raise _bad(f"unsupported entry type: {name}")
            total += member.size
            if total > MAX_UNCOMPRESSED:
                raise _bad("uncompressed size exceeds 50 MB")
            fobj = tar.extractfile(member)
            files["/".join(parts)] = fobj.read() if fobj else b""
    if "agent.yaml" not in files:
        raise _bad("agent.yaml missing at the bundle root")
    return BundleContents(files=files)
