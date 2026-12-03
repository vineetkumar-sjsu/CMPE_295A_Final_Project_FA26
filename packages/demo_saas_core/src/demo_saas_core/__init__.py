"""Pure-Python sandbox business domain (helpdesk, Stripe subset, market data) and tax tables.

Contract I-12 (docs/plan/06 §3.6).
"""

from . import datasets, tax
from .workspace import ToolError, Workspace

__version__ = "0.1.0"

__all__ = ["ToolError", "Workspace", "datasets", "tax"]
