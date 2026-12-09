"""Driver entity for registration and authentication.

Azure DevOps Task AB#55.
"""

import re
from datetime import datetime, timezone
from typing import Literal
from uuid import uuid4

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
)


class Driver(BaseModel):
    """Driver profile and credential record."""

    model_config = ConfigDict(
        populate_by_name=True,
        hide_input_in_errors=True,
    )

    driver_id: str = Field(
        default_factory=lambda: uuid4().hex,
        alias="driverId",
        validation_alias=AliasChoices(
            "driverId", "driver_id", "id", "Id"
        ),
    )

    full_name: str = Field(
        min_length=1,
        alias="fullName",
        validation_alias=AliasChoices(
            "fullName", "full_name", "name", "Name"
        ),
    )

    email: str = Field(
        validation_alias=AliasChoices(
            "email", "Email"
        )
    )

    phone: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "phone", "Phone"
        ),
    )

    password_hash: SecretStr | None = Field(
        default=None,
        alias="passwordHash",
        validation_alias=AliasChoices(
            "passwordHash",
            "password_hash",
            "PasswordHash",
        ),
        exclude=True,
    )

    role: Literal["Driver", "Employee"] = Field(
        default="Driver",
        validation_alias=AliasChoices(
            "role", "Role"
        ),
    )

    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        alias="createdAt",
        validation_alias=AliasChoices(
            "createdAt",
            "created_at",
            "registeredAt",
            "registered_at",
            "RegisteredAt",
        ),
    )

    is_active: bool = Field(
        default=True,
        alias="isActive",
    )

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        email = value.strip().lower()

        if not re.fullmatch(
            r"[^@\s]+@[^@\s]+\.[^@\s]+",
            email,
        ):
            raise ValueError("Invalid email address")

        local, domain = email.rsplit("@", 1)

        if (
            local.startswith(".")
            or local.endswith(".")
            or ".." in local
            or ".." in domain
        ):
            raise ValueError("Invalid email address")

        return email

    @field_validator("full_name", mode="before")
    @classmethod
    def validate_name(cls, value: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Full name is required")

        return value.strip()

    @field_validator("phone", mode="before")
    @classmethod
    def validate_phone(cls, value):
        if isinstance(value, str):
            return value.strip() or None

        return value

    @field_validator("role", mode="before")
    @classmethod
    def validate_role(cls, value):
        if isinstance(value, str):
            return value.strip().capitalize()

        return value

    @field_validator("password_hash")
    @classmethod
    def validate_password_hash(
        cls, value: SecretStr | None
    ) -> SecretStr | None:

        # OAuth accounts may have no password.
        if value is None:
            return None

        if not value.get_secret_value().strip():
            raise ValueError("Password hash cannot be blank")

        return value

    def to_dict(self) -> dict:
        """Return the public API profile.

        Password hashes are deliberately excluded.
        Do not use this method for database persistence
        or credential reconstruction.
        """

        return self.model_dump(
            mode="json",
            by_alias=True,
        )

    def to_document(self) -> dict:
        """Return the internal database record.

        Includes the credential field, which may be
        None for an OAuth account. Never expose this
        document in public API responses.
        """

        document = self.model_dump(
            mode="python",
            by_alias=True,
        )

        document["name"] = document.pop("fullName")
        document["registeredAt"] = document.pop("createdAt")

        document["passwordHash"] = (
            self.password_hash.get_secret_value()
            if self.password_hash is not None
            else None
        )

        return document

    @classmethod
    def from_dict(cls, data: dict) -> "Driver":
        """Restore a driver from an internal database record.

        Accepts current Python fields and supported legacy
        C# field names. Use to_document() for a complete
        round-trip, not the credential-free public dict.
        """

        return cls.model_validate(data)