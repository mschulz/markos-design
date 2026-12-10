"""Solar exported kWh: a later extraction kept beside a bill's stored report (kind `exports-v1`).

The stored report never changes, so this reading lives in its own row. Every bill read runs it
again on the original and must get the same facts. Only Origin and Amber PDF bills show exports.
"""

import re
from decimal import Decimal

from markos_runtime.knowledge.amber import (
    RATE,
    SUMMARY_TITLE,
    SUMMARY_TITLES_V2,
    amount,
    unspace,
    unspace_v2,
)
from markos_runtime.knowledge.bills import Evidence, Fact, FactState
from markos_runtime.knowledge.origin import Reader

KIND = "exports-v1"
READERS = {"origin-pdf-v1", "amber-pdf-v1", "amber-pdf-v2"}
AMBER = re.compile(rf"Solar Exports (?P<kwh>{RATE}) kWh {RATE} \$/kWh {amount('credit')}")


def amber_exports(pages: list[str], v2: bool = False) -> list[tuple[Decimal, Evidence]]:
    titles, norm = (SUMMARY_TITLES_V2, unspace_v2) if v2 else ({SUMMARY_TITLE}, unspace)
    found = []
    for number, page in enumerate(pages, 1):
        if page.splitlines()[:1] not in [[t] for t in titles]:
            continue
        for n, quote in enumerate(page.splitlines(), 1):
            match = AMBER.fullmatch(norm(quote))
            if match:
                evidence = Evidence(schema_version=1, page=number, line=n, quote=quote)
                found.append((Decimal(match["kwh"]), evidence))
    return found


def exports(extractor: str, pages: list[str]) -> list[Fact]:
    """The exported-kWh fact, or nothing for a bill format without exports."""
    if extractor not in READERS:
        return []
    if extractor == "origin-pdf-v1":
        reader = Reader(pages)
        reader.read()
        # One exports table per rate period, so the rows add up.
        found = reader.exported
        value = sum((v for v, _ in found), Decimal(0))
    else:
        found = amber_exports(pages, extractor == "amber-pdf-v2")
        value = found[0][0] if found else Decimal(0)
    state: FactState = "found" if found else "missing"
    if extractor.startswith("amber-") and len({v for v, _ in found}) > 1:
        state = "conflicting"
    fact = Fact(
        schema_version=1,
        key="export_kwh",
        label="Solar exported",
        value=str(value) if state == "found" else None,
        unit="kWh",
        state=state,
        evidence=[e for _, e in found],
    )
    return [fact]
