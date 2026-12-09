"""Driver and authentication API integration tests."""

import mongomock
import pytest

from fastapi.testclient import TestClient

from app.main import create_app
from app.models.driver import Driver
from app.core.security import hash_password


@pytest.fixture
def client():
    database = mongomock.MongoClient().driver_analytics

    app = create_app(
        driver_collection=database.drivers
    )

    employee = Driver(
        full_name="Test Employee",
        email="employee@example.com",
        password_hash=hash_password(
            "EmployeePassword123"
        ),
        role="Employee",
    )

    database.drivers.insert_one(
        employee.to_document()
    )

    with TestClient(app) as client:
        yield client


def register(client):
    return client.post(
        "/api/drivers/register",
        json={
            "fullName": "Test Driver",
            "email": "driver@example.com",
            "password": "TestPassword123",
        },
    )


def login(client, employee=False):
    response = client.post(
        "/api/auth/login",
        json={
            "email": (
                "employee@example.com"
                if employee
                else "driver@example.com"
            ),
            "password": (
                "EmployeePassword123"
                if employee
                else "TestPassword123"
            ),
        },
    )

    assert response.status_code == 200
    return {
        "X-Auth-Token": response.json()["token"]
    }


def test_registration(client):
    response = register(client)

    assert response.status_code == 201
    assert response.json()["driver"]["role"] == "Driver"
    assert "passwordHash" not in response.json()["driver"]


def test_duplicate_email(client):
    assert register(client).status_code == 201
    assert register(client).status_code == 409


def test_invalid_registration(client):
    response = client.post(
        "/api/drivers/register",
        json={
            "fullName": "Test Driver",
            "email": "invalid-email",
            "password": "TestPassword123",
        },
    )

    assert response.status_code == 400


def test_login(client):
    register(client)
    headers = login(client)

    assert headers["X-Auth-Token"]


def test_wrong_password(client):
    register(client)

    response = client.post(
        "/api/auth/login",
        json={
            "email": "driver@example.com",
            "password": "WrongPassword",
        },
    )

    assert response.status_code == 401


def test_employee_driver_list(client):
    register(client)

    response = client.get(
        "/api/drivers",
        headers=login(client, employee=True),
    )

    assert response.status_code == 200
    assert len(response.json()["drivers"]) == 1


def test_employee_driver_detail(client):
    driver = register(client).json()["driver"]
    driver_id = driver["driverId"]

    response = client.get(
        f"/api/drivers/{driver_id}",
        headers=login(client, employee=True),
    )

    assert response.status_code == 200
    assert response.json()["driver"]["driverId"] == driver_id


def test_driver_access_denied(client):
    register(client)

    response = client.get(
        "/api/drivers",
        headers=login(client),
    )

    assert response.status_code == 403


def test_missing_token(client):
    response = client.get("/api/drivers")

    assert response.status_code == 401


def test_invalid_token(client):
    response = client.get(
        "/api/drivers",
        headers={"X-Auth-Token": "invalid"},
    )

    assert response.status_code == 401


def test_missing_driver(client):
    response = client.get(
        "/api/drivers/unknown",
        headers=login(client, employee=True),
    )

    assert response.status_code == 404


def test_current_user(client):
    register(client)

    response = client.get(
        "/api/auth/me",
        headers=login(client),
    )

    assert response.status_code == 200
    assert response.json()["user"]["role"] == "Driver"


def test_logout(client):
    register(client)
    headers = login(client)

    response = client.post(
        "/api/auth/logout",
        headers=headers,
    )

    assert response.status_code == 200

    response = client.get(
        "/api/auth/me",
        headers=headers,
    )

    assert response.status_code == 401


def test_employee_list_endpoint(client):
    register(client)

    response = client.get(
        "/api/drivers/list",
        headers=login(client, employee=True),
    )

    assert response.status_code == 200
    assert len(response.json()["drivers"]) == 1

    for driver in response.json()["drivers"]:
        assert "passwordHash" not in driver
        assert "password_hash" not in driver


def test_driver_cannot_access_list(client):
    register(client)

    response = client.get(
        "/api/drivers/list",
        headers=login(client),
    )

    assert response.status_code == 403


def test_unauthenticated_list(client):
    response = client.get("/api/drivers/list")

    assert response.status_code == 401


def test_driver_can_view_own_profile(client):
    driver = register(client).json()["driver"]

    response = client.get(
        f"/api/drivers/{driver['driverId']}",
        headers=login(client),
    )

    assert response.status_code == 200
    assert response.json()["driver"]["driverId"] == driver["driverId"]
    assert "passwordHash" not in response.json()["driver"]


def test_driver_cannot_view_other_driver(client):
    register(client)

    second = client.post(
        "/api/drivers/register",
        json={
            "fullName": "Second Driver",
            "email": "second@example.com",
            "password": "SecondPassword123",
        },
    )

    assert second.status_code == 201

    other_id = second.json()["driver"]["driverId"]

    response = client.get(
        f"/api/drivers/{other_id}",
        headers=login(client),
    )

    assert response.status_code == 403