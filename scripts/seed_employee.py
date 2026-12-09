"""One-off seed for the demo Employee account.

The public /register endpoint hardcodes role="Driver", so an Employee must be
written straight to the MongoDB drivers collection. Run from the repo root:

    $env:MONGODB_URI="mongodb://127.0.0.1:27017"
    $env:MONGODB_DB="driver_analytics"
    python scripts/seed_employee.py

Credentials default to the Neon demo account; override them with
DEMO_EMPLOYEE_EMAIL / DEMO_EMPLOYEE_PASSWORD.
"""

import os
import sys

from pymongo import MongoClient
from pymongo.errors import PyMongoError

from app.db.drivers import demo_employee_from_env, seed_demo_employee


def main() -> int:
    uri = os.getenv("MONGODB_URI", "mongodb://127.0.0.1:27017")
    db_name = os.getenv("MONGODB_DB", "driver_analytics")

    client = MongoClient(uri, serverSelectionTimeoutMS=2000, tz_aware=True)
    client.admin.command("ping")

    collection = client[db_name]["drivers"]
    demo = demo_employee_from_env()

    employee = seed_demo_employee(
        collection,
        email=demo["email"],
        password=demo["password"],
    )

    print(f"Seeded Employee: {employee.email} (role={employee.role})")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except PyMongoError as exc:
        print(f"MongoDB error: {exc}", file=sys.stderr)
        sys.exit(1)
    except Exception as exc:  # noqa: BLE001
        print(f"Seed failed: {exc}", file=sys.stderr)
        sys.exit(1)
