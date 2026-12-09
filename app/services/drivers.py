"""Driver registration and MongoDB persistence service.

Azure DevOps AB#54.
"""

from pymongo.errors import DuplicateKeyError

from app.core.security import hash_password
from app.models.driver import Driver


class DuplicateEmailError(Exception):
    """Raised when an email is already registered."""


class DriverService:
    """Manage driver accounts using a MongoDB collection."""

    def __init__(self, collection):
        self.collection = collection
        self.ensure_indexes()

    def ensure_indexes(self) -> None:
        """Enforce unique driver IDs and normalized emails."""

        self.collection.create_index(
            "driverId",
            unique=True,
        )

        self.collection.create_index(
            "email",
            unique=True,
        )

    def register_driver(
        self,
        full_name: str,
        email: str,
        password: str,
        phone: str | None = None,
    ) -> Driver:
        """Register a driver with a securely hashed password."""

        driver = Driver(
            full_name=full_name,
            email=email,
            phone=phone,
            role="Driver",
        )

        driver.password_hash = Driver.model_fields[
            "password_hash"
        ].annotation and None

        from pydantic import SecretStr

        driver.password_hash = SecretStr(
            hash_password(password)
        )

        try:
            self.collection.insert_one(
                driver.to_document()
            )

        except DuplicateKeyError as exc:
            raise DuplicateEmailError(
                "Email or driver ID already registered."
            ) from exc

        return driver

    def list_drivers(self) -> list[Driver]:
        """Return registered driver accounts."""

        documents = self.collection.find(
            {"role": "Driver"}
        )

        return [
            Driver.from_dict(document)
            for document in documents
        ]

    def get_driver(
        self,
        driver_id: str,
    ) -> Driver | None:
        """Find an individual driver."""

        document = self.collection.find_one({
            "driverId": driver_id,
            "role": "Driver",
        })

        if document is None:
            return None

        return Driver.from_dict(document)

    def get_by_email(
        self,
        email: str,
    ) -> Driver | None:
        """Find an account for authentication."""

        document = self.collection.find_one({
            "email": email.strip().lower()
        })

        if document is None:
            return None

        return Driver.from_dict(document)