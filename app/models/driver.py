"""Driver entity for registration and authentication.

Azure DevOps Task AB#55.
"""

from datetime import datetime, timezone
from uuid import uuid4
import re

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    field_validator,
)


class Driver(BaseModel):
    """Driver profile and credential record."""

    model_config = ConfigDict(
        populate_by_name=True
    )

    driver_id: str = Field(
        default_factory=lambda: str(uuid4()),
        alias="driverId"
    )

    full_name: str = Field(
        min_length=1,
        alias="fullName"
    )

    email: str

    password_hash: SecretStr = Field(
        alias="passwordHash",
        exclude=True
    )

    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        alias="createdAt"
    )

    is_active: bool = Field(
        default=True,
        alias="isActive"
    )

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        email = value.strip().lower()

        if not re.fullmatch(
            r"[^@\s]+@[^@\s]+\.[^@\s]+",
            email
        ):
            raise ValueError("Invalid email address")

        return email

    @field_validator("full_name", mode="before")
    @classmethod
    def validate_name(cls, value: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Full name is required")

        return value.strip()

    @field_validator("password_hash")
    @classmethod
    def validate_password_hash(
        cls, value: SecretStr
    ) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("Password hash is required")

        return value

    def to_dict(self) -> dict:
        """Return public profile without credentials."""

        return self.model_dump(
            mode="json",
            by_alias=True
        )

    def to_document(self) -> dict:
        """Return the internal MongoDB record."""

        document = self.to_dict()

        document["passwordHash"] = (
            self.password_hash.get_secret_value()
        )

        return document

    @classmethod
    def from_dict(cls, data: dict) -> "Driver":
        """Restore a driver from a database record."""

        return cls.model_validate(data)
