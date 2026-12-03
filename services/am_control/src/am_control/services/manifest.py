"""Manifest parsing/validation for publishing (contract I-13, `am_manifest`, owner NG).

When `am_manifest` provides the I-13 functions they are used as-is. Until P1-NG-01 lands, a small
built-in validator applies the documented defaults (docs/plan/07 §1.1) and the checks control-api
itself relies on (docs/plan/10 P1-VK-04: "use a test double").  # WORKAROUND(pre-P1-NG-01)
"""

import copy
import re
from typing import Any

import yaml

from am_control.services.catalog_tools import Catalog

LLM_PROFILES = ("fast", "smart", "local", "mock")
CATEGORIES = ("support", "pricing", "finance", "marketing", "analytics", "operations", "other")
DEFAULT_RESOURCES = {
    "cpu": 0.5,
    "memory_mb": 512,
    "active_timeout_s": 600,
    "max_input_wait_s": 86400,
}


class ManifestInvalid(Exception):
    def __init__(self, errors: list[dict[str, Any]]):
        super().__init__("manifest invalid")
        self.errors = errors


def _am_manifest() -> Any | None:
    try:
        import am_manifest
    except ImportError:  # pragma: no cover
        return None
    if all(
        hasattr(am_manifest, n)
        for n in ("parse_manifest", "validate_manifest", "derive_capabilities")
    ):
        return am_manifest
    return None


def parse_and_validate(
    text: str,
    catalog: Catalog,
    *,
    bundle_files: set[str],
    platform_phase: int,
    file_contents: dict[str, bytes] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Returns (normalized manifest dict, capabilities). Raises ManifestInvalid."""
    lib = _am_manifest()
    if lib is not None:
        try:
            raw = lib.parse_manifest(text)
            manifest = lib.validate_manifest(
                raw, catalog.raw, bundle_files=bundle_files, platform_phase=platform_phase
            )
            if file_contents is not None and hasattr(lib, "validate_bundle_files"):
                lib.validate_bundle_files(file_contents)
        except lib.ManifestError as exc:
            raise ManifestInvalid(list(exc.errors)) from exc
        caps = list(lib.derive_capabilities(manifest))
        data = (
            manifest.model_dump(mode="json") if hasattr(manifest, "model_dump") else dict(manifest)
        )
        return data, caps
    return _fallback(text, catalog, bundle_files=bundle_files, platform_phase=platform_phase)


def derive_capabilities(manifest: dict[str, Any]) -> list[str]:
    perms = manifest.get("permissions") or {}
    caps: set[str] = set()
    caps.update(f"llm:{p}" for p in perms.get("llm_profiles") or [])
    caps.update(f"tool:{t}" for t in perms.get("tools") or [])
    if perms.get("input"):
        caps.add("input:ask")
    if perms.get("knowledge"):
        caps.add("knowledge:search")
    caps.update(f"agents:start:{s}" for s in perms.get("start_agents") or [])
    return sorted(caps)


def _fallback(
    text: str, catalog: Catalog, *, bundle_files: set[str], platform_phase: int
) -> tuple[dict[str, Any], list[str]]:
    errors: list[dict[str, Any]] = []

    def err(path: str, code: str, message: str) -> None:
        errors.append({"path": path, "code": code, "message": message})

    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ManifestInvalid([{"path": "", "code": "MANIFEST_YAML", "message": str(exc)}]) from exc
    if not isinstance(raw, dict):
        raise ManifestInvalid(
            [{"path": "", "code": "MANIFEST_YAML", "message": "manifest must be a mapping"}]
        )
    m = copy.deepcopy(raw)
    if m.get("schema_version") != 1:
        err("/schema_version", "UNSUPPORTED_SCHEMA_VERSION", "schema_version must be 1")
    for key in (
        "slug",
        "name",
        "version",
        "summary",
        "description",
        "category",
        "entrypoint_module",
        "modes",
    ):
        if key not in m:
            err(f"/{key}", "MANIFEST_SCHEMA", f"'{key}' is a required property")
    slug = m.get("slug")
    if slug is not None and not (
        isinstance(slug, str) and re.fullmatch(r"[a-z][a-z0-9-]{2,62}", slug)
    ):
        err("/slug", "MANIFEST_SCHEMA", "slug must match ^[a-z][a-z0-9-]{2,62}$")
    version = m.get("version")
    if version is not None and not (
        isinstance(version, str) and re.fullmatch(r"\d+\.\d+\.\d+", version)
    ):
        err("/version", "MANIFEST_SCHEMA", "version must be MAJOR.MINOR.PATCH")
    if m.get("category") is not None and m.get("category") not in CATEGORIES:
        err("/category", "MANIFEST_SCHEMA", "unknown category")
    modes = m.get("modes") or []
    if (
        not isinstance(modes, list)
        or not modes
        or any(x not in ("ready_to_use", "configurable") for x in modes)
    ):
        err("/modes", "MANIFEST_SCHEMA", "modes must be a non-empty subset of the delivery modes")
        modes = []
    m.setdefault("triggers", ["manual"])
    perms = m.setdefault("permissions", {}) or {}
    m["permissions"] = perms
    perms.setdefault("llm_profiles", [])
    perms.setdefault("tools", [])
    perms.setdefault("input", False)
    perms.setdefault("knowledge", False)
    perms.setdefault("start_agents", [])
    for i, p in enumerate(perms["llm_profiles"]):
        if p not in LLM_PROFILES:
            err(f"/permissions/llm_profiles/{i}", "UNKNOWN_LLM_PROFILE", f"unknown profile {p}")
    for i, t in enumerate(perms["tools"]):
        tool = catalog.get(t) if catalog.tools else None
        if catalog.tools and tool is None:
            err(f"/permissions/tools/{i}", "UNKNOWN_TOOL", f"unknown tool {t}")
        elif tool is not None and tool.phase > platform_phase:
            err(f"/permissions/tools/{i}", "TOOL_NOT_AVAILABLE", f"{t} needs phase {tool.phase}")
    m.setdefault(
        "configuration_schema", {"type": "object", "additionalProperties": False, "properties": {}}
    )
    has_rtu = "ready_to_use" in m and m["ready_to_use"] is not None
    if ("ready_to_use" in modes) != has_rtu:
        err(
            "/ready_to_use",
            "MODE_SECTION_MISMATCH",
            "ready_to_use section must be present iff ready_to_use is a mode",
        )
    if not has_rtu:
        m["ready_to_use"] = None
    else:
        m["ready_to_use"].setdefault("defaults", {})
    m.setdefault("sandbox_dataset", "default")
    m.setdefault("input_schema", None)
    m.setdefault("result_schema", None)
    m["resources"] = {**DEFAULT_RESOURCES, **(m.get("resources") or {})}
    m.setdefault("default_policy", None)
    m.setdefault("pricing", {"model": "free", "price_cents": 0})
    m.setdefault("estimated_minutes_saved_per_run", 5)
    m.setdefault("internal", False)
    entry = m.get("entrypoint_module")
    if entry and f"src/{entry}/__main__.py" not in bundle_files:
        err("/entrypoint_module", "ENTRYPOINT_MISSING", f"src/{entry}/__main__.py not in bundle")
    if errors:
        raise ManifestInvalid(sorted(errors, key=lambda e: e["path"])[:50])
    return m, derive_capabilities(m)
