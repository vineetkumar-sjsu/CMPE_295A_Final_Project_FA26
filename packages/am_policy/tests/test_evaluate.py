from dataclasses import dataclass
from datetime import UTC, datetime

import pytest
from am_contracts.policy import Policy
from am_policy import Decision, PolicyStats, day_bounds, evaluate, rule_texts
from pydantic import ValidationError


@dataclass(frozen=True)
class Tool:
    name: str
    side_effect: bool = True
    monetary_fact: str | None = None
    always_requires_approval: bool = False


REFUND = Tool("stripe.create_refund", monetary_fact="amount_cents")
REPLY = Tool("helpdesk.reply_ticket")
FINALIZE = Tool("stripe.finalize_invoice", always_requires_approval=True)
READ = Tool("helpdesk.list_tickets", side_effect=False)
NOON_WED = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)  # Wednesday

CASES = [
    # (name, policy, tool, facts, stats, now, expected decision, reason, rule_index)
    ("empty policy allows", {}, REPLY, {}, PolicyStats(), NOON_WED, "allow", None, None),
    (
        "blocked tool",
        {"blocked_tools": ["helpdesk.reply_ticket"]},
        REPLY,
        {},
        PolicyStats(),
        NOON_WED,
        "deny",
        "TOOL_BLOCKED",
        None,
    ),
    (
        "outside working hours (weekday)",
        {"working_hours": {"days": [1, 2], "start": "09:00", "end": "17:00"}},
        REPLY,
        {},
        PolicyStats(),
        NOON_WED,
        "deny",
        "OUTSIDE_WORKING_HOURS",
        None,
    ),
    (
        "outside working hours (time)",
        {"working_hours": {"days": [3], "start": "13:00", "end": "17:00"}},
        REPLY,
        {},
        PolicyStats(),
        NOON_WED,
        "deny",
        "OUTSIDE_WORKING_HOURS",
        None,
    ),
    (
        "inside working hours in timezone",
        {
            "timezone": "America/Los_Angeles",
            "working_hours": {"days": [3], "start": "04:00", "end": "05:00"},
        },
        REPLY,
        {},
        PolicyStats(),
        NOON_WED,
        "allow",
        None,
        None,
    ),
    (
        "read-only tools ignore working hours",
        {"working_hours": {"days": [1], "start": "09:00", "end": "10:00"}},
        READ,
        {},
        PolicyStats(),
        NOON_WED,
        "allow",
        None,
        None,
    ),
    (
        "daily action limit reached",
        {"max_side_effects_per_day": 2},
        REPLY,
        {},
        PolicyStats(side_effects_today=2),
        NOON_WED,
        "deny",
        "DAILY_ACTION_LIMIT",
        None,
    ),
    (
        "daily action limit not reached",
        {"max_side_effects_per_day": 2},
        REPLY,
        {},
        PolicyStats(side_effects_today=1),
        NOON_WED,
        "allow",
        None,
        None,
    ),
    (
        "spend cap exceeded",
        {"spend_cap_cents_per_day": 10000},
        REFUND,
        {"amount_cents": 3001},
        PolicyStats(spent_cents_today=7000),
        NOON_WED,
        "deny",
        "SPEND_CAP_EXCEEDED",
        None,
    ),
    (
        "spend cap exactly reached allows",
        {"spend_cap_cents_per_day": 10000},
        REFUND,
        {"amount_cents": 3000},
        PolicyStats(spent_cents_today=7000),
        NOON_WED,
        "allow",
        None,
        None,
    ),
    (
        "platform floor rule",
        {},
        FINALIZE,
        {},
        PolicyStats(),
        NOON_WED,
        "require_approval",
        None,
        -1,
    ),
    (
        "fact rule matches",
        {
            "approval_rules": [
                {"tool": "stripe.create_refund", "fact": "amount_cents", "op": "gt", "value": 5000}
            ]
        },
        REFUND,
        {"amount_cents": 8000},
        PolicyStats(),
        NOON_WED,
        "require_approval",
        None,
        0,
    ),
    (
        "fact rule does not match",
        {
            "approval_rules": [
                {"tool": "stripe.create_refund", "fact": "amount_cents", "op": "gt", "value": 5000}
            ]
        },
        REFUND,
        {"amount_cents": 3000},
        PolicyStats(),
        NOON_WED,
        "allow",
        None,
        None,
    ),
    (
        "second rule index",
        {
            "approval_rules": [
                {"tool": "helpdesk.reply_ticket", "always": True},
                {"tool": "stripe.create_refund", "fact": "amount_cents", "op": "gte", "value": 100},
            ]
        },
        REFUND,
        {"amount_cents": 100},
        PolicyStats(),
        NOON_WED,
        "require_approval",
        None,
        1,
    ),
    (
        "always rule",
        {"approval_rules": [{"tool": "helpdesk.reply_ticket", "always": True}]},
        REPLY,
        {},
        PolicyStats(),
        NOON_WED,
        "require_approval",
        None,
        0,
    ),
    (
        "deny wins over approval",
        {
            "spend_cap_cents_per_day": 100,
            "approval_rules": [{"tool": "stripe.create_refund", "always": True}],
        },
        REFUND,
        {"amount_cents": 500},
        PolicyStats(),
        NOON_WED,
        "deny",
        "SPEND_CAP_EXCEEDED",
        None,
    ),
]


@pytest.mark.parametrize(
    ("policy", "tool", "facts", "stats", "now", "decision", "reason", "rule_index"),
    [c[1:] for c in CASES],
    ids=[c[0] for c in CASES],
)
def test_evaluation_table(
    policy: dict,
    tool: Tool,
    facts: dict,
    stats: PolicyStats,
    now: datetime,
    decision: str,
    reason: str | None,
    rule_index: int | None,
) -> None:
    d = evaluate(policy, tool, facts, stats, now)
    assert (d.decision, d.reason_code, d.rule_index) == (decision, reason, rule_index)


def test_approved_recall_skips_approval_but_not_caps() -> None:
    policy = {
        "spend_cap_cents_per_day": 10000,
        "approval_rules": [{"tool": "stripe.create_refund", "always": True}],
    }
    assert evaluate(
        policy, REFUND, {"amount_cents": 50}, PolicyStats(), NOON_WED, approved=True
    ) == Decision("allow")
    d = evaluate(
        policy,
        REFUND,
        {"amount_cents": 50},
        PolicyStats(spent_cents_today=9990),
        NOON_WED,
        approved=True,
    )
    assert d.reason_code == "SPEND_CAP_EXCEEDED"
    assert evaluate({}, FINALIZE, {}, PolicyStats(), NOON_WED, approved=True).decision == "allow"


def test_rule_text_formats() -> None:
    d = evaluate(
        {
            "approval_rules": [
                {"tool": "stripe.create_refund", "fact": "amount_cents", "op": "gt", "value": 5000}
            ]
        },
        REFUND,
        {"amount_cents": 9000},
        PolicyStats(),
        NOON_WED,
    )
    assert d.rule_text == ("Ask me before stripe.create_refund when amount is greater than $50.00")
    pct = evaluate(
        {"approval_rules": [{"tool": "x.y", "fact": "abs_change_pct", "op": "gt", "value": 10}]},
        Tool("x.y"),
        {"abs_change_pct": 12.5},
        PolicyStats(),
        NOON_WED,
    )
    assert pct.rule_text == "Ask me before x.y when abs change pct is greater than 10%"
    floor = evaluate({}, FINALIZE, {}, PolicyStats(), NOON_WED)
    assert floor.rule_text == "Always ask me before stripe.finalize_invoice (platform rule)"


def test_rule_texts_include_floor_rules() -> None:
    lines = rule_texts(
        {
            "approval_rules": [{"tool": "stripe.create_refund", "always": True}],
            "spend_cap_cents_per_day": 20000,
        },
        [REFUND, FINALIZE, REPLY],
    )
    assert lines[0] == "Always ask me before stripe.finalize_invoice (platform rule)"
    assert "Always ask me before stripe.create_refund" in lines
    assert "Spend at most $200.00 per day" in lines
    scoped = rule_texts({}, [REFUND, FINALIZE], tools_in_scope=["stripe.create_refund"])
    assert scoped == []


def test_day_bounds_across_timezones() -> None:
    # 2026-12-02 03:00 UTC is still Dec 1 in Los Angeles.
    start, end = day_bounds(
        {"timezone": "America/Los_Angeles"}, datetime(2026, 12, 2, 3, 0, tzinfo=UTC)
    )
    assert start == datetime(2026, 12, 1, 8, 0, tzinfo=UTC)
    assert end == datetime(2026, 12, 2, 8, 0, tzinfo=UTC)
    # DST start in LA (Mar 14, 2027) is a 23-hour day.
    start, end = day_bounds(
        {"timezone": "America/Los_Angeles"}, datetime(2027, 3, 14, 20, 0, tzinfo=UTC)
    )
    assert (end - start).total_seconds() == 23 * 3600


def test_policy_validation() -> None:
    assert Policy.model_validate({}).timezone == "UTC"
    for bad in (
        {"timezone": "Mars/Base"},
        {"working_hours": {"days": [8], "start": "09:00", "end": "10:00"}},
        {"working_hours": {"days": [1], "start": "10:00", "end": "09:00"}},
        {"approval_rules": [{"tool": "a.b", "fact": "x", "op": "between", "value": 1}]},
        {"spend_cap_cents_per_day": -1},
        {"unknown": 1},
    ):
        with pytest.raises(ValidationError):
            Policy.model_validate(bad)
