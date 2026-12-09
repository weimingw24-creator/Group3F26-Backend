"""Tests for app/db/scores.py (AB#62).

Every storage test runs against both InMemoryScoreStorage and MongoScoreStorage
(on mongomock, skipped if mongomock isn't installed), so both behave the same.
"""

import asyncio
from datetime import datetime, timedelta

import pytest

from app.db.scores import (
    InMemoryScoreStorage,
    MongoScoreStorage,
    create_score_storage,
    session_from_doc,
    session_to_doc,
    snapshot_from_doc,
    snapshot_to_doc,
)
from app.models.session import DriverSession, TripStatus
from app.models.snapshot import DimensionScore, ScoreSnapshot

T0 = datetime(2026, 12, 1, 9, 0, 0)
GPS = {"speedKmh": 78.5, "latitude": 43.467216, "longitude": -80.568317}


def _memory():
    return InMemoryScoreStorage()


def _mongo():
    mongomock = pytest.importorskip("mongomock")
    return MongoScoreStorage(mongomock.MongoClient()["test_db"])


@pytest.fixture(params=[_memory, _mongo], ids=["memory", "mongo"])
def storage(request):
    return request.param()


def make_session(sid, driver="alice", minutes=0, **kw):
    return DriverSession(session_id=sid, driver_name=driver, started_at=T0 + timedelta(minutes=minutes), **kw)


def make_snapshot(sid, score=100.0, seconds=0):
    return ScoreSnapshot(
        session_id=sid,
        recorded_at=T0 + timedelta(seconds=seconds),
        overall_score=score,
        risk_category="Low" if score >= 80 else "High",
        rule_version="classroom-v1.0",
        hard_brake_events=1,
        dimensions=[DimensionScore(key="braking", name="Hard Braking", score=97.0, penalty=3.0, event_count=1)],
        latest_gps=dict(GPS),
        sample_count=seconds,
        elapsed_seconds=float(seconds),
    )


# ------------------------------------------------------------------ mapping


def test_session_doc_round_trip():
    s = make_session("s1", vehicle_id="v1", vehicle_label="Toyota Corolla (ABC 123)")
    s.is_active, s.status, s.ended_at, s.final_score, s.risk_category = False, TripStatus.COMPLETED, T0, 91.0, "Low"
    doc = session_to_doc(s)
    assert doc["status"] == "Completed" and doc["vehicleLabel"] == "Toyota Corolla (ABC 123)"
    assert session_from_doc(doc) == s


def test_snapshot_doc_round_trip():
    snap = make_snapshot("s1", 94.0, 30)
    back = snapshot_from_doc(snapshot_to_doc(snap))
    assert back.latest_gps == GPS
    assert back.to_dict() == snap.to_dict()


def test_session_from_doc_accepts_iso_strings():
    doc = session_to_doc(make_session("s1"))
    doc["startedAt"] = T0.isoformat() + "Z"
    assert session_from_doc(doc).started_at.hour == 9


# ------------------------------------------------------------------ storage


def test_save_session_upserts(storage):
    s = make_session("s1")
    storage.save_session(s)
    s.sample_count, s.final_score = 42, 88.0
    storage.save_session(s)
    rows = storage.get_recent_sessions()
    assert len(rows) == 1 and rows[0].sample_count == 42 and rows[0].final_score == 88.0


def test_saved_state_is_a_copy(storage):
    s = make_session("s1")
    storage.save_session(s)
    s.sample_count = 999  # mutate after save without saving again
    assert storage.get_recent_sessions()[0].sample_count == 0


def test_latest_dimension_keeps_newest(storage):
    storage.save_dimension(make_snapshot("s1", 100.0, 1))
    storage.save_dimension(make_snapshot("s1", 95.0, 2))
    latest = storage.get_latest_dimension("s1")
    assert latest.overall_score == 95.0 and latest.sample_count == 2
    assert latest.dimension("braking").event_count == 1
    assert latest.latest_gps == GPS  # GPS survives the storage round-trip (review on PR #3)
    assert storage.get_latest_dimension("missing") is None


def test_history_newest_first_and_limited(storage):
    for i in range(5):
        storage.save_session(make_session(f"s{i}", minutes=i))
    rows = storage.get_recent_sessions(3)
    assert [r.session_id for r in rows] == ["s4", "s3", "s2"]


def test_history_driver_filter_vs_employee(storage):  # UC11: drivers see only their own
    storage.save_session(make_session("a1", "alice", 0))
    storage.save_session(make_session("b1", "bob", 1))
    storage.save_session(make_session("a2", "alice", 2))
    assert [r.session_id for r in storage.get_recent_sessions(10, "alice")] == ["a2", "a1"]
    assert [r.session_id for r in storage.get_recent_sessions(10, "bob")] == ["b1"]
    assert len(storage.get_recent_sessions(10, None)) == 3
    assert storage.get_recent_sessions(10, "nobody") == []


@pytest.mark.parametrize("bad", [0, -5, "x", None])
def test_history_limit_is_clamped(storage, bad):
    storage.save_session(make_session("s1"))
    assert len(storage.get_recent_sessions(bad)) == 1


def test_latest_for_driver(storage):
    storage.save_session(make_session("a1", "alice", 0))
    storage.save_session(make_session("a2", "alice", 5))
    storage.save_dimension(make_snapshot("a1", 70.0))
    storage.save_dimension(make_snapshot("a2", 99.0))
    assert storage.get_latest_for_driver("alice").session_id == "a2"
    assert storage.get_latest_for_driver("bob") is None


def test_storage_mode(storage):
    assert storage.storage_mode in {"memory", "mongo"}


# ------------------------------------------------------------------ factory


def test_factory_without_uri_is_memory(monkeypatch):
    monkeypatch.delenv("MONGODB_URI", raising=False)
    assert create_score_storage().storage_mode == "memory"


def test_factory_falls_back_when_mongo_unreachable():
    s = create_score_storage("mongodb://127.0.0.1:1", timeout_ms=200)
    assert s.storage_mode == "memory"


# ------------------------------------------- end-to-end with SessionEngine


class _Gps:
    """1 Hz fake samples; every 3rd sample brakes hard (-4 m/s^2)."""

    def __init__(self):
        self.n = 0

    def next_sample(self, timestamp, step_seconds):
        self.n += 1
        return {"timestamp": timestamp, "speed": 50.0, "acceleration": -4.0 if self.n % 3 == 0 else 0.0}


class _Dims:
    def get_rule_set(self):
        from app.models.dimension import SafetyRuleSet

        return SafetyRuleSet.default()


def test_session_engine_persists_through_storage(storage):
    from app.core.scoring import ScoringService
    from app.services.session_engine import SessionEngine

    async def run():
        engine = SessionEngine(_Gps(), _Dims(), ScoringService(), storage)
        trip = await engine.start_session("alice", vehicle_id="v1", vehicle_label="Toyota Corolla (ABC 123)")
        for _ in range(5):
            await engine.advance(trip.session_id)
        ended = await engine.end_session(trip.session_id)
        return engine, trip, ended

    engine, trip, ended = asyncio.run(run())
    history = storage.get_recent_sessions(10, "alice")
    assert len(history) == 1
    row = history[0]
    assert row.status == TripStatus.COMPLETED and not row.is_active
    assert row.vehicle_label == "Toyota Corolla (ABC 123)"
    assert row.final_score == ended.final_score == 94.0  # 2 hard brakes x -3
    assert row.risk_category == "Low"
    latest = storage.get_latest_dimension(trip.session_id)
    assert latest.hard_brake_events == 2 and latest.overall_score == 94.0
    assert asyncio.run(engine.get_latest(trip.session_id)).overall_score == 94.0
