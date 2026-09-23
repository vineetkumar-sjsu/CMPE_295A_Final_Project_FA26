"""Mock-LLM rules (docs/plan/06 §2.5).

Rules are evaluated in order and the first match wins. A rule's `respond` is one of:
- `json`: a fixed value;
- `text`: a fixed string;
- `per_evidence`: one item per evidence block in the searched text, with `{ref}` substituted and
  `overrides` applied when the block's body contains every `when.contains` string.

Without a match the engine returns a minimal instance of `response_schema`, or "mock response".
"""

import copy
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from am_contracts.llm import ChatMessage, LlmRule, PerEvidence

EVIDENCE_RE = re.compile(
    r"<<<EVIDENCE ref=(\S+) source=(\S+) boundary=([0-9a-f]{16})>>>(.*?)"
    r"<<<END EVIDENCE boundary=\3>>>",
    re.DOTALL,
)
FALLBACK_TEXT = "mock response"
_MAX_DEPTH = 32


@dataclass(frozen=True)
class Evidence:
    ref: str
    source: str
    boundary: str
    body: str


@dataclass(frozen=True)
class MockCompletion:
    content: str
    parsed: Any | None
    rule: str | None  # name of the matched rule; None for the fallback


def find_evidence(text: str) -> list[Evidence]:
    """Every evidence block (`agentmkt.untrusted.evidence` format) in `text`, in order."""
    return [
        Evidence(ref=m.group(1), source=m.group(2), boundary=m.group(3), body=m.group(4))
        for m in EVIDENCE_RE.finditer(text)
    ]


def _message(m: ChatMessage | Mapping[str, Any]) -> tuple[str, str]:
    if isinstance(m, ChatMessage):
        return m.role, m.content
    return str(m.get("role", "")), str(m.get("content", ""))


def mock_usage(
    messages: Sequence[ChatMessage | Mapping[str, Any]], content: str
) -> tuple[int, int]:
    """Mock token usage: `ceil(total_chars / 4)` in, `ceil(len(content) / 4)` out."""
    total = sum(len(_message(m)[1]) for m in messages)
    return math.ceil(total / 4), math.ceil(len(content) / 4)


# ---------------------------------------------------------------------------
# Minimal instance generator
# ---------------------------------------------------------------------------


def _resolve(schema: Any, root: Mapping[str, Any]) -> Any:
    hops = 0
    while isinstance(schema, Mapping) and isinstance(schema.get("$ref"), str) and hops < _MAX_DEPTH:
        ref: str = schema["$ref"]
        if not ref.startswith("#"):
            return {}
        target: Any = root
        for raw in ref[1:].split("/"):
            if not raw:
                continue
            part = raw.replace("~1", "/").replace("~0", "~")
            if not isinstance(target, Mapping) or part not in target:
                return {}
            target = target[part]
        schema = target
        hops += 1
    return schema


def _number(schema: Mapping[str, Any], integer: bool) -> int | float:
    minimum = schema.get("minimum")
    if not isinstance(minimum, int | float) or isinstance(minimum, bool):
        exclusive = schema.get("exclusiveMinimum")
        if isinstance(exclusive, int | float) and not isinstance(exclusive, bool):
            minimum = exclusive + 1
        else:
            minimum = 0
    return math.ceil(minimum) if integer else minimum


def _instance(schema: Any, root: Mapping[str, Any], depth: int) -> Any:
    if depth > _MAX_DEPTH:
        return None
    schema = _resolve(schema, root)
    if not isinstance(schema, Mapping):
        return None
    if "const" in schema:
        return copy.deepcopy(schema["const"])
    enum = schema.get("enum")
    if isinstance(enum, list) and enum:
        return copy.deepcopy(enum[0])
    for key in ("anyOf", "oneOf"):
        options = schema.get(key)
        if isinstance(options, list) and options:
            non_null = [o for o in options if _resolve(o, root) != {"type": "null"}]
            return _instance((non_null or options)[0], root, depth + 1)
    all_of = schema.get("allOf")
    if isinstance(all_of, list) and all_of:
        merged: dict[str, Any] = {k: v for k, v in schema.items() if k != "allOf"}
        for part in all_of:
            resolved = _resolve(part, root)
            if isinstance(resolved, Mapping):
                for k, v in resolved.items():
                    if k == "required" and isinstance(v, list):
                        merged["required"] = [*merged.get("required", []), *v]
                    elif k == "properties" and isinstance(v, Mapping):
                        merged["properties"] = {**merged.get("properties", {}), **v}
                    else:
                        merged.setdefault(k, v)
        return _instance(merged, root, depth + 1)

    typ = schema.get("type")
    if isinstance(typ, list):
        typ = next((t for t in typ if t != "null"), typ[0] if typ else None)
    if typ is None:
        if "properties" in schema or "required" in schema:
            typ = "object"
        elif "items" in schema:
            typ = "array"
    if typ == "object":
        props = schema.get("properties")
        props = props if isinstance(props, Mapping) else {}
        out: dict[str, Any] = {}
        for name in schema.get("required") or []:
            out[str(name)] = _instance(props.get(name, {}), root, depth + 1)
        return out
    if typ == "array":
        count = schema.get("minItems", 0)
        count = count if isinstance(count, int) and not isinstance(count, bool) else 0
        items = schema.get("items", {})
        return [_instance(items, root, depth + 1) for _ in range(count)]
    if typ == "string":
        min_len = schema.get("minLength", 0)
        text = "mock"
        if isinstance(min_len, int) and len(text) < min_len:
            text += "x" * (min_len - len(text))
        return text
    if typ in ("number", "integer"):
        return _number(schema, typ == "integer")
    if typ == "boolean":
        return False
    return None


def minimal_instance(schema: Mapping[str, Any]) -> Any:
    """A minimal value for `schema` (06 §2.5).

    object → required properties only; string → `enum[0]` or "mock" padded to `minLength`;
    number/integer → `minimum` or 0; boolean → false; array → `minItems` items.
    Local `$ref`s (`#/$defs/...`) are resolved.
    """
    return _instance(schema, schema, 0)


# ---------------------------------------------------------------------------
# Rule engine
# ---------------------------------------------------------------------------


def _substitute(value: Any, ref: str) -> Any:
    if isinstance(value, str):
        return value.replace("{ref}", ref)
    if isinstance(value, list):
        return [_substitute(v, ref) for v in value]
    if isinstance(value, dict):
        return {k: _substitute(v, ref) for k, v in value.items()}
    return value


def _per_evidence(spec: PerEvidence, searched: str) -> dict[str, Any]:
    items = []
    for block in find_evidence(searched):
        item = _substitute(copy.deepcopy(spec.item), block.ref)
        body = block.body.lower()
        for override in spec.overrides:
            if all(s.lower() in body for s in override.when.contains):
                item.update(_substitute(copy.deepcopy(override.set), block.ref))
        items.append(item)
    return {spec.array_field: items}


def _try_json(text: str) -> Any | None:
    try:
        return json.loads(text)
    except ValueError:
        return None


def _as_completion(
    value: Any, schema: Mapping[str, Any] | None, rule: str | None
) -> MockCompletion:
    content = json.dumps(value, ensure_ascii=False)
    return MockCompletion(content=content, parsed=value if schema is not None else None, rule=rule)


class LlmRuleEngine:
    """Evaluates rules against chat messages; deterministic and free of I/O."""

    def __init__(self, rules: Sequence[LlmRule | Mapping[str, Any]]) -> None:
        self.rules: list[LlmRule] = [
            r if isinstance(r, LlmRule) else LlmRule.model_validate(r) for r in rules
        ]
        self._regex = [re.compile(r.match.regex) if r.match.regex else None for r in self.rules]

    @staticmethod
    def _searched_text(messages: list[tuple[str, str]], last_user_only: bool) -> str:
        if last_user_only:
            for role, content in reversed(messages):
                if role == "user":
                    return content
            return ""
        return "\n".join(content for _, content in messages)

    def _match(
        self, index: int, messages: list[tuple[str, str]], schema: Mapping[str, Any] | None
    ) -> str | None:
        """The searched text when rule `index` matches, else None."""
        m = self.rules[index].match
        if m.schema_title is not None:
            title = schema.get("title") if schema is not None else None
            if title != m.schema_title:
                return None
        searched = self._searched_text(messages, m.last_user_only)
        lowered = searched.lower()
        if not all(s.lower() in lowered for s in m.contains):
            return None
        pattern = self._regex[index]
        if pattern is not None and not pattern.search(searched):
            return None
        return searched

    def complete(
        self,
        messages: Sequence[ChatMessage | Mapping[str, Any]],
        response_schema: Mapping[str, Any] | None = None,
    ) -> MockCompletion:
        msgs = [_message(m) for m in messages]
        for i, rule in enumerate(self.rules):
            searched = self._match(i, msgs, response_schema)
            if searched is None:
                continue
            respond = rule.respond
            if respond.per_evidence is not None:
                return _as_completion(
                    _per_evidence(respond.per_evidence, searched), response_schema, rule.name
                )
            if respond.text is not None:
                parsed = _try_json(respond.text) if response_schema is not None else None
                return MockCompletion(content=respond.text, parsed=parsed, rule=rule.name)
            value = copy.deepcopy(respond.json_)
            if response_schema is None and isinstance(value, str):
                return MockCompletion(content=value, parsed=None, rule=rule.name)
            return _as_completion(value, response_schema, rule.name)
        if response_schema is not None:
            return _as_completion(minimal_instance(response_schema), response_schema, None)
        return MockCompletion(content=FALLBACK_TEXT, parsed=None, rule=None)


def load_rules_file(path: str | Path) -> list[LlmRule]:
    """Load a YAML rules file `{rules: [LlmRule, ...]}` (missing or empty `rules` → [])."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    if not isinstance(data, Mapping):
        raise ValueError(f"{path}: a rules file must be a mapping with a 'rules' list")
    rules = data.get("rules") or []
    if not isinstance(rules, list):
        raise ValueError(f"{path}: 'rules' must be a list")
    return [LlmRule.model_validate(r) for r in rules]
