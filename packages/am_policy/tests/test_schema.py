"""contracts/schemas/policy.schema.json agrees with the Policy model."""

import json
from pathlib import Path

import pytest
from am_contracts.policy import Policy
from jsonschema import Draft202012Validator
from pydantic import ValidationError

SCHEMA = json.loads(
    (Path(__file__).resolve().parents[3] / "contracts/schemas/policy.schema.json").read_text()
)

GOOD = [
    {},
    {
        "timezone": "America/Los_Angeles",
        "spend_cap_cents_per_day": 20000,
        "max_side_effects_per_day": 5,
        "working_hours": {"days": [1, 2, 3, 4, 5], "start": "09:00", "end": "17:30"},
        "approval_rules": [
            {"tool": "stripe.create_refund", "fact": "amount_cents", "op": "gt", "value": 5000},
            {"tool": "stripe.finalize_invoice", "always": True},
        ],
        "blocked_tools": ["helpdesk.reply_ticket"],
    },
]
BAD = [
    {"extra": 1},
    {"spend_cap_cents_per_day": -1},
    {"working_hours": {"days": [0], "start": "09:00", "end": "10:00"}},
    {"approval_rules": [{"tool": "x", "always": False}]},
    {"approval_rules": [{"tool": "x", "fact": "a", "op": "ne", "value": 1}]},
]


def test_schema_is_valid() -> None:
    Draft202012Validator.check_schema(SCHEMA)


@pytest.mark.parametrize("doc", GOOD)
def test_good_documents(doc: dict) -> None:  # type: ignore[type-arg]
    assert not list(Draft202012Validator(SCHEMA).iter_errors(doc))
    Policy.model_validate(doc)


@pytest.mark.parametrize("doc", BAD)
def test_bad_documents(doc: dict) -> None:  # type: ignore[type-arg]
    assert list(Draft202012Validator(SCHEMA).iter_errors(doc))
    with pytest.raises(ValidationError):
        Policy.model_validate(doc)
