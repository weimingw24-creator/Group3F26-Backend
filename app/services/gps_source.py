"""Mock GPS 数据源（回放真实轨迹 CSV + 缺失时随机兜底）。

对应 Azure Boards Task #65 `MockGpsDataService - app/services/gps_source.py`，
对齐 C# `DriverAnalyticsNeon/Services/MockGpsDataService.cs`：

  1. 读取 `app/data/gps-trace.csv`（Conestoga 周边约 11 分钟、1 Hz 的真实轨迹）；
  2. 游标循环读取（`index % rows`），`reset()` 回到开头；
  3. 每条样本的 `timestamp` 用调用方传入的 now（CSV 里的时间只用来算 dt），
     这样一次演示的时长由前端轮询节奏决定；
  4. 派生量用差分计算：
       纵向加速度 = Δv(m/s) / dt
       航向 = atan2(Δlat, Δlon)，横向加速度 = 航向角速度 × v(m/s)
       转向角 = 航向角速度(度) × 2
  5. 低于 1 km/h 时速度加 ±0.05 抖动，避免演示时“完全静止”；
  6. CSV 读不到时退化为随机生成，保证演示不中断。

注意 C# 版有个 bug：解析限速时取了 `parts[3]`（实际是 "gps" 列），导致
限速恒为 null、永远判不出超速。这里按表头正确取第 6 列 `PostedSpeedLimit (km/h)`。
"""

from __future__ import annotations

import csv
import logging
import math
import random
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from app.models.gps import GpsSample

_logger = logging.getLogger(__name__)

DEFAULT_CSV = Path(__file__).resolve().parent.parent / "data" / "gps-trace.csv"

#: CSV 表头（顺序固定）
_COLUMNS = {
    "timestamp": 0,
    "latitude": 1,
    "longitude": 2,
    "speed": 3,
    "speed_source": 4,
    "posted_limit": 5,
    "sample_flag": 6,
}

_MIN_DT_SECONDS = 0.5
_MIN_SPEED_FOR_JITTER = 1.0


@dataclass
class _TraceRow:
    """CSV 一行（原样保存，派生量在使用时计算）。"""

    latitude: float
    longitude: float
    speed_kmh: float
    speed_source: str
    posted_limit_kmh: float | None
    sample_data_flag: bool
    timestamp: datetime | None


class MockGpsDataService:
    """按 1 Hz 节奏逐条产出 GPS 样本（循环回放，可 reset）。"""

    def __init__(self, csv_path: str | Path | None = None, rng: random.Random | None = None) -> None:
        self._csv_path = Path(csv_path) if csv_path else DEFAULT_CSV
        self._rng = rng or random.Random()
        self._rows: list[_TraceRow] = self._load_trace(self._csv_path)
        self.using_fallback = not self._rows

        self._index = 0
        self._prev_speed: float | None = None
        self._prev_point: tuple[float, float] | None = None
        self._prev_heading: float | None = None

        if self.using_fallback:
            _logger.warning("GPS trace %s not found; using generated samples.", self._csv_path)

    # ---- 生命周期 ----

    def reset(self) -> None:
        """游标回到数据流开头并清空差分状态（对应 C# Reset()）。"""
        self._index = 0
        self._prev_speed = None
        self._prev_point = None
        self._prev_heading = None

    @property
    def sample_rate_hz(self) -> float:
        """CSV 的采样频率（按前两行时间差估算，失败时按 1 Hz）。"""
        if len(self._rows) < 2:
            return 1.0
        t0, t1 = self._rows[0].timestamp, self._rows[1].timestamp
        if t0 is None or t1 is None:
            return 1.0
        delta = (t1 - t0).total_seconds()
        return 1.0 / delta if delta > 0 else 1.0

    # ---- 取样本 ----

    def next_sample(self, timestamp: datetime | None = None, step_seconds: float | None = None) -> GpsSample:
        """返回下一条样本。

        :param timestamp: 样本时间（前端轮询的当前时刻），缺省为 now
        :param step_seconds: 距上一条样本的间隔秒数；缺省按 CSV 相邻时间差（>=0.5s）
        """
        now = timestamp or datetime.now()
        dt = self._resolve_dt(step_seconds)

        if self.using_fallback:
            sample = self._generate(now, dt)
        else:
            sample = self._replay(now, dt)
        return sample

    # ---- 回放 ----

    def _replay(self, now: datetime, dt: float) -> GpsSample:
        row = self._rows[self._index % len(self._rows)]
        self._index += 1

        speed = row.speed_kmh
        lat, lon = row.latitude, row.longitude

        # 静止时的轻微抖动，模拟 GPS 噪声（与 C# 一致 ±0.05）
        if speed < _MIN_SPEED_FOR_JITTER:
            speed += self._rng.uniform(-0.05, 0.05)

        accel = self._acceleration(speed, dt)
        lateral, steering = self._turn_rates(lat, lon, speed, dt)

        self._prev_speed = speed
        self._prev_point = (lat, lon)

        return GpsSample(
            timestamp=now,
            latitude=round(lat, 6),
            longitude=round(lon, 6),
            speed_kmh=_clean(speed, 1),
            posted_speed_limit_kmh=row.posted_limit_kmh,
            longitudinal_acceleration=_clean(accel, 2),
            lateral_acceleration=_clean(lateral, 2),
            steering_angle=_clean(steering, 1),
            sample_data_flag=row.sample_data_flag,
            speed_source=row.speed_source,
        )

    def _acceleration(self, speed: float, dt: float) -> float:
        """纵向加速度 (m/s²) = (v₂ − v₁) / 3.6 / dt。"""
        if self._prev_speed is None:
            return 0.0
        return (speed - self._prev_speed) / 3.6 / dt

    def _turn_rates(self, lat: float, lon: float, speed: float, dt: float) -> tuple[float, float]:
        """横向加速度 (m/s²) 与转向角（度），由航向角速度推导。"""
        if self._prev_point is None:
            self._prev_heading = None
            return 0.0, 0.0

        dlat = lat - self._prev_point[0]
        dlon = lon - self._prev_point[1]
        if abs(dlat) < 1e-9 and abs(dlon) < 1e-9:
            return 0.0, 0.0

        heading = math.atan2(dlat, dlon)  # 弧度
        if self._prev_heading is None:
            self._prev_heading = heading
            return 0.0, 0.0

        heading_rate = (heading - self._prev_heading) / dt  # 弧度/秒
        self._prev_heading = heading

        lateral = heading_rate * (speed / 3.6)
        steering = math.degrees(heading_rate) * 2.0
        return lateral, steering

    # ---- 随机兜底（CSV 缺失时） ----

    def _generate(self, now: datetime, dt: float) -> GpsSample:
        speed = self._rng.uniform(55.0, 85.0)
        posted_limit = self._rng.choice([50.0, 60.0, 80.0])
        accel = self._rng.uniform(-1.5, 1.5)
        steering = self._rng.uniform(-1.0, 1.0)

        roll = self._rng.random()
        if roll < 0.08:  # 8% 超速样本（105–118 km/h），让演示能出现扣分
            speed = self._rng.uniform(105.0, 118.0)
            posted_limit = 80.0
        elif roll < 0.14:  # 6% 急加速
            accel = self._rng.uniform(3.2, 4.7)
        elif roll < 0.20:  # 6% 急刹
            accel = self._rng.uniform(-5.6, -3.8)
        elif roll < 0.27:  # 7% 急转
            steering = self._rng.choice([-1, 1]) * self._rng.uniform(4.6, 6.1)

        if speed < _MIN_SPEED_FOR_JITTER:
            speed = 0.0

        # 位置按速度推进：distance(km) = speed / 3600 × dt；纬度 1° ≈ 111 km
        distance_km = (speed / 3600.0) * dt
        dlat = distance_km / 111.0 * self._rng.uniform(-0.3, 1.0)
        dlon = distance_km / 111.0 * self._rng.uniform(-1.0, 1.0)

        if self._prev_point is None:
            lat = 43.467216 + dlat
            lon = -80.568317 + dlon
        else:
            lat = self._prev_point[0] + dlat
            lon = self._prev_point[1] + dlon

        self._prev_point = (lat, lon)
        self._prev_speed = speed
        self._prev_heading = None

        return GpsSample(
            timestamp=now,
            latitude=round(lat, 6),
            longitude=round(lon, 6),
            speed_kmh=_clean(speed, 1),
            posted_speed_limit_kmh=posted_limit,
            longitudinal_acceleration=_clean(accel, 2),
            lateral_acceleration=_clean(steering * 0.01, 2),
            steering_angle=_clean(steering, 1),
            sample_data_flag=False,
            speed_source="mock",
        )

    # ---- 内部工具 ----

    def _resolve_dt(self, step_seconds: float | None) -> float:
        if step_seconds is not None:
            return max(_MIN_DT_SECONDS, float(step_seconds))

        current = self._index % len(self._rows) if self._rows else 0
        prev = (current - 1) % len(self._rows) if self._rows else 0
        if self._rows:
            t_current = self._rows[current].timestamp
            t_prev = self._rows[prev].timestamp
            if t_current and t_prev:
                delta = (t_current - t_prev).total_seconds()
                return max(_MIN_DT_SECONDS, delta if delta > 0 else 1.0)
        return 1.0

    @staticmethod
    def _load_trace(path: Path) -> list[_TraceRow]:
        if not path.exists():
            return []
        rows: list[_TraceRow] = []
        try:
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.reader(handle)
                next(reader, None)  # 跳过表头
                for raw in reader:
                    if len(raw) < 7:
                        continue
                    rows.append(
                        _TraceRow(
                            latitude=float(raw[_COLUMNS["latitude"]]),
                            longitude=float(raw[_COLUMNS["longitude"]]),
                            speed_kmh=float(raw[_COLUMNS["speed"]]),
                            speed_source=raw[_COLUMNS["speed_source"]].strip() or "gps",
                            posted_limit_kmh=_parse_optional_float(raw[_COLUMNS["posted_limit"]]),
                            sample_data_flag=str(raw[_COLUMNS["sample_flag"]]).strip().lower()
                            in {"true", "1", "yes"},
                            timestamp=_parse_timestamp(raw[_COLUMNS["timestamp"]]),
                        )
                    )
        except (OSError, ValueError, csv.Error) as exc:
            _logger.warning("Failed to parse GPS trace %s (%s); using generated samples.", path, exc)
            return []
        return rows


def _clean(value: float, digits: int) -> float:
    """四舍五入并消灭 -0.0（JSON 里 -0.0 会让前端显示成 “-0”）。"""
    rounded = round(value, digits)
    return 0.0 if rounded == 0 else rounded


def _parse_optional_float(text: str) -> float | None:
    text = (text or "").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _parse_timestamp(text: str) -> datetime | None:
    text = (text or "").strip().strip('"')
    if not text:
        return None
    for fmt in ("%m/%d/%Y, %I:%M:%S %p", "%m/%d/%Y %I:%M:%S %p", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
