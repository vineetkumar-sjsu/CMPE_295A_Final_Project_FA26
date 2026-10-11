# echo (internal test fixture)

Owner: NG. Spec: docs/plan/07 §7.1. Published by the admin (`internal: true`), never listed.

| `input.behaviour` | Attempt 1 | Later attempts |
|---|---|---|
| `ok` (default) | result `{message, attempt}` | same |
| `ask` | asks `echo-ask` (approve/reject); result adds `choice` | same |
| `exception` | raises `ValueError` → `failed AGENT_ERROR` | same |
| `crash` | `os._exit(3)` (no result) | `ok` |
| `oom` | allocates memory until the container is OOM-killed | `ok` |
| `hang` | stops heartbeating and sleeps 600 s | `ok` |
| `sleep` | sleeps `sleep_s` seconds with a progress event each second | same |
| `llm` | one mock chat; result adds `llm` (the reply) | same |
| `tool` | `helpdesk.list_tickets`; result adds `tickets` (count) | same |
| `fail_retryable` | `AgentError("TEMP", retryable=True)` | `ok` |

Local scenarios cover every behaviour except `oom` and `hang`, which need the platform's
container limits and heartbeat monitor (`tests/e2e`).
