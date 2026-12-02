"""Gateway 三车道流量隔离与轻量化观测中间件（借鉴 EvoFlow Control / Data / Best-effort 架构）。

设计原则（桌面单进程 FastAPI）：
1. **CONTROL 车道**：健康检查、保存章节、取消/停止 AI、模型配置、工具审批 —— 永不限流、永不泄压。
2. **STREAM 车道**：SSE 流式接口（`/stream`）—— 独立长连接通道，不占用 REST 并发槽。
3. **BEST_EFFORT 车道**：扫榜同步、图片代理、封面图代理、日志上报、统计大盘、全书快扫 ——
   设置并发上限（默认 12），过载时立即返回 HTTP 503 软泄压，防止慢爬虫/大图代理拖死写作与对话主链路。
4. **DATA 车道**：所有其他 `/api/*` 默认进 DATA（未知新路由绝不默认进 CONTROL），并发上限默认 48。
5. **本地观测环缓 + 慢请求/错误采样**：内存环形缓冲最近 500 条请求指标，并把所有 HTTP >= 500 或耗时 >= 3000ms
   的异常/慢调用异步写入 `data/obs_metrics.db`，随时可通过 `GET /api/health/metrics` 查看各接口错误率与 P95 耗时。
"""

from __future__ import annotations

import asyncio
import collections
import logging
import os
import sqlite3
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Deque

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.core.paths import DATA_DIR

logger = logging.getLogger(__name__)


class Lane(str, Enum):
    CONTROL = "control"
    DATA = "data"
    BEST_EFFORT = "best_effort"
    STREAM = "stream"


@dataclass(frozen=True)
class LaneDecision:
    lane: Lane
    reason: str


_CONTROL_EXACT = frozenset(
    {
        "/health",
        "/api/health",
        "/api/health/metrics",
        "/api/system/health",
    }
)

_CONTROL_PREFIXES = (
    "/api/ai/model-config",
    "/api/settings",
)

_CONTROL_SUFFIXES = (
    "/cancel",
    "/stop",
    "/interrupt",
    "/approve",
    "/reject",
)

_STREAM_MARKERS = (
    "/stream",
    "/generate/stream",
    "/chat/stream",
    "/events",
)

_BEST_EFFORT_CONTAINS = (
    "/ranking/proxy-image",
    "/ranking/cover/",
    "/ranking/sync",
    "/ranking/batch",
    "/cover/style-presets",
    "/token-usage",
    "/observability",
    "/telemetry",
    "/metrics",
    "/browser/log",
    "/audit",
)


def classify_lane(path: str, method: str = "GET") -> LaneDecision:
    """将任意 HTTP 路径归类至 Control / Stream / Best-effort / Data 四车道。"""
    p = (path or "").split("?", 1)[0]
    m = (method or "GET").upper()

    if not p.startswith("/api") and p != "/health":
        return LaneDecision(Lane.CONTROL, "static_or_non_api")

    if p in _CONTROL_EXACT:
        return LaneDecision(Lane.CONTROL, "control_exact")

    # 保存章节 PUT /api/novel/{id}/chapters/{cid} 必须永不阻塞
    if m in ("PUT", "POST") and "/chapters/" in p and p.startswith("/api/novel/"):
        return LaneDecision(Lane.CONTROL, "chapter_save")

    for suffix in _CONTROL_SUFFIXES:
        if p.endswith(suffix):
            return LaneDecision(Lane.CONTROL, f"control_suffix:{suffix}")

    for prefix in _CONTROL_PREFIXES:
        if p.startswith(prefix):
            return LaneDecision(Lane.CONTROL, f"control_prefix:{prefix}")

    for marker in _STREAM_MARKERS:
        if marker in p:
            return LaneDecision(Lane.STREAM, f"stream:{marker}")

    for marker in _BEST_EFFORT_CONTAINS:
        if marker in p:
            return LaneDecision(Lane.BEST_EFFORT, f"best_effort:{marker}")

    # 未知 /api/* 一律默认 DATA
    return LaneDecision(Lane.DATA, "default_data")


class _ObservabilityStore:
    """轻量级进程内指标环缓 + 异常/慢请求落盘 SQLite。"""

    def __init__(self, max_ring: int = 500) -> None:
        self._ring: Deque[dict[str, Any]] = collections.deque(maxlen=max_ring)
        self._shed_count: int = 0
        self._db_path: Path = DATA_DIR / "obs_metrics.db"
        self._db_ready = False

    def _ensure_db(self) -> None:
        if self._db_ready:
            return
        try:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self._db_path), timeout=2.0)
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS api_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    method TEXT NOT NULL,
                    path TEXT NOT NULL,
                    lane TEXT NOT NULL,
                    status INTEGER NOT NULL,
                    elapsed_ms INTEGER NOT NULL,
                    note TEXT DEFAULT ''
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_api_events_ts ON api_events(ts)")
            conn.commit()
            conn.close()
            self._db_ready = True
        except Exception as e:
            logger.debug("[TrafficLanes] obs_metrics.db 初始化跳过: %s", e)

    def record(
        self,
        *,
        method: str,
        path: str,
        lane: Lane,
        status: int,
        elapsed_ms: int,
        note: str = "",
    ) -> None:
        entry = {
            "ts": round(time.time(), 3),
            "method": method,
            "path": path,
            "lane": lane.value,
            "status": status,
            "elapsed_ms": elapsed_ms,
            "note": note,
        }
        self._ring.append(entry)
        if status == 503 and note == "lane_shed":
            self._shed_count += 1
        # 仅将 5xx 错误或 >= 3s 慢请求异步落盘，避免对正常请求增加任何 IO 延迟
        if status >= 500 or elapsed_ms >= 3000:
            try:
                loop = asyncio.get_running_loop()
                loop.run_in_executor(None, self._persist_row, entry)
            except RuntimeError as exc:
                logger.debug("[TrafficLanes] 无运行中事件循环，跳过异步落盘: %s", exc)

    def _persist_row(self, entry: dict[str, Any]) -> None:
        try:
            self._ensure_db()
            if not self._db_ready:
                return
            conn = sqlite3.connect(str(self._db_path), timeout=2.0)
            conn.execute(
                "INSERT INTO api_events (ts, method, path, lane, status, elapsed_ms, note) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    entry["ts"],
                    entry["method"],
                    entry["path"],
                    entry["lane"],
                    entry["status"],
                    entry["elapsed_ms"],
                    entry["note"][:200],
                ),
            )
            # 仅保留最近 5000 条异常/慢记录，防无限膨胀
            conn.execute(
                "DELETE FROM api_events WHERE id NOT IN (SELECT id FROM api_events ORDER BY id DESC LIMIT 5000)"
            )
            conn.commit()
            conn.close()
        except Exception as e:
            logger.debug("[TrafficLanes] 落盘观测记录跳过: %s", e)

    def snapshot(self) -> dict[str, Any]:
        items = list(self._ring)
        by_lane: dict[str, int] = {}
        errors: list[dict[str, Any]] = []
        slowest: list[dict[str, Any]] = []
        for it in items:
            by_lane[it["lane"]] = by_lane.get(it["lane"], 0) + 1
            if it["status"] >= 500:
                errors.append(it)
        slowest = sorted(items, key=lambda x: x["elapsed_ms"], reverse=True)[:10]
        return {
            "recent_total": len(items),
            "by_lane": by_lane,
            "shed_total": self._shed_count,
            "recent_5xx_count": len(errors),
            "recent_5xx": errors[-10:],
            "slowest_top10": slowest,
        }


obs_store = _ObservabilityStore()


class TrafficLaneMiddleware(BaseHTTPMiddleware):
    """三车道并发保护与观测中间件。"""

    def __init__(self, app: Any) -> None:
        super().__init__(app)
        self._best_effort_limit = max(4, int(os.getenv("LANE_BEST_EFFORT_LIMIT", "12")))
        self._data_limit = max(16, int(os.getenv("LANE_DATA_LIMIT", "48")))
        self._best_effort_inflight = 0
        self._data_inflight = 0

    async def dispatch(self, request: Request, call_next: Any) -> Response:
        path = request.url.path
        method = request.method
        decision = classify_lane(path, method)

        # Best-effort 过载立即 503 软泄压，保护主链路
        if decision.lane == Lane.BEST_EFFORT:
            if self._best_effort_inflight >= self._best_effort_limit:
                obs_store.record(
                    method=method,
                    path=path,
                    lane=decision.lane,
                    status=503,
                    elapsed_ms=0,
                    note="lane_shed",
                )
                return JSONResponse(
                    status_code=503,
                    content={"detail": "服务繁忙，请稍后重试", "lane": decision.lane.value},
                )
            self._best_effort_inflight += 1
        elif decision.lane == Lane.DATA:
            if self._data_inflight >= self._data_limit:
                obs_store.record(
                    method=method,
                    path=path,
                    lane=decision.lane,
                    status=503,
                    elapsed_ms=0,
                    note="lane_shed",
                )
                return JSONResponse(
                    status_code=503,
                    content={"detail": "当前请求较多，请稍后再试", "lane": decision.lane.value},
                )
            self._data_inflight += 1

        t0 = time.monotonic()
        status_code = 500
        note = ""
        try:
            response = await call_next(request)
            status_code = getattr(response, "status_code", 200)
            response.headers["X-Traffic-Lane"] = decision.lane.value
            return response
        except Exception as exc:
            status_code = 500
            note = f"{type(exc).__name__}: {str(exc)[:120]}"
            raise
        finally:
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            if decision.lane == Lane.BEST_EFFORT:
                self._best_effort_inflight = max(0, self._best_effort_inflight - 1)
            elif decision.lane == Lane.DATA:
                self._data_inflight = max(0, self._data_inflight - 1)
            if path.startswith("/api"):
                obs_store.record(
                    method=method,
                    path=path,
                    lane=decision.lane,
                    status=status_code,
                    elapsed_ms=elapsed_ms,
                    note=note,
                )
