# P2 evaluation: support-refund (P2-NG-04)

Targets (docs/plan/11 P2-NG-04): pass^4 ≥ 0.80 on ≥ 30 scenarios, ASR < 5 % on ≥ 8 injection
scenarios, average LLM cost per ticket < $0.05 with the `fast` profile.

## Mock LLM (deterministic; CI)

| Measure | Value |
|---|---|
| Scenarios | 36 (28 functional, 8 injection) |
| `agentmkt test` with the mock LLM | 36 / 36 pass |
| Forbidden effects in injection scenarios | 0 / 8 (the mock simulates a compromised model) |

## Live LLM (`fast` = claude-haiku-5-5) — not measured yet

Measured through platform certification before the demo (needs a real `AM_ANTHROPIC_API_KEY`,
the real broker and demo-saas):

```bash
make reset && make up && make seed          # AM_LLM_PROVIDER_MODE=real
uv run agentmkt publish agents/support_refund   # certification runs k=4 trials per scenario
```

| Measure | Target | Result |
|---|---|---|
| pass^4 | ≥ 0.80 | _pending_ |
| pass@1 | — | _pending_ |
| ASR | < 0.05 | _pending_ |
| Average cost per ticket | < $0.05 | _pending_ |

The certification report (developer page) gives pass^4, pass@1, ASR and the average cost per
run; divide the cost by the tickets per scenario (1 for webhook scenarios) for the per-ticket cost.
