# am-llm-gateway

Owner: **NG**. LLM gateway: chat with structured output, embeddings, cost and budget.

Spec: see `docs/plan/` (start with README.md).

## Run

```bash
uv run python -m am_llm_gateway   # listens on :8300
```

## Implementation decisions

- **P1-NG-00 skeleton:** every `/internal/v1` route of 06 §2.1 is declared with its `am_contracts.llm` models, guarded by the internal token, and returns `501 NOT_IMPLEMENTED` until P1-NG-07.
- `ChatRequest.profile` is a free string (1–32 chars) so unknown profiles get `400 UNKNOWN_PROFILE` rather than a 422. Known names: `am_contracts.llm.PROFILE_NAMES`.
- Limits the plan left open: `max_tokens` 1–8192, `temperature` 0–1 (Anthropic's range), `messages` non-empty with roles `system|user|assistant`.
- `LlmRule.respond` needs exactly one of `json`, `text`, `per_evidence` (the Python field is `json_`, alias `json`; dump with `by_alias=True`).
