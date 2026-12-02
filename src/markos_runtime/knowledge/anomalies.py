"""Unusual bills in the history: fixed rules, each with an explanation and the bills it cites.

The baseline is the bill for the same months last year when one exists, otherwise the bill
just before. Thresholds are fixed. A figure that is not established is never compared.
"""

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

USAGE_JUMP = Decimal("0.30")
COST_JUMP = Decimal("0.30")
EXPORT_DROP = Decimal("0.50")
# A bill counts as "same months last year" when its midpoint is this close to one year earlier.
SEASON_WINDOW = timedelta(days=45)


def midpoint(r: dict[str, Any]) -> date:
    start, end = date.fromisoformat(r["start"]), date.fromisoformat(r["end"])
    return start + (end - start) / 2


def export_per_day(r: dict[str, Any]) -> Decimal | None:
    value = r["figures"]["export_credit"]["value"]
    if value is None or not r["days"]:
        return None
    return abs(Decimal(value)) / Decimal(r["days"])


def baseline(r: dict[str, Any], earlier: list[dict[str, Any]]) -> tuple[dict[str, Any], str] | None:
    target = midpoint(r) - timedelta(days=365)
    seasonal = [e for e in earlier if abs(midpoint(e) - target) <= SEASON_WINDOW]
    if seasonal:
        return min(seasonal, key=lambda e: abs(midpoint(e) - target)), "the same months last year"
    if earlier:
        return earlier[-1], "the bill before"
    return None


def cite(r: dict[str, Any]) -> dict[str, Any]:
    return {"bill_id": r["bill_id"], "name": r["name"], "period": f"{r['start']} to {r['end']}"}


def label(r: dict[str, Any]) -> str:
    return f"{r['name']} ({r['start']} to {r['end']})"


def percent(change: Decimal) -> str:
    return f"{(abs(change) * 100).quantize(Decimal('1'))}%"


def anomalies(view: dict[str, Any]) -> list[dict[str, Any]]:
    dated = [r for r in view["items"] if r["start"] and r["available"]]
    found: list[dict[str, Any]] = []
    for i, r in enumerate(dated):
        if r["review"]:
            found.append(
                {
                    "kind": "needs_review",
                    "text": f"{label(r)} needs review: "
                    + " ".join(n.removeprefix("Needs review: ") for n in r["review"]),
                    "citations": [cite(r)],
                }
            )
        base = baseline(r, dated[:i])
        if base is None:
            continue
        b, against = base
        checks = [
            ("usage_jump", "Usage", r["kwh_per_day"], b["kwh_per_day"], USAGE_JUMP, " kWh a day"),
            ("cost_jump", "Cost", r["cost_per_day"], b["cost_per_day"], COST_JUMP, " a day"),
        ]
        for kind, name, now, then, limit, unit in checks:
            if now is None or then is None or Decimal(then) == 0:
                continue
            change = (Decimal(now) - Decimal(then)) / Decimal(then)
            if abs(change) <= limit:
                continue
            money = "$" if kind == "cost_jump" else ""
            direction = "rose" if change > 0 else "fell"
            found.append(
                {
                    "kind": kind,
                    "text": (
                        f"{name} {direction} {percent(change)} in {label(r)}: {money}{now}{unit}, "
                        f"against {money}{then}{unit} in {label(b)}, {against}."
                    ),
                    "citations": [cite(r), cite(b)],
                }
            )
        now_x, then_x = export_per_day(r), export_per_day(b)
        if now_x is not None and then_x:
            change = (now_x - then_x) / then_x
            if change < -EXPORT_DROP:
                found.append(
                    {
                        "kind": "export_drop",
                        "text": (
                            f"Solar export credit fell {percent(change)} in {label(r)}: "
                            f"${now_x.quantize(Decimal('0.01'))} a day, against "
                            f"${then_x.quantize(Decimal('0.01'))} a day in {label(b)}, {against}. "
                            "Check the solar system and the meter."
                        ),
                        "citations": [cite(r), cite(b)],
                    }
                )
    for notice in view["notices"]:
        if notice.startswith(("Gap:", "Overlap:")):
            found.append({"kind": "period", "text": "Needs review. " + notice, "citations": []})
    return found
