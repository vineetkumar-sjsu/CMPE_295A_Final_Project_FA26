"""Sandbox stand-in: tax tables and filing calendar (docs/plan/06 §3.6)."""

from datetime import date

import pytest
from agentmkt_testkit.sandbox import tax


@pytest.mark.parametrize(
    ("country", "region", "bps", "jurisdiction"),
    [
        ("US", "CA", 725, "US-CA"),
        ("US", "NY", 400, "US-NY"),
        ("US", "TX", 625, "US-TX"),
        ("US", "WA", 650, "US-WA"),
        ("US", "FL", 600, "US-FL"),
        ("US", "OR", 0, "US-OR"),
        ("DE", None, 1900, "DE"),
        ("fr", None, 2000, "FR"),
        ("NL", None, 2100, "NL"),
        ("IE", None, 2300, "IE"),
        ("GB", None, 2000, "GB"),
        ("US", "ZZ", 0, "unknown"),
        ("JP", None, 0, "unknown"),
    ],
)
def test_lookup_rate(country: str, region: str | None, bps: int, jurisdiction: str) -> None:
    out = tax.lookup_rate(country, region, "00000")
    assert out == {
        "rate_bps": bps,
        "jurisdiction": jurisdiction,
        "source": "static-2026",
        "disclaimer": tax.DISCLAIMER,
    }


def test_us_calendar_last_day_of_month_after_quarter() -> None:
    out = tax.filing_calendar("US", "CA", date(2026, 12, 1))
    assert out["disclaimer"] == tax.DISCLAIMER
    assert out["deadlines"] == [
        {
            "jurisdiction": "US-CA",
            "period": "2026-Q4",
            "due_date": "2027-01-31",
            "form": "State sales tax return",
        },
        {
            "jurisdiction": "US-CA",
            "period": "2027-Q1",
            "due_date": "2027-04-30",
            "form": "State sales tax return",
        },
    ]


def test_vat_calendar_one_month_and_seven_days() -> None:
    out = tax.filing_calendar("DE", None, date(2026, 4, 15))
    assert [(d["period"], d["due_date"], d["form"]) for d in out["deadlines"]] == [
        ("2026-Q1", "2026-05-07", "VAT return"),
        ("2026-Q2", "2026-08-07", "VAT return"),
    ]


def test_calendar_starts_with_open_previous_quarter_and_handles_year_end() -> None:
    out = tax.filing_calendar("US", "NY", date(2027, 1, 10))
    assert [d["period"] for d in out["deadlines"]] == ["2026-Q4", "2027-Q1"]
    assert tax.filing_calendar("JP", None, date(2026, 1, 1))["deadlines"] == []
