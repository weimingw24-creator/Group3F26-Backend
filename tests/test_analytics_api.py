"""Analytics API 冒烟测试（#59）。

覆盖：鉴权、开始/推进/结束/最新/历史五个接口、错误格式、结束后再推进的 404。
运行：pytest -q
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import create_app

def make_client():
    import mongomock
    from unittest.mock import patch

    database = mongomock.MongoClient().driver_analytics

    with patch.dict("os.environ", {"MONGODB_URI": ""}):
        app = create_app(
            driver_collection=database.drivers
        )

    app.state.driver_service.register_driver(
        full_name="alice",
        email="alice@example.com",
        password="TestPassword123",
    )

    token = app.state.auth.login(
        "alice@example.com",
        "TestPassword123",
    )

    assert token is not None

    return TestClient(app), {"X-Auth-Token": token}


def test_requires_token():
    client, token = make_client()
    response = client.get("/api/analytics/history")
    assert response.status_code == 401
    assert response.json() == {"message": "Authentication required."}


def test_health_reports_storage_and_rules():
    client, token = make_client()
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["ruleVersion"] == "classroom-v1.0"
    assert body["gpsSource"] == "csv"


def test_full_trip_flow():
    client, token = make_client()

    start = client.post(
        "/api/analytics/start",
        json={"driverName": "alice", "vehicleLabel": "Toyota Corolla (ABC 123)"},
        headers=token,
    )
    assert start.status_code == 200, start.text
    body = start.json()
    session_id = body["session"]["sessionId"]
    assert body["session"]["driverName"] == "alice"
    assert body["latest"]["latestGps"]["postedSpeedLimitKmh"] == 50.0
    assert body["storageMode"] in {"memory", "mongo", "postgresql"}

    for _ in range(10):
        advance = client.get(f"/api/analytics/advance/{session_id}", headers=token)
        assert advance.status_code == 200, advance.text
        snapshot = advance.json()["snapshot"]
        assert 0.0 <= snapshot["overallScore"] <= 100.0
        assert snapshot["sampleCount"] >= 1
        assert "latestGps" in snapshot

    latest = client.get(f"/api/analytics/latest/{session_id}", headers=token)
    assert latest.status_code == 200
    assert latest.json()["snapshot"]["sessionId"] == session_id

    end = client.post(f"/api/analytics/end/{session_id}", headers=token)
    assert end.status_code == 200, end.text
    finished = end.json()["session"]
    assert finished["status"] == "Completed" and finished["isActive"] is False
    assert finished["endedAt"] is not None

    # 重复结束 / 结束后推进
    assert client.post(f"/api/analytics/end/{session_id}", headers=token).status_code == 404
    assert client.get(f"/api/analytics/advance/{session_id}", headers=token).status_code == 404

    history = client.get("/api/analytics/history?limit=10", headers=token)
    assert history.status_code == 200
    sessions = history.json()["sessions"]
    assert len(sessions) == 1 and sessions[0]["sessionId"] == session_id


def test_history_limit_validation():
    client, token = make_client()
    assert client.get("/api/analytics/history?limit=0", headers=token).status_code == 400
    assert client.get("/api/analytics/history?limit=999", headers=token).status_code == 400


def test_unknown_session_returns_404():
    client, token = make_client()
    assert client.get("/api/analytics/latest/nope", headers=token).status_code == 404


def test_invalid_token_rejected():
    client, token = make_client()

    response = client.get(
        "/api/analytics/history",
        headers={"X-Auth-Token": "fake-token"},
    )

    assert response.status_code == 401
