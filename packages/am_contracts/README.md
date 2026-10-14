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

