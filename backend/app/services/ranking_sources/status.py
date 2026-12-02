"""status.py — 适配器健康门证据链（dry-run 结果落盘 → /ranking/sources 合成最终状态）。

status 文件：backend/data/ranking_source_status.json
    { "<platform>": {"last_dryrun_at": iso, "ok": bool, "parse_rate": float,
                      "sample_count": int, "list_key": str, "notes": str, "ok_streak": int} }

ui_status 规则（方案健康门第 7 条）：
- planned：无 dry-run 证据——不出现在任何界面；
- dryrun_ok：至少一次通过——只在诊断/设置页可见；
- active：ok_streak >= 3（连续 3 次 dry-run 通过，对应方案「连续 3 天、至少 3 次成功」）——主界面可见。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

ACTIVE_STREAK_REQUIRED = 3


def _status_path() -> Path:
    from app.core.paths import DATA_DIR

    d = Path(DATA_DIR)
    d.mkdir(parents=True, exist_ok=True)
    return d / "ranking_source_status.json"


def load_status() -> Dict[str, Dict[str, Any]]:
    try:
        with open(_status_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}


def record_dryrun(
    platform: str,
    *,
    ok: bool,
    parse_rate: float = 0.0,
    sample_count: int = 0,
    list_key: str = "",
    notes: str = "",
) -> Dict[str, Any]:
    """落一次 dry-run 证据；ok_streak 连续累计，失败清零。

    active 门要求「连续 3 天、至少 3 次成功」——ok_dates 记最近 3 个不同日期，
    重复同日多次只算一天，防止一天刷三次就冒充三天。
    """
    data = load_status()
    prev = data.get(platform) or {}
    streak = int(prev.get("ok_streak") or 0)
    today = datetime.now().strftime("%Y-%m-%d")
    if ok:
        streak += 1
        dates = [d for d in (prev.get("ok_dates") or []) if d != today]
        dates.append(today)
        dates = dates[-ACTIVE_STREAK_REQUIRED:]
    else:
        streak = 0
        dates = []
    entry = {
        "last_dryrun_at": datetime.now().isoformat(timespec="seconds"),
        "ok": bool(ok),
        "parse_rate": round(float(parse_rate), 4),
        "sample_count": int(sample_count),
        "list_key": list_key,
        "notes": notes[:200],
        "ok_streak": streak,
        "ok_dates": dates,
    }
    data[platform] = entry
    try:
        with open(_status_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError as exc:
        logger.warning("[RankingSources] dry-run 证据落盘失败（不影响本次结果）: %s", exc)
    return entry


def ui_status_of(platform: str, declared_status: str) -> str:
    """合成最终 status（用户裁定 2026-11-10）：适配器实机 dry-run 通过（真实数据、
    健康门字段达标）即 active 上主界面——开发期不等日历天。ok_streak/ok_dates
    保留为无人值守调度（P2）的稳定性遥测，不再拦 UI。"""
    if declared_status == "active":
        ev = load_status().get(platform)
        if ev and ev.get("ok") is False and ev.get("last_dryrun_at"):
            return "dryrun_ok"  # 明确的最近一次失败：降为诊断可见
        return "active"
    ev = load_status().get(platform)
    if ev and ev.get("ok"):
        return "active"
    return "planned"


def streak_of(platform: str) -> int:
    ev = load_status().get(platform)
    return int((ev or {}).get("ok_streak") or 0)


def last_dryrun_of(platform: str) -> Optional[str]:
    ev = load_status().get(platform)
    return (ev or {}).get("last_dryrun_at")
