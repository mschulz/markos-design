import asyncio
from typing import Any

import httpx2  # type: ignore[import-not-found,unused-ignore]
import pytest

from markos_runtime.alerts import OK_GAP_SECONDS, Alerts
from markos_runtime.control_lifecycle.service import mail_pass
from markos_runtime.knowledge.objects import (
    STORE_FAILURE_HOOKS,
    BillObjectError,
    log_store_failure,
)
from markos_runtime.lifecycle.health import HealthState
from markos_runtime.mail import worker
from markos_runtime.mail.google import GrantRevoked
from markos_runtime.mail.worker import PassResult

KEY = "synthetic-ping-key"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def alerts(status: int = 200) -> tuple[Alerts, list[httpx2.Request], Clock]:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(status)

    clock = Clock()
    return Alerts(KEY, "markos-gateway", httpx2.MockTransport(handler), clock), seen, clock


def test_ok_is_sent_at_most_once_per_gap_and_never_when_unhealthy() -> None:
    check, seen, clock = alerts()
    check.flush(healthy=False)
    assert seen == []
    check.flush()
    check.flush()
    clock.now += OK_GAP_SECONDS - 1
    check.flush()
    assert [r.url.path for r in seen] == [f"/{KEY}/markos-gateway"]
    clock.now += 1
    check.flush()
    assert len(seen) == 2
    assert all(r.method == "POST" and r.content == b"" for r in seen)


def test_failure_is_sent_at_once_with_its_code_only_and_delays_the_next_ok() -> None:
    check, seen, clock = alerts()
    check.flush()
    clock.now += OK_GAP_SECONDS
    check.failed("save-write")
    check.flush(healthy=False)
    (failure,) = seen[1:]
    assert failure.url.path == f"/{KEY}/markos-gateway/fail"
    assert failure.content == b"save-write"
    check.flush()
    assert len(seen) == 2
    check.failed("Bill 123 for someone@example.com")
    check.flush()
    assert seen[-1].content == b"other"


def test_a_failed_check_in_is_logged_without_the_key(capsys: pytest.CaptureFixture[str]) -> None:
    check, _, _ = alerts(status=404)
    check.flush()
    out = capsys.readouterr().out
    assert '"event": "checkin_failed", "status": 404' in out
    assert KEY not in out

    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("down", request=request)

    Alerts(KEY, "markos-mail", httpx2.MockTransport(refuse)).flush()
    out = capsys.readouterr().out
    assert '"event": "checkin_failed"}' in out and KEY not in out


@pytest.mark.parametrize(("key", "slug"), [("short", "markos-mail"), (KEY, "Bad Slug"), (KEY, "")])
def test_settings_are_validated(key: str, slug: str) -> None:
    with pytest.raises(ValueError, match="ping key"):
        Alerts(key, slug)


def test_a_logged_store_failure_reaches_the_hooks() -> None:
    codes: list[str] = []
    STORE_FAILURE_HOOKS.append(codes.append)
    try:
        log_store_failure("save", BillObjectError("refused", "write", 403))
        log_store_failure("unknown", BillObjectError("refused", "write", 403))
    finally:
        STORE_FAILURE_HOOKS.remove(codes.append)
    assert codes == ["save-write"]


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def failed(self, code: str) -> None:
        self.calls.append(("failed", code))

    def flush(self, healthy: bool = True) -> None:
        self.calls.append(("flush", healthy))


@pytest.mark.parametrize(
    ("outcome", "calls"),
    [
        (PassResult(), []),
        (PassResult(worked=True), [("flush", True)]),
        (GrantRevoked(), [("failed", "google_revoked"), ("flush", False)]),
    ],
)
def test_mail_checks_in_after_work_and_on_failure(
    monkeypatch: pytest.MonkeyPatch, outcome: Any, calls: list[tuple[str, Any]]
) -> None:
    async def run_once(*_: Any) -> PassResult:
        if isinstance(outcome, Exception):
            raise outcome
        return outcome  # type: ignore[no-any-return]

    monkeypatch.setattr(worker, "run_once", run_once)
    recorder = Recorder()
    run = mail_pass(HealthState(), None, None, None, recorder)
    if isinstance(outcome, Exception):
        with pytest.raises(type(outcome)):
            asyncio.run(run)
    else:
        asyncio.run(run)
    assert recorder.calls == calls
