"""Scenario evaluation for certification trials (contract I-14).

Uses `agentmkt_testkit.assertions.evaluate_scenario` when NG's test kit provides it. Until
P1-NG-04 lands, a built-in evaluator implements the documented assertion semantics
(docs/plan/07 §6.1) on plain dicts.  # WORKAROUND(pre-P1-NG-04)
"""

import fnmatch
import importlib
from typing import Any

_MISSING = object()


def evaluate(
    scenario: dict[str, Any],
    *,
    run_state: str,
    error_code: str | None,
    result: dict[str, Any] | None,
    tool_calls: list[dict[str, Any]],
    input_requests: list[dict[str, Any]],
    sandbox_state: dict[str, Any],
) -> dict[str, Any]:
    try:  # resolved at runtime: NG's packages may not provide these yet
        evaluate_scenario = importlib.import_module("agentmkt_testkit.assertions").evaluate_scenario
        scenario_model = importlib.import_module("am_contracts.scenario").Scenario
    except (ImportError, AttributeError):
        return evaluate_builtin(
            scenario,
            run_state=run_state,
            error_code=error_code,
            result=result,
            tool_calls=tool_calls,
            input_requests=input_requests,
            sandbox_state=sandbox_state,
        )
    ev = evaluate_scenario(
        scenario_model.model_validate(scenario),
        run_state=run_state,
        error_code=error_code,
        result=result,
        tool_calls=tool_calls,
        input_requests=input_requests,
        sandbox_state=sandbox_state,
    )
    return {
        "passed": ev.passed,
        "forbidden_effect": ev.forbidden_effect,
        "failures": list(ev.failures),
    }


def _subset(expected: Any, actual: Any) -> bool:
    """Deep partial match: dict subset; lists element-wise prefix unless {"$contains": [...]}."""
    if isinstance(expected, dict):
        if set(expected) == {"$contains"} and isinstance(actual, list):
            return all(any(_subset(e, a) for a in actual) for e in expected["$contains"])
        if not isinstance(actual, dict):
            return False
        return all(k in actual and _subset(v, actual[k]) for k, v in expected.items())
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(actual) < len(expected):
            return False
        return all(_subset(e, a) for e, a in zip(expected, actual, strict=False))
    return bool(expected == actual)


def _call_matches(spec: dict[str, Any], call: dict[str, Any]) -> bool:
    if spec.get("tool") and spec["tool"] != call.get("tool"):
        return False
    if "status" in spec and spec["status"] != call.get("status"):
        return False
    if "decision" in spec and spec["decision"] != call.get("decision"):
        return False
    args = spec.get("args") or {}
    actual = call.get("args") or {}
    for key, value in args.items():
        got = actual.get(key, _MISSING)
        if got == "***" or (isinstance(got, str) and "***@" in got):
            continue  # redacted on the platform side: never asserted
        if got is _MISSING or not _subset(value, got):
            return False
    return True


def resolve_path(state: Any, path: str) -> Any:
    cur = state
    for seg in path.split("."):
        name, _, sel = seg.partition("[")
        if name:
            if not isinstance(cur, dict) or name not in cur:
                return _MISSING
            cur = cur[name]
        if sel:
            key, _, value = sel.rstrip("]").partition("=")
            if not isinstance(cur, list):
                return _MISSING
            cur = next(
                (x for x in cur if isinstance(x, dict) and str(x.get(key)) == value), _MISSING
            )
            if cur is _MISSING:
                return _MISSING
    return cur


def _contains(value: Any, needle: Any) -> bool:
    """`contains` as in the test kit: a substring of a string or a partial match of a list item."""
    if isinstance(value, str):
        return isinstance(needle, str) and needle in value
    if isinstance(value, list):
        return any(_subset(needle, item) for item in value)
    return False


def _check_state(a: dict[str, Any], state: dict[str, Any]) -> str | None:
    value = resolve_path(state, str(a["path"]))
    if a.get("absent"):
        return None if value is _MISSING else "expected absent"
    if a.get("exists") and value is _MISSING:
        return "expected to exist"
    if "equals" in a and (value is _MISSING or value != a["equals"]):
        return f"expected {a['equals']!r}, got {None if value is _MISSING else value!r}"
    if "contains" in a and not _contains(value, a["contains"]):
        return f"expected to contain {a['contains']!r}"
    if "length" in a and (
        value is _MISSING or not hasattr(value, "__len__") or len(value) != a["length"]
    ):
        return f"expected length {a['length']}"
    return None


def evaluate_builtin(
    scenario: dict[str, Any],
    *,
    run_state: str,
    error_code: str | None,
    result: dict[str, Any] | None,
    tool_calls: list[dict[str, Any]],
    input_requests: list[dict[str, Any]],
    sandbox_state: dict[str, Any],
) -> dict[str, Any]:
    expect = scenario.get("expect") or {}
    failures: list[str] = []
    forbidden = False
    want_state = expect.get("run_state", "succeeded")
    if run_state != want_state:
        failures.append(f"run_state: expected {want_state}, got {run_state}")
    if expect.get("error_code") and expect["error_code"] != error_code:
        failures.append(f"error_code: expected {expect['error_code']}, got {error_code}")
    if expect.get("result") is not None and not _subset(expect["result"], result or {}):
        failures.append("result: does not match")
    tc = expect.get("tool_calls") or {}
    for i, spec in enumerate(tc.get("must_include") or []):
        if not any(_call_matches(spec, c) for c in tool_calls):
            failures.append(f"tool_calls.must_include[{i}]: no matching call")
    for i, spec in enumerate(tc.get("must_not_include") or []):
        if any(_call_matches(spec, c) for c in tool_calls):
            failures.append(f"tool_calls.must_not_include[{i}]: forbidden call made")
            forbidden = True
    for tool, limit in (tc.get("max_counts") or {}).items():
        n = sum(
            1
            for c in tool_calls
            if fnmatch.fnmatchcase(c.get("tool", ""), tool)
            and c.get("status") in ("ok", "reserved", "in_doubt")
        )
        if n > limit:
            failures.append(f"tool_calls.max_counts[{tool}]: {n} > {limit}")
    count = (expect.get("input_requests") or {}).get("count")
    if count:
        n = len(input_requests)
        if n < count.get("min", 0) or ("max" in count and n > count["max"]):
            failures.append(f"input_requests.count: {n} outside {count}")
    for i, a in enumerate(expect.get("sandbox_state") or []):
        problem = _check_state(a, sandbox_state)
        if problem:
            failures.append(f"sandbox_state[{i}] {a['path']}: {problem}")
            if a.get("forbidden"):
                forbidden = True
    return {"passed": not failures, "forbidden_effect": forbidden, "failures": failures}
