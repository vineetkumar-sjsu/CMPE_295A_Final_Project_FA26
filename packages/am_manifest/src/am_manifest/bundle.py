"""Bundle build-configuration rules (docs/plan/06 §1.1 step 1).

No developer code may run while the platform builds an agent image. The image template builds
the agent wheel with the platform's pinned hatchling and `--no-build-isolation`, so the only way
developer code could run is through the bundle's own build configuration. These rules close it.
"""

import tomllib
from collections.abc import Mapping
from typing import Any

from am_manifest.errors import ManifestError, error

CODE = "BUILD_CONFIG_NOT_ALLOWED"
ALLOWED_REQUIRES = (["hatchling"], ["hatchling==1.33.0"])
BUILD_BACKEND = "hatchling.build"
FORBIDDEN_FILES = ("setup.py", "setup.cfg")


def _table(data: Any, *keys: str) -> Any:
    for key in keys:
        if not isinstance(data, Mapping):
            return None
        data = data.get(key)
    return data


def validate_bundle_files(files: Mapping[str, bytes]) -> None:
    """Check the bundle's build configuration. Raises `ManifestError` (`BUILD_CONFIG_NOT_ALLOWED`).

    `files` maps bundle-relative paths to contents (at least `pyproject.toml`).
    """
    errors: list[dict[str, Any]] = []
    for name in FORBIDDEN_FILES:
        if name in files:
            errors.append(error(name, CODE, f"{name} is not allowed; use pyproject.toml only"))

    raw = files.get("pyproject.toml")
    if raw is None:
        errors.append(error("pyproject.toml", CODE, "pyproject.toml is missing"))
        raise ManifestError(errors)
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        errors.append(error("pyproject.toml", CODE, f"pyproject.toml is not valid TOML: {exc}"))
        raise ManifestError(errors) from exc

    requires = _table(data, "build-system", "requires")
    if requires not in ALLOWED_REQUIRES:
        errors.append(
            error(
                "pyproject.toml/build-system/requires",
                CODE,
                'build-system.requires must be exactly ["hatchling"] or ["hatchling==1.33.0"]',
            )
        )
    if _table(data, "build-system", "build-backend") != BUILD_BACKEND:
        errors.append(
            error(
                "pyproject.toml/build-system/build-backend",
                CODE,
                f'build-system.build-backend must be "{BUILD_BACKEND}"',
            )
        )
    if _table(data, "build-system", "backend-path") is not None:
        errors.append(
            error("pyproject.toml/build-system/backend-path", CODE, "backend-path is not allowed")
        )

    hatch = _table(data, "tool", "hatch")
    for keys in (("build", "hooks"), ("metadata", "hooks")):
        if _table(hatch, *keys) is not None:
            errors.append(
                error(
                    "pyproject.toml/tool/hatch/" + "/".join(keys),
                    CODE,
                    f"[tool.hatch.{'.'.join(keys)}] is not allowed (build hooks run code)",
                )
            )
    targets = _table(hatch, "build", "targets")
    if isinstance(targets, Mapping):
        for target, conf in targets.items():
            base = f"pyproject.toml/tool/hatch/build/targets/{target}"
            if _table(conf, "hooks") is not None:
                errors.append(
                    error(
                        f"{base}/hooks",
                        CODE,
                        f"[tool.hatch.build.targets.{target}.hooks] is not allowed",
                    )
                )
            if target == "custom":
                errors.append(error(base, CODE, "custom build targets are not allowed"))
    source = _table(hatch, "version", "source")
    if source not in (None, "regex"):
        errors.append(
            error(
                "pyproject.toml/tool/hatch/version/source",
                CODE,
                f"version source '{source}' is not allowed; set [project] version",
            )
        )
    if errors:
        raise ManifestError(errors)
