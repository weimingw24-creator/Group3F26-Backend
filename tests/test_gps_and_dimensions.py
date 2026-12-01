"""Mock GPS 数据源与规则提供者的单元测试（#63 #65 #66）。

运行：pytest -q
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.models.gps import GpsSample
from app.services.dimensions import MockDimensionProvider
from app.services.gps_source import MockGpsDataService

T0 = datetime(2026, 11, 20, 9, 0, 0)


def test_gps_sample_round_trip():
    sample = GpsSample(
        timestamp=T0,
        latitude=43.467216,
        longitude=-80.568317,
        speed_kmh=78.5,
        posted_speed_limit_kmh=50.0,
        longitudinal_acceleration=3.2,
        lateral_acceleration=0.4,
        steering_angle=2.1,
    )
    doc = sample.to_dict()
    assert doc["speedKmh"] == 78.5 and doc["postedSpeedLimitKmh"] == 50.0
    assert GpsSample.from_dict(doc).to_dict() == doc


def test_csv_replay_reads_limit_and_resets():
    gps = MockGpsDataService()
    assert gps.using_fallback is False

    first = gps.next_sample(T0, 1.0)
    # C# 版的 bug 是把限速取成了 "gps" 列 → None；这里必须拿到真实限速
    assert first.posted_speed_limit_kmh == 50.0
    assert first.sample_data_flag is True

    gps.next_sample(T0 + timedelta(seconds=1), 1.0)
    gps.reset()
    again = gps.next_sample(T0, 1.0)
    assert (again.latitude, again.longitude) == (first.latitude, first.longitude)
    assert again.speed_kmh == first.speed_kmh


def test_longitudinal_acceleration_uses_delta_speed():
    gps = MockGpsDataService()
    gps.next_sample(T0, 1.0)
    # 直接注入上一条速度，验证 (v2 - v1) / 3.6 / dt
    gps._prev_speed = 50.0  # noqa: SLF001 - 单元测试白盒
    sample = gps.next_sample(T0 + timedelta(seconds=1), 1.0)
    expected = (sample.speed_kmh - 50.0) / 3.6 / 1.0
    assert sample.longitudinal_acceleration == pytest.approx(round(expected, 2), abs=0.02)


def test_fallback_when_csv_missing(tmp_path: Path):
    gps = MockGpsDataService(csv_path=tmp_path / "missing.csv")
    assert gps.using_fallback is True
    samples = [gps.next_sample(T0 + timedelta(seconds=i), 1.0) for i in range(50)]
    assert all(0.0 <= s.speed_kmh <= 120.0 for s in samples)
    assert all(s.sample_data_flag is False for s in samples)
    assert all(s.posted_speed_limit_kmh is not None for s in samples)


def test_dimension_provider_loads_file_and_falls_back(tmp_path: Path):
    provider = MockDimensionProvider()
    rules = provider.get_rule_set()
    assert rules.rule_version == "classroom-v1.0"
    assert [d.key for d in rules.dimensions] == ["speeding", "acceleration", "braking"]
    assert rules.category_for(100) == "Low"
    assert rules.category_for(79.9) == "Medium"
    assert rules.category_for(49.9) == "High"

    broken = tmp_path / "broken.json"
    broken.write_text("{ not json", encoding="utf-8")
    fallback = MockDimensionProvider(json_path=broken)
    assert fallback.rule_source == "default"
    assert len(fallback.get_rule_set().dimensions) == 3
