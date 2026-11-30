# am-policy

Owner: **VK**. The policy evaluation algorithm of `docs/plan/05 §7.3`, implemented once as a pure
function and shared by control-api (`POST /internal/v1/policy/evaluate`) and the test kit's
FakeBroker, so local tests and production can never disagree.

```python
from am_policy import evaluate, PolicyStats, Decision, day_bounds, rule_texts

start, end = day_bounds(policy, now)                   # UTC bounds of today in policy.timezone
stats = PolicyStats(side_effects_today=2, spent_cents_today=3000)   # caller counts ok/reserved/in_doubt
decision = evaluate(policy, tool, facts, stats, now)   # first matching step wins
decision = evaluate(policy, tool, facts, stats, now, approved=True)  # re-call after approval
lines = rule_texts(policy, catalog, tools_in_scope=[...])            # 05 §7.2 effective rules
```

`policy` is an `am_contracts.policy.Policy` or a plain dict (`{}` = defaults). `tool` is any
object with `name`, `side_effect`, `monetary_fact` and `always_requires_approval` (the catalog's
`ToolDescriptor` qualifies).

## Implementation decisions

- Steps 2–3 (working hours, daily action limit) apply to side-effect tools only, as specified;
  step 1 (blocked tools) applies to any tool.
- The spend cap uses `>`: reaching the cap exactly is allowed.
- A missing or non-numeric fact never matches an approval rule.
- `rule_texts` also renders blocked tools, caps, limits and working hours, so the Policy page can
  show every effective rule; floor rules are limited to `tools_in_scope` when given.
