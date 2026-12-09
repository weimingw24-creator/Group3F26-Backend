"""Driver account persistence and demo-employee seeding.

Azure DevOps AB#54.

The public registration endpoint always creates ``role="Driver"``, so the
demo Employee account (mirroring the Neon reference app) is upserted straight
into the drivers collection at startup. When MongoDB is not configured or
unreachable, :class:`InMemoryDriverCollection` stands in for the Mongo
collection so the demo can still authenticate offline — the same fallback
idea as ``InMemoryScoreStorage`` in ``app/db/scores.py``.
"""

from __future__ import annotations

import os
from typing import Any

from pymongo.errors import DuplicateKeyError

from app.core.security import hash_password
from app.models.driver import Driver

# Demo Employee credentials (aligned with the Neon reference app).
# Override with DEMO_EMPLOYEE_EMAIL / DEMO_EMPLOYEE_PASSWORD env vars.
DEMO_EMPLOYEE_EMAIL = "employee@conestoga.ca"
DEMO_EMPLOYEE_NAME = "System Employee"
DEMO_EMPLOYEE_PASSWORD = "DemoPass1!"


class InMemoryDriverCollection:
    """Minimal in-memory stand-in for a Mongo drivers collection.

    Implements only the pymongo surface that :class:`DriverService` and the
    seed helper use. It is intentionally process-local and resets on restart.
    """

    def __init__(self) -> None:
        self._docs: list[dict[str, Any]] = []
        self._unique: dict[str, bool] = {}

    def create_index(self, keys: str, unique: bool = False) -> None:
        """Record uniqueness rules (no-op for the in-memory store)."""

        self._unique[keys] = unique

    @staticmethod
    def _matches(doc: dict[str, Any], query: dict[str, Any]) -> bool:
        return all(doc.get(key) == value for key, value in query.items())

    def find(self, query: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        query = query or {}
        return [dict(doc) for doc in self._docs if self._matches(doc, query)]

    def find_one(
        self, query: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        query = query or {}
        for doc in self._docs:
            if self._matches(doc, query):
                return dict(doc)
        return None

    def insert_one(self, doc: dict[str, Any]) -> None:
        email = doc.get("email")
        driver_id = doc.get("driverId")

        for existing in self._docs:
            if self._unique.get("email") and existing.get("email") == email:
                raise DuplicateKeyError("email")
            if self._unique.get("driverId") and existing.get("driverId") == driver_id:
                raise DuplicateKeyError("driverId")

        self._docs.append(dict(doc))

    def update_one(
        self,
        query: dict[str, Any],
        update: dict[str, Any],
    ) -> None:
        set_fields = update.get("$set", {})
        for doc in self._docs:
            if self._matches(doc, query):
                doc.update(set_fields)
                return


def seed_demo_employee(
    collection: Any,
    email: str | None = None,
    password: str | None = None,
    full_name: str = DEMO_EMPLOYEE_NAME,
) -> Driver:
    """Upsert the demo Employee account into the drivers collection.

    If an account with the email already exists, it is promoted to Employee
    (and activated) without overwriting its stored password hash. Otherwise a
    new Employee with a hashed password is inserted.
    """

    email = (email or DEMO_EMPLOYEE_EMAIL).strip().lower()
    password = password or DEMO_EMPLOYEE_PASSWORD

    existing = collection.find_one({"email": email})

    if existing is not None:
        collection.update_one(
            {"email": email},
            {"$set": {"role": "Employee", "isActive": True}},
        )
        refreshed = collection.find_one({"email": email})
        return Driver.from_dict(refreshed or existing)

    employee = Driver(
        full_name=full_name,
        email=email,
        role="Employee",
        password_hash=hash_password(password),
    )
    collection.insert_one(employee.to_document())
    return employee


def demo_employee_from_env() -> dict[str, str]:
    """Read demo Employee credentials from the environment (for startup)."""

    return {
        "email": os.getenv("DEMO_EMPLOYEE_EMAIL", DEMO_EMPLOYEE_EMAIL),
        "password": os.getenv("DEMO_EMPLOYEE_PASSWORD", DEMO_EMPLOYEE_PASSWORD),
    }
