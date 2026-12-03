# am-contracts

Owner: **VK/SP/NG**. Shared Pydantic wire models and the tool-catalog loader (file-level ownership, see docs/plan/02 §3).

Spec: see `docs/plan/` (start with README.md).

## Implementation decisions

- VK modules: `common.py` (enums, `ErrorEnvelope`, `Page[T]`), `control_public.py` (every
  `/api/v1` body of 04 §1–§2 for P1 and P2), `control_internal.py` (04 §3), `policy.py` (05 §7.1).
- `InputRequest.schema` is declared as `schema_` with the alias `schema` (pydantic reserves the
  name); it is serialised as `schema`. `UsageSummary.from` is `from_` with the alias `from`.
- Agent event types are plain strings in `AgentEventIn`, so control-api can reject a bad event
  per item (`rejected[]`) instead of failing the whole batch.

## NG modules (P1-NG-00)

- `runtime.py`, `llm.py`, `events.py`, `scenario.py` (docs/plan/06 §1–2, 07 §4, §6).
- `events.py` uses `common.RunState`, `AttemptOutcome` and `InputRequestKind` (VK). `EVENT_PAYLOAD_MODELS[type]` validates one payload; `RunEventAdapter` validates a whole stored event. Agent payloads forbid unknown keys; platform payloads ignore them.
- `LlmRule` lives in `llm.py` (the gateway's per-run rules body) and is reused by `scenario.py`.
- `scenario.policy` is `am_contracts.policy.Policy` (VK).
- `progress.percent` defaults to `null` when omitted (control-api's event check also accepts that).

### P2-NG-00 (Phase 2 contract additions)

- `scenario.py` already carries every Phase 2 field: `policy` (the shared `Policy` model),
  `knowledge_documents`, the `human.answers` `kind`/`tool` matchers and the sandbox `forbidden`
  flag. No change was needed.
- `CertificationReport` (VK, `control_public.py`) uses the `certification_reports` column names plus
  `trials` for owners, as agreed; the certification worker consumes `agentmkt_testkit`'s
  `evaluate_scenario` (`Evaluation.passed`, `forbidden_effect`, `failures`).

## SP modules (P1-SP-00)

- **P1-SP-00** added `sdk_api.py`, `broker_internal.py`, `tools.py` (incl. `load_tool_catalog`)
  and `demo_saas.py` (SP's file-level ownership per 02 §3).
- `sdk_api.py` includes the full P1–P3 `/sdk/v1` surface (knowledge search and agent delegation
  are modelled now even though they execute from P2/P3), since 02 §3 asks for "every `/sdk/v1`
  model" and the plan does not say to defer them.
- `HumanRequestCreate.schema_` uses a pydantic alias (`schema`) because `schema` collides with
  `BaseModel.schema()`/reserved namespace conventions; `populate_by_name=True` lets code
  construct it either way, and `model_dump(by_alias=True)` produces the wire shape `schema`.
- `ToolDescriptor`/`ToolCatalog` validate eagerly on load: every `input_schema`/`output_schema`
  must be a valid JSON Schema (Draft 2020-12), no tool may declare an `idempotency_key`
  property (reserved for the SDK/MCP layer, 05 §10.3), and a `monetary_fact` must appear in
  `facts`. This fails fast in CI rather than at run time in the broker.
- `jsonschema` ships no inline type stubs and `types-jsonschema` is not in the root dev group
  (owned by VK); the single import in `tools.py` is `# type: ignore[import-untyped]` rather than
  touching root `pyproject.toml`.
