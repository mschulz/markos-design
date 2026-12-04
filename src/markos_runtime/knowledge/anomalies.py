"""Unusual bills in the history: fixed rules, each with an explanation and the bills it cites.

The baseline is the bill for the same months last year when one exists, otherwise the bill
just before. Only earlier bills that end before this bill starts, have no review notes and
have the figure established are baselines. A bill with review notes is flagged, not compared.
"""

import re
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

USAGE_JUMP = Decimal("0.30")
COST_JUMP = Decimal("0.30")
EXPORT_DROP = Decimal("0.50")


def midpoint(r: dict[str, Any]) -> date:
    start, end = date.fromisoformat(r["start"]), date.fromisoformat(r["end"])
    return start + (end - start) / 2


def export_per_day(r: dict[str, Any]) -> Decimal | None:
    value = r["figures"]["export_credit"]["value"]
    if value is None or not r["days"]:
        return None
    return abs(Decimal(value)) / Decimal(r["days"])


def last_year(r: dict[str, Any], earlier: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The earlier bill whose midpoint is closest to one year before, within half this bill."""
    target = midpoint(r) - timedelta(days=365)
    window = timedelta(days=r["days"] / 2)
    seasonal = [e for e in reversed(earlier) if abs(midpoint(e) - target) <= window]
    return min(seasonal, key=lambda e: abs(midpoint(e) - target)) if seasonal else None


def baseline(r: dict[str, Any], earlier: list[dict[str, Any]]) -> tuple[dict[str, Any], str] | None:
    seasonal = last_year(r, earlier)
    if seasonal:
        return seasonal, "the same months last year"
    if earlier:  # The bill that ends last; a later upload wins a tie.
        return max(reversed(earlier), key=lambda e: e["end"]), "the bill before"
    return None


def cite(r: dict[str, Any]) -> dict[str, Any]:
    period = f"{r['start']} to {r['end']}" if r["start"] else "period not established"
    return {"bill_id": r["bill_id"], "name": r["name"], "period": period}


def label(r: dict[str, Any]) -> str:
    return f"{r['name']} ({r['start']} to {r['end']})" if r["start"] else r["name"]


def percent(change: Decimal) -> str:
    return f"{(abs(change) * 100).quantize(Decimal('1'))}%"


def per_day(key: str) -> Callable[[dict[str, Any]], Decimal | None]:
    return lambda r: None if r[key] is None else Decimal(r[key])


def money(value: Decimal) -> str:
    return f"${value.quantize(Decimal('0.01'))}"


# kind, name, figure, limit, format, whether only a drop counts
CHECKS: list[
    tuple[
        str,
        str,
        Callable[[dict[str, Any]], Decimal | None],
        Decimal,
        Callable[[Decimal], str],
        bool,
    ]
] = [
    ("usage_jump", "Usage", per_day("kwh_per_day"), USAGE_JUMP, lambda v: f"{v} kWh a day", False),
    ("cost_jump", "Cost", per_day("cost_per_day"), COST_JUMP, lambda v: f"{money(v)} a day", False),
    (
        "export_drop",
        "Solar export credit",
        export_per_day,
        EXPORT_DROP,
        lambda v: f"{money(v)} a day",
        True,
    ),
]


def anomalies(view: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    """The flags, and how many bills were compared with an earlier bill."""
    found: list[dict[str, Any]] = []
    for r in view["items"]:
        if not r["available"]:
            text = f"{r['name']} needs review: its original failed a check, so it is not compared."
            found.append({"kind": "needs_review", "text": text, "citations": [cite(r)]})
        elif r["review"]:
            notes = " ".join(re.sub(r"^Needs review[^:]*: ", "", n) for n in r["review"])
            text = f"{label(r)} needs review: {notes}"
            found.append({"kind": "needs_review", "text": text, "citations": [cite(r)]})
    dated = [r for r in view["items"] if r["start"] and r["available"]]
    compared: set[str] = set()
    for i, r in enumerate(dated):
        if r["review"]:
            continue
        earlier = [e for e in dated[:i] if e["end"] < r["start"] and not e["review"]]
        for kind, name, figure, limit, show, drop_only in CHECKS:
            now = figure(r)
            base = baseline(r, [e for e in earlier if (figure(e) or 0) > 0])
            if now is None or now < 0 or base is None:
                continue
            b, against = base
            then = figure(b)
            assert then is not None
            compared.add(r["bill_id"])
            change = (now - then) / then
            if (change >= -limit) if drop_only else (abs(change) <= limit):
                continue
            direction = "rose" if change > 0 else "fell"
            found.append(
                {
                    "kind": kind,
                    "text": (
                        f"{name} {direction} {percent(change)} in {label(r)}: {show(now)}, "
                        f"against {show(then)} in {label(b)}, {against}."
                    ),
                    "citations": [cite(r), cite(b)],
                }
            )
    for p in view["periods"]:
        found.append(
            {"kind": "period", "text": "Needs review. " + p["text"], "citations": p["citations"]}
        )
    return found, len(compared)
