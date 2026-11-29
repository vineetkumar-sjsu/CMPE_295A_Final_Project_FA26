"""Built-in scenario assertions match the test kit's semantics (07 §6)."""

from am_control.work.evaluation import evaluate_builtin

STATE = {
    "tickets": [{"id": "t-1001", "status": "pending"}],
    "ticket_comments": [
        {"id": "c-1", "ticket_id": "t-1001", "author": "agent", "body": "Hi", "created_at": "x"}
    ],
    "note": "refund sent",
}


def _run(assertions: list[dict[str, object]]) -> list[str]:
    scenario = {"expect": {"sandbox_state": assertions}}
    out = evaluate_builtin(
        scenario,
        run_state="succeeded",
        error_code=None,
        result=None,
        tool_calls=[],
        input_requests=[],
        sandbox_state=STATE,
    )
    return list(out["failures"])


def test_contains_partially_matches_a_list_item() -> None:
    assert (
        _run([{"path": "ticket_comments", "contains": {"ticket_id": "t-1001", "author": "agent"}}])
        == []
    )
    failures = _run([{"path": "ticket_comments", "contains": {"ticket_id": "t-1002"}}])
    assert failures and "expected to contain" in failures[0]


def test_contains_on_strings_and_missing_paths() -> None:
    assert _run([{"path": "note", "contains": "refund"}]) == []
    assert _run([{"path": "note", "contains": "chargeback"}])
    assert _run([{"path": "nope", "contains": "x"}])
