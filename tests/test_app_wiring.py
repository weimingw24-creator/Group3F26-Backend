"""AB#57: the real app (app.main) must expose the vehicle endpoints."""

from fastapi.testclient import TestClient

from app.api import vehicles
from app.main import create_app


def test_vehicle_routes_are_mounted_on_the_app():
    client = TestClient(create_app())
    # 401 (sign-in required) proves the route exists; an unmounted router gives 404
    assert client.get("/api/vehicles").status_code == 401
    assert client.get("/api/vehicles/some-id").status_code == 401


def test_vehicle_round_trip_through_the_app():
    app = create_app()
    store = vehicles.InMemoryVehicleStore()
    app.dependency_overrides[vehicles.get_vehicle_store] = lambda: store
    client = TestClient(app)
    headers = {"X-Auth-Token": "driver-1"}

    created = client.post(
        "/api/vehicles", json={"plate": "abcd 123", "make": "Honda", "model": "Civic"}, headers=headers
    )
    assert created.status_code == 201
    assert client.get("/api/vehicles", headers=headers).json()[0]["plate"] == "ABCD 123"
    assert client.get("/api/vehicles").status_code == 401
