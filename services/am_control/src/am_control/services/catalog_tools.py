"""Tool catalog access for control-api (catalog file owned by SP: contracts/tools/tool-catalog.yaml).

Uses `am_contracts.tools.load_tool_catalog` when it exists. Until SP's P1-SP-00 lands this module
reads the YAML itself (format: docs/plan/05 §6.1).  # WORKAROUND(pre-P1-SP-00)
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import structlog
import yaml

log = structlog.get_logger()


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    risk: str
    side_effect: bool
    phase: int = 1
    connector: str = ""
    monetary_fact: str | None = None
    facts: tuple[str, ...] = ()
    always_requires_approval: bool = False
    approval_title: str | None = None
    consequence: str | None = None
    input_schema: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Connector:
    name: str
    title: str
    live_backend: bool = False
    local: bool = False


@dataclass(frozen=True)
class Catalog:
    tools: dict[str, Tool]
    connectors: dict[str, Connector]
    raw: Any = None  # the am_contracts ToolCatalog when available (passed to am_manifest)

    def get(self, name: str) -> Tool | None:
        return self.tools.get(name)


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _tool_from(obj: Any) -> Tool:
    name = str(_get(obj, "name"))
    return Tool(
        name=name,
        title=str(_get(obj, "title", name)),
        description=str(_get(obj, "description", "")),
        risk=str(_get(obj, "risk", "low")),
        side_effect=bool(_get(obj, "side_effect", False)),
        phase=int(_get(obj, "phase", 1) or 1),
        connector=name.split(".", 1)[0],
        monetary_fact=_get(obj, "monetary_fact"),
        facts=tuple(_get(obj, "facts", None) or ()),
        always_requires_approval=bool(_get(obj, "always_requires_approval", False)),
        approval_title=_get(obj, "approval_title"),
        consequence=_get(obj, "consequence"),
        input_schema=dict(_get(obj, "input_schema", None) or {}),
    )


def _from_any(raw: Any) -> Catalog:
    tools_raw = _get(raw, "tools", []) or []
    if isinstance(tools_raw, dict):
        tools_raw = list(tools_raw.values())
    connectors_raw = _get(raw, "connectors", {}) or {}
    connectors = {}
    for cname, c in dict(connectors_raw).items():
        connectors[cname] = Connector(
            name=cname,
            title=str(_get(c, "title", cname)),
            live_backend=bool(_get(c, "live_backend", False)),
            local=bool(_get(c, "local", False)),
        )
    tools = {t.name: t for t in (_tool_from(x) for x in tools_raw)}
    return Catalog(tools=tools, connectors=connectors, raw=raw)


def load_catalog(path: str) -> Catalog:
    try:
        from am_contracts.tools import load_tool_catalog  # type: ignore[import-not-found]
    except ImportError:
        load_tool_catalog = None
    p = Path(path)
    if not p.exists():
        log.warning("tool_catalog.missing", path=path)
        return Catalog(tools={}, connectors={})
    if load_tool_catalog is not None:
        return _from_any(load_tool_catalog(p))
    return _from_any(yaml.safe_load(p.read_text()) or {})
