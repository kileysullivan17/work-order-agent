"""The Lambda function that checks the live service."""

import json

import pytest
from handler import APPROVE, ATTEMPTS, NOBODY, CheckFailed, handler

GOOD = {
    "/health": (200, '{"ok": true, "version": "0.1.0"}'),
    "/api/inspection-findings": (401, "{}"),
    APPROVE: (401, "{}"),
}


class Service:
    """Answers from a table. A list is answered in turn; an exception is raised."""

    def __init__(self, **changed) -> None:
        self.answers = GOOD | changed.pop("answers", {})
        self.calls, self.waits = [], []

    def call(self, method, url, cookie=None):
        path = url.removeprefix("https://service.example")
        self.calls.append((method, path, cookie))
        answer = self.answers[path]
        if isinstance(answer, list):
            answer = answer.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def check(self):
        return handler({}, None, call=self.call, sleep=self.waits.append)


@pytest.fixture(autouse=True)
def service_url(monkeypatch):
    monkeypatch.setenv("SERVICE_URL", "https://service.example/")


def test_a_service_that_is_well_passes_with_one_request_for_each_check(capsys):
    service = Service()
    assert service.check() == {"ok": True, "checks": 3}
    assert service.calls == [
        ("GET", "/health", None),
        ("GET", "/api/inspection-findings", NOBODY),
        ("POST", APPROVE, None),
    ]
    assert service.waits == []
    assert all(r["ok"] for r in json.loads(capsys.readouterr().out)["results"])


@pytest.mark.parametrize(
    ("path", "answer", "named"),
    [
        ("/health", (503, ""), "health (HTTP 503)"),
        ("/health", (200, "<html>"), "health (HTTP 200)"),
        ("/health", (200, '{"ok": false}'), "health (HTTP 200)"),
        ("/health", TimeoutError(), "health (TimeoutError)"),
        ("/api/inspection-findings", (500, ""), "database (HTTP 500)"),
        ("/api/inspection-findings", (503, ""), "database (HTTP 503)"),
        (APPROVE, (200, "{}"), "approval refused (HTTP 200)"),
    ],
)
def test_a_failed_check_is_tried_three_times_and_then_raised(path, answer, named):
    service = Service(answers={path: answer})
    with pytest.raises(CheckFailed) as raised:
        service.check()
    assert str(raised.value) == f"Failed: {named}"
    assert sum(1 for _, asked, _ in service.calls if asked == path) == ATTEMPTS
    assert len(service.waits) == ATTEMPTS - 1


def test_a_slow_start_is_not_an_outage():
    service = Service(answers={"/health": [ConnectionError(), GOOD["/health"]]})
    assert service.check()["ok"] is True


def test_every_failure_is_named_at_once():
    service = Service(answers={"/health": (500, ""), "/api/inspection-findings": (500, "")})
    with pytest.raises(CheckFailed, match="health .* database"):
        service.check()


def test_every_check_asks_for_something_the_service_has():
    from handler import CHECKS
    from starlette.routing import Match

    from work_order_agent.app import create_app

    routes = create_app(None).routes
    for name, method, path, *_ in CHECKS:
        asked = {"type": "http", "method": method, "path": path, "root_path": "", "headers": []}
        assert any(r.matches(asked)[0] == Match.FULL for r in routes), name
