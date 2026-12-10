"""Authenticated bill imports and grounded answers through the shared API."""

import asyncio
import hashlib
import json
import re
import time
from collections import OrderedDict
from typing import Any
from uuid import UUID

from psycopg.types.json import Jsonb

from markos_runtime.api.application import ApiFault
from markos_runtime.knowledge.bills import (
    SAMPLE,
    BillFacts,
    BillImport,
    BillQuestion,
    BillRecord,
    answer,
    extract,
    plain_text,
)
from markos_runtime.knowledge.corrections import CorrectionRequest, effective, normalise
from markos_runtime.knowledge.exports import KIND, exports
from markos_runtime.knowledge.history import answer as history_answer
from markos_runtime.knowledge.history import history, row
from markos_runtime.knowledge.objects import BillObjectError, BillStore, log_store_failure
from markos_runtime.knowledge.pdf import PdfError, read_pages
from markos_runtime.knowledge.plans import PlanRates, review
from markos_runtime.knowledge.profiles import PDF_PROFILES

PDF_PATH = "/api/v1/bills/pdf"
HISTORY_PATH = "/api/v1/bills/history"


class PageCache:
    """PDF page text by verified original fingerprint, in memory until the gateway restarts.

    Reading a PDF takes 1-4 s. Every bill read still fetches the original, checks its fingerprint
    and runs the extractor again on these pages. Only the PDF-to-text step is reused. Bounded by
    entry count and total characters, least recently used first out.
    """

    def __init__(self, entries: int = 64, chars: int = 4_000_000) -> None:
        self.entries, self.chars = entries, chars
        self.items: OrderedDict[str, list[str]] = OrderedDict()
        self.size = 0

    async def pages(self, digest: str, original: bytes) -> tuple[list[str], bool]:
        """The pages of a fingerprint-checked original, and whether they came from the cache."""
        if digest in self.items:
            self.items.move_to_end(digest)
            return list(self.items[digest]), True
        pages = await read_pages(original)
        size = sum(map(len, pages))
        if size <= self.chars:
            self.items[digest] = list(pages)
            self.size += size
            while len(self.items) > self.entries or self.size > self.chars:
                _, old = self.items.popitem(last=False)
                self.size -= sum(map(len, old))
        return pages, False


def log_read_timing(
    started: float, fetched: float, size: int, pages: int, cached: bool = False
) -> None:
    """One JSON line of durations and sizes for a bill read; never IDs, names or content."""
    event = {
        "component": "bills",
        "event": "bill_read",
        "fetch_ms": round((fetched - started) * 1000),
        "parse_ms": round((time.monotonic() - fetched) * 1000),
        "kb": size // 1024,
        "pages": pages,
        "cached": cached,
    }
    print(json.dumps(event), flush=True)


def present(record: dict[str, Any]) -> dict[str, Any]:
    """A stored bill plus its effective view: corrections applied, totals checked again."""
    bill = BillRecord.from_wire(json.dumps(record).encode())
    view = effective(bill.report, bill.corrections)
    return {**record, "effective": view.model_dump(mode="json")}


class BillRoutes:
    def __init__(self, api: Any, objects: BillStore, plan_review: bool = False) -> None:
        self.api, self.objects = api, objects
        self.plan_review = plan_review
        self.cache = PageCache()

    async def handle(self, request: Any, body: bytes) -> Any:
        from fastapi.responses import JSONResponse  # type: ignore[import-not-found]

        api = self.api
        path, method = request.url.path, request.method
        params = api.query(
            request, {"owner_id", "domain", "name"} if path == PDF_PATH else {"owner_id", "domain"}
        )
        owner, domain = api.scope(params)
        ctx, binding, raw = await api.authenticate(request)
        if method == "POST":
            await api.write(request, ctx, binding, raw)
        await api.store._call(
            "bill_access",
            ctx.session_id,
            ctx.lookup_hash,
            owner,
            domain,
            method == "POST"
            and (
                path in {"/api/v1/bills", PDF_PATH}
                or path.endswith("/corrections")
                or path.endswith("/exports")
                or path.endswith("/delete")
            ),
        )
        if path == PDF_PATH:
            if method != "POST":
                raise ApiFault("not-found", 404)
            return await self.import_pdf(ctx, owner, domain, params.get("name", ""), body)
        if path == "/api/v1/bills/sample" and method == "GET":
            return JSONResponse({"name": "Sample electricity bill", "text": SAMPLE})
        if path == "/api/v1/bills":
            if method == "GET":
                items = await api.store._call(
                    "list_bills", ctx.session_id, ctx.lookup_hash, owner, domain
                )
                pending = await api.store._call(
                    "bill_erasures", ctx.session_id, ctx.lookup_hash, owner, domain
                )
                return JSONResponse({"items": items, "erasures_pending": pending})
            if method != "POST":
                raise ApiFault("not-found", 404)
            value = BillImport.from_wire(body)
            report = extract(value.text)
            try:
                digest = await asyncio.to_thread(
                    self.objects.put, owner, domain, value.text.encode()
                )
            except (BillObjectError, OSError) as error:
                log_store_failure("save", error)
                raise ApiFault("bill-source-unavailable", 503) from None
            result = await api.store._call(
                "save_bill",
                ctx.session_id,
                ctx.lookup_hash,
                owner,
                domain,
                value.name,
                digest,
                Jsonb(report.model_dump(mode="json")),
            )
            return JSONResponse(present(result), status_code=201)
        if path == HISTORY_PATH and method == "GET":
            return JSONResponse(await self.history(ctx, owner, domain))
        if path == HISTORY_PATH + "/plan" and method == "POST" and self.plan_review:
            plan = PlanRates.from_wire(body)
            return JSONResponse(review(await self.history(ctx, owner, domain), plan))
        if path == HISTORY_PATH + "/questions" and method == "POST":
            question = BillQuestion.from_wire(body)
            view = await self.history(ctx, owner, domain)
            return JSONResponse(history_answer(view, question.question))
        match = re.fullmatch(
            r"/api/v1/bills/([a-f0-9-]{36})(/source|/questions|/corrections|/exports|/delete)?",
            path,
        )
        if not match:
            raise ApiFault("not-found", 404)
        try:
            bill_id = UUID(match[1])
        except ValueError:
            raise ApiFault("invalid", 400) from None
        if match[2] == "/delete":
            if method != "POST":
                raise ApiFault("not-found", 404)
            return JSONResponse(await self.delete(ctx, owner, domain, bill_id))
        record = await api.store._call(
            "read_bill", ctx.session_id, ctx.lookup_hash, owner, domain, bill_id
        )
        bill = BillRecord.from_wire(json.dumps(record).encode())
        # Every result verifies the original; corrupt/missing evidence cannot produce an answer.
        pdf = bill.report.extractor in PDF_PROFILES
        started = time.monotonic()
        try:
            original = await asyncio.to_thread(
                self.objects.read, owner, domain, bill.source_sha256, ".pdf" if pdf else ".txt"
            )
        except (BillObjectError, OSError) as error:
            log_store_failure("read", error)
            raise ApiFault("bill-source-unavailable", 503) from None
        fetched = time.monotonic()
        pages: list[str] = []
        cached = False
        if pdf:
            try:
                # objects.read has checked the bytes against source_sha256.
                pages, cached = await self.cache.pages(bill.source_sha256, original)
            except PdfError:
                log_read_timing(started, fetched, len(original), 0)
                raise ApiFault("bill-evidence-unavailable", 503) from None
        log_read_timing(started, fetched, len(original), len(pages), cached)
        current = (
            PDF_PROFILES[bill.report.extractor][1](pages, bill.source_sha256)
            if pdf
            else extract(original.decode())
        )
        if bill.report != current:
            raise ApiFault("bill-evidence-unavailable", 503)
        # Later extractions are rechecked against the original the same way.
        read_exports = exports(bill.report.extractor, pages) if pdf else []
        for extraction in bill.extractions:
            if extraction.kind == KIND and extraction.facts != read_exports:
                raise ApiFault("bill-evidence-unavailable", 503)
        if match[2] == "/exports" and method == "POST":
            if not self.plan_review:
                raise ApiFault("not-found", 404)
            if not read_exports:
                raise ApiFault("invalid", 400)
            result = await api.store._call(
                "add_bill_extraction",
                ctx.session_id,
                ctx.lookup_hash,
                owner,
                domain,
                bill_id,
                KIND,
                Jsonb([f.model_dump(mode="json") for f in read_exports]),
            )
            return JSONResponse(present(result), status_code=201)
        if match[2] == "/questions" and method == "POST":
            question = BillQuestion.from_wire(body)
            return JSONResponse(answer(effective(bill.report, bill.corrections), question.question))
        if match[2] == "/corrections" and method == "POST":
            change = CorrectionRequest.from_wire(body)
            if change.key not in {f.key for f in bill.report.facts}:
                raise ApiFault("invalid", 400)
            try:
                corrected = None if change.value is None else normalise(change.key, change.value)
            except ValueError:
                raise ApiFault("invalid", 400) from None
            result = await api.store._call(
                "correct_bill",
                ctx.session_id,
                ctx.lookup_hash,
                owner,
                domain,
                bill_id,
                change.key,
                corrected,
                change.reason.strip(),
            )
            return JSONResponse(present(result), status_code=201)
        if method != "GET":
            raise ApiFault("not-found", 404)
        if match[2] == "/source" and pdf:
            return JSONResponse(
                {
                    "source_sha256": bill.source_sha256,
                    "pages": [
                        {"page": n, "lines": page.splitlines()} for n, page in enumerate(pages, 1)
                    ],
                }
            )
        if match[2] == "/source":
            return JSONResponse(
                {"source_sha256": bill.source_sha256, "lines": original.decode().splitlines()}
            )
        if match[2]:
            raise ApiFault("not-found", 404)
        return JSONResponse(present(record))

    async def delete(self, ctx: Any, owner: UUID, domain: str, bill_id: UUID) -> dict[str, Any]:
        """Delete the bill, then erase its original and any earlier ones still pending."""
        store = self.api.store
        pending = await store._call(
            "delete_bill", ctx.session_id, ctx.lookup_hash, owner, domain, bill_id
        )
        for item in pending:
            entry = {"kind": "bill", "owner_id": str(owner), "domain": domain, **item}
            try:
                await asyncio.to_thread(
                    self.objects.log_tombstone,
                    owner,
                    domain,
                    "bill-" + item["source_sha256"],
                    json.dumps(entry, sort_keys=True).encode(),
                )
                await asyncio.to_thread(
                    self.objects.delete, owner, domain, item["source_sha256"], item["suffix"]
                )
            except (BillObjectError, OSError) as error:
                log_store_failure("erase", error)
                # The bill is gone. Its original stays listed as pending until a retry erases it.
                raise ApiFault("bill-erasure-pending", 503) from None
            await store._call(
                "bill_erased", ctx.session_id, ctx.lookup_hash, owner, domain, item["source_sha256"]
            )
        return {"bill_id": str(bill_id), "deleted": True}

    async def history(self, ctx: Any, owner: UUID, domain: str) -> dict[str, Any]:
        """All bills in period order. Each original must pass its integrity check.

        The history does not parse every PDF again: one request may cover 500 bills. A bill whose
        original is missing or changed is listed without figures. The bill page still rechecks its
        report against the original in full.
        """
        records = await self.api.store._call(
            "bill_history", ctx.session_id, ctx.lookup_hash, owner, domain
        )
        rows = []
        for record in records:
            bill = BillRecord.from_wire(json.dumps(record).encode())
            suffix = ".pdf" if bill.report.extractor in PDF_PROFILES else ".txt"
            try:
                await asyncio.to_thread(
                    self.objects.read, owner, domain, bill.source_sha256, suffix
                )
                view: BillFacts | None = effective(bill.report, bill.corrections)
            except (BillObjectError, OSError) as error:
                log_store_failure("history", error)
                view = None
            rows.append(row(bill.bill_id, bill.name, view, bill.extractions))
        return history(rows)

    async def import_pdf(self, ctx: Any, owner: UUID, domain: str, name: str, body: bytes) -> Any:
        from fastapi.responses import JSONResponse

        api = self.api
        try:
            name = plain_text(name)
        except ValueError:
            raise ApiFault("invalid", 400) from None
        if len(name) > 120:
            raise ApiFault("invalid", 400)
        try:
            pages = await read_pages(body)
        except PdfError as error:
            raise ApiFault(
                "bill-pdf-" + error.code, 413 if error.code == "too-large" else 422
            ) from None
        profile = next((p for p in PDF_PROFILES.values() if p[0](pages)), None)
        if profile is None:
            raise ApiFault("bill-pdf-unsupported-supplier", 422)
        report: BillFacts = profile[1](pages, hashlib.sha256(body).hexdigest())
        try:
            digest = await asyncio.to_thread(self.objects.put, owner, domain, body, ".pdf")
        except (BillObjectError, OSError) as error:
            log_store_failure("save", error)
            raise ApiFault("bill-source-unavailable", 503) from None
        result = await api.store._call(
            "save_bill",
            ctx.session_id,
            ctx.lookup_hash,
            owner,
            domain,
            name,
            digest,
            Jsonb(report.model_dump(mode="json")),
        )
        return JSONResponse(present(result), status_code=201)
