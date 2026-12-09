"""Score storage (ScoreStorageService).

Azure Boards Task #62 `ScoreStorageService - app/db/scores.py` (PBI #34).

Persists trips (``DriverSession``) and score snapshots (``ScoreSnapshot``) and
serves the indexed reads behind trip history and "latest score" (PBI #26).

It implements exactly the interface ``SessionEngine`` (#58) calls:

    save_session(session)            upsert one trip by sessionId
    save_dimension(snapshot)         upsert the latest snapshot of a trip
    get_latest_dimension(session_id) newest snapshot of a trip, or None
    get_recent_sessions(limit, driver_name=None)
                                     newest trips first; None = all drivers
                                     (Employee), a name = that driver only
    storage_mode                     "memory" | "mongo"

plus ``get_latest_for_driver(driver_name)`` for ``GET /api/analytics/latest``.

Only the newest snapshot per trip is kept: the engine re-scores the whole
trip every second, so the latest snapshot already contains everything and
the collection stays small. Trip rows (history) keep the final score.

Two implementations with the same methods:
  - ``InMemoryScoreStorage``  zero dependencies (tests, offline demo)
  - ``MongoScoreStorage``     pymongo; ``ensure_indexes()`` creates
        sessions:  {sessionId} unique, {driverName, startedAt desc}, {startedAt desc}
        snapshots: {sessionId} unique, {recordedAt desc}
``create_score_storage()`` picks Mongo from MONGODB_URI / MONGODB_DB and falls
back to memory when Mongo is unreachable, so the demo never hard-fails.

Documents use camelCase field names (team API contract).
"""

from __future__ import annotations

import logging
import os
import threading
from datetime import datetime
from typing import Any

from app.models.session import DriverSession, TripStatus
from app.models.snapshot import DimensionScore, ScoreSnapshot

_logger = logging.getLogger(__name__)

DEFAULT_HISTORY_LIMIT = 20
MAX_HISTORY_LIMIT = 200


# ------------------------------------------------------------------ mapping


def session_to_doc(session: DriverSession) -> dict[str, Any]:
    return {
        "sessionId": session.session_id,
        "driverName": session.driver_name,
        "startedAt": session.started_at,
        "endedAt": session.ended_at,
        "isActive": session.is_active,
        "status": session.status.value if isinstance(session.status, TripStatus) else str(session.status),
        "vehicleId": session.vehicle_id,
        "vehicleLabel": session.vehicle_label,
        "sampleDataFlag": session.sample_data_flag,
        "finalScore": session.final_score,
        "riskCategory": session.risk_category,
        "sampleCount": session.sample_count,
        "durationSeconds": session.duration_seconds,
        "driverId": session.driver_id,
    }


def session_from_doc(doc: dict[str, Any]) -> DriverSession:
    return DriverSession(
        session_id=str(doc["sessionId"]),
        driver_name=str(doc.get("driverName", "")),
        started_at=_as_datetime(doc["startedAt"]),
        is_active=bool(doc.get("isActive", False)),
        status=TripStatus(doc.get("status", TripStatus.ACTIVE.value)),
        vehicle_id=doc.get("vehicleId"),
        vehicle_label=doc.get("vehicleLabel"),
        sample_data_flag=bool(doc.get("sampleDataFlag", True)),
        ended_at=_as_datetime(doc.get("endedAt")),
        final_score=doc.get("finalScore"),
        risk_category=doc.get("riskCategory"),
        sample_count=int(doc.get("sampleCount", 0)),
        duration_seconds=float(doc.get("durationSeconds", 0.0)),
        driver_id=doc.get("driverId"),
    )


def snapshot_to_doc(snapshot: ScoreSnapshot) -> dict[str, Any]:
    doc = snapshot.to_dict()
    doc["recordedAt"] = snapshot.recorded_at  # keep a real datetime for sorting/indexes
    return doc


def snapshot_from_doc(doc: dict[str, Any]) -> ScoreSnapshot:
    return ScoreSnapshot(
        session_id=str(doc["sessionId"]),
        recorded_at=_as_datetime(doc["recordedAt"]),
        overall_score=float(doc.get("overallScore", 100.0)),
        risk_category=str(doc.get("riskCategory", "High")),
        rule_version=str(doc.get("ruleVersion", "")),
        speeding_episodes=int(doc.get("speedingEpisodes", 0)),
        hard_accel_events=int(doc.get("hardAccelEvents", 0)),
        hard_brake_events=int(doc.get("hardBrakeEvents", 0)),
        dimensions=[DimensionScore.from_dict(d) for d in doc.get("dimensions") or []],
        latest_gps=doc.get("latestGps"),
        sample_count=int(doc.get("sampleCount", 0)),
        elapsed_seconds=float(doc.get("elapsedSeconds", 0.0)),
    )


def _as_datetime(value: Any) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _clamp_limit(limit: Any) -> int:
    try:
        value = int(limit)
    except (TypeError, ValueError):
        value = DEFAULT_HISTORY_LIMIT
    return max(1, min(value, MAX_HISTORY_LIMIT))


# ------------------------------------------------------------------ memory


class InMemoryScoreStorage:
    """Process-local storage. Stores copies, so callers can't mutate saved state."""

    storage_mode = "memory"

    def __init__(self) -> None:
        self._sessions: dict[str, dict[str, Any]] = {}
        self._snapshots: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def save_session(self, session: DriverSession) -> None:
        with self._lock:
            self._sessions[session.session_id] = session_to_doc(session)

    def save_dimension(self, snapshot: ScoreSnapshot) -> None:
        with self._lock:
            self._snapshots[snapshot.session_id] = snapshot_to_doc(snapshot)

    def get_latest_dimension(self, session_id: str) -> ScoreSnapshot | None:
        with self._lock:
            doc = self._snapshots.get(session_id)
        return snapshot_from_doc(doc) if doc else None

    def get_session(self, session_id: str) -> DriverSession | None:
        with self._lock:
            doc = self._sessions.get(session_id)
        return session_from_doc(doc) if doc else None

    def get_recent_sessions(
        self,
        limit: int = DEFAULT_HISTORY_LIMIT,
        driver_name: str | None = None,
        driver_id: str | None = None,
    ) -> list[DriverSession]:
        with self._lock:
            docs = [
                d for d in self._sessions.values()
                if (driver_name is None or d["driverName"] == driver_name)
                and (driver_id is None or d.get("driverId") == driver_id)
            ]
        docs.sort(key=lambda d: d["startedAt"], reverse=True)
        return [session_from_doc(d) for d in docs[: _clamp_limit(limit)]]

    def get_latest_for_driver(self, driver_name: str) -> ScoreSnapshot | None:
        recent = self.get_recent_sessions(1, driver_name)
        return self.get_latest_dimension(recent[0].session_id) if recent else None


# ------------------------------------------------------------------- mongo


class MongoScoreStorage:
    """pymongo-backed storage. Pass a ``pymongo.database.Database``."""

    storage_mode = "mongo"

    def __init__(self, database: Any, create_indexes: bool = True) -> None:
        self._sessions = database["sessions"]
        self._snapshots = database["snapshots"]
        if create_indexes:
            self.ensure_indexes()

    def ensure_indexes(self) -> None:
        self._sessions.create_index("sessionId", unique=True)
        self._sessions.create_index([("driverName", 1), ("startedAt", -1)])
        self._sessions.create_index([("driverId", 1), ("startedAt", -1)])
        self._sessions.create_index([("startedAt", -1)])
        self._snapshots.create_index("sessionId", unique=True)
        self._snapshots.create_index([("recordedAt", -1)])

    def save_session(self, session: DriverSession) -> None:
        doc = session_to_doc(session)
        self._sessions.replace_one({"sessionId": doc["sessionId"]}, doc, upsert=True)

    def save_dimension(self, snapshot: ScoreSnapshot) -> None:
        doc = snapshot_to_doc(snapshot)
        self._snapshots.replace_one({"sessionId": doc["sessionId"]}, doc, upsert=True)

    def get_latest_dimension(self, session_id: str) -> ScoreSnapshot | None:
        doc = self._snapshots.find_one({"sessionId": session_id}, {"_id": 0})
        return snapshot_from_doc(doc) if doc else None

    def get_session(self, session_id: str) -> DriverSession | None:
        doc = self._sessions.find_one({"sessionId": session_id}, {"_id": 0})
        return session_from_doc(doc) if doc else None

    def get_recent_sessions(
        self,
        limit: int = DEFAULT_HISTORY_LIMIT,
        driver_name: str | None = None,
        driver_id: str | None = None,
    ) -> list[DriverSession]:
        query: dict[str, Any] = {}
        if driver_name is not None:
            query["driverName"] = driver_name
        if driver_id is not None:
            query["driverId"] = driver_id
        cursor = self._sessions.find(query, {"_id": 0}).sort("startedAt", -1).limit(_clamp_limit(limit))
        return [session_from_doc(d) for d in cursor]

    def get_latest_for_driver(self, driver_name: str) -> ScoreSnapshot | None:
        recent = self.get_recent_sessions(1, driver_name)
        return self.get_latest_dimension(recent[0].session_id) if recent else None


# ----------------------------------------------------------------- factory


def create_score_storage(
    uri: str | None = None, db_name: str | None = None, timeout_ms: int = 2000
) -> InMemoryScoreStorage | MongoScoreStorage:
    """Mongo if reachable (MONGODB_URI / MONGODB_DB), otherwise in-memory."""
    uri = uri or os.getenv("MONGODB_URI")
    db_name = db_name or os.getenv("MONGODB_DB", "driver_analytics")
    if not uri:
        _logger.info("MONGODB_URI not set; using in-memory score storage.")
        return InMemoryScoreStorage()
    try:
        from pymongo import MongoClient

        client = MongoClient(uri, serverSelectionTimeoutMS=timeout_ms)
        client.admin.command("ping")
        return MongoScoreStorage(client[db_name])
    except Exception as exc:  # unreachable server, missing driver, auth error
        _logger.warning("MongoDB unavailable (%s); falling back to in-memory score storage.", exc)
        return InMemoryScoreStorage()
