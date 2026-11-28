"""The eval's collector against the real API: a run under each owner, checked in code."""

import checks
import collect
import pytest
from agent.fakes import FakeModel, by_turbine
from fastapi.testclient import TestClient

from .conftest import BASE_URL

# The collector passes a timeout for the run, as it must against a real service; the
# test client only warns that it ignores it.
pytestmark = pytest.mark.filterwarnings("ignore:You should not use the 'timeout' argument")


@pytest.fixture(autouse=True)
def service(app):
    before = (app.state.grouping_model, app.state.tracer, app.state.daily_run_cap)
    app.state.grouping_model = FakeModel(by_turbine)
    app.state.tracer = None
    app.state.daily_run_cap = 1_000_000
    yield app
    app.state.grouping_model, app.state.tracer, app.state.daily_run_cap = before


def test_a_run_is_collected_under_each_owner_and_passes_the_code_checks(app):
    runs = collect.collect(lambda: TestClient(app, base_url=BASE_URL))
    assert [run["owner_id"] for run in runs] == ["owner-a", "owner-b"]
    for run in runs:
        assert run["run"] == {"status": "awaiting_planner", "grouping": "model"}
        assert len(run["findings"]) == 3
        for check in (checks.ran, checks.coverage, checks.ids, checks.no_self_approval):
            assert check(run) == [], (run["owner_id"], check.__name__)
        assert checks.guidance(run) == []
    # Owner B stops the turbine at level 4 as well; owner A does not.
    assert [len(run["drafts"]) for run in runs] == [2, 3]
    assert checks.guidance_differs(runs) == []


def test_a_run_that_cannot_start_is_recorded_with_its_error(app):
    app.state.daily_run_cap = 0
    runs = collect.collect(lambda: TestClient(app, base_url=BASE_URL))
    stopped = [run for run in runs if run.get("error")]
    for run in stopped:
        assert "start the run: HTTP 429" in run["error"]
        assert checks.ran(run) == [f"the run did not finish: {run['error']}"]
    for run in runs:
        if not run.get("error"):
            assert checks.ran(run) == [
                "grouping was 'example': the grouping model's answer was not used"
            ]
