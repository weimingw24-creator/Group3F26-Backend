"""GPS 样本模型（GpsSample）。

对应 Azure Boards Task #63 `GpsSample - app/models/gps.py`。

字段来源：
  - `DriverAnalyticsNeon/Models/GpsSample.cs`
  - `app/data/gps-trace.csv`
    （Timestamp, Latitude, Longitude, Speed (km/h), Speed source,
      PostedSpeedLimit (km/h), SampleDataFlag）

约定：
  - 时间用 `datetime`（API 输出 ISO 8601）；
  - 速度单位 km/h，加速度单位 m/s²，转向角单位度；
  - `posted_speed_limit_kmh` 允许为 None：数据源没给限速时**不编造**，
    评分层遇到 None 会跳过超速判定（报告 Sec 10）；
  - 字段用 snake_case（Python 惯例），`to_dict()` 输出 camelCase。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

_MISSING = object()


def _pick(data: dict[str, Any], *names: str, default: Any = _MISSING) -> Any:
    """按候选键名取字段，兼容 camelCase / snake_case / PascalCase。"""
    for name in names:
        if name in data:
            return data[name]
        target = str(name).replace("_", "").lower()
        for key, value in data.items():
            if str(key).replace("_", "").lower() == target:
                return value
    if default is _MISSING:
        raise KeyError(f"缺少字段，候选键：{names}")
    return default


@dataclass
class GpsSample:
    """一条 GPS 采样记录（含派生量：纵向/横向加速度、转向角）。"""

    timestamp: datetime
    latitude: float
    longitude: float
    speed_kmh: float
    posted_speed_limit_kmh: float | None = None
    longitudinal_acceleration: float = 0.0
    lateral_acceleration: float = 0.0
    steering_angle: float = 0.0
    sample_data_flag: bool = True
    speed_source: str = "gps"

    @property
    def is_over_limit(self) -> bool:
        """是否超过限速（不含评分里 +5 km/h 的缓冲；限速未知返回 False）。"""
        if self.posted_speed_limit_kmh is None:
            return False
        return self.speed_kmh > self.posted_speed_limit_kmh

    def to_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp.isoformat(),
            "latitude": self.latitude,
            "longitude": self.longitude,
            "speedKmh": self.speed_kmh,
            "postedSpeedLimitKmh": self.posted_speed_limit_kmh,
            "longitudinalAcceleration": self.longitudinal_acceleration,
            "lateralAcceleration": self.lateral_acceleration,
            "steeringAngle": self.steering_angle,
            "sampleDataFlag": self.sample_data_flag,
            "speedSource": self.speed_source,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GpsSample":
        return cls(
            timestamp=_as_datetime(_pick(data, "timestamp", "Timestamp")),
            latitude=float(_pick(data, "latitude", "Latitude", default=0.0)),
            longitude=float(_pick(data, "longitude", "Longitude", default=0.0)),
            speed_kmh=float(_pick(data, "speedKmh", "speed_kmh", "SpeedKmh", default=0.0)),
            posted_speed_limit_kmh=_optional_float(
                _pick(data, "postedSpeedLimitKmh", "posted_speed_limit_kmh", "PostedSpeedLimitKmh", default=None)
            ),
            longitudinal_acceleration=float(
                _pick(
                    data,
                    "longitudinalAcceleration",
                    "longitudinal_acceleration",
                    "LongitudinalAcceleration",
                    default=0.0,
                )
            ),
            lateral_acceleration=float(
                _pick(data, "lateralAcceleration", "lateral_acceleration", "LateralAcceleration", default=0.0)
            ),
            steering_angle=float(_pick(data, "steeringAngle", "steering_angle", "SteeringAngle", default=0.0)),
            sample_data_flag=bool(
                _pick(data, "sampleDataFlag", "sample_data_flag", "SampleDataFlag", default=True)
            ),
            speed_source=str(_pick(data, "speedSource", "speed_source", "SpeedSource", default="gps")),
        )


def _optional_float(value: Any) -> float | None:
    return None if value is None else float(value)


def _as_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    raise TypeError(f"无法解析时间字段：{value!r}")
