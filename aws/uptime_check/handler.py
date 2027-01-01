"""An AWS Lambda function that checks the live service from outside Google Cloud.

It runs on a schedule and uses only the standard library. Three checks: the service is up,
its database answers, and an approval from nobody is refused. If any fails it raises, which
AWS counts as an error; an alarm on that count sends the email.

The second check sends a workspace cookie that matches nothing. The service has to look it
up in the database to say so, and no workspace is made.
"""

import json
import os
import time
import urllib.error
import urllib.request

NOBODY = "workspace=uptime-check"
APPROVE = "/api/draft-work-orders/00000000-0000-4000-8000-000000000000/approve"
ATTEMPTS = 3
WAIT_SECONDS = 5


class CheckFailed(Exception):
    """At least one check failed. Its message is what the log and the error show."""


def call(method: str, url: str, cookie: str | None = None) -> tuple[int, str]:
    """The status and body of one request. An error status is an answer, not a failure."""
    headers = {"User-Agent": "work-order-agent-uptime-check"}
    if cookie:
        headers["Cookie"] = cookie
    request = urllib.request.Request(url, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=20) as answer:
            return answer.status, answer.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def is_healthy(status: int, body: str) -> bool:
    if status != 200:
        return False
    try:
        return json.loads(body).get("ok") is True
    except (ValueError, AttributeError):
        return False


def is_refused(status: int, body: str) -> bool:
    return status == 401


CHECKS = (
    ("health", "GET", "/health", None, is_healthy),
    ("database", "GET", "/api/inspection-findings", NOBODY, is_refused),
    ("approval refused", "POST", APPROVE, None, is_refused),
)


def run_check(base_url: str, check: tuple, call=call, sleep=time.sleep) -> dict:
    """One check, tried up to three times: a cold start is not an outage."""
    name, method, path, cookie, passes = check
    seen = ""
    for attempt in range(1, ATTEMPTS + 1):
        started = time.monotonic()
        try:
            status, body = call(method, base_url + path, cookie)
            seen = f"HTTP {status}"
            ok = passes(status, body)
        except OSError as e:  # no answer: DNS, a refused connection, a timeout
            seen, ok = type(e).__name__, False
        if ok or attempt == ATTEMPTS:
            ms = round((time.monotonic() - started) * 1000)
            return {"check": name, "ok": ok, "seen": seen, "attempts": attempt, "ms": ms}
        sleep(WAIT_SECONDS)


def handler(event, context, call=call, sleep=time.sleep) -> dict:
    base_url = os.environ["SERVICE_URL"].rstrip("/")
    results = [run_check(base_url, check, call, sleep) for check in CHECKS]
    print(json.dumps({"service": base_url, "results": results}))
    failed = [f"{r['check']} ({r['seen']})" for r in results if not r["ok"]]
    if failed:
        raise CheckFailed("Failed: " + ", ".join(failed))
    return {"ok": True, "checks": len(results)}
