"""Unit tests for app/services/session_engine.py (AB#58).

The engine is exercised with the real ScoringService and the in-memory score
storage; only GPS and the rule provider are fakes, so the tests check the real
orchestration (start -> advance -> end) instead of a mocked one.
"""

import asyncio

import pytest

from app.core.scoring import ScoringService
from app.db.scores import InMemoryScoreStorage
from app.models.dimension import SafetyRuleSet
from app.models.session import TripStatus
from app.services.session_engine import SessionEngine


class FakeGps:
    """Deterministic 1 Hz samples; every ``accel_every``-th sample brakes hard."""

    def __init__(self, accel_every: int = 3) -> None:
        self.n = 0
        self.accel_every = accel_every
        self.reset_called = False

    def reset(self) -> None:
        self.reset_called = True
        self.n = 0

    def next_sample(self, timestamp, step_seconds):
        self.n += 1
        accel = -4.0 if self.accel_every and self.n % self.accel_every == 0 else 0.0
        return {"timestamp": timestamp, "speed": 50.0, "acceleration": accel}


class FakeDims:
    def get_rule_set(self):
        return SafetyRuleSet.default()


class AsyncGps:
    """Async variant to prove ``_resolve`` awaits coroutine dependencies."""

    def __init__(self) -> None:
        self.reset_called = False

    async def reset(self) -> None:
        self.reset_called = True

    async def next_sample(self, timestamp, step_seconds):
        return {"timestamp": timestamp, "speed": 50.0, "acceleration": 0.0}


class AsyncDims:
    async def get_rule_set(self):
        return SafetyRuleSet.default()


class AsyncScoring:
    async def compute_score(self, session_id, rule_set, samples, started_at, now=None):
        return ScoringService().compute_score(session_id, rule_set, samples, started_at, now)


class AsyncStorage:
    """Wraps InMemoryScoreStorage so every call has to be awaited."""

    storage_mode = "async-memory"

    def __init__(self) -> None:
        self.inner = InMemoryScoreStorage()

    async def save_session(self, session):
        self.inner.save_session(session)

    async def save_dimension(self, snapshot):
        self.inner.save_dimension(snapshot)

    async def get_latest_dimension(self, session_id):
        return self.inner.get_latest_dimension(session_id)

    async def get_recent_sessions(self, limit=20, driver_name=None):
        return self.inner.get_recent_sessions(limit, driver_name)


def make_engine(gps=None, dims=None, scoring=None, storage=None):
    return SessionEngine(
        gps or FakeGps(),
        dims or FakeDims(),
        scoring or ScoringService(),
        storage or InMemoryScoreStorage(),
    )


def run(coro):
    return asyncio.run(coro)


def test_start_creates_active_trip():
    async def scenario():
        storage = InMemoryScoreStorage()
        gps = FakeGps()
        engine = make_engine(gps=gps, storage=storage)
        trip = await engine.start_session(
            "  Alice  ", vehicle_id="v1", vehicle_label="Toyota Corolla (ABC 123)"
        )
        return engine, gps, storage, trip

    engine, gps, storage, trip = run(scenario())
    assert trip.driver_name == "Alice"
    assert trip.status is TripStatus.ACTIVE and trip.is_active
    assert trip.vehicle_id == "v1"
    assert trip.vehicle_label == "Toyota Corolla (ABC 123)"
    assert len(trip.session_id) == 32 and trip.session_id.isalnum()
    assert engine.is_active(trip.session_id)
    assert gps.reset_called
    assert storage.get_recent_sessions(5, "Alice")[0].session_id == trip.session_id


def test_start_defaults_blank_driver_name():
    async def scenario():
        engine = make_engine()
        return await engine.start_session("   ")

    trip = run(scenario())
    assert trip.driver_name == "Driver"


def test_start_seeds_first_score():
    async def scenario():
        engine = make_engine()
        trip = await engine.start_session("alice")
        return engine, trip

    engine, trip = run(scenario())
    latest = run(engine.get_latest(trip.session_id))
    assert latest is not None
    assert latest.sample_count == 1
    assert latest.overall_score == 100.0
    assert latest.risk_category == "Low"


def test_advance_unknown_session_returns_none():
    engine = make_engine()
    assert run(engine.advance("does-not-exist")) is None


def test_advance_persists_counts_and_duration():
    async def scenario():
        engine = make_engine()
        trip = await engine.start_session("alice")
        for _ in range(4):
            await engine.advance(trip.session_id)
        return engine, trip

    engine, trip = run(scenario())
    latest = run(engine.get_latest(trip.session_id))
    assert latest.sample_count == 5
    assert latest.elapsed_seconds >= 0.0

    session = next(s for s in asyncio.run(engine.get_recent_sessions(5, "alice")) if s.session_id == trip.session_id)
    assert session.sample_count == 5
    assert session.duration_seconds >= 0.0


def test_sample_buffer_is_capped():
    engine = make_engine()
    engine.MAX_SAMPLES = 3

    async def scenario():
        trip = await engine.start_session("alice")
        for _ in range(5):
            await engine.advance(trip.session_id)
        return trip

    trip = run(scenario())
    assert len(engine._active[trip.session_id].samples) == 3


def test_end_completes_and_second_end_is_noop():
    async def scenario():
        engine = make_engine()
        trip = await engine.start_session("alice", vehicle_id="v1")
        for _ in range(5):
            await engine.advance(trip.session_id)
        return engine, trip, await engine.end_session(trip.session_id)

    engine, trip, ended = run(scenario())
    assert ended.status is TripStatus.COMPLETED
    assert ended.is_active is False
    assert ended.ended_at is not None
    assert ended.sample_count == 6
    assert ended.final_score == 94.0  # two hard brakes at -3
    assert ended.risk_category == "Low"
    assert not engine.is_active(trip.session_id)

    assert run(engine.end_session(trip.session_id)) is None
    history = asyncio.run(engine.get_recent_sessions(5, "alice"))
    assert len(history) == 1 and history[0].status is TripStatus.COMPLETED


def test_get_latest_prefers_memory_then_storage():
    async def scenario():
        engine = make_engine()
        trip = await engine.start_session("alice")
        before_end = await engine.get_latest(trip.session_id)
        await engine.end_session(trip.session_id)
        after_end = await engine.get_latest(trip.session_id)
        return before_end, after_end

    before_end, after_end = run(scenario())
    assert before_end.overall_score == 100.0
    # memory entry was popped, so this must come from storage
    assert after_end.overall_score == 100.0 and after_end.sample_count == 1


def test_recent_sessions_filters_by_driver():
    async def scenario():
        engine = make_engine()
        await engine.start_session("alice")
        await engine.start_session("bob")
        return engine

    engine = run(scenario())
    assert len(asyncio.run(engine.get_recent_sessions(10, "alice"))) == 1
    assert len(asyncio.run(engine.get_recent_sessions(10))) == 2


def test_async_dependencies_are_awaited():
    async def scenario():
        gps, storage = AsyncGps(), AsyncStorage()
        engine = SessionEngine(gps, AsyncDims(), AsyncScoring(), storage)
        trip = await engine.start_session("alice")
        await engine.advance(trip.session_id)
        ended = await engine.end_session(trip.session_id)
        return gps, storage, ended

    gps, storage, ended = run(scenario())
    assert gps.reset_called
    assert ended.status is TripStatus.COMPLETED
    assert storage.inner.get_latest_dimension(ended.session_id) is not None


def test_storage_mode_property():
    assert make_engine().storage_mode == "memory"


@pytest.mark.parametrize("limit,expected", [(1, 1), (2, 2), (5, 4), (0, 1)])
def test_recent_sessions_limit_is_passed_through(limit, expected):
    """Storage clamps the limit to >= 1, so 0 still returns the newest trip."""

    async def scenario():
        engine = make_engine()
        for _ in range(4):
            await engine.start_session("alice")
        return engine

    engine = run(scenario())
    assert len(asyncio.run(engine.get_recent_sessions(limit))) == expected
