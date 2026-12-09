"""PBI #26 trip history + PBI #15 AC7, through the real app with real sign-in.

- vehicles belong to the driver account, not the login token
- the trip's driver comes from the token, never from the request body
- a trip can only use a vehicle the driver owns
- drivers see only their own trips (history, latest, advance, end); employees see all
"""

from __future__ import annotations

from unittest.mock import patch

import mongomock
import pytest
from fastapi.testclient import TestClient

from app.api import vehicles
from app.db.drivers import DEMO_EMPLOYEE_EMAIL, DEMO_EMPLOYEE_PASSWORD
from app.main import create_app

PASSWORD = "Password123"


@pytest.fixture()
def env():
    with patch.dict("os.environ", {"MONGODB_URI": ""}):
        app = create_app(driver_collection=mongomock.MongoClient().driver_analytics.drivers)
    store = vehicles.InMemoryVehicleStore()
    app.dependency_overrides[vehicles.get_vehicle_store] = lambda: store
    for name in ("alice", "bob"):
        app.state.driver_service.register_driver(full_name=name.title(), email=f"{name}@example.com", password=PASSWORD)
    return app, TestClient(app)


def login(app, email, password=PASSWORD):
    token = app.state.auth.login(email, password)
    assert token, email
    return {"X-Auth-Token": token}


def add_vehicle(client, headers, plate):
    r = client.post("/api/vehicles", json={"plate": plate, "make": "Toyota", "model": "Corolla"}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def start(client, headers, **body):
    r = client.post("/api/analytics/start", json=body, headers=headers)
    return r


def test_vehicles_survive_signing_in_again(env):
    app, client = env
    car = add_vehicle(client, login(app, "alice@example.com"), "AAA 111")
    again = client.get("/api/vehicles", headers=login(app, "alice@example.com")).json()
    assert [v["vehicleId"] for v in again] == [car["vehicleId"]]
    assert client.get("/api/vehicles", headers=login(app, "bob@example.com")).json() == []


def test_trip_driver_comes_from_token_not_body(env):
    app, client = env
    alice = login(app, "alice@example.com")
    r = start(client, alice, driverName="Bob")
    assert r.status_code == 200, r.text
    session = r.json()["session"]
    assert session["driverName"] == "Alice"
    assert session["driverId"] == app.state.auth.get_session(alice["X-Auth-Token"]).driver_id


def test_trip_uses_own_vehicle_label(env):
    app, client = env
    alice = login(app, "alice@example.com")
    car = add_vehicle(client, alice, "AAA 111")
    r = start(client, alice, vehicleId=car["vehicleId"], vehicleLabel="spoofed")
    assert r.status_code == 200
    assert r.json()["session"]["vehicleLabel"] == car["label"]


def test_cannot_start_trip_with_someone_elses_vehicle(env):  # PBI #15 AC7
    app, client = env
    bobs_car = add_vehicle(client, login(app, "bob@example.com"), "BBB 222")
    r = start(client, login(app, "alice@example.com"), vehicleId=bobs_car["vehicleId"])
    assert r.status_code == 404
    assert r.json() == {"message": "Vehicle not found."}


def test_history_is_private_per_driver(env):
    app, client = env
    alice, bob = login(app, "alice@example.com"), login(app, "bob@example.com")
    a_trip = start(client, alice).json()["session"]["sessionId"]
    b_trip = start(client, bob).json()["session"]["sessionId"]

    a_hist = client.get("/api/analytics/history", headers=alice).json()["sessions"]
    b_hist = client.get("/api/analytics/history", headers=bob).json()["sessions"]
    assert [s["sessionId"] for s in a_hist] == [a_trip]
    assert [s["sessionId"] for s in b_hist] == [b_trip]


def test_other_drivers_trip_is_hidden(env):
    app, client = env
    alice, bob = login(app, "alice@example.com"), login(app, "bob@example.com")
    trip = start(client, alice).json()["session"]["sessionId"]
    for method, path in [
        ("get", f"/api/analytics/latest/{trip}"),
        ("get", f"/api/analytics/advance/{trip}"),
        ("post", f"/api/analytics/end/{trip}"),
    ]:
        r = getattr(client, method)(path, headers=bob)
        assert r.status_code == 404, path
        assert r.json() == {"message": "Trip not found."}
    # the owner is unaffected
    assert client.get(f"/api/analytics/latest/{trip}", headers=alice).status_code == 200
    assert client.post(f"/api/analytics/end/{trip}", headers=alice).status_code == 200


def test_finished_trip_still_visible_to_owner(env):  # PBI #26 "last snapshot"
    app, client = env
    alice = login(app, "alice@example.com")
    trip = start(client, alice).json()["session"]["sessionId"]
    client.get(f"/api/analytics/advance/{trip}", headers=alice)
    client.post(f"/api/analytics/end/{trip}", headers=alice)
    hist = client.get("/api/analytics/history", headers=alice).json()["sessions"]
    assert hist[0]["sessionId"] == trip and hist[0]["isActive"] is False
    snap = client.get(f"/api/analytics/latest/{trip}", headers=alice).json()["snapshot"]
    assert snap["sessionId"] == trip


def test_employee_sees_every_drivers_trips(env):
    app, client = env
    a = start(client, login(app, "alice@example.com")).json()["session"]["sessionId"]
    b = start(client, login(app, "bob@example.com")).json()["session"]["sessionId"]
    staff = login(app, DEMO_EMPLOYEE_EMAIL, DEMO_EMPLOYEE_PASSWORD)
    ids = {s["sessionId"] for s in client.get("/api/analytics/history", headers=staff).json()["sessions"]}
    assert {a, b} <= ids
    assert client.get(f"/api/analytics/latest/{a}", headers=staff).status_code == 200


# ------------------------------------------------ PBI #26: GET /api/analytics/latest


def test_latest_without_trips_is_404(env):
    app, client = env
    r = client.get("/api/analytics/latest", headers=login(app, "alice@example.com"))
    assert r.status_code == 404
    assert r.json() == {"message": "No trips recorded yet."}


def test_latest_returns_callers_newest_snapshot(env):
    app, client = env
    alice, bob = login(app, "alice@example.com"), login(app, "bob@example.com")
    first = start(client, alice).json()["session"]["sessionId"]
    client.post(f"/api/analytics/end/{first}", headers=alice)
    newest = start(client, alice).json()["session"]["sessionId"]
    for _ in range(3):
        client.get(f"/api/analytics/advance/{newest}", headers=alice)
    start(client, bob)  # bob's newer trip must not leak into alice's answer

    body = client.get("/api/analytics/latest", headers=alice).json()
    assert body["session"]["sessionId"] == newest
    assert body["snapshot"]["sessionId"] == newest
    assert body["snapshot"]["sampleCount"] >= 3


def test_latest_for_employee_is_newest_of_anyone(env):
    app, client = env
    start(client, login(app, "alice@example.com"))
    bobs = start(client, login(app, "bob@example.com")).json()["session"]["sessionId"]
    staff = login(app, DEMO_EMPLOYEE_EMAIL, DEMO_EMPLOYEE_PASSWORD)
    assert client.get("/api/analytics/latest", headers=staff).json()["session"]["sessionId"] == bobs


def test_history_rows_have_the_fields_the_story_needs(env):
    """#26 acceptance: each row shows final score, category, duration, sample count and vehicle."""
    app, client = env
    alice = login(app, "alice@example.com")
    car = add_vehicle(client, alice, "AAA 111")
    trip = start(client, alice, vehicleId=car["vehicleId"]).json()["session"]["sessionId"]
    for _ in range(4):
        client.get(f"/api/analytics/advance/{trip}", headers=alice)
    client.post(f"/api/analytics/end/{trip}", headers=alice)

    row = client.get("/api/analytics/history", headers=alice).json()["sessions"][0]
    assert row["finalScore"] is not None
    assert row["riskCategory"] in {"Low", "Medium", "High"}
    assert row["durationSeconds"] >= 0
    assert row["sampleCount"] >= 4
    assert row["vehicleLabel"] == car["label"]
