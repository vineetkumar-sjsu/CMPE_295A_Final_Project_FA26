"""Sandbox for local tests: the `demo_saas_core` interface (docs/plan/06 §3.6).

`load_workspace_class()` / `load_tax_module()` return SP's `demo_saas_core` implementations once
they exist and fall back to the stand-in in this package until then.
"""

import importlib
from types import ModuleType

from agentmkt_testkit.sandbox import datasets, tax
from agentmkt_testkit.sandbox.workspace import ToolError, Workspace


def load_workspace_class() -> type:
    """`demo_saas_core.Workspace` if available, else the local stand-in."""
    try:
        core = importlib.import_module("demo_saas_core")
    except ImportError:
        core = None
    if core is not None and hasattr(core, "Workspace"):
        cls: type = core.Workspace
        return cls
    return Workspace  # WORKAROUND(pre-P1-SP-02): demo_saas_core has no Workspace yet


def load_tax_module() -> ModuleType:
    """`demo_saas_core.tax` if available, else the local stand-in."""
    try:
        return importlib.import_module("demo_saas_core.tax")
    except ImportError:
        return tax  # WORKAROUND(pre-P1-SP-02): demo_saas_core has no tax module yet


__all__ = [
    "ToolError",
    "Workspace",
    "datasets",
    "load_tax_module",
    "load_workspace_class",
    "tax",
]
