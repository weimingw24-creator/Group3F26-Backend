"""Password hashing and verification."""

import hashlib
import hmac
import secrets


ALGORITHM = "pbkdf2_sha256"
ITERATIONS = 600_000
SALT_BYTES = 16


def hash_password(password: str) -> str:
    """Create a salted password hash."""

    if not isinstance(password, str):
        raise ValueError("Password must be a string.")

    if not 8 <= len(password) <= 128:
        raise ValueError(
            "Password must contain 8 to 128 characters."
        )

    salt = secrets.token_bytes(SALT_BYTES)

    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        ITERATIONS,
    )

    return (
        f"{ALGORITHM}${ITERATIONS}"
        f"${salt.hex()}${digest.hex()}"
    )


def verify_password(
    password: str,
    stored_hash: str | None,
) -> bool:
    """Verify a password without exposing its hash."""

    if not isinstance(password, str):
        return False

    if not stored_hash or len(password) > 128:
        return False

    try:
        algorithm, rounds, salt_hex, digest_hex = (
            stored_hash.split("$")
        )

        iterations = int(rounds)

        if algorithm != ALGORITHM:
            return False

        if not 100_000 <= iterations <= 2_000_000:
            return False

        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)

        if len(salt) != SALT_BYTES or len(expected) != 32:
            return False

        actual = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt,
            iterations,
        )

        return hmac.compare_digest(actual, expected)

    except (ValueError, TypeError, AttributeError):
        return False