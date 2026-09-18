"""Agent manifest parsing, validation and capability derivation (docs/plan/07 §1, contract I-13)."""

from am_manifest.bundle import validate_bundle_files
from am_manifest.errors import ManifestError
from am_manifest.models import Manifest, Permissions, Pricing, ReadyToUse, Resources
from am_manifest.schema_utils import apply_schema_defaults, is_valid_schema
from am_manifest.validate import (
    derive_capabilities,
    manifest_json_schema,
    parse_manifest,
    tool_phases,
    validate_manifest,
)

__version__ = "0.1.0"

__all__ = [
    "Manifest",
    "ManifestError",
    "Permissions",
    "Pricing",
    "ReadyToUse",
    "Resources",
    "apply_schema_defaults",
    "derive_capabilities",
    "is_valid_schema",
    "manifest_json_schema",
    "parse_manifest",
    "tool_phases",
    "validate_bundle_files",
    "validate_manifest",
]
