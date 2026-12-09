"""Startup demo-employee seeding tests."""

import mongomock
import pytest
from fastapi.testclient import TestClient

from app.db.drivers import (
    DEMO_EMPLOYEE_EMAIL,
    InMemoryDriverCollection,
    seed_demo_employee,
)
from app.services.auth import AuthService
from app.services.drivers import DriverService


@pytest.fixture
def memory_collection():
    return InMemoryDriverCollection()


def test_seed_creates_employee(memory_collection):
    employee = seed_demo_employee(memory_collection)

    assert employee.role == "Employee"
    assert employee.email == DEMO_EMPLOYEE_EMAIL

    doc = memory_collection.find_one({"email": employee.email})
    assert doc["role"] == "Employee"
    assert doc["isActive"] is True
    assert doc["passwordHash"]
    assert doc["passwordHash"] != "DemoPass1!"


def test_seed_is_idempotent(memory_collection):
    first = seed_demo_employee(memory_collection)
    second = seed_demo_employee(memory_collection)

    assert first.driver_id == second.driver_id
    assert len(memory_collection.find({})) == 1


def test_seed_promotes_existing_driver_to_employee(memory_collection):
    service = DriverService(memory_collection)
    service.register_driver(
        full_name="Existing Driver",
        email=DEMO_EMPLOYEE_EMAIL,
        password="DriverPassword123",
    )

    employee = seed_demo_employee(memory_collection)

    assert employee.role == "Employee"
    doc = memory_collection.find_one({"email": DEMO_EMPLOYEE_EMAIL})
    assert doc["role"] == "Employee"
    # existing password hash is preserved on promotion
    assert doc["passwordHash"]


def test_seeded_employee_can_log_in(memory_collection):
    service = DriverService(memory_collection)
    seed_demo_employee(memory_collection)
    auth = AuthService(service)

    token = auth.login(DEMO_EMPLOYEE_EMAIL, "DemoPass1!")
    assert token is not None

    session = auth.get_session(token)
    assert session is not None
    assert session.role == "Employee"


def test_seed_works_against_mongomock():
    client = mongomock.MongoClient()
    collection = client.driver_analytics.drivers

    employee = seed_demo_employee(collection)

    assert employee.role == "Employee"
    assert collection.find_one({"email": employee.email}) is not None


def test_app_seeds_demo_employee_offline(monkeypatch):
    monkeypatch.delenv("MONGODB_URI", raising=False)

    from app.main import create_app

    app = create_app()
    client = TestClient(app)

    res = client.post(
        "/api/auth/login",
        json={"email": DEMO_EMPLOYEE_EMAIL, "password": "DemoPass1!"},
    )

    assert res.status_code == 200
    assert res.json()["user"]["role"] == "Employee"
