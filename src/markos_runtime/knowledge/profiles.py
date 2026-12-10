"""Supplier PDF profiles by extractor name: (recognises the pages, extracts the facts)."""

from collections.abc import Callable

from markos_runtime.knowledge.amber import extract_amber, extract_amber_v2, is_amber
from markos_runtime.knowledge.bills import BillFacts
from markos_runtime.knowledge.origin import extract_origin, is_origin

PDF_PROFILES: dict[
    str, tuple[Callable[[list[str]], bool], Callable[[list[str], str], BillFacts]]
] = {
    # Import uses the first profile that recognises the pages; reading again uses the stored name.
    "amber-pdf-v2": (is_amber, extract_amber_v2),
    "amber-pdf-v1": (is_amber, extract_amber),
    "origin-pdf-v1": (is_origin, extract_origin),
}
