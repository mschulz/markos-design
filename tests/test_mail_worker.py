"""Mail worker pass on fakes: alert parsing, renewal, sync and kept renewals."""

import asyncio
import json

import pytest

from markos_runtime.knowledge.objects import BillObjectError
from markos_runtime.mail.ingest import Mailbox, SyncResult
from markos_runtime.mail.worker import (
    PassResult,
    WorkClaim,
    alert_history,
    log_pass_failure,
    run_once,
)
from tests.gmail_support import FakeGmail, MemoryWork

BILLS = "Label_bills"


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b'{"emailAddress": "a@example.invalid", "historyId": 1234}', 1234),
        (b'{"historyId": "1234"}', 1234),
        (b'{"historyId": 0}', None),
        (b'{"historyId": -5}', None),
        (b'{"historyId": 1.5}', None),
        (b'{"historyId": true}', None),
        (b'{"historyId": "12a"}', None),
        (b'{"historyId": 18446744073709551616}', None),
        (b'{"emailAddress": "a@example.invalid"}', None),
        (b"[1234]", None),
        (b"not json", None),
        (b"\xff\xfe", None),
        (b'{"historyId": 1, "pad": "' + b"x" * 1024 + b'"}', None),
    ],
)
def test_alert_history_reads_only_a_valid_history_id(data: bytes, expected: int | None) -> None:
    assert alert_history(data) == expected


def test_no_due_mailbox_makes_no_google_client() -> None:
    # Production boots with mail on before any mailbox is connected. That must stay offline.
    class NoGoogle:
        def client(self, token: object) -> object:
            raise AssertionError("Google contacted with no mailbox due")

    work = MemoryWork(Mailbox((BILLS,), 1000))

    assert asyncio.run(run_once(NoGoogle(), work)) == PassResult()  # type: ignore[arg-type]
    assert work.finished == []


def test_due_work_renews_the_allowlisted_watch_and_syncs() -> None:
    gmail = FakeGmail()
    work = MemoryWork(Mailbox((BILLS,), 1000), due=WorkClaim(1, True, True, 0, (BILLS,)))
    gmail.deliver([BILLS])

    result = asyncio.run(run_once(gmail, work))

    assert result == PassResult(True, SyncResult("incremental", 1), worked=True)
    assert gmail.watched == [(BILLS,)]
    assert len(work.finished) == 1 and work.finished[0][0] is True
    assert work.finished[0][1] is not None


def test_failed_sync_keeps_the_renewal_and_leaves_the_sync_due() -> None:
    gmail = FakeGmail()
    work = MemoryWork(None, due=WorkClaim(1, True, True, 0, (BILLS,)))

    with pytest.raises(Exception, match="no connected mailbox"):
        asyncio.run(run_once(gmail, work))
    assert len(work.finished) == 1 and work.finished[0][0] is False
    assert work.finished[0][1] is not None


def test_disconnect_stops_the_watch_then_revokes_before_it_finishes() -> None:
    gmail = FakeGmail()
    work = MemoryWork(None, due=WorkClaim(4, False, False, 0, (BILLS,), disconnect=True))

    assert asyncio.run(run_once(gmail, work)) == PassResult(disconnected=True)
    assert (gmail.stopped, gmail.revoked, gmail.watched) == (1, 1, [])
    assert work.finished == [(False, None)]


def test_unreachable_google_leaves_the_disconnect_for_the_next_lease() -> None:
    gmail = FakeGmail(unreachable=True)
    work = MemoryWork(None, due=WorkClaim(4, False, False, 0, (BILLS,), disconnect=True))

    with pytest.raises(OSError, match="unreachable"):
        asyncio.run(run_once(gmail, work))
    assert (gmail.revoked, work.finished) == (0, [])


class GoogleError(Exception):
    """Stands in for mail.google.GoogleError, which needs the control extra."""


class GrantRevoked(GoogleError):
    pass


class StorageError(ValueError):
    pass


SECRET = "ya29.secret-token Label_123 msg-18c2f"


@pytest.mark.parametrize(
    ("error", "fields"),
    [
        (
            GoogleError("message: HTTP 400"),
            {"error": "google", "operation": "message", "status": 400},
        ),
        (
            GoogleError("watch: unreachable"),
            {"error": "google", "operation": "watch", "reason": "unreachable"},
        ),
        (
            GoogleError("token refresh: HTTP 503"),
            {"error": "google", "operation": "token refresh", "status": 503},
        ),
        (GrantRevoked("token refresh: invalid_grant"), {"error": "google_revoked"}),
        (GoogleError(SECRET + ": HTTP 400"), {"error": "google"}),
        (GoogleError("list: " + SECRET), {"error": "google", "operation": "list"}),
        (GoogleError("list: HTTP 4000"), {"error": "google", "operation": "list"}),
        (
            BillObjectError(SECRET, "write", 403),
            {"error": "bill_store", "step": "write", "status": 403},
        ),
        (BillObjectError(SECRET, SECRET, 99), {"error": "bill_store"}),
        (StorageError(SECRET), {"error": "database"}),
        (TimeoutError(), {"error": "timeout"}),
        (RuntimeError(SECRET), {"error": "other"}),
    ],
)
def test_failed_pass_logs_only_fixed_codes(
    error: Exception, fields: dict[str, object], capsys: pytest.CaptureFixture[str]
) -> None:
    log_pass_failure(error)
    out = capsys.readouterr().out
    assert json.loads(out) == {"component": "mail", "event": "pass_failed", **fields}
    assert "secret" not in out and "Label_123" not in out


def test_real_google_errors_match_by_name(capsys: pytest.CaptureFixture[str]) -> None:
    google = pytest.importorskip("markos_runtime.mail.google")
    log_pass_failure(google.GoogleError("history: HTTP 403"))
    log_pass_failure(google.GrantRevoked("no stored token"))
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert [x["error"] for x in lines] == ["google", "google_revoked"]
    assert lines[0]["status"] == 403


@pytest.mark.parametrize(
    ("body", "logged"),
    [
        ({"error": {"errors": [{"reason": "rateLimitExceeded"}]}}, "rateLimitExceeded"),
        ({"error": {"status": "PERMISSION_DENIED"}}, "PERMISSION_DENIED"),
        ({"error": {"errors": [{"reason": SECRET}]}}, None),
        ({"error": SECRET}, None),
        ({}, None),
    ],
)
def test_google_reason_is_logged_only_when_known(
    body: dict[str, object], logged: str | None, capsys: pytest.CaptureFixture[str]
) -> None:
    google = pytest.importorskip("markos_runtime.mail.google")
    error = google.GoogleError("message: HTTP 403")
    error.google_reason = google._reason(body)
    log_pass_failure(error)
    out = capsys.readouterr().out
    line = json.loads(out)
    assert line["status"] == 403 and line.get("google_reason") == logged
    assert "secret" not in out
