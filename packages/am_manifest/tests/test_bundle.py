"""P1-NG-01: bundle build-configuration rules (docs/plan/06 §1.1 step 1)."""

import pytest
from am_manifest import ManifestError, validate_bundle_files

GOOD = b"""
[project]
name = "support-triage"
version = "0.1.0"
requires-python = ">=3.13,<3.14"
dependencies = []

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/support_triage"]
"""


def errors_for(files: dict[str, bytes]) -> list[tuple[str, str]]:
    with pytest.raises(ManifestError) as exc:
        validate_bundle_files(files)
    assert {e["code"] for e in exc.value.errors} == {"BUILD_CONFIG_NOT_ALLOWED"}
    return [(e["path"], e["message"]) for e in exc.value.errors]


def test_good_pyproject_passes() -> None:
    validate_bundle_files({"pyproject.toml": GOOD, "agent.yaml": b""})
    pinned = GOOD.replace(b'requires = ["hatchling"]', b'requires = ["hatchling==1.33.0"]')
    validate_bundle_files({"pyproject.toml": pinned})


def test_missing_or_broken_pyproject() -> None:
    assert errors_for({})[0][0] == "pyproject.toml"
    assert errors_for({"pyproject.toml": b"[project"})[0][0] == "pyproject.toml"
    assert errors_for({"pyproject.toml": b"\xff\xfe"})[0][0] == "pyproject.toml"


@pytest.mark.parametrize(
    "requires",
    [b'["setuptools"]', b'["hatchling", "hatch-vcs"]', b'["hatchling>=1"]', b'"hatchling"', b"[]"],
)
def test_build_requires_must_be_exactly_hatchling(requires: bytes) -> None:
    text = GOOD.replace(b'["hatchling"]', requires)
    assert [p for p, _ in errors_for({"pyproject.toml": text})] == [
        "pyproject.toml/build-system/requires"
    ]


def test_build_backend_must_be_hatchling() -> None:
    text = GOOD.replace(b'"hatchling.build"', b'"setuptools.build_meta"')
    assert [p for p, _ in errors_for({"pyproject.toml": text})] == [
        "pyproject.toml/build-system/build-backend"
    ]


def test_missing_build_system_is_rejected() -> None:
    text = b'[project]\nname = "x"\nversion = "0.1.0"\n'
    paths = [p for p, _ in errors_for({"pyproject.toml": text})]
    assert paths == [
        "pyproject.toml/build-system/build-backend",
        "pyproject.toml/build-system/requires",
    ]


@pytest.mark.parametrize(
    ("table", "path"),
    [
        (b"[tool.hatch.build.hooks.custom]\n", "pyproject.toml/tool/hatch/build/hooks"),
        (b"[tool.hatch.metadata.hooks.custom]\n", "pyproject.toml/tool/hatch/metadata/hooks"),
        (
            b"[tool.hatch.build.targets.wheel.hooks.custom]\n",
            "pyproject.toml/tool/hatch/build/targets/wheel/hooks",
        ),
        (
            b"[tool.hatch.build.targets.sdist.hooks.custom]\n",
            "pyproject.toml/tool/hatch/build/targets/sdist/hooks",
        ),
        (b"[tool.hatch.build.targets.custom]\n", "pyproject.toml/tool/hatch/build/targets/custom"),
        (b'[tool.hatch.version]\nsource = "code"\n', "pyproject.toml/tool/hatch/version/source"),
        (b"[build-system.x]\n", None),
    ],
)
def test_code_running_hatch_tables_are_rejected(table: bytes, path: str | None) -> None:
    text = GOOD + b"\n" + table
    if path is None:
        validate_bundle_files({"pyproject.toml": text})
        return
    assert path in [p for p, _ in errors_for({"pyproject.toml": text})]


def test_backend_path_is_rejected() -> None:
    text = GOOD.replace(
        b'build-backend = "hatchling.build"',
        b'build-backend = "hatchling.build"\nbackend-path = ["."]',
    )
    assert [p for p, _ in errors_for({"pyproject.toml": text})] == [
        "pyproject.toml/build-system/backend-path"
    ]


@pytest.mark.parametrize("name", ["setup.py", "setup.cfg"])
def test_setup_files_are_rejected(name: str) -> None:
    assert [p for p, _ in errors_for({"pyproject.toml": GOOD, name: b""})] == [name]
