"""API tests for app/api/vehicles.py (AB#57) - covers PBI #15 acceptance criteria."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import vehicles

ALICE = {"X-Auth-Token": "alice"}
BOB = {"X-Auth-Token": "bob"}
CAR = {"plate": "abcd 123", "make": "Toyota", "model": "Corolla"}


@pytest.fixture()
def client():
    store = vehicles.InMemoryVehicleStore()
    app = FastAPI()
    app.include_router(vehicles.router)
    app.dependency_overrides[vehicles.get_vehicle_store] = lambda: store
    return TestClient(app)


def test_requires_sign_in(client):  # AC1
    r = client.get("/api/vehicles")
    assert r.status_code == 401 and r.json() == {"message": "Sign in required."}
    assert client.post("/api/vehicles", json=CAR).status_code == 401


def test_add_then_list(client):  # AC1, AC4
    r = client.post("/api/vehicles", json=CAR, headers=ALICE)
    assert r.status_code == 201
    body = r.json()
    assert body["plate"] == "ABCD 123" and body["ownerId"] == "alice"
    listed = client.get("/api/vehicles", headers=ALICE).json()
    assert [v["vehicleId"] for v in listed] == [body["vehicleId"]]


@pytest.mark.parametrize(
    "payload",
    [{}, {"plate": "ABC123", "make": "Toyota"}, {"plate": "!!", "make": "Toyota", "model": "X"}],
)
def test_add_rejects_incomplete_or_invalid(client, payload):  # AC2, AC3
    r = client.post("/api/vehicles", json=payload, headers=ALICE)
    assert r.status_code == 400 and "message" in r.json()


def test_add_rejects_non_object_body(client):
    r = client.post("/api/vehicles", content="not json", headers=ALICE)
    assert r.status_code == 400
    assert client.post("/api/vehicles", json=[1, 2], headers=ALICE).status_code == 400


def test_duplicate_plate_conflicts(client):
    client.post("/api/vehicles", json=CAR, headers=ALICE)
    r = client.post("/api/vehicles", json={**CAR, "plate": "ABCD   123"}, headers=BOB)
    assert r.status_code == 409


def test_view_and_update_own_vehicle(client):  # AC5
    vid = client.post("/api/vehicles", json=CAR, headers=ALICE).json()["vehicleId"]
    assert client.get(f"/api/vehicles/{vid}", headers=ALICE).json()["model"] == "Corolla"
    r = client.put(f"/api/vehicles/{vid}", json={"model": "Camry"}, headers=ALICE)
    assert r.status_code == 200
    assert r.json()["model"] == "Camry" and r.json()["make"] == "Toyota"
    assert r.json()["updatedAt"] is not None


def test_invalid_update_leaves_vehicle_unchanged(client):
    vid = client.post("/api/vehicles", json=CAR, headers=ALICE).json()["vehicleId"]
    assert client.put(f"/api/vehicles/{vid}", json={"make": ""}, headers=ALICE).status_code == 400
    assert client.get(f"/api/vehicles/{vid}", headers=ALICE).json()["make"] == "Toyota"


def test_update_to_taken_plate_conflicts(client):
    client.post("/api/vehicles", json=CAR, headers=ALICE)
    vid = client.post("/api/vehicles", json={**CAR, "plate": "XYZ 789"}, headers=ALICE).json()["vehicleId"]
    assert client.put(f"/api/vehicles/{vid}", json={"plate": "abcd 123"}, headers=ALICE).status_code == 409
    # keeping its own plate is fine
    assert client.put(f"/api/vehicles/{vid}", json={"plate": "xyz 789"}, headers=ALICE).status_code == 200


def test_cannot_see_or_edit_others_vehicles(client):  # AC6
    vid = client.post("/api/vehicles", json=CAR, headers=ALICE).json()["vehicleId"]
    assert client.get("/api/vehicles", headers=BOB).json() == []
    assert client.get(f"/api/vehicles/{vid}", headers=BOB).status_code == 404
    assert client.put(f"/api/vehicles/{vid}", json={"model": "X"}, headers=BOB).status_code == 404


def test_get_owned_vehicle_helper():  # AC7 hook for trip start
    store = vehicles.InMemoryVehicleStore()
    from app.models.vehicle import Vehicle

    v = store.save(Vehicle.create("alice", "ABC123", "Honda", "Civic"))
    assert vehicles.get_owned_vehicle(store, "alice", v.vehicle_id) is v
    assert vehicles.get_owned_vehicle(store, "bob", v.vehicle_id) is None
    assert vehicles.get_owned_vehicle(store, "alice", "missing") is None
