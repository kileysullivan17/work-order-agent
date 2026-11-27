from fastapi.testclient import TestClient

from work_order_agent.app import create_app


def test_health_reports_ok_and_version():
    r = TestClient(create_app()).get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["version"]


def test_unknown_path_is_404_json():
    r = TestClient(create_app()).get("/nope")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")
