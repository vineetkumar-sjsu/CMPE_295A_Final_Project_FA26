from __future__ import annotations

from datetime import date

import pytest
from demo_saas_core import tax


@pytest.mark.parametrize(
    ("country", "region", "bps", "jurisdiction"),
    [
        ("US", "CA", 725, "US-CA"),
        ("US", "ny", 400, "US-NY"),
        ("US", "OR", 0, "US-OR"),
        ("DE", None, 1900, "DE"),
        ("GB", None, 2000, "GB"),
        ("IE", "Dublin", 2300, "IE"),
        ("US", None, 0, "unknown"),
        ("US", "ZZ", 0, "unknown"),
        ("JP", None, 0, "unknown"),
    ],
)
def test_lookup_rate(country: str, region: str | None, bps: int, jurisdiction: str) -> None:
    r = tax.lookup_rate(country, region)
    assert r["rate_bps"] == bps
    assert r["jurisdiction"] == jurisdiction
    assert r["disclaimer"] == tax.DISCLAIMER


def test_us_filing_calendar() -> None:
    r = tax.filing_calendar("US", "CA", date(2026, 12, 2))
    assert r["deadlines"] == [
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


def test_previous_quarter_still_due_is_included() -> None:
    r = tax.filing_calendar("US", "TX", date(2027, 1, 15))
    assert [d["period"] for d in r["deadlines"]] == ["2026-Q4", "2027-Q1"]


def test_vat_filing_calendar() -> None:
    r = tax.filing_calendar("DE", None, date(2026, 12, 2))
    assert [(d["period"], d["due_date"], d["form"]) for d in r["deadlines"]] == [
        ("2026-Q4", "2027-02-07", "VAT return"),
        ("2027-Q1", "2027-05-07", "VAT return"),
    ]
    # Q2 ends Jun 30 -> Jul 30 + 7 days
    r = tax.filing_calendar("FR", None, date(2027, 7, 1))
    assert r["deadlines"][0] == {
        "jurisdiction": "FR",
        "period": "2027-Q2",
        "due_date": "2027-08-06",
        "form": "VAT return",
    }


def test_unknown_jurisdiction_calendar_is_empty() -> None:
    assert tax.filing_calendar("JP", None, date(2026, 12, 2)) == {
        "deadlines": [],
        "disclaimer": tax.DISCLAIMER,
    }
