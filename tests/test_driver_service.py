"""Automated tests for the DriverService."""

import mongomock
import pytest

from app.core.security import verify_password
from app.services.drivers import (
    DriverService,
    DuplicateEmailError,
)


@pytest.fixture
def service():
    client = mongomock.MongoClient()
    collection = client.driver_analytics.drivers

    return DriverService(collection)


def register(service):
    return service.register_driver(
        full_name="Test Driver",
        email="test@example.com",
        password="TestPassword123",
    )


def test_register_driver(service):
    driver = register(service)

    assert driver.full_name == "Test Driver"
    assert driver.role == "Driver"
    assert driver.email == "test@example.com"


def test_password_stored_as_hash(service):
    driver = register(service)

    document = service.collection.find_one({
        "driverId": driver.driver_id
    })

    stored = document["passwordHash"]

    assert stored != "TestPassword123"

    assert verify_password(
        "TestPassword123",
        stored,
    )


def test_duplicate_email(service):
    register(service)

    with pytest.raises(DuplicateEmailError):
        service.register_driver(
            full_name="Second Driver",
            email=" TEST@example.com ",
            password="AnotherPassword123",
        )


def test_list_drivers(service):
    register(service)

    drivers = service.list_drivers()

    assert len(drivers) == 1
    assert drivers[0].full_name == "Test Driver"


def test_get_driver(service):
    driver = register(service)

    found = service.get_driver(driver.driver_id)

    assert found is not None
    assert found.driver_id == driver.driver_id


def test_missing_driver(service):
    assert service.get_driver("unknown") is None


def test_get_by_email(service):
    register(service)

    driver = service.get_by_email(
        " TEST@example.com "
    )

    assert driver is not None
    assert driver.email == "test@example.com"


def test_password_not_exposed(service):
    driver = register(service)

    assert "passwordHash" not in driver.to_dict()


def test_unique_email_index(service):
    indexes = service.collection.index_information()

    assert indexes["email_1"]["unique"] is True


def test_registration_cannot_create_employee(service):
    driver = register(service)

    assert driver.role == "Driver"