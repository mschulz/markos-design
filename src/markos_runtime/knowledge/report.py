"""Per-bill comparison report: one bill against the bill before and the same months last year.

Every figure comes from the history rows, so it is a found or corrected fact. A figure that is
not established shows as "Not established" and is never compared. Review notes on either bill
are shown with the comparison, so an uncertain baseline is visible.
"""

from decimal import Decimal
from typing import Any

from markos_runtime.knowledge.anomalies import cite, export_per_day, last_year, percent

NOT_ESTABLISHED = "Not established"
UNCOMPARED = "This bill is not compared: its billing period is not clear."
FAILED = "This bill is not compared: its original failed its check."
BEFORE_AND_LAST_YEAR = "the bill before, which covers the same months last year"


def money(value: Decimal | str | None) -> str | None:
    return None if value is None else f"${Decimal(value).quantize(Decimal('0.01'))}"


def figures(r: dict[str, Any]) -> dict[str, tuple[Decimal | None, str | None]]:
    """Each figure as (unrounded value to compare, text to show)."""
    kwh = None if r["kwh_per_day"] is None else Decimal(r["kwh_per_day"])
    cost = None if r["cost_per_day"] is None else Decimal(r["cost_per_day"])
    export = export_per_day(r)
    total = r["figures"]["bill_total"]["value"]
    total = None if total is None else Decimal(total)
    return {
        "Cost a day": (cost, money(cost)),
        "Electricity a day": (kwh, None if kwh is None else f"{r['kwh_per_day']} kWh"),
        "Export credit a day": (export, money(export)),
        "Bill total": (total, money(total)),
    }


def change(a: Decimal, c: Decimal) -> str:
    if c == a:
        return "No change"
    if a == 0:
        return "No percentage: the earlier figure is zero"
    shown = percent((c - a) / a)
    return ("Up " if c > a else "Down ") + ("less than 1%" if shown == "0%" else shown)


def compare(r: dict[str, Any], b: dict[str, Any], against: str) -> dict[str, Any]:
    rows = []
    then_figures = figures(b)
    for name, (now, now_text) in figures(r).items():
        then, then_text = then_figures[name]
        result = NOT_ESTABLISHED
        if now is not None and then is not None:
            if name == "Bill total" and r["days"] != b["days"]:
                result = "Not compared: the periods have different lengths"
            else:
                result = change(then, now)
        rows.append(
            {
                "figure": name,
                "this_bill": now_text or NOT_ESTABLISHED,
                "earlier": then_text or NOT_ESTABLISHED,
                "change": result,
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
            "notices": [UNCOMPARED if r["available"] else FAILED],
        }
    for i, r in enumerate(dated):
        earlier = dated[:i]
        report = out[r["bill_id"]]
        report["notices"] = []
        if not earlier:
            report["notices"].append("No earlier bill to compare with.")
            continue
        seasonal = last_year(r, earlier)
        if seasonal is earlier[-1]:
            report["comparisons"].append(compare(r, seasonal, BEFORE_AND_LAST_YEAR))
        else:
            report["comparisons"].append(compare(r, earlier[-1], "the bill before"))
            if seasonal is None:
                report["notices"].append("No bill covers the same months last year.")
            else:
                report["comparisons"].append(compare(r, seasonal, "the same months last year"))
        if any(c["review"] for c in report["comparisons"]):
            report["notices"].append("Needs review: an earlier bill has open review notes.")
    for a in view["anomalies"]:
        if a["citations"] and a["kind"] != "needs_review":
            out[a["citations"][0]["bill_id"]]["anomalies"].append(a["text"])
    return out
