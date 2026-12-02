"""Check-ins to Healthchecks.io, which emails the owner when a check fails or goes quiet.

A check-in carries a fixed failure code at most, never IDs, tokens or content. A failed
check-in is logged with a fixed code and never stops the process.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from typing import Any

import httpx2  # type: ignore[import-not-found,unused-ignore]

PING_BASE = "https://hc-ping.com"
OK_GAP_SECONDS = 300
CODE = re.compile(r"[a-z0-9_-]{1,64}")


class Alerts:
    """One Healthchecks.io check, addressed by the project ping key and the check's slug."""

    def __init__(
        self,
        ping_key: str,
        slug: str,
        transport: Any = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", ping_key) or not CODE.fullmatch(slug):
            raise ValueError("valid Healthchecks ping key and slug required")
        self.url = f"{PING_BASE}/{ping_key}/{slug}"
        self.clock = clock
        self.last_ok: float | None = None
        self.pending: str | None = None
        self.http = httpx2.Client(
            timeout=httpx2.Timeout(5.0),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    def failed(self, code: str) -> None:
        """Record a failure. `flush` sends it. Only a fixed code is ever sent."""
        self.pending = code if CODE.fullmatch(code) else "other"

    def flush(self, healthy: bool = True) -> None:
        """Send a recorded failure now, or an OK when healthy and none was sent recently."""
        now = self.clock()
        if self.pending is not None:
            code, self.pending = self.pending, None
            # Wait a full gap before the next OK, so the failure stays visible.
            self.last_ok = now
            self._send("/fail", code)
        elif healthy and (self.last_ok is None or now - self.last_ok >= OK_GAP_SECONDS):
            self.last_ok = now
            self._send("", "")

    def _send(self, path: str, body: str) -> None:
        try:
            response = self.http.post(self.url + path, content=body.encode())
            status = response.status_code
        except httpx2.HTTPError:
            status = None
        if status != 200:
            event: dict[str, object] = {"component": "alerts", "event": "checkin_failed"}
            if status is not None:
                event["status"] = status
            print(json.dumps(event), flush=True)

    def close(self) -> None:
        self.http.close()
