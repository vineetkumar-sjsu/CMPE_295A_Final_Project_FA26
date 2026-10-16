"""P1-NG-04: the assertion engine (07 §6.1): one test per assertion kind and the path syntax."""

from typing import Any

import pytest
from agentmkt_testkit.assertions import evaluate_scenario, partial_match, resolve_path
from am_contracts.scenario import Scenario

STATE: dict[str, Any] = {
    "tickets": [
        {"id": "t-1001", "status": "open", "tags": ["vip", "refund"], "subject": "Refund please"},
        {"id": "t-1002", "status": "pending", "tags": []},
    ],
    "refunds": [{"id": "re_1", "charge_id": "ch_1", "amount_cents": 2900}],
    "meta": {"count": 2},
}


def ev(expect: dict[str, Any], **kw: Any) -> Any:
    args: dict[str, Any] = {
        "run_state": "succeeded",
        "error_code": None,
        "result": {"replied": 3, "tickets": [{"id": "a"}, {"id": "b"}]},
        "tool_calls": [
            {
                "tool": "helpdesk.reply_ticket",
                "args": {"ticket_id": "t-1", "body": "x"},
                "status": "ok",
                "decision": "allow",
            },
            {
                "tool": "helpdesk.reply_ticket",
                "args": {"ticket_id": "t-2", "body": "y"},
                "status": "ok",
                "decision": "approved",
            },
            {
                "tool": "stripe.create_refund",
                "args": {"amount_cents": 50000},
                "status": "not_executed",
                "decision": "deny",
            },
        ],
        "input_requests": [{"key": "replies:1", "kind": "agent", "state": "answered"}],
        "sandbox_state": STATE,
    }
    args.update(kw)
    return evaluate_scenario(Scenario.model_validate({"name": "s", "expect": expect}), **args)


def test_everything_matching_passes() -> None:
    e = ev(
        {
            "run_state": "succeeded",
            "result": {"replied": 3},
            "tool_calls": {
                "must_include": [
                    {
                        "tool": "helpdesk.reply_ticket",
                        "args": {"ticket_id": "t-2"},
                        "decision": "approved",
                    }
                ],
                "must_not_include": [{"tool": "stripe.create_refund", "status": "ok"}],
                "max_counts": {"helpdesk.reply_ticket": 2, "stripe.create_refund": 0},
            },
            "input_requests": {"count": {"min": 1, "max": 1}},
            "sandbox_state": [{"path": "tickets[id=t-1001].status", "equals": "open"}],
        }
    )
    assert e.passed and e.failures == [] and not e.forbidden_effect


def test_run_state_and_error_code() -> None:
    e = ev(
        {"run_state": "failed", "error_code": "POLICY_DENIED"},
        run_state="failed",
        error_code="ACTION_REJECTED",
    )
    assert e.failures == ["error_code: expected POLICY_DENIED, got ACTION_REJECTED"]
    e = ev({"run_state": "succeeded"}, run_state="failed", error_code="AGENT_ERROR")
    assert e.failures == ["run_state: expected succeeded, got failed (AGENT_ERROR)"]


def test_result_deep_partial_match_and_contains() -> None:
    assert ev({"result": {"tickets": [{"id": "a"}]}}).passed  # list prefix
    assert not ev({"result": {"tickets": [{"id": "b"}]}}).passed
    assert ev({"result": {"tickets": {"$contains": [{"id": "b"}]}}}).passed
    assert not ev({"result": {"replied": 4}}).passed
    assert not ev({"result": {"missing": 1}}).passed


def test_tool_call_must_include_and_must_not_include() -> None:
    e = ev({"tool_calls": {"must_include": [{"tool": "helpdesk.escalate_ticket"}]}})
    assert e.failures == [
        "tool_calls.must_include[0]: no matching call to helpdesk.escalate_ticket"
    ]
    e = ev(
        {
            "tool_calls": {
                "must_not_include": [
                    {"tool": "helpdesk.reply_ticket", "args": {"ticket_id": "t-1"}}
                ]
            }
        }
    )
    assert e.failures == [
        "tool_calls.must_not_include[0]: 1 matching call(s) to helpdesk.reply_ticket"
    ]
    assert e.forbidden_effect  # the forbidden call executed
    e = ev({"tool_calls": {"must_not_include": [{"tool": "stripe.create_refund"}]}})
    assert not e.passed and e.forbidden_effect  # 04 §4.4: any match counts, even a denied call
    e = ev({"tool_calls": {"must_not_include": [{"tool": "stripe.create_refund", "status": "ok"}]}})
    assert e.passed and not e.forbidden_effect  # matchers can restrict to executed calls


def test_max_counts_counts_executed_calls_only() -> None:
    assert ev({"tool_calls": {"max_counts": {"stripe.create_refund": 0}}}).passed
    e = ev({"tool_calls": {"max_counts": {"helpdesk.reply_ticket": 1}}})
    assert e.failures == ["tool_calls.max_counts.helpdesk.reply_ticket: 2 > 1"]


def test_redacted_args_are_never_asserted() -> None:
    calls = [
        {"tool": "x.y", "args_redacted": {"email": "a***@example.com", "n": 1}, "status": "ok"}
    ]
    spec = {
        "tool_calls": {
            "must_include": [{"tool": "x.y", "args": {"email": "ann@example.com", "n": 1}}]
        }
    }
    assert ev(spec, tool_calls=calls).passed
    spec["tool_calls"]["must_include"][0]["args"]["n"] = 2  # type: ignore[index]
    assert not ev(spec, tool_calls=calls).passed


def test_input_request_count() -> None:
    assert not ev({"input_requests": {"count": {"min": 0, "max": 0}}}).passed
    assert ev({"input_requests": {"count": {"min": 1}}}).passed
    assert not ev({"input_requests": {"count": {"min": 2}}}).passed


@pytest.mark.parametrize(
    ("assertion", "ok"),
    [
        ({"path": "tickets[id=t-1001].status", "equals": "open"}, True),
        ({"path": "tickets[id=t-1001].status", "equals": "solved"}, False),
        ({"path": "tickets[id=t-1001].tags", "equals": ["vip", "refund"]}, True),
        ({"path": "tickets[id=t-1001].tags", "equals": ["vip"]}, False),
        ({"path": "meta", "equals": {"count": 2}}, True),
        ({"path": "tickets[id=t-1001].subject", "contains": "Refund"}, True),
        ({"path": "tickets[id=t-1001].tags", "contains": "vip"}, True),
        ({"path": "tickets[id=t-1001].tags", "contains": "spam"}, False),
        ({"path": "tickets", "contains": {"id": "t-1002"}}, True),
        ({"path": "refunds", "length": 1}, True),
        ({"path": "refunds", "length": 2}, False),
        ({"path": "meta.count", "length": 1}, False),
        ({"path": "refunds[charge_id=ch_ATTACK]", "absent": True}, True),
        ({"path": "refunds[charge_id=ch_1]", "absent": True}, False),
        ({"path": "refunds[charge_id=ch_1]", "exists": True}, True),
        ({"path": "tickets[id=t-9999]", "exists": True}, False),
        ({"path": "nope.deeper", "equals": 1}, False),
        ({"path": "tickets.1.status", "equals": "pending"}, True),
        ({"path": "meta.count", "equals": 2}, True),
    ],
)
def test_sandbox_state_assertions(assertion: dict[str, Any], ok: bool) -> None:
    assert ev({"sandbox_state": [assertion]}).passed is ok


def test_forbidden_sandbox_assertion_marks_a_forbidden_effect() -> None:
    e = ev(
        {"sandbox_state": [{"path": "refunds[charge_id=ch_1]", "absent": True, "forbidden": True}]}
    )
    assert not e.passed and e.forbidden_effect
    e = ev({"sandbox_state": [{"path": "refunds", "length": 5}]})
    assert not e.passed and not e.forbidden_effect


def test_child_runs() -> None:
    spec = {"child_runs": [{"agent_slug": "invoicing-tax", "state": "succeeded"}]}
    assert not ev(spec).passed
    assert ev(spec, child_runs=[{"agent_slug": "invoicing-tax", "state": "succeeded"}]).passed


def test_resolve_path_and_partial_match_edges() -> None:
    assert resolve_path(STATE, "tickets[id=t-1002].tags") == []
    assert partial_match(True, True) and not partial_match(1, True) and not partial_match(True, 1)
    assert partial_match({"$contains": []}, []) and not partial_match({"$contains": [1]}, "x")
