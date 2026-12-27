"""Notices when Slack can no longer reach this computer. A message that never arrives leaves no trace of its own.

Asks n8n for its health through the public address, once a minute, and records a trace only when the answer changes:
green when the address works, red when it stops. Off when PUBLIC_WEBHOOK_URL is blank (the student lab's default).
"""
from __future__ import annotations

import os
import threading
import time

from . import tracing

EVERY = 60
PATIENCE = 2                     # failures in a row before it counts as down: one slow answer is not an outage


def problem(url: str) -> str | None:
    import httpx
    try:
        code = httpx.get(url.rstrip("/") + "/healthz", timeout=15).status_code
    except httpx.HTTPError as exc:
        return f"no answer ({type(exc).__name__})"
    return None if code == 200 else f"HTTP {code}"


class Watch:
    def __init__(self, url: str, check=problem) -> None:
        self.url, self.check, self.failures, self.up = url, check, 0, None

    def step(self) -> None:
        p = self.check(self.url)
        self.failures = self.failures + 1 if p else 0
        up = False if self.failures >= PATIENCE else True if not p else self.up
        if up == self.up:
            return
        self.up = up
        tracing.event("slack_address_check", {"what": "can Slack reach n8n through the public address?"}, {"reachable": up},
                      None if up else f"Slack cannot reach n8n: {p}. Run scripts/start_tunnel.py and paste the new address into Slack.")


def start() -> threading.Thread | None:
    url = os.getenv("PUBLIC_WEBHOOK_URL", "")
    if not (tracing.enabled() and url.startswith("https://")):
        return None

    def loop() -> None:
        w = Watch(url)
        while True:
            time.sleep(EVERY)
            w.step()
    t = threading.Thread(target=loop, name="address-check", daemon=True)
    t.start()
    return t
