"""Authentication and session management.

Azure DevOps AB#54.
"""

import hashlib
import secrets
import threading
import time

from dataclasses import dataclass

from app.core.security import verify_password
from app.services.drivers import DriverService


@dataclass(frozen=True)
class AuthSession:
    """Authenticated account information."""

    driver_id: str
    name: str
    email: str
    role: str
    expires_at: float


class AuthService:
    """Authenticate accounts and manage session tokens."""

    def __init__(
        self,
        driver_service: DriverService,
        session_ttl: int = 3600,
    ):
        if session_ttl <= 0:
            raise ValueError("Session TTL must be positive.")

        self.driver_service = driver_service
        self.session_ttl = session_ttl
        self._sessions = {}
        self._lock = threading.Lock()

    @staticmethod
    def _token_key(token: str) -> str:
        return hashlib.sha256(
            token.encode("utf-8")
        ).hexdigest()

    def login(
        self,
        email: str,
        password: str,
    ) -> str | None:
        """Return a session token for valid credentials."""

        driver = self.driver_service.get_by_email(email)

        if driver is None or not driver.is_active:
            return None

        if driver.password_hash is None:
            return None

        stored_hash = (
            driver.password_hash.get_secret_value()
        )

        if not verify_password(password, stored_hash):
            return None

        token = secrets.token_urlsafe(32)
        now = time.monotonic()

        session = AuthSession(
            driver_id=driver.driver_id,
            name=driver.full_name,
            email=driver.email,
            role=driver.role,
            expires_at=now + self.session_ttl,
        )

        with self._lock:
            expired = [
                key
                for key, value in self._sessions.items()
                if value.expires_at <= now
            ]

            for key in expired:
                self._sessions.pop(key, None)

            self._sessions[
                self._token_key(token)
            ] = session

        return token

    def get_session(
        self,
        token: str,
    ) -> AuthSession | None:
        """Validate a session and its current account."""

        if not isinstance(token, str):
            return None

        if not token or len(token) > 256:
            return None

        key = self._token_key(token)

        with self._lock:
            session = self._sessions.get(key)

            if session is None:
                return None

            if session.expires_at <= time.monotonic():
                self._sessions.pop(key, None)
                return None

        driver = self.driver_service.get_by_email(
            session.email
        )

        if (
            driver is None
            or not driver.is_active
            or driver.driver_id != session.driver_id
        ):
            self.logout(token)
            return None

        return AuthSession(
            driver_id=driver.driver_id,
            name=driver.full_name,
            email=driver.email,
            role=driver.role,
            expires_at=session.expires_at,
        )

    def logout(self, token: str) -> None:
        """Invalidate an existing session token."""

        if not isinstance(token, str):
            return

        with self._lock:
            self._sessions.pop(
                self._token_key(token),
                None,
            )