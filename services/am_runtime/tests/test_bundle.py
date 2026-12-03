"""Safe bundle extraction (docs/plan/07 §2)."""

import io
import tarfile
from pathlib import Path

import pytest
from am_runtime.bundle import MAX_ENTRIES, BundleInvalid, read_bundle, write_tree


def tgz(entries: list[tarfile.TarInfo], data: dict[str, bytes] | None = None) -> bytes:
    data = data or {}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for info in entries:
            payload = data.get(info.name, b"")
            if info.isfile():
                info.size = len(payload)
            tar.addfile(info, io.BytesIO(payload) if info.isfile() else None)
    return buf.getvalue()


def file(name: str) -> tarfile.TarInfo:
    return tarfile.TarInfo(name)


def special(name: str, kind: bytes, link: str = "") -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.type = kind
    info.linkname = link
    return info


def test_reads_regular_files_and_normalises_paths() -> None:
    d = tarfile.TarInfo("src")
    d.type = tarfile.DIRTYPE
    data = tgz(
        [file("agent.yaml"), d, file("./src/x.py")], {"agent.yaml": b"a", "./src/x.py": b"x"}
    )
    assert read_bundle(data) == {"agent.yaml": b"a", "src/x.py": b"x"}


@pytest.mark.parametrize(
    ("entry", "reason"),
    [
        (file("/etc/passwd"), "absolute path"),
        (file("C:/x"), "absolute path"),
        (file("a/../../x"), "path traversal"),
        (special("l", tarfile.SYMTYPE, "/etc/passwd"), "link not allowed"),
        (special("h", tarfile.LNKTYPE, "agent.yaml"), "link not allowed"),
        (special("dev", tarfile.CHRTYPE), "device file"),
        (special("fifo", tarfile.FIFOTYPE), "device file"),
    ],
)
def test_unsafe_entries_are_rejected(entry: tarfile.TarInfo, reason: str) -> None:
    with pytest.raises(BundleInvalid, match=reason):
        read_bundle(tgz([file("agent.yaml"), entry]))


def test_limits() -> None:
    with pytest.raises(BundleInvalid, match="10 MB"):
        read_bundle(b"x" * (10 * 1024 * 1024 + 1))
    with pytest.raises(BundleInvalid, match="entries"):
        read_bundle(tgz([file(f"f{i}") for i in range(MAX_ENTRIES + 1)]))
    big = {"agent.yaml": b"a", "big": b"\0" * (50 * 1024 * 1024 + 1)}
    with pytest.raises(BundleInvalid, match="50 MB"):
        read_bundle(tgz([file("agent.yaml"), file("big")], big))
    with pytest.raises(BundleInvalid, match=r"agent\.yaml missing"):
        read_bundle(tgz([file("other")]))
    with pytest.raises(BundleInvalid, match="gzip"):
        read_bundle(b"junk")


def test_write_tree(tmp_path: Path) -> None:
    write_tree({"a/b.txt": b"hi", "c": b""}, tmp_path / "out")
    target = tmp_path / "out" / "a" / "b.txt"
    assert target.read_bytes() == b"hi"
    assert target.stat().st_mode & 0o777 == 0o644
    with pytest.raises(BundleInvalid):
        write_tree({"../escape": b""}, tmp_path / "out2")
