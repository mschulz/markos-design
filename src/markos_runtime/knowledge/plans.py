"""Plan review: what each past bill would have cost at rates the owner enters.

Every input is either a cited bill figure or a rate the owner typed. Nothing is looked up or
guessed, and nothing is stored. A bill without a clear period, used kWh, exported kWh or total
is listed as not established and is left out of the summary.
"""

from decimal import Decimal
from typing import Any

from pydantic import Field, field_validator

from markos_runtime.contracts.control import ControlValue
from markos_runtime.knowledge.anomalies import cite
from markos_runtime.knowledge.bills import plain_text

RATE = r"^[0-9]{1,4}(?:\.[0-9]{1,4})?$"
CENT = Decimal("0.01")
NOTES = [
    "Estimates use the rates you entered, including GST. They are not a quote.",
    "The entered plan is one flat usage rate. Time-of-use, demand charges, discounts, rebates "
    "and one-off credits are not in the estimate.",
    "The subscription is counted per day: the monthly amount times 12, divided by 365.",
]


class PlanRates(ControlValue):
    name: str = Field(min_length=1, max_length=60)
    usage_cents_per_kwh: str = Field(pattern=RATE)
    supply_cents_per_day: str = Field(pattern=RATE)
    feed_in_cents_per_kwh: str = Field(pattern=RATE)
    subscription_per_month: str = Field(default="0", pattern=RATE)

    @field_validator("name")
    @classmethod
    def plain(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a plan name is required")
        return plain_text(value.strip())


def dollars(value: Decimal) -> str:
    sign = "-" if value < 0 else ""
    return f"{sign}${abs(value).quantize(CENT)}"


def estimate(r: dict[str, Any], plan: PlanRates) -> tuple[Decimal | None, str]:
    """The bill's cost at the entered rates, or None and the reason it is not established."""
    if not r["available"]:
        return None, "Not established: the original failed its check."
    if not r["days"]:
        return None, "Not established: the billing period is not clear."
    used = r["figures"]["usage_kwh"]["value"]
    if used is None:
        return None, "Not established: electricity used is not established."
    if r["figures"]["bill_total"]["value"] is None:
        return None, "Not established: the bill total is not established."
    if r["demand_charge"] and Decimal(r["demand_charge"]) != 0:
        return None, "Not comparable: the entered plan does not cover this bill's demand charge."
    if r["export_kwh"] is None:
        reason = "not read yet" if r["exports_pending"] else "not established"
        return None, f"Not established: solar exported is {reason}."
    days = Decimal(r["days"])
    cost = (
        Decimal(used) * Decimal(plan.usage_cents_per_kwh) / 100
        + days * Decimal(plan.supply_cents_per_day) / 100
        + Decimal(plan.subscription_per_month) * 12 * days / 365
        - Decimal(r["export_kwh"]) * Decimal(plan.feed_in_cents_per_kwh) / 100
    )
    return cost.quantize(CENT), ""


def review(view: dict[str, Any], plan: PlanRates) -> dict[str, Any]:
    rows, compared, skipped = [], [], []
    for r in view["items"]:
        cost, reason = estimate(r, plan)
        total = r["figures"].get("bill_total", {}).get("value")
        item = {
            "bill": cite(r),
            "actual": None if total is None else dollars(Decimal(total)),
            "estimate": None if cost is None else dollars(cost),
            "difference": None,
            "note": reason,
        }
        if cost is None:
            skipped.append(r["name"])
        else:
            change = cost - Decimal(total)
            item["difference"] = dollars(change)
            compared.append(change)
        rows.append(item)
    if not compared:
        summary = "No bill has the figures needed for an estimate."
    else:
        change = sum(compared, Decimal(0))
        if change == 0:
            result = "the same in total as you were billed"
        else:
            direction = "more" if change > 0 else "less"
            result = f"{dollars(abs(change))} {direction} in total than you were billed"
        summary = f"At the rates for {plan.name}, {len(compared)} bill(s) would have cost {result}."
    if skipped:
        summary += " Not included: " + ", ".join(skipped) + "."
    return {"plan": plan.name, "summary": summary, "rows": rows, "notes": NOTES}
