# agentmkt-sdk

Owner: **NG**. The agent SDK. Runtime dependencies are deliberately limited to httpx and pydantic.

Spec: docs/plan/07 §3 (SDK), 05 §3 (the broker API it calls).

## Usage

```python
from pydantic import BaseModel

from agentmkt import Agent, RunContext


class Config(BaseModel):
    message: str = "hello"


agent = Agent(config_model=Config)


@agent.run
async def run(ctx: RunContext) -> dict:
    ctx.events.progress(50, "working")
    answer = await ctx.human.ask(
        "echo-ask", title="Continue?", prompt="OK?", choices=["approve", "reject"]
    )
    return {"message": ctx.config.message, "choice": answer["choice"]}


if __name__ == "__main__":
    agent.serve()
```

`python -m <module> --self-check` prints `{"sdk": "<version>", "protocol": "v1"}`.

## Modules

| Module | Contents |
|---|---|
| `agent.py` | `Agent`, `RunContext`, the lifecycle of 07 §3.2 (handshake, heartbeat, outcome mapping, exit codes) |
| `transport.py` | `BrokerClient`: retries, 25 s outage budget, error mapping (07 §3.3) |
| `clients.py` | `llm`, `tools` (approval wait), `human`, `events` (buffered), `actions.once`, `knowledge`, `agents`, `mcp` |
| `models.py` | `RunInfo`, `ChatResult`, `Passage`, `Preview` and its blocks, `choices_schema` |
| `errors.py` | the exception classes and the run error code each one posts |
| `untrusted.py`, `redact.py` | evidence markers and redaction (07 §3.5–3.6) |

## Implementation decisions

- **No `am_contracts` dependency.** The SDK may depend only on httpx and pydantic (07 §3), so
  it builds request bodies from the field lists in 05 §3 and reads responses leniently.
- **Handshake `agent_slug`** is read from the run token's `agt` claim (decoded without
  verification; the broker verifies the token). `Agent()` has no slug parameter in 07 §3.1.
- **Run error codes for SDK exceptions not listed in 07 §3.2:** `ToolError` → `TOOL_ERROR`,
  `NeedsConnection` → `NEEDS_CONNECTION`, `StructuredOutputInvalid` →
  `STRUCTURED_OUTPUT_INVALID`, `OutcomeUnknown` → `OUTCOME_UNKNOWN`; all non-retryable. Broker
  errors with no specific class raise `BrokerError` (an `AgentError` carrying the broker's code).
- **429 `BUDGET_EXCEEDED`** is not retried (the monthly budget will not recover within the
  outage budget); every other 429 is retried per 07 §3.3.
- **Outage budget:** measured from the first failure of one logical call; when it reaches 25 s
  the call raises `BrokerUnavailable`. `MODEL_UNAVAILABLE` is retried at most twice and then
  re-raised as `ModelUnavailable`.
- **Heartbeat** failures other than cancellation are printed to stderr and retried on the next
  tick (the platform detects a lost attempt by itself). `RUN_CANCELLED`/`ATTEMPT_SUPERSEDED` on a
  heartbeat cancel the run like `cancel_requested`.
- **Cancellation** (heartbeat, SIGTERM, or `Cancelled` from any call) posts `failed
  RUN_CANCELLED`. A run function that catches `Exception` cannot swallow `Cancelled`.
- **Unhandled exceptions** post `AGENT_ERROR` with the redacted message; the redacted traceback
  goes to stderr and into one `log` event (`fields.traceback`, last 4000 chars).
- **Events:** buffer of 1000; on overflow the oldest are dropped and a single warning event is
  added per flush cycle. Flushing sends ≤ 200 events per request and keeps events buffered if
  the broker is unreachable. `log` fields are redacted with `redact_value` (strings inside also go
  through `redact_text`); log messages are truncated to 4000 chars and progress messages to 500.
  `metric`, `artifact` and invalid levels raise `ValueError` for out-of-range values.
- **`actions.once` claim token:** one random token per process (= per attempt), sent as
  `X-Claim-Token`, so a retried claim from the same attempt stays `claimed` and a new attempt
  sees `in_doubt`.
- **`human.ask`:** key regex and the reserved `policy:` prefix are checked locally (`ValueError`);
  `expired` raises `InputTimeout`, `cancelled` raises `Cancelled`.
- **`evidence()`** also requires `ref` and `source` to match `^[A-Za-z0-9_.:\-]{1,64}$` and the
  boundary to be 16 hex chars, so a marker can always be parsed by the gateway's regex.
- **Phone redaction** masks 10–15 digit numbers (optional `+`, separators allowed) and keeps the
  last 4 digits.
- `Agent.transport` and `Agent.broker_options` are test seams (inject an httpx transport and a
  virtual clock); production code never sets them.
