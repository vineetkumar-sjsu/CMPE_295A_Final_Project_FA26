# am-manifest

Owner: **NG**. Agent manifest parsing, validation and capability derivation (docs/plan/07 §1).

Spec: see `docs/plan/` (start with README.md).

## Implementation decisions

## API (contract I-13)

```python
from am_manifest import (
    parse_manifest,
    validate_manifest,
    derive_capabilities,
    validate_bundle_files,
    Manifest,
    ManifestError,
)

raw = parse_manifest(text)  # MANIFEST_YAML
m = validate_manifest(raw, catalog, bundle_files=paths, known_agents=slugs, platform_phase=1)
caps = derive_capabilities(m)  # sorted, unique
validate_bundle_files(files)  # BUILD_CONFIG_NOT_ALLOWED
m.model_dump(mode="json")  # the normalised manifest (every default applied)
```

Also exported: `apply_schema_defaults(schema, value)`, `is_valid_schema(schema)`,
`manifest_json_schema()`, `tool_phases(catalog)`.

## Implementation decisions

- **Structure vs semantics.** The JSON Schema (`agent-manifest.schema.json`, packaged copy of
  `contracts/schemas/`, kept identical by a test) gives `MANIFEST_SCHEMA` errors. Every rule with
  its own code in 07 §1.3 is checked in code, and the schema deliberately leaves those values open
  (e.g. `llm_profiles` items are any string, so an unknown profile is `UNKNOWN_LLM_PROFILE`, not
  `MANIFEST_SCHEMA`). Schema errors on `/schema_version` are folded into
  `UNSUPPORTED_SCHEMA_VERSION`.
- **Error paths** are JSON pointers. `required` and `additionalProperties` errors point at the
  missing or unknown key itself (e.g. `/summary`, `/bogus`). Bundle-rule errors use the file path
  (`pyproject.toml/build-system/requires`, `setup.py`). Errors are sorted by path, then code, and
  capped at 50.
- **`catalog`** is duck-typed until `am_contracts.tools.ToolCatalog` (SP) exists: any object or
  mapping with `tools` (a list of descriptors with `name` and `phase`, or a `{name: descriptor}`
  mapping). `None` skips `UNKNOWN_TOOL`/`TOOL_NOT_AVAILABLE`; control-api passes `None` while the
  catalog file is missing.
- **`platform_phase`** is an extra keyword argument (an addition to I-13; it does not change the
  existing parameters). When omitted it is read from `AM_PLATFORM_PHASE`, default 1.
- **`READY_DEFAULTS_INVALID`** validates `ready_to_use.defaults` after filling in the
  configuration schema's property `default`s (recursively through nested objects). It is skipped
  when the configuration schema itself is invalid.
- **`SECRET_IN_CONFIGURATION`** walks the whole configuration schema (properties, items,
  `$defs`, combinators) and reports each matching property name or `format: password`.
- **`POLICY_INVALID`** validates `default_policy` with `am_contracts.policy.Policy` (VK) and then
  checks that every `approval_rules[].tool` and `blocked_tools[]` entry is in
  `permissions.tools`.
- **Bundle rules** follow 06 §1.1 step 1, plus three more ways a build could run developer code:
  `build-system.backend-path`, a `[tool.hatch.build.targets.custom]` target, and a
  `[tool.hatch.version]` source other than `regex` (the `code` source executes a file).
  `setup.py`/`setup.cfg` are rejected at the bundle root (the build runs `pip wheel` there).
- `Manifest` models are frozen; `default_policy` keeps the developer's object as written.
