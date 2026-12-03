"""Informational tax tables and filing calendar (docs/plan/06 §3.6). Pure, no I/O beyond the
packaged YAML table."""

from __future__ import annotations

import calendar
from datetime import date
from functools import lru_cache
from importlib import resources
from typing import Any

import yaml

DISCLAIMER: str = "Informational estimate only; not tax advice. A human must review and file."
SOURCE = "demo_saas_core illustrative 2026 tables"
_DEADLINES_RETURNED = 2


@lru_cache(maxsize=1)
def _tables() -> dict[str, dict[str, int]]:
    text = resources.files("demo_saas_core").joinpath("data/tax_rates.yaml").read_text()
    data: dict[str, dict[str, int]] = yaml.safe_load(text)
    return data


def _jurisdiction(country: str, region: str | None) -> tuple[str, str, int] | None:
    """(jurisdiction, kind, rate_bps) or None if unknown. kind is "us" or "vat"."""
    country = country.upper()
    tables = _tables()
    if country == "US":
        if region and region.upper() in tables["us_states"]:
            return f"US-{region.upper()}", "us", tables["us_states"][region.upper()]
        return None
    if country in tables["vat"]:
        return country, "vat", tables["vat"][country]
    return None


def lookup_rate(
    country: str, region: str | None = None, postal_code: str | None = None
) -> dict[str, Any]:
    """Rate for a jurisdiction. `postal_code` is accepted but unused (state/country rates only)."""
    del postal_code
    found = _jurisdiction(country, region)
    if found is None:
        return {
            "rate_bps": 0,
            "jurisdiction": "unknown",
            "source": SOURCE,
            "disclaimer": DISCLAIMER,
        }
    jurisdiction, _, rate = found
    return {
        "rate_bps": rate,
        "jurisdiction": jurisdiction,
        "source": SOURCE,
        "disclaimer": DISCLAIMER,
    }


def _quarter_end(year: int, quarter: int) -> date:
    month = quarter * 3
    return date(year, month, calendar.monthrange(year, month)[1])


def _add_months(d: date, months: int) -> tuple[int, int]:
    total = d.year * 12 + (d.month - 1) + months
    return total // 12, total % 12 + 1


def _due_date(kind: str, quarter_end: date) -> date:
    year, month = _add_months(quarter_end, 1)
    if kind == "us":  # last day of the month after quarter end
        return date(year, month, calendar.monthrange(year, month)[1])
    # VAT: 1 month + 7 days after quarter end
    day = min(quarter_end.day, calendar.monthrange(year, month)[1])
    return date.fromordinal(date(year, month, day).toordinal() + 7)


def filing_calendar(country: str, region: str | None, as_of: date) -> dict[str, Any]:
    """The next two quarterly deadlines whose due date is on or after `as_of`."""
    found = _jurisdiction(country, region)
    if found is None:
        return {"deadlines": [], "disclaimer": DISCLAIMER}
    jurisdiction, kind, _ = found
    form = "State sales tax return" if kind == "us" else "VAT return"
    deadlines: list[dict[str, str]] = []
    year, quarter = as_of.year, (as_of.month - 1) // 3 + 1
    # start from the previous quarter: its return may still be due after as_of
    quarter -= 1
    if quarter == 0:
        year, quarter = year - 1, 4
    while len(deadlines) < _DEADLINES_RETURNED:
        end = _quarter_end(year, quarter)
        due = _due_date(kind, end)
        if due >= as_of:
            deadlines.append(
                {
                    "jurisdiction": jurisdiction,
                    "period": f"{year}-Q{quarter}",
                    "due_date": due.isoformat(),
                    "form": form,
                }
            )
        quarter += 1
        if quarter == 5:
            year, quarter = year + 1, 1
    return {"deadlines": deadlines, "disclaimer": DISCLAIMER}
