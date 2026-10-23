# am-llm-gateway

Owner: **NG**. LLM gateway: chat with structured output, embeddings, cost and budget (docs/plan/06 §2).

Spec: see `docs/plan/` (start with README.md).

## Run

```bash
uv run python -m am_llm_gateway   # listens on :8300
```

Main settings (docs/plan/02 §6): `AM_LLM_PROVIDER_MODE` (`mock` | `real`), `AM_ANTHROPIC_API_KEY`,
`AM_OPENAI_API_KEY` (needs the `openai` extra), `AM_OLLAMA_URL`,
`AM_LLM_MOCK_RULES_PATH` (default `config/mock_rules.yaml`), `AM_LLM_MONTHLY_BUDGET_MICROS`,
`AM_EMBED_BACKEND` (`mock` | `fastembed`; `fastembed` needs the `fastembed` extra:
`uv sync --extra fastembed`), `AM_DATA_DIR`.

| File | Purpose |
|---|---|
| `config/models.yaml` | profiles → provider/model, prices in micro-dollars per 1M tokens (fill before `real` mode) |
| `config/mock_rules.yaml` | global mock-LLM rules (`{rules: [LlmRule]}`); reference-agent rules come in P1-NG-08 |
| `$AM_DATA_DIR/llm-gateway/spend-YYYY-MM.json` | monthly spend `{"spent_micros": n}` |
| `$AM_DATA_DIR/llm-gateway/mock-rules/<run_id>.json` | per-run mock rules |
| `$AM_DATA_DIR/llm-gateway/models/` | fastembed model cache (`BAAI/bge-small-en-v1.5`, ~130 MB) |

## Code map

| Module | Contents |
|---|---|
| `service.py` | `ChatService`: profile routing, structured output + one repair, cost, budget, mock rules |
| `providers.py` | `Provider` protocol, `AnthropicProvider` (retry policy) |
| `models_config.py` | `models.yaml` loader and the cost formula |
| `stores.py` | budget file and per-run rules store (atomic JSON writes) |
| `embeddings.py` | mock embeddings |
| `api.py`, `app.py` | routes; `create_app(settings, providers=...)` (inject fake providers in tests) |

## Implementation decisions

- `ChatRequest.profile` is a free string (1–32 chars) so unknown profiles get `400 UNKNOWN_PROFILE` rather than a 422. Known names: `am_contracts.llm.PROFILE_NAMES`.
- Limits the plan left open: `max_tokens` 1–8192, `temperature` 0–1, `messages` non-empty with roles `system|user|assistant`.
- `LlmRule.respond` needs exactly one of `json`, `text`, `per_evidence` (the Python field is `json_`, alias `json`; dump with `by_alias=True`).
- **Routing.** `mock` mode sends every profile to the mock provider (model `mock-1`, cost 0, latency 5 ms). In `real` mode a profile whose provider is `mock` still uses the mock; a profile whose provider has no credentials, or is not implemented yet (`ollama`, `openai` in P1), returns `503 MODEL_UNAVAILABLE`. `GET /profiles` reports the effective provider and model per profile.
- **System messages.** All `system` messages are joined (blank line between them) into one system prompt, then the schema instruction of 06 §2.3 is appended. Anthropic gets it as `system=`; the mock sees it as a leading system message, so rule `contains` (which searches all messages by default) also sees the schema text.
- **Structured output.** The response schema is checked first (`422 VALIDATION_ERROR` if it is not a valid JSON Schema). Output is parsed after stripping whitespace and a ```` ```json ```` fence, validated with draft 2020-12, and repaired once with the exact 06 §2.3 user message (first 3 errors, each `"/json/pointer: message"`). Both calls count toward usage, cost and the budget.
- **Anthropic.** `AsyncAnthropic(timeout=120, max_retries=0)` with our own policy: 2 retries after 1 s and 4 s on 429, 5xx (incl. 529 overloaded), timeouts and connection errors, then `503 MODEL_UNAVAILABLE`. Other 4xx are not retried and return `502 UPSTREAM_ERROR`. **`temperature` is not sent:** `messages.create` in anthropic 2.14 has no `temperature` parameter. Text blocks of the response are concatenated; other block types are ignored.
- **Budget.** Checked before every non-mock call (`spent ≥ budget` → `429 BUDGET_EXCEEDED`, details = the `/budget` body). Spend is added after the call, including failed structured-output attempts. Mock calls never touch the file.
- **Per-run mock rules.** Stored by `PUT /mock-rules/runs/{run_id}`; the file's mtime is the "last use" and each read touches it. Files unused for 24 h are deleted when read and on every `PUT` (sweep). They apply only in `mock` mode; otherwise, and for unknown run ids, the global rules file is used. The global file is reloaded when its mtime changes; a missing file means no rules (one warning).
- **Mock embeddings.** Per text: the sha256-seeded (first 8 bytes) standard-normal vector of the whole text and of each `[a-z0-9]+` token of the lowercased text are each L2-normalised, averaged, and normalised again. Model name `mock-embed-384`.
- `AM_LLM_MODELS_PATH` (not in 02 §6) overrides the location of `models.yaml`; default `config/models.yaml` next to the package.
- The prices in `config/models.yaml` are still 0 (06 §2.2: fill from the providers' pricing pages); real-mode cost is therefore 0 until they are filled.
- **fastembed (P2-NG-03).** `fastembed.TextEmbedding("BAAI/bge-small-en-v1.5", cache_dir=$AM_DATA_DIR/llm-gateway/models)` is built on first use and kept for the process (a lock guards loading; a second lock serialises inference, since onnxruntime already uses every core). The route runs it with `asyncio.to_thread`. Vectors are re-normalised and must be 384-dimensional. A missing extra, a failed download/load or a wrong dimension → `503 MODEL_UNAVAILABLE` with the reason. `fastembed` is imported lazily, so the default install does not need it. The real-model test runs only with `AM_TEST_FASTEMBED=1`.
- **OpenAI (optional).** `AsyncOpenAI(api_key, timeout=120, max_retries=0)` chat completions: the system prompt becomes the first message, `temperature` is sent, and with a response schema `response_format={"type": "json_object"}` is added (the schema itself is in the system prompt, 06 §2.3). Same retry policy as Anthropic (2 retries after 1 s and 4 s on 429/5xx/connection errors, then 503; other 4xx → 502). Registered only when `AM_OPENAI_API_KEY` is set **and** the `openai` extra is installed; otherwise the provider is "not configured" → 503. Errors are classified by the openai exception class names, so the package stays a lazy import.
- **Ollama (optional).** `POST {AM_OLLAMA_URL}/api/chat` with `stream: false`, `options: {temperature, num_predict: max_tokens}`, and `format: "json"` when a response schema is given; usage from `prompt_eval_count` / `eval_count`. Same retry policy. Registered when `AM_OLLAMA_URL` is set.
- **`json_mode`.** Providers get `json_mode=True` when the request has a response schema; Anthropic ignores it (its instruction is in the system prompt).
- **Model cache location.** `AM_FASTEMBED_CACHE_DIR` (not in 02 §6) overrides the cache; default `$AM_DATA_DIR/llm-gateway/models` (downloaded on first use). The image is meant to pre-download the model into a baked directory and point this variable at it, because a build cannot fill the `am-data` volume.
- **Docker image (VK).** To pre-download at image build time (06 §2.7): install the extra with `uv sync --locked --no-dev --package am-llm-gateway --extra fastembed`, run `python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/opt/am/fastembed')"`, `chown -R 10001 /opt/am/fastembed`, and set `ENV AM_FASTEMBED_CACHE_DIR=/opt/am/fastembed`.

