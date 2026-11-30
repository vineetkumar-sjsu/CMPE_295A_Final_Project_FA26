"""Pure policy evaluation shared by control-api and the test kit (docs/plan/05 §7.1a, §7.3).

No I/O: the caller computes today's aggregates (`PolicyStats`) for the local day returned by
`day_bounds()` and passes them in, so control-api and the FakeBroker can never disagree.
"""

import operator
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any, Literal, Protocol
from zoneinfo import ZoneInfo

from am_contracts.policy import AlwaysRule, FactRule, Policy

__version__ = "0.1.0"

__all__ = [
    "Decision",
    "PolicyStats",
    "ToolLike",
    "day_bounds",
    "evaluate",
    "format_fact_value",
    "rule_text",
    "rule_texts",
]


class ToolLike(Protocol):
    """The fields of a tool-catalog descriptor that policy evaluation needs (05 §6.1)."""

    @property
    def name(self) -> str: ...
    @property
    def side_effect(self) -> bool: ...
    @property
    def monetary_fact(self) -> str | None: ...
    @property
    def always_requires_approval(self) -> bool: ...


@dataclass(frozen=True)
class PolicyStats:
    """Today's aggregates (local day in policy.timezone) for one installation.

    Counted over side-effect tool_calls in status ok, reserved or in_doubt (05 §7.3 steps 3-4).
    """

    side_effects_today: int = 0
    spent_cents_today: int = 0


@dataclass(frozen=True)
class Decision:
    decision: Literal["allow", "deny", "require_approval"]
    reason_code: str | None = None
    rule_index: int | None = None
    rule_text: str | None = None


_OPS: dict[str, Callable[[Any, Any], bool]] = {
    "gt": operator.gt,
    "gte": operator.ge,
    "lt": operator.lt,
    "lte": operator.le,
    "eq": operator.eq,
}
_OP_TEXT = {
    "gt": "greater than",
    "gte": "at least",
    "lt": "less than",
    "lte": "at most",
    "eq": "equal to",
}


def _as_policy(policy: Policy | Mapping[str, Any] | None) -> Policy:
    if isinstance(policy, Policy):
        return policy
    return Policy.model_validate(dict(policy or {}))


def day_bounds(
    policy: Policy | Mapping[str, Any] | None, now: datetime
) -> tuple[datetime, datetime]:
    """UTC start/end of the local calendar day containing `now` in the policy timezone."""
    tz = ZoneInfo(_as_policy(policy).timezone)
    local = now.astimezone(tz)
    start_local = datetime.combine(local.date(), time(0, 0), tzinfo=tz)
    end_local = datetime.combine(local.date() + timedelta(days=1), time(0, 0), tzinfo=tz)
    return start_local.astimezone(UTC), end_local.astimezone(UTC)


def _within_working_hours(policy: Policy, now: datetime) -> bool:
    wh = policy.working_hours
    if wh is None:
        return True
    local = now.astimezone(ZoneInfo(policy.timezone))
    if local.isoweekday() not in wh.days:
        return False
    hhmm = local.strftime("%H:%M")
    return wh.start <= hhmm < wh.end


def _fact_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def evaluate(
    policy: Policy | Mapping[str, Any] | None,
    tool: ToolLike,
    facts: Mapping[str, Any],
    stats: PolicyStats,
    now: datetime,
    *,
    approved: bool = False,
) -> Decision:
    """05 §7.3: the first matching step wins. `approved=True` skips the approval steps 5-6."""
    p = _as_policy(policy)
    # 1. blocked tools
    if tool.name in p.blocked_tools:
        return Decision("deny", "TOOL_BLOCKED")
    if tool.side_effect:
        # 2. working hours
        if not _within_working_hours(p, now):
            return Decision("deny", "OUTSIDE_WORKING_HOURS")
        # 3. daily action limit
        if (
            p.max_side_effects_per_day is not None
            and stats.side_effects_today >= p.max_side_effects_per_day
        ):
            return Decision("deny", "DAILY_ACTION_LIMIT")
    # 4. spend cap
    if tool.monetary_fact and p.spend_cap_cents_per_day is not None:
        amount = _fact_number(facts.get(tool.monetary_fact)) or 0
        if stats.spent_cents_today + amount > p.spend_cap_cents_per_day:
            return Decision("deny", "SPEND_CAP_EXCEEDED")
    if approved:
        return Decision("allow")
    # 5. platform floor rule
    if tool.always_requires_approval:
        return Decision(
            "require_approval",
            rule_index=-1,
            rule_text=f"Always ask me before {tool.name} (platform rule)",
        )
    # 6. buyer approval rules, in order
    for index, rule in enumerate(p.approval_rules):
        if rule.tool != tool.name:
            continue
        if isinstance(rule, AlwaysRule):
            return Decision("require_approval", rule_index=index, rule_text=rule_text(rule))
        value = _fact_number(facts.get(rule.fact))
        if value is not None and _OPS[rule.op](value, rule.value):
            return Decision("require_approval", rule_index=index, rule_text=rule_text(rule))
    # 7.
    return Decision("allow")


def format_fact_value(fact: str, value: float) -> str:
    """`*_cents` facts as dollars, facts containing `pct` with a % suffix (05 §7.2)."""
    if fact.endswith("_cents"):
        return f"${value / 100:,.2f}"
    number = f"{value:g}"
    return f"{number}%" if "pct" in fact else number


def _fact_label(fact: str) -> str:
    label = fact.removesuffix("_cents")
    return label.replace("_", " ")


def rule_text(rule: AlwaysRule | FactRule) -> str:
    if isinstance(rule, AlwaysRule):
        return f"Always ask me before {rule.tool}"
    return (
        f"Ask me before {rule.tool} when {_fact_label(rule.fact)} is "
        f"{_OP_TEXT[rule.op]} {format_fact_value(rule.fact, rule.value)}"
    )


def _catalog_tools(catalog: Any) -> Iterable[ToolLike]:
    tools = getattr(catalog, "tools", catalog)
    if isinstance(tools, Mapping):
        return list(tools.values())
    return list(tools)


def rule_texts(
    policy: Policy | Mapping[str, Any] | None,
    catalog: Any,
    *,
    tools_in_scope: Iterable[str] | None = None,
) -> list[str]:
    """Human-readable effective rules, including platform floor rules (05 §7.2).

    `catalog` is a ToolCatalog (with `.tools`) or an iterable of tool descriptors.
    `tools_in_scope` limits floor rules to the installation's tools.
    """
    p = _as_policy(policy)
    scope = set(tools_in_scope) if tools_in_scope is not None else None
    lines: list[str] = []
    for tool in sorted(_catalog_tools(catalog), key=lambda t: t.name):
        if tool.always_requires_approval and (scope is None or tool.name in scope):
            lines.append(f"Always ask me before {tool.name} (platform rule)")
    lines.extend(rule_text(rule) for rule in p.approval_rules)
    for name in p.blocked_tools:
        lines.append(f"Never allow {name}")
    if p.spend_cap_cents_per_day is not None:
        lines.append(
            f"Spend at most {format_fact_value('cap_cents', p.spend_cap_cents_per_day)} per day"
        )
    if p.max_side_effects_per_day is not None:
        lines.append(f"At most {p.max_side_effects_per_day} actions per day")
    if p.working_hours is not None:
        wh = p.working_hours
        days = ",".join(str(d) for d in wh.days)
        lines.append(f"Act only between {wh.start} and {wh.end} ({p.timezone}) on days {days}")
    return lines
