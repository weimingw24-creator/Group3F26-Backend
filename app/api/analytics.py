"""行程分析 API（路由层）。

对应 Azure Boards Task #59 `AnalyticsApiController - app/api/analytics.py`，
对齐 C# `DriverAnalyticsNeon/Controllers/AnalyticsApiController.cs` 的五个接口：

    POST /api/analytics/start            开始行程（可选车辆）
    GET  /api/analytics/advance/{id}     推进一秒，返回最新评分
    POST /api/analytics/end/{id}         结束行程，返回最终评分
    GET  /api/analytics/latest           调用者最新一次快照（PBI #26）
    GET  /api/analytics/latest/{id}      单个行程的最新评分
    GET  /api/analytics/history          最近行程（员工全部 / 司机仅自己）

约定（README）：
  - 路由前缀 `/api`
  - 鉴权头 `X-Auth-Token`，缺失或为空返回 401
  - 错误响应 `{"message": "..."}`（由 `app.main` 的错误处理器统一包装）
  - 响应字段 camelCase，时间 ISO 8601

编排逻辑全部在 `SessionEngine`，本层只做参数校验、鉴权与序列化。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.models.session import DriverSession
from app.models.snapshot import ScoreSnapshot
from app.api import vehicles
from app.services.session_engine import SessionEngine

_logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/analytics", tags=["analytics"])

from app.deps import TOKEN_HEADER, require_session
from app.services.auth import AuthSession


# ---------------------------------------------------------------- 依赖


def get_engine(request: Request) -> SessionEngine:
    """从 app.state 取引擎实例（在 `app.main` 启动时装配）。"""
    engine = getattr(request.app.state, "engine", None)
    if engine is None:
        raise HTTPException(status_code=503, detail="Analytics engine is not initialised.")
    return engine


def require_token(
    session: AuthSession = Depends(require_session),
    x_auth_token: str | None = Header(
        default=None,
        alias=TOKEN_HEADER,
    ),
) -> str:
    """Require a valid authenticated session."""
    if not x_auth_token:
        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
        )
    return x_auth_token


def _driver_for_token(request: Request, token: str) -> str | None:
    """尝试把 token 解析成司机名；AuthService 未接入时返回 None（不过滤）。"""
    auth = getattr(request.app.state, "auth", None)
    lookup = getattr(auth, "get_session", None)
    if not callable(lookup):
        return None
    try:
        session = lookup(token)
    except Exception:  # pragma: no cover - 依赖实现差异
        return None
    if session is None:
        return None
    return getattr(session, "name", None) or getattr(session, "driver_name", None)


# ---------------------------------------------------------------- 请求模型


class StartSessionRequest(BaseModel):
    driverName: str | None = Field(default=None, description="司机名；缺省用 token 对应的司机")
    vehicleId: str | None = Field(default=None, description="车辆 ID（可选）")
    vehicleLabel: str | None = Field(default=None, description="车辆显示名（可选）")
    driver_name: str | None = Field(default=None, exclude=True)

    def resolved_driver(self) -> str | None:
        return (self.driverName or self.driver_name or "").strip() or None


# ---------------------------------------------------------------- 序列化


def _session_payload(session: DriverSession | None) -> dict[str, Any] | None:
    if session is None:
        return None
    to_dict = getattr(session, "to_dict", None)
    if callable(to_dict):
        return to_dict()
    return {
        "sessionId": session.session_id,
        "driverName": session.driver_name,
        "startedAt": session.started_at.isoformat(),
        "endedAt": session.ended_at.isoformat() if session.ended_at else None,
        "isActive": session.is_active,
        "status": getattr(session.status, "value", session.status),
        "vehicleId": session.vehicle_id,
        "vehicleLabel": session.vehicle_label,
        "sampleDataFlag": session.sample_data_flag,
        "finalScore": session.final_score,
        "riskCategory": session.risk_category,
        "sampleCount": session.sample_count,
        "durationSeconds": session.duration_seconds,
    }


def _snapshot_payload(snapshot: ScoreSnapshot | None) -> dict[str, Any] | None:
    if snapshot is None:
        return None
    to_dict = getattr(snapshot, "to_dict", None)
    if callable(to_dict):
        return to_dict()
    return None


# ---------------------------------------------------------------- 接口


EMPLOYEE_ROLE = "Employee"


def _is_employee(account: AuthSession) -> bool:
    return str(getattr(account, "role", "")).lower() == EMPLOYEE_ROLE.lower()


async def _require_trip_access(engine: SessionEngine, session_id: str, account: AuthSession) -> DriverSession:
    """PBI #26 / UC11: a driver may only touch their own trips; employees may see all.

    Someone else's trip answers 404 (same as a missing one) so ids can't be probed.
    """
    trip = await engine.get_session(session_id)
    if trip is None or (not _is_employee(account) and trip.driver_id != account.driver_id):
        raise HTTPException(status_code=404, detail="Trip not found.")
    return trip


@router.post("/start")
async def start_session(
    payload: StartSessionRequest,
    account: AuthSession = Depends(require_session),
    engine: SessionEngine = Depends(get_engine),
    vehicle_store: vehicles.VehicleStore = Depends(vehicles.get_vehicle_store),
) -> dict[str, Any]:
    """开始一次行程，返回 session + 初始评分快照。

    The driver comes from the signed-in account, not the request body, and a
    vehicle must belong to that driver (PBI #15 AC7).
    """
    vehicle_label = payload.vehicleLabel
    if payload.vehicleId:
        vehicle = vehicles.get_owned_vehicle(vehicle_store, account.driver_id, payload.vehicleId)
        if vehicle is None:
            raise HTTPException(status_code=404, detail="Vehicle not found.")
        vehicle_label = vehicle.label

    trip = await engine.start_session(
        account.name or "Driver",
        payload.vehicleId,
        vehicle_label,
        driver_id=account.driver_id,
    )
    latest = await engine.get_latest(trip.session_id)
    return {
        "session": _session_payload(trip),
        "latest": _snapshot_payload(latest),
        "storageMode": engine.storage_mode,
    }


@router.get("/advance/{session_id}")
async def advance(
    session_id: str,
    engine: SessionEngine = Depends(get_engine),
    account: AuthSession = Depends(require_session),
) -> dict[str, Any]:
    """推进一秒（前端轮询此接口），返回最新评分。"""
    await _require_trip_access(engine, session_id, account)
    snapshot = await engine.advance(session_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="Trip not found or already ended.")
    return {
        "snapshot": _snapshot_payload(snapshot),
        "isActive": engine.is_active(session_id),
        "storageMode": engine.storage_mode,
    }


@router.post("/end/{session_id}")
async def end_session(
    session_id: str,
    engine: SessionEngine = Depends(get_engine),
    account: AuthSession = Depends(require_session),
) -> dict[str, Any]:
    """结束行程，返回最终 session 与评分。"""
    await _require_trip_access(engine, session_id, account)
    trip = await engine.end_session(session_id)
    if trip is None:
        raise HTTPException(status_code=404, detail="Trip not found or already ended.")
    latest = await engine.get_latest(session_id)
    return {
        "session": _session_payload(trip),
        "latest": _snapshot_payload(latest),
        "storageMode": engine.storage_mode,
    }


@router.get("/latest")
async def latest_for_caller(
    engine: SessionEngine = Depends(get_engine),
    account: AuthSession = Depends(require_session),
) -> dict[str, Any]:
    """PBI #26: the caller's newest snapshot (an Employee gets the newest of any driver).

    Returns the trip it belongs to as well, so the app can label it.
    """
    if _is_employee(account):
        recent = await engine.get_recent_sessions(1)
    else:
        recent = await engine.get_recent_sessions(1, driver_id=account.driver_id)
    trip = recent[0] if recent else None
    snapshot = await engine.get_latest(trip.session_id) if trip else None
    if trip is None or snapshot is None:
        raise HTTPException(status_code=404, detail="No trips recorded yet.")
    return {
        "session": _session_payload(trip),
        "snapshot": _snapshot_payload(snapshot),
        "storageMode": engine.storage_mode,
    }


@router.get("/latest/{session_id}")
async def latest(
    session_id: str,
    engine: SessionEngine = Depends(get_engine),
    account: AuthSession = Depends(require_session),
) -> dict[str, Any]:
    """单个行程的最新评分。"""
    await _require_trip_access(engine, session_id, account)
    snapshot = await engine.get_latest(session_id)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="No snapshot found.")
    return {"snapshot": _snapshot_payload(snapshot), "storageMode": engine.storage_mode}


@router.get("/history")
async def history(
    limit: int = Query(default=20, ge=1, le=100),
    engine: SessionEngine = Depends(get_engine),
    account: AuthSession = Depends(require_session),
) -> dict[str, Any]:
    """最近行程列表 (PBI #26)：司机只看自己的行程，员工看全部（UC11）。"""
    if _is_employee(account):
        sessions = await engine.get_recent_sessions(limit)
    else:
        sessions = await engine.get_recent_sessions(limit, driver_id=account.driver_id)
    return {
        "sessions": [_session_payload(s) for s in sessions],
        "storageMode": engine.storage_mode,
    }
