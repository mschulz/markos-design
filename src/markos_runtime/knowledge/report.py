"""Per-bill comparison report: one bill against the bill before and the same months last year.

Every figure comes from the history rows, so it is a found or corrected fact. A figure that is
not established shows as "Not established" and is never compared. Review notes on either bill
are shown with the comparison, so an uncertain baseline is visible.
"""

from decimal import Decimal
from typing import Any

from markos_runtime.knowledge.anomalies import cite, export_per_day, last_year, percent

NOT_ESTABLISHED = "Not established"


def money(value: Decimal | str | None) -> str | None:
    return None if value is None else f"${Decimal(value).quantize(Decimal('0.01'))}"


def figures(r: dict[str, Any]) -> dict[str, str | None]:
    kwh = r["kwh_per_day"]
    return {
        "Cost a day": money(r["cost_per_day"]),
        "Electricity a day": None if kwh is None else f"{kwh} kWh",
        "Export credit a day": money(export_per_day(r)),
        "Bill total": money(r["figures"]["bill_total"]["value"]),
    }


def number(text: str) -> Decimal:
    return Decimal(text.lstrip("$").removesuffix(" kWh"))


def compare(r: dict[str, Any], b: dict[str, Any], against: str) -> dict[str, Any]:
    rows = []
    then_figures = figures(b)
    for name, now in figures(r).items():
        then = then_figures[name]
        change = NOT_ESTABLISHED
        if now is not None and then is not None:
            a, c = number(then), number(now)
            if a == 0:
                change = "No percentage: the earlier figure is zero"
            elif c == a:
                change = "No change"
            else:
                change = ("Up " if c > a else "Down ") + percent((c - a) / a)
        rows.append(
            {
                "figure": name,
                "this_bill": now or NOT_ESTABLISHED,
                "earlier": then or NOT_ESTABLISHED,
                "change": change,
            }
        )
    return {"against": against, "bill": cite(b), "review": b["review"], "rows": rows}


def reports(view: dict[str, Any]) -> dict[str, dict[str, Any]]:
    dated = [r for r in view["items"] if r["start"] and r["available"]]
    out: dict[str, dict[str, Any]] = {}
    for r in view["items"]:
        out[r["bill_id"]] = {
            "review": r["review"],
            "comparisons": [],
            "anomalies": [],
            "notices": ["This bill has no clear billing period, so it is not compared."],
        }
    for i, r in enumerate(dated):
        earlier = dated[:i]
        report = out[r["bill_id"]]
        report["notices"] = []
        if not earlier:
            report["notices"].append("No earlier bill to compare with.")
            continue
        report["comparisons"].append(compare(r, earlier[-1], "the bill before"))
        seasonal = last_year(r, earlier)
        if seasonal is None:
            report["notices"].append("No bill covers the same months last year.")
        elif seasonal is not earlier[-1]:
            report["comparisons"].append(compare(r, seasonal, "the same months last year"))
        if any(c["review"] for c in report["comparisons"]):
            report["notices"].append("Needs review: an earlier bill has open review notes.")
    for a in view["anomalies"]:
        if a["citations"] and a["kind"] != "needs_review":
            out[a["citations"][0]["bill_id"]]["anomalies"].append(a["text"])
    return out
