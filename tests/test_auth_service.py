"""Automated tests for authentication."""

import mongomock
import pytest

from app.core.security import hash_password
from app.models.driver import Driver
from app.services.auth import AuthService
from app.services.drivers import DriverService


@pytest.fixture
def services():
    client = mongomock.MongoClient()

    drivers = DriverService(
        client.driver_analytics.drivers
    )

    drivers.register_driver(
        full_name="Test Driver",
        email="driver@example.com",
        password="TestPassword123",
    )

    employee = Driver(
        full_name="Test Employee",
        email="employee@example.com",
        password_hash=hash_password(
            "EmployeePassword123"
        ),
        role="Employee",
    )

    drivers.collection.insert_one(
        employee.to_document()
    )

    return drivers, AuthService(drivers)


def test_successful_login(services):
    _, auth = services

    token = auth.login(
        "driver@example.com",
        "TestPassword123",
    )

    assert token is not None
    assert len(token) > 20


def test_wrong_password(services):
    _, auth = services

    assert auth.login(
        "driver@example.com",
        "WrongPassword",
    ) is None


def test_unknown_account(services):
    _, auth = services

    assert auth.login(
        "unknown@example.com",
        "TestPassword123",
    ) is None


def test_driver_session(services):
    _, auth = services

    token = auth.login(
        "driver@example.com",
        "TestPassword123",
    )

    session = auth.get_session(token)

    assert session is not None
    assert session.role == "Driver"
    assert session.name == "Test Driver"


def test_employee_session(services):
    _, auth = services

    token = auth.login(
        "employee@example.com",
        "EmployeePassword123",
    )

    session = auth.get_session(token)

    assert session is not None
    assert session.role == "Employee"


def test_invalid_token(services):
    _, auth = services

    assert auth.get_session(
        "invalid-token"
    ) is None


def test_logout(services):
    _, auth = services

    token = auth.login(
        "driver@example.com",
        "TestPassword123",
    )

    auth.logout(token)

    assert auth.get_session(token) is None


def test_expired_session(services, monkeypatch):
    drivers, _ = services

    clock = [100.0]

    monkeypatch.setattr(
        "app.services.auth.time.monotonic",
        lambda: clock[0],
    )

    auth = AuthService(
        drivers,
        session_ttl=60,
    )

    token = auth.login(
        "driver@example.com",
        "TestPassword123",
    )

    clock[0] = 161.0

    assert auth.get_session(token) is None


def test_disabled_account(services):
    drivers, auth = services

    token = auth.login(
        "driver@example.com",
        "TestPassword123",
    )

    drivers.collection.update_one(
        {"email": "driver@example.com"},
        {"$set": {"isActive": False}},
    )

    assert auth.get_session(token) is None

    assert auth.login(
        "driver@example.com",
        "TestPassword123",
    ) is None


def test_oauth_account(services):
    drivers, auth = services

    driver = Driver(
        full_name="OAuth Driver",
        email="oauth@example.com",
        password_hash=None,
    )

    drivers.collection.insert_one(
        driver.to_document()
    )

    assert auth.login(
        "oauth@example.com",
        "TestPassword123",
    ) is None