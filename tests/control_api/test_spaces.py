"""Spaces bill object adapter: SigV4 vector, in-process refusals, and a disposable SeaweedFS S3."""

import asyncio
import hashlib
import json
import os
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx2  # type: ignore[import-not-found,unused-ignore]
import pytest

from markos_runtime.knowledge.objects import LIMITS, BillObjectError, log_store_failure
from markos_runtime.knowledge.spaces import (
    EMPTY_SHA256,
    MirroredObjects,
    SpacesObjects,
    authorization,
    copy_originals,
)

OWNER = uuid4()
BODY = b"Synthetic bill: 412 kWh, total $123.45\n"
DIGEST = hashlib.sha256(BODY).hexdigest()


def test_signature_matches_the_aws_sigv4_example() -> None:
    # "GET Object" example from the AWS S3 SigV4 header-based authentication documentation.
    headers = {
        "host": "examplebucket.s3.amazonaws.com",
        "range": "bytes=0-9",
        "x-amz-content-sha256": EMPTY_SHA256,
        "x-amz-date": "20130524T000000Z",
    }
    value = authorization(
        "GET",
        "/test.txt",
        headers,
        access_key="AKIAIOSFODNN7EXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        region="us-east-1",
    )
    assert value.endswith(
        "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date,"
        " Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
    )


def adapter(handler: Callable[[httpx2.Request], httpx2.Response], **extra: Any) -> SpacesObjects:
    return SpacesObjects(
        "https://syd1.example.test",
        "syd1",
        "markos-bills",
        "synthetic-key",
        "synthetic-secret",
        clock=lambda: datetime(2030, 1, 2, 3, 4, 5, tzinfo=UTC),
        transport=httpx2.MockTransport(handler),
        **extra,
    )


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://syd1.example.test",
        "https://syd1.example.test/bucket",
        "https://user:pass@syd1.example.test",
        "https://syd1.example.test?x=1",
        "ftp://syd1.example.test",
    ],
)
def test_endpoint_must_be_https_origin(endpoint: str) -> None:
    with pytest.raises(BillObjectError):
        SpacesObjects(endpoint, "syd1", "markos-bills", "k", "s")


@pytest.mark.parametrize(
    ("bucket", "region", "key", "secret"),
    [
        ("Bad_Bucket", "syd1", "k", "s"),
        ("ok-bucket", "SYD 1", "k", "s"),
        ("ok-bucket", "syd1", "", "s"),
    ],
)
def test_settings_are_validated(bucket: str, region: str, key: str, secret: str) -> None:
    with pytest.raises(BillObjectError):
        SpacesObjects("https://syd1.example.test", region, bucket, key, secret)


def test_secret_is_not_in_repr() -> None:
    assert "synthetic-secret" not in repr(adapter(lambda r: httpx2.Response(404)))


def test_requests_are_signed_scoped_and_private() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(404 if request.method == "GET" else 200)

    assert adapter(handler).put(OWNER, "personal", BODY) == DIGEST
    get, put = seen
    assert put.url.path == f"/markos-bills/bills/{OWNER}/personal/{DIGEST}.txt"
    assert put.headers["x-amz-acl"] == "private"
    assert put.headers["x-amz-content-sha256"] == DIGEST
    assert put.headers["authorization"].startswith(
        "AWS4-HMAC-SHA256 Credential=synthetic-key/20300102/syd1/s3/aws4_request,"
    )
    assert get.headers["x-amz-content-sha256"] == EMPTY_SHA256


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (200, BODY + b"changed"),  # wrong content under the hash name
        (200, b""),  # empty
        (200, b"x" * (LIMITS[".txt"] + 1)),  # too large
        (302, b""),  # redirect, never followed
        (403, b""),
        (404, b""),
        (500, b""),
    ],
)
def test_bad_reads_are_refused(status: int, body: bytes) -> None:
    objects = adapter(lambda r: httpx2.Response(status, content=body))
    with pytest.raises(BillObjectError):
        objects.read(OWNER, "personal", DIGEST)


def test_existing_object_with_other_bytes_fails_put() -> None:
    objects = adapter(lambda r: httpx2.Response(200, content=b"other"))
    with pytest.raises(BillObjectError, match="integrity"):
        objects.put(OWNER, "personal", BODY)


def put_refused(request: httpx2.Request) -> httpx2.Response:
    # A read-only key: the existence check finds nothing, the upload is refused.
    return httpx2.Response(404 if request.method == "GET" else 403)


@pytest.mark.parametrize(
    ("handler", "call", "step", "status"),
    [
        (put_refused, "put", "write", 403),
        (lambda r: httpx2.Response(403), "read", "read", 403),
        (lambda r: httpx2.Response(404), "read", "missing", None),
        (lambda r: httpx2.Response(200, content=b"other"), "read", "integrity", None),
        (lambda r: httpx2.Response(500), "delete", "delete", 500),
    ],
)
def test_errors_name_the_failed_step(
    handler: Callable[[httpx2.Request], httpx2.Response], call: str, step: str, status: int | None
) -> None:
    objects = adapter(handler)
    with pytest.raises(BillObjectError) as caught:
        if call == "put":
            objects.put(OWNER, "personal", BODY)
        elif call == "read":
            objects.read(OWNER, "personal", DIGEST)
        else:
            objects.delete(OWNER, "personal", DIGEST, ".txt")
    assert (caught.value.step, caught.value.status) == (step, status)


def test_store_failure_logs_carry_only_fixed_codes(capsys: pytest.CaptureFixture[str]) -> None:
    log_store_failure("save", BillObjectError("x", "write", 403))
    log_store_failure("read", OSError(str(OWNER)))
    log_store_failure("save", BillObjectError("x", "write", 99999))
    log_store_failure("save", BillObjectError(str(OWNER), str(OWNER), 403))
    log_store_failure(str(OWNER), BillObjectError("x", "write", 403))
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    event = {"component": "bill_store", "event": "store_failed"}
    assert lines == [
        {**event, "action": "save", "step": "write", "status": 403},
        {**event, "action": "read", "step": "local"},
        {**event, "action": "save", "step": "write"},
    ]


def test_bill_read_timing_logs_only_durations_and_sizes(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from markos_runtime.api.bills import log_read_timing

    now = time.monotonic()
    log_read_timing(now - 3.5, now - 1.25, 300 * 1024 + 7, 4)
    (line,) = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert line.keys() == {"component", "event", "fetch_ms", "parse_ms", "kb", "pages", "cached"}
    assert line["cached"] is False
    assert line["component"] == "bills" and line["event"] == "bill_read"
    assert 2200 <= line["fetch_ms"] <= 2300 and 1200 <= line["parse_ms"] < 2000
    assert line["kb"] == 300 and line["pages"] == 4


def test_page_cache_reads_each_original_once_within_its_bounds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from markos_runtime.api import bills

    reads: list[bytes] = []

    async def read_pages(body: bytes) -> list[str]:
        reads.append(body)
        return [body.decode()] * 2

    monkeypatch.setattr(bills, "read_pages", read_pages)
    cache = bills.PageCache(entries=2, chars=20)

    async def scenario() -> None:
        assert await cache.pages("a", b"aaa") == (["aaa", "aaa"], False)
        pages, hit = await cache.pages("a", b"aaa")
        assert (pages, hit) == (["aaa", "aaa"], True)
        pages.append("changed")  # a caller's change never reaches the cache
        assert await cache.pages("a", b"aaa") == (["aaa", "aaa"], True)
        await cache.pages("b", b"bbb")
        await cache.pages("c", b"ccc")  # over 2 entries: "a" goes
        assert (await cache.pages("a", b"aaa"))[1] is False
        await cache.pages("big", b"x" * 11)  # 22 characters: never kept
        assert (await cache.pages("big", b"x" * 11))[1] is False
        assert cache.size <= 20 and len(cache.items) <= 2

    asyncio.run(scenario())
    assert reads == [b"aaa", b"bbb", b"ccc", b"aaa", b"x" * 11, b"x" * 11]


def test_network_failure_is_an_object_error() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("synthetic")

    with pytest.raises(BillObjectError, match="unavailable"):
        adapter(handler).read(OWNER, "personal", DIGEST)


@pytest.mark.parametrize(
    ("owner", "domain", "digest", "suffix"),
    [
        (OWNER, "other", DIGEST, ".txt"),
        (OWNER.__class__(int=0), "personal", DIGEST, ".txt"),
        (OWNER, "personal", "../" + DIGEST[3:], ".txt"),
        (OWNER, "personal", DIGEST, ".exe"),
    ],
)
def test_scope_and_reference_are_validated(
    owner: Any, domain: str, digest: str, suffix: str
) -> None:
    objects = adapter(lambda r: pytest.fail("no request expected"))
    with pytest.raises(BillObjectError):
        objects.read(owner, domain, digest, suffix)


# One bucket per session: SeaweedFS reserves volumes for every new bucket.
@pytest.fixture(scope="session")
def s3() -> Iterator[SpacesObjects]:
    endpoint = os.environ.get("MARKOS_TEST_S3_ENDPOINT")
    if not endpoint:
        if os.environ.get("MARKOS_REQUIRE_S3_TESTS") == "1":
            pytest.fail("set MARKOS_TEST_S3_ENDPOINT to a disposable local S3 store")
        pytest.skip("set MARKOS_TEST_S3_ENDPOINT to a disposable local S3 store")
    if urlsplit(endpoint).hostname not in {"127.0.0.1", "localhost"}:
        pytest.fail("the S3 test store must be local and disposable")
    objects = SpacesObjects(
        endpoint,
        "us-east-1",
        "markos-test-" + uuid4().hex[:12],
        os.environ["MARKOS_TEST_S3_ACCESS_KEY"],
        os.environ["MARKOS_TEST_S3_SECRET_KEY"],
    )
    response = objects.request("PUT", "/" + objects.bucket)
    response.close()
    assert response.status_code == 200
    yield objects


def test_store_round_trip_dedup_and_scope(s3: SpacesObjects) -> None:
    owner, other = uuid4(), uuid4()
    assert s3.put(owner, "personal", BODY) == DIGEST
    assert s3.put(owner, "personal", BODY) == DIGEST
    assert s3.read(owner, "personal", DIGEST) == BODY
    pdf = b"%PDF-1.4 synthetic"
    pdf_digest = s3.put(owner, "work", pdf, ".pdf")
    assert s3.read(owner, "work", pdf_digest, ".pdf") == pdf
    for args in [
        (other, "personal", DIGEST),
        (owner, "work", DIGEST),
        (owner, "personal", pdf_digest),
    ]:
        with pytest.raises(BillObjectError, match="missing"):
            s3.read(*args)


def test_store_detects_tampered_original(s3: SpacesObjects) -> None:
    owner = uuid4()
    s3.put(owner, "personal", BODY)
    response = s3.request("PUT", s3.key(owner, "personal", DIGEST, ".txt"), b"tampered")
    response.close()
    assert response.status_code == 200
    with pytest.raises(BillObjectError, match="integrity"):
        s3.read(owner, "personal", DIGEST)
    with pytest.raises(BillObjectError, match="integrity"):
        s3.put(owner, "personal", BODY)


def test_store_refuses_unsigned_and_wrongly_signed_requests(s3: SpacesObjects) -> None:
    owner = uuid4()
    s3.put(owner, "personal", BODY)
    url = s3.base + s3.key(owner, "personal", DIGEST, ".txt")
    assert httpx2.get(url, trust_env=False).status_code == 403
    wrong = SpacesObjects(s3.endpoint, s3.region, s3.bucket, s3.access_key, "wrong-secret")
    with pytest.raises(BillObjectError, match="refused"):
        wrong.read(owner, "personal", DIGEST)


@pytest.mark.parametrize(
    ("status", "erased"), [(204, True), (200, True), (404, True), (403, False)]
)
def test_delete_is_signed_and_a_missing_object_counts_as_erased(status: int, erased: bool) -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(status)

    objects = adapter(handler)
    if erased:
        objects.delete(OWNER, "personal", DIGEST, ".pdf")
    else:
        with pytest.raises(BillObjectError, match="refused the delete"):
            objects.delete(OWNER, "personal", DIGEST, ".pdf")
    (request,) = seen
    assert request.method == "DELETE"
    assert request.url.path == f"/markos-bills/bills/{OWNER}/personal/{DIGEST}.pdf"
    assert request.headers["authorization"].startswith("AWS4-HMAC-SHA256 ")


def test_store_delete_erases_one_original_only(s3: SpacesObjects) -> None:
    owner = uuid4()
    s3.put(owner, "personal", BODY)
    s3.put(owner, "work", BODY)
    s3.delete(owner, "personal", DIGEST, ".txt")
    with pytest.raises(BillObjectError, match="missing"):
        s3.read(owner, "personal", DIGEST)
    s3.delete(owner, "personal", DIGEST, ".txt")  # already erased
    assert s3.read(owner, "work", DIGEST) == BODY


def backup_of(s3: SpacesObjects) -> SpacesObjects:
    """A stand-in backup bucket: the same test bucket under another prefix."""
    return SpacesObjects(s3.endpoint, s3.region, s3.bucket, s3.access_key, s3.secret_key, "backup")


def test_mirror_saves_and_erases_in_both_and_reads_the_primary(s3: SpacesObjects) -> None:
    backup = backup_of(s3)
    mirror = MirroredObjects(s3, backup)
    owner = uuid4()
    assert mirror.put(owner, "personal", BODY) == DIGEST
    assert backup.read(owner, "personal", DIGEST) == BODY
    backup.delete(owner, "personal", DIGEST, ".txt")
    assert mirror.read(owner, "personal", DIGEST) == BODY
    mirror.log_tombstone(owner, "personal", "bill-" + DIGEST, b"{}")
    mirror.delete(owner, "personal", DIGEST, ".txt")
    for store in (s3, backup):
        with pytest.raises(BillObjectError, match="missing"):
            store.read(owner, "personal", DIGEST)
        assert f"{store.prefix}-tombstones/{owner}/personal/bill-{DIGEST}.json" in (
            store.tombstone_keys()
        )


def test_a_failed_backup_write_fails_the_save(s3: SpacesObjects) -> None:
    wrong = SpacesObjects(s3.endpoint, s3.region, s3.bucket, s3.access_key, "wrong", "backup")
    with pytest.raises(BillObjectError, match="refused"):
        MirroredObjects(s3, wrong).put(uuid4(), "personal", BODY)


def test_copy_fills_gaps_both_ways_and_never_copies_unlisted_originals(
    s3: SpacesObjects,
) -> None:
    backup = backup_of(s3)
    owner = uuid4()
    pdf = b"%PDF-1.4 only in backup"
    only_primary = s3.put(owner, "personal", BODY)
    only_backup = backup.put(owner, "personal", pdf, ".pdf")
    erased = s3.put(owner, "work", b"erased bill")
    backup.log_tombstone(owner, "personal", "bill-" + erased, b"{}")
    listed = [
        (owner, "personal", only_primary, ".txt"),
        (owner, "personal", only_backup, ".pdf"),
        (owner, "personal", "0" * 64, ".pdf"),
    ]
    before = set(s3.tombstone_keys())
    counts = copy_originals(s3, backup, listed, write=False)
    assert counts["copied"] == 2 and counts["lost"] == 1 and counts["tombstones"] >= 1
    with pytest.raises(BillObjectError, match="missing"):
        backup.read(owner, "personal", only_primary)
    assert set(s3.tombstone_keys()) == before
    copy_originals(s3, backup, listed, write=True)
    assert backup.read(owner, "personal", only_primary) == BODY
    assert s3.read(owner, "personal", only_backup, ".pdf") == pdf
    with pytest.raises(BillObjectError, match="missing"):
        backup.read(owner, "work", erased)
    assert f"bills-tombstones/{owner}/personal/bill-{erased}.json" in s3.tombstone_keys()
    again = copy_originals(s3, backup, listed[:2], write=True)
    assert again == {"present": 2, "copied": 0, "lost": 0, "tombstones": 0}


def test_copy_refuses_a_tampered_original(s3: SpacesObjects) -> None:
    backup = backup_of(s3)
    owner = uuid4()
    backup.put(owner, "personal", BODY)
    response = backup.request("PUT", backup.key(owner, "personal", DIGEST, ".txt"), b"bad")
    response.close()
    with pytest.raises(BillObjectError, match="integrity"):
        copy_originals(s3, backup, [(owner, "personal", DIGEST, ".txt")], write=True)
    with pytest.raises(BillObjectError, match="missing"):
        s3.read(owner, "personal", DIGEST)


def test_the_backup_must_be_another_bucket_in_another_region() -> None:
    from pydantic import ValidationError

    from markos_runtime.control_lifecycle.production import SpacesSettings

    main = {"endpoint": "https://syd1.digitaloceanspaces.com", "region": "syd1", "bucket": "bills"}
    backup = {"endpoint": "https://sgp1.digitaloceanspaces.com", "region": "sgp1"}
    settings = SpacesSettings.model_validate(main | {"backup": backup | {"bucket": "copy"}})
    assert settings.backup is not None and settings.backup.region == "sgp1"
    for wrong in [backup | {"bucket": "bills"}, backup | {"bucket": "copy", "region": "syd1"}]:
        with pytest.raises(ValidationError, match="another bucket"):
            SpacesSettings.model_validate(main | {"backup": wrong})
