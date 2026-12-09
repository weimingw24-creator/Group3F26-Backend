"""FastAPI 应用入口：装配依赖、注册路由与统一错误格式。

对应 Azure Boards Task #59 `AnalyticsApiController - app/api/analytics.py` 的接线部分
（路由本身在 `app/api/analytics.py`，本文件只负责组装）：

    SessionEngine( MockGpsDataService, MockDimensionProvider,
                   ScoringService, ScoreStorageService )

运行：

    uvicorn app.main:app --reload --port 8000

存储优先级：`app/db/scores.py` 的 `create_score_storage()`（#62，Mongo / 内存，
PR #3）。该模块尚未合并时退化为本文件的进程内存储，保证接口能跑通。
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pymongo import MongoClient
from pymongo.errors import PyMongoError
import threading
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.analytics import router as analytics_router
from app.api.drivers import router as drivers_router
from app.api.auth import router as auth_router
from app.api.vehicles import router as vehicles_router
from app.services.drivers import DriverService
from app.services.auth import AuthService
from app.db.drivers import (
    InMemoryDriverCollection,
    demo_employee_from_env,
    seed_demo_employee,
)
from app.core.scoring import ScoringService
from app.models.session import DriverSession
from app.models.snapshot import ScoreSnapshot
from app.services.dimensions import MockDimensionProvider
from app.services.gps_source import MockGpsDataService
from app.services.session_engine import SessionEngine

_logger = logging.getLogger(__name__)


class _FallbackStorage:
    """临时进程内存储：仅在 #62 ScoreStorageService 未合并时使用。

    接口与 `app/db/scores.py` 的 `InMemoryScoreStorage` 保持一致，
    合并后 `build_storage()` 会自动优先使用正式实现。
    """

    storage_mode = "memory"

    def __init__(self) -> None:
        self._sessions: dict[str, DriverSession] = {}
        self._snapshots: dict[str, ScoreSnapshot] = {}
        self._lock = threading.Lock()

    def save_session(self, session: DriverSession) -> None:
        with self._lock:
            self._sessions[session.session_id] = session

    def save_dimension(self, snapshot: ScoreSnapshot) -> None:
        with self._lock:
            self._snapshots[snapshot.session_id] = snapshot

    def get_latest_dimension(self, session_id: str) -> ScoreSnapshot | None:
        with self._lock:
            return self._snapshots.get(session_id)

    def get_session(self, session_id: str) -> DriverSession | None:
        with self._lock:
            return self._sessions.get(session_id)

    def get_recent_sessions(
        self, limit: int = 20, driver_name: str | None = None, driver_id: str | None = None
    ) -> list[DriverSession]:
        with self._lock:
            sessions = list(self._sessions.values())
        if driver_name:
            sessions = [s for s in sessions if s.driver_name.lower() == driver_name.lower()]
        if driver_id is not None:
            sessions = [s for s in sessions if s.driver_id == driver_id]
        sessions.sort(key=lambda s: s.started_at, reverse=True)
        return sessions[: max(1, min(int(limit), 100))]


def build_storage() -> Any:
    """优先用 #62 的存储工厂；模块缺失或连接失败时退化为进程内存储。"""
    try:
        from app.db.scores import create_score_storage  # type: ignore[import-not-found]
    except Exception as exc:  # 模块还没合并（PR #3）
        _logger.info("Mongo score storage not available (%s); using in-memory fallback.", exc)
        return _FallbackStorage()

    try:
        storage = create_score_storage()
    except Exception as exc:
        _logger.warning("create_score_storage() failed (%s); using in-memory fallback.", exc)
        return _FallbackStorage()

    _logger.info("Score storage ready (mode=%s).", getattr(storage, "storage_mode", "unknown"))
    return storage


def create_app(driver_collection=None) -> FastAPI:

    mongo_client = None

    @asynccontextmanager
    async def lifespan(application):
        try:
            yield
        finally:
            if mongo_client is not None:
                mongo_client.close()

    app = FastAPI(
        title="Driver Analytics System API",
        version="0.1.0",
        lifespan=lifespan,
    )

    app.state.driver_service = None
    app.state.auth = None

    try:
        if driver_collection is None:
            uri = os.getenv("MONGODB_URI")

            if uri:
                mongo_client = MongoClient(
                    uri,
                    serverSelectionTimeoutMS=2000,
                    tz_aware=True,
                )
                mongo_client.admin.command("ping")

                database = mongo_client[
                    os.getenv(
                        "MONGODB_DB",
                        "driver_analytics",
                    )
                ]

                driver_collection = database["drivers"]

    except PyMongoError:
        if mongo_client is not None:
            mongo_client.close()
            mongo_client = None
        driver_collection = None
        _logger.warning("Driver database unavailable; using in-memory driver store.")

    if driver_collection is None:
        driver_collection = InMemoryDriverCollection()
        _logger.warning("Driver database not configured; using in-memory driver store.")

    app.state.driver_service = DriverService(driver_collection)
    app.state.auth = AuthService(app.state.driver_service)

    demo = demo_employee_from_env()
    seed_demo_employee(
        driver_collection,
        email=demo["email"],
        password=demo["password"],
    )


    storage = build_storage()
    gps = MockGpsDataService()
    dimensions = MockDimensionProvider()
    engine = SessionEngine(
        gps=gps,
        dimensions=dimensions,
        scoring=ScoringService(),
        storage=storage,
    )

    app.state.engine = engine
    app.state.storage = storage
    app.state.gps = gps
    app.state.dimensions = dimensions

    # 演示环境允许跨域；上线前应改成前端域名白名单
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(analytics_router)
    app.include_router(drivers_router)
    app.include_router(auth_router)
    app.include_router(vehicles_router)  # AB#57 / PBI #15

    @app.exception_handler(HTTPException)
    async def http_error_handler(request: Request, exc: HTTPException) -> JSONResponse:
        detail = exc.detail
        if isinstance(detail, dict):
            message = str(detail.get("message") or detail)
        else:
            message = str(detail)
        return JSONResponse(
            status_code=exc.status_code,
            content={"message": message},
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        first = (exc.errors() or [{}])[0]
        message = f"{'.'.join(str(p) for p in first.get('loc', []))}: {first.get('msg', 'invalid request')}"
        return JSONResponse(status_code=400, content={"message": message})

    @app.get("/health")
    async def health() -> dict[str, Any]:
        rule_set = dimensions.get_rule_set()
        return {
            "status": "ok",
            "storageMode": getattr(storage, "storage_mode", "unknown"),
            "ruleVersion": rule_set.rule_version,
            "gpsSource": "fallback" if gps.using_fallback else "csv",
        }

    return app


app = create_app()
