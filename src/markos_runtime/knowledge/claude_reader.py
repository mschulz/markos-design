"""Claude bill reader, slice 1: Claude proposes cited figures, code checks every one.

Claude returns each figure with its page, line and the exact quoted line. A figure counts
only when the quote is that line, the value is in the quote, and the supplier's totals
arithmetic holds. Claude never decides whether a figure is correct.
"""

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

import httpx2  # type: ignore[import-not-found,unused-ignore]

from markos_runtime.knowledge import amber, origin
from markos_runtime.knowledge.bills import BillKey

API_URL = "https://api.anthropic.com/v1/messages"
MODEL = "claude-sonnet-5-5"


@dataclass
class Supplier:
    name: str
    labels: dict[BillKey, str]
    money: set[BillKey]
    summed: set[BillKey]
    credits: set[BillKey]
    zero_if_absent: set[BillKey]

    def totals_problems(self, values: dict[BillKey, Decimal]) -> list[str]:
        if self.name == "Amber Electric":
            return amber.totals_problems(values)
        return origin.totals_problems(values)


AMBER = Supplier(
    "Amber Electric",
    amber.LABELS,
    amber.MONEY,
    set(),
    set(),
    {*amber.CHARGE_LINES, *amber.CREDIT_LINES},
)
ORIGIN = Supplier(
    "Origin Energy",
    origin.LABELS,
    origin.MONEY,
    origin.SUMMED | {"usage_kwh"},
    origin.CREDITS,
    {"meter_charge", "brought_forward"},
)


def supplier_of(pages: list[str]) -> Supplier:
    return AMBER if amber.is_amber(pages) else ORIGIN


def numbered(pages: list[str]) -> str:
    """The same numbering readers and the app use: page.splitlines(), from 1."""
    out = []
    for p, page in enumerate(pages, 1):
        out.append(f"Page {p}")
        out.extend(f"{n}: {line}" for n, line in enumerate(page.splitlines(), 1))
    return "\n".join(out)


def tool(supplier: Supplier) -> dict[str, Any]:
    keys = list(supplier.labels)
    return {
        "name": "record_bill_figures",
        "description": "Record each bill figure with the exact lines it comes from.",
        "input_schema": {
            "type": "object",
            "properties": {
                "figures": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "key": {"type": "string", "enum": keys},
                            "value": {"type": "string"},
                            "rows": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "page": {"type": "integer"},
                                        "line": {"type": "integer"},
                                        "quote": {"type": "string"},
                                        "value": {"type": "string"},
                                    },
                                    "required": ["page", "line", "quote", "value"],
                                },
                            },
                        },
                        "required": ["key", "value", "rows"],
                    },
                }
            },
            "required": ["figures"],
        },
    }


def prompt(supplier: Supplier, pages: list[str]) -> str:
    keys = "\n".join(f"- {k}: {label}" for k, label in supplier.labels.items())
    return (
        f"This is the text of a {supplier.name} electricity bill, as numbered lines per page.\n"
        "Record these figures with record_bill_figures:\n"
        f"{keys}\n\n"
        "Rules:\n"
        "- Each row cites one page and line number, and quotes that whole line exactly.\n"
        "- A row's value is the number on that line, as printed, with its minus sign.\n"
        "  Money is like 93.77 or -12.30, without $ or commas. kWh is the number only.\n"
        "- When a figure is split over several rows (for example two rate periods), give one\n"
        "  row per line. The figure's value is then the sum of the rows.\n"
        "- period is 'YYYY-MM-DD to YYYY-MM-DD'. due_date is 'YYYY-MM-DD'.\n"
        "- Leave out a figure the bill does not show. Never guess or calculate one.\n\n"
        + numbered(pages)
    )


def ask_claude(api_key: str, supplier: Supplier, pages: list[str], model: str) -> dict[str, Any]:
    body = {
        "model": model,
        "max_tokens": 4096,
        "tools": [tool(supplier)],
        "tool_choice": {"type": "tool", "name": "record_bill_figures"},
        "messages": [{"role": "user", "content": prompt(supplier, pages)}],
    }
    headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01"}
    response = httpx2.post(API_URL, json=body, headers=headers, timeout=120.0)
    response.raise_for_status()
    reply = response.json()
    figures = next(c for c in reply["content"] if c["type"] == "tool_use")["input"]["figures"]
    return {"figures": figures, "usage": reply["usage"]}


MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def date_forms(day: date) -> list[str]:
    mon = MONTHS[day.month - 1]
    full = day.strftime("%B")
    return [
        day.strftime("%d/%m/%Y"),
        f"{day.day:02d} {mon} {day.year}",
        f"{day.day} {mon} {day.year}",
        f"{day.day:02d} {full} {day.year}",
        f"{day.day} {full} {day.year}",
        f"{day.day:02d} {mon} {day.year % 100:02d}",
    ]


def compact(text: str) -> str:
    return text.replace(",", "").replace(" ", "")


def number_in(quote: str, value: Decimal, money: bool) -> bool:
    if money:
        found = re.findall(r"(-?)\$(-?)([0-9]+\.[0-9]{2})", compact(quote))
        return any(Decimal(n) * (-1 if a or b else 1) == value for a, b, n in found)
    found = re.findall(r"(-?[0-9]+(?:\.[0-9]+)?)kWh", compact(quote))
    return any(Decimal(n) == value for n in found)


def dates_in(quotes: str, days: list[date]) -> bool:
    text = " ".join(quotes.split())
    flat = compact(quotes)
    return all(any(form in text or compact(form) in flat for form in date_forms(d)) for d in days)


@dataclass
class Checked:
    values: dict[BillKey, Decimal | str] = field(default_factory=dict)
    failed: dict[BillKey, str] = field(default_factory=dict)
    totals: str = "not checked"


def check(supplier: Supplier, pages: list[str], figures: list[dict[str, Any]]) -> Checked:
    """Keep a figure only when every row's quote is its cited line and holds its value."""
    lines = [page.splitlines() for page in pages]
    out = Checked()
    for fig in figures:
        key: BillKey = fig["key"]
        if key in out.values or key in out.failed:
            out.failed[key] = "given twice"
            out.values.pop(key, None)
            continue
        rows = fig["rows"]
        if not rows:
            out.failed[key] = "no cited line"
            continue
        reason = ""
        for row in rows:
            p, n = row["page"], row["line"]
            if not (1 <= p <= len(lines) and 1 <= n <= len(lines[p - 1])):
                reason = "cited line does not exist"
            elif " ".join(row["quote"].split()) != " ".join(lines[p - 1][n - 1].split()):
                reason = "quote is not the cited line"
            if reason:
                break
        if reason:
            out.failed[key] = reason
            continue
        quotes = " ".join(lines[r["page"] - 1][r["line"] - 1] for r in rows)
        if key in {"period", "due_date"}:
            days = [date.fromisoformat(d) for d in fig["value"].split(" to ")]
            if dates_in(quotes, days):
                out.values[key] = fig["value"]
            else:
                out.failed[key] = "date is not in the quoted lines"
            continue
        money = key != "usage_kwh"
        row_values = [Decimal(r["value"]) for r in rows]
        quoted = [lines[r["page"] - 1][r["line"] - 1] for r in rows]
        if not all(number_in(q, v, money) for q, v in zip(quoted, row_values, strict=True)):
            out.failed[key] = "value is not in the quoted line"
            continue
        if len(rows) > 1 and key not in supplier.summed:
            if len(set(row_values)) > 1:
                out.failed[key] = "rows disagree"
                continue
            total = row_values[0]
        else:
            total = sum(row_values, Decimal(0))
        out.values[key] = abs(total) if key in supplier.credits else total
    money_values = {
        k: v for k, v in out.values.items() if isinstance(v, Decimal) and k in supplier.money
    }
    for key in supplier.zero_if_absent:
        if key not in out.failed:
            money_values.setdefault(key, Decimal(0))
    if money_values.keys() >= supplier.money:
        problems = supplier.totals_problems(money_values)
        out.totals = "ok" if not problems else "fail: " + "; ".join(problems)
    return out
