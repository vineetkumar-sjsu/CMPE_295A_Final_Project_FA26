# am-llm-rules

Owner: **NG**. Deterministic mock-LLM rule engine shared by llm-gateway and the test kit (docs/plan/06 §2.5).

Spec: see `docs/plan/` (start with README.md).

## API

```python
from am_llm_rules import (
    LlmRuleEngine,
    MockCompletion,
    find_evidence,
    load_rules_file,
    minimal_instance,
    mock_usage,
)

engine = LlmRuleEngine(rules)  # list[LlmRule | dict]
out = engine.complete(messages, response_schema)  # MockCompletion(content, parsed, rule)
in_tokens, out_tokens = mock_usage(messages, out.content)
rules = load_rules_file("config/mock_rules.yaml")  # {rules: [...]}
```

Pure Python and deterministic; the only I/O is `load_rules_file`.

## Implementation decisions

- **Searched text.** All message contents joined with `\n` (system messages included), or only
  the last `user` message when `last_user_only: true` (no user message → empty text).
- **Matching.** `schema_title` compares `response_schema["title"]` (no schema → no match);
  `contains` is case-insensitive and needs every string; `regex` uses `re.search` on the
  searched text (case-sensitive unless the pattern says otherwise).
- **Responses.** With a `response_schema`, `content` is the JSON text of the value and `parsed`
  the value; without one, `parsed` is `None`. A `json` string value without a schema is
  returned as plain text. A `text` response is returned verbatim; with a schema, `parsed` is
  its JSON parse or `None` (the gateway then validates and repairs as usual).
- **`per_evidence`.** Evidence blocks are found with the 06 §2.5 regex (the closing marker must
  repeat the same boundary). `{ref}` is substituted in every string of `item` and of override
  `set` values; overrides apply in order and match `when.contains` case-insensitively against the
  block body. The result is `{array_field: [items]}`.
- **`minimal_instance`.** Resolves local `$ref`s (`#/...`, JSON-pointer escapes), takes `const`,
  then `enum[0]`, then the first non-null `anyOf`/`oneOf` option, merges `allOf`; for type lists
  it uses the first non-null type. `exclusiveMinimum` → that value + 1. Unknown or recursive
  schemas yield `None` (depth-limited, never loops).
- **Rule order.** First match wins; no match → minimal instance (schema) or `"mock response"`.
