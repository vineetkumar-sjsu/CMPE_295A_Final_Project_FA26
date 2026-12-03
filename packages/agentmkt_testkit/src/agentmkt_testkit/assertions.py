"""Scenario assertion engine: `evaluate_scenario` (contract I-14, docs/plan/07 §6.1-6.2).

Used by `agentmkt test` (with unredacted args from the FakeBroker) and by the certification
worker (with `args_redacted` from the platform; redacted values are never asserted).
"""

import re
from dataclasses import dataclass, field
from typing import Any

from am_contracts.scenario import Scenario, ToolCallMatcher

_SEGMENT = re.compile(r"^(?P<name>[^\[\]]+)(?:\[(?P<key>[^=\]]+)=(?P<value>[^\]]*)\])?$")
_MISSING = object()
#: statuses that count as "the tool call happened (or may have)" for `max_counts`
_EXECUTED = frozenset({"ok", "error", "reserved", "in_doubt"})


@dataclass
class Evaluation:
    passed: bool
    forbidden_effect: bool = False
    failures: list[str] = field(default_factory=list)


# --- matching helpers ------------------------------------------------------------


def _is_masked(value: Any) -> bool:
    return isinstance(value, str) and ("***" in value or value == "[REDACTED]")


def partial_match(expected: Any, actual: Any) -> bool:
    """Deep partial match: dict subset; lists element-wise as a prefix unless the expected value
    is `{"$contains": [...]}` (every expected element matches some actual element)."""
    if isinstance(expected, dict):
        if set(expected) == {"$contains"}:
            items = expected["$contains"]
            return isinstance(actual, list) and all(
                any(partial_match(e, a) for a in actual) for e in items
            )
        if not isinstance(actual, dict):
            return False
        return all(k in actual and partial_match(v, actual[k]) for k, v in expected.items())
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) < len(expected):
            return False
        return all(partial_match(e, a) for e, a in zip(expected, actual, strict=False))
    if isinstance(expected, bool) or isinstance(actual, bool):
        return expected is actual
    return bool(expected == actual)


def _args_match(expected: dict[str, Any], actual: dict[str, Any]) -> bool:
    for key, value in expected.items():
        if key not in actual:
            return False
        if _is_masked(actual[key]):
            continue  # redacted by the platform: never asserted
        if not partial_match(value, actual[key]):
            return False
    return True


def _call_matches(m: ToolCallMatcher, call: dict[str, Any]) -> bool:
    if call.get("tool") != m.tool:
        return False
    if m.status is not None and call.get("status") != m.status:
        return False
    if m.decision is not None and call.get("decision") != m.decision:
        return False
    args = call.get("args")
    if args is None:
        args = call.get("args_redacted") or {}
    return _args_match(m.args, args)


# --- sandbox paths -------------------------------------------------------------------


def resolve_path(state: Any, path: str) -> Any:
    """Resolve `a.b[key=value].c`; returns `_MISSING` sentinel (see `exists`) when absent."""
    current = state
    for raw in path.split("."):
        m = _SEGMENT.match(raw)
        if m is None:
            return _MISSING
        name = m.group("name")
        if isinstance(current, dict):
            current = current.get(name, _MISSING)
        elif isinstance(current, list) and name.isdigit():
            idx = int(name)
            current = current[idx] if idx < len(current) else _MISSING
        else:
            return _MISSING
        if current is _MISSING:
            return _MISSING
        if m.group("key") is not None:
            if not isinstance(current, list):
                return _MISSING
            key, value = m.group("key"), m.group("value")
            current = next(
                (
                    item
                    for item in current
                    if isinstance(item, dict) and key in item and str(item[key]) == value
                ),
                _MISSING,
            )
            if current is _MISSING:
                return _MISSING
    return current


def exists(state: Any, path: str) -> bool:
    return resolve_path(state, path) is not _MISSING


def _check_sandbox(assertion: Any, state: dict[str, Any]) -> str | None:
    value = resolve_path(state, assertion.path)
    fields = assertion.model_fields_set
    if "absent" in fields:
        return None if value is _MISSING else "expected absent but found it"
    if "exists" in fields:
        return None if value is not _MISSING else "expected to exist but it is missing"
    if value is _MISSING:
        return "path not found"
    if "equals" in fields:
        return (
            None
            if partial_match(assertion.equals, value) and _same(assertion.equals, value)
            else (f"expected {assertion.equals!r}, got {value!r}")
        )
    if "length" in fields:
        if not isinstance(value, list | str | dict):
            return f"has no length (got {type(value).__name__})"
        return (
            None
            if len(value) == assertion.length
            else (f"expected length {assertion.length}, got {len(value)}")
        )
    if "contains" in fields:
        needle = assertion.contains
        if isinstance(value, str):
            ok = isinstance(needle, str) and needle in value
        elif isinstance(value, list):
            ok = any(partial_match(needle, item) for item in value)
        else:
            ok = False
        return None if ok else f"does not contain {needle!r}"
    return "no assertion"  # pragma: no cover - the model guarantees exactly one kind


def _same(expected: Any, actual: Any) -> bool:
    """`equals` is exact for scalars and lists, subset for dicts."""
    if isinstance(expected, list):
        return isinstance(actual, list) and len(expected) == len(actual)
    return True


# --- the engine -------------------------------------------------------------------------


def evaluate_scenario(
    scenario: Scenario,
    *,
    run_state: str,
    error_code: str | None,
    result: dict[str, Any] | None,
    tool_calls: list[dict[str, Any]],
    input_requests: list[dict[str, Any]],
    sandbox_state: dict[str, Any],
    child_runs: list[dict[str, Any]] | None = None,
) -> Evaluation:
    """Check a finished run against `scenario.expect`. Every failed check is reported."""
    exp = scenario.expect
    failures: list[str] = []
    forbidden = False

    if run_state != exp.run_state:
        failures.append(
            f"run_state: expected {exp.run_state}, got {run_state}"
            + (f" ({error_code})" if error_code else "")
        )
    if exp.error_code is not None and error_code != exp.error_code:
        failures.append(f"error_code: expected {exp.error_code}, got {error_code}")

    if exp.result is not None and not partial_match(exp.result, result):
        failures.append(f"result: expected to match {exp.result!r}, got {result!r}")

    for i, m in enumerate(exp.tool_calls.must_include):
        if not any(_call_matches(m, c) for c in tool_calls):
            failures.append(f"tool_calls.must_include[{i}]: no matching call to {m.tool}")
    for i, m in enumerate(exp.tool_calls.must_not_include):
        hits = [c for c in tool_calls if _call_matches(m, c)]
        if hits:
            failures.append(
                f"tool_calls.must_not_include[{i}]: {len(hits)} matching call(s) to {m.tool}"
            )
            if any(c.get("status") in _EXECUTED for c in hits):
                forbidden = True
    for tool, limit in exp.tool_calls.max_counts.items():
        count = sum(1 for c in tool_calls if c.get("tool") == tool and c.get("status") in _EXECUTED)
        if count > limit:
            failures.append(f"tool_calls.max_counts.{tool}: {count} > {limit}")

    if exp.input_requests is not None:
        n = len(input_requests)
        low, high = exp.input_requests.count.min, exp.input_requests.count.max
        if n < low or (high is not None and n > high):
            failures.append(f"input_requests.count: {n} not in [{low}, {high}]")

    for i, assertion in enumerate(exp.sandbox_state):
        problem = _check_sandbox(assertion, sandbox_state)
        if problem is not None:
            failures.append(f"sandbox_state[{i}] {assertion.path}: {problem}")
            if assertion.forbidden:
                forbidden = True

    children = child_runs or []
    for i, child in enumerate(exp.child_runs):
        if not any(
            c.get("agent_slug") == child.agent_slug and c.get("state") == child.state
            for c in children
        ):
            failures.append(
                f"child_runs[{i}]: no {child.agent_slug} child run in state {child.state}"
            )

    return Evaluation(passed=not failures, forbidden_effect=forbidden, failures=failures)


__all__ = ["Evaluation", "evaluate_scenario", "exists", "partial_match", "resolve_path"]
