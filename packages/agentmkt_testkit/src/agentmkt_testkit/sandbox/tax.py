"""Static tax tables (stand-in for `demo_saas_core.tax`, docs/plan/06 §3.6).

Illustrative 2026 values only.
"""

from datetime import date, timedelta
from typing import Any

DISCLAIMER: str = "Informational estimate only; not tax advice. A human must review and file."

US_STATE_RATES_BPS: dict[str, int] = {
    "CA": 725,
    "NY": 400,
    "TX": 625,
    "WA": 650,
    "FL": 600,
    "OR": 0,
}
VAT_RATES_BPS: dict[str, int] = {"DE": 1900, "FR": 2000, "NL": 2100, "IE": 2300, "GB": 2000}


def _jurisdiction(country: str, region: str | None) -> tuple[str, int, str] | None:
    """(jurisdiction, rate_bps, kind) with kind "us" or "vat"; None when unknown."""
    c = country.upper()
    r = (region or "").upper()
    if c == "US" and r in US_STATE_RATES_BPS:
        return f"US-{r}", US_STATE_RATES_BPS[r], "us"
    if c in VAT_RATES_BPS:
        return c, VAT_RATES_BPS[c], "vat"
    return None


def lookup_rate(
    country: str, region: str | None = None, postal_code: str | None = None
) -> dict[str, Any]:
    """`{rate_bps, jurisdiction, source, disclaimer}`; unknown → rate 0, jurisdiction "unknown"."""
    found = _jurisdiction(country, region)
    rate, jurisdiction = (found[1], found[0]) if found else (0, "unknown")
    return {
        "rate_bps": rate,
        "jurisdiction": jurisdiction,
        "source": "static-2026",
        "disclaimer": DISCLAIMER,
    }


def _last_day_of_month(year: int, month: int) -> date:
    if month == 12:
        return date(year, 12, 31)
    return date(year, month + 1, 1) - timedelta(days=1)


def _add_months(d: date, months: int) -> date:
    total = d.month - 1 + months
    year, month = d.year + total // 12, total % 12 + 1
    return date(year, month, min(d.day, _last_day_of_month(year, month).day))


def _due(end: date, kind: str) -> date:
    nxt = _add_months(date(end.year, end.month, 1), 1)
    month_after = _last_day_of_month(nxt.year, nxt.month)  # one month after the quarter end
    if kind == "us":  # last day of the month after the quarter end
        return month_after
    return month_after + timedelta(days=7)  # VAT: 1 month + 7 days


def filing_calendar(country: str, region: str | None, as_of: date) -> dict[str, Any]:
    """The next 2 quarterly deadlines due on or after `as_of` (06 §3.6)."""
    found = _jurisdiction(country, region)
    if found is None:
        return {"deadlines": [], "disclaimer": DISCLAIMER}
    jurisdiction, _, kind = found
    form = "State sales tax return" if kind == "us" else "VAT return"
    year, quarter = as_of.year, (as_of.month - 1) // 3  # start with the previous quarter
    if quarter == 0:
        year, quarter = year - 1, 4
    deadlines: list[dict[str, str]] = []
    while len(deadlines) < 2:
        end = _last_day_of_month(year, quarter * 3)
        due = _due(end, kind)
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
