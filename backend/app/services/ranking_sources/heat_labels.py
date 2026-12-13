"""heat_labels.py — 「热度」这一列到底是什么，按平台/榜单给出唯一答案。

同一个 `heat` 字段，在六个平台是六种东西：

* 番茄        ：在读人数（阅读榜/新书榜/短故事）
* 七猫        ：热度（平台自己的热度值）
* 起点月票榜  ：月票数；畅销榜是热度；阅读指数榜是阅读指数
* 飞卢月票榜  ：月票数；点击榜是点击数；打赏榜是打赏额
* 晋江        ：总积分（23 位数，且是累计值，不是"现在有多少人在读"）
* 盐言        ：热度榜是热度；盐气榜是盐值

所以后端必须把口径一起返回（`heatLabel`），前端不许拿一个平台的单位去解释
另一个平台的数。取不到时返回空字符串，由调用方决定怎么措辞——这里不编"在读"。

口径优先级（细 → 粗）：
1. 适配器 `_LIST_ROUTES[list_key]["heat_label"]`（按榜单，最准）
2. 注册表 `PLATFORM_SOURCES[i]["heat_label"]`（平台级默认）
3. 空字符串（真的不知道，不硬给一个）
"""

from __future__ import annotations

import importlib
from functools import lru_cache
from typing import Any, Dict, Optional

# 有按榜单区分口径的适配器（其余平台整站一个口径）
_ADAPTER_MODULES: Dict[str, str] = {
    "qidian": "qidian",
    "faloo": "faloo",
    "zhihu_yanyan": "yanyan",
}


def _source_def(platform: str) -> Dict[str, Any]:
    from app.services.ranking_sources.registry import get_source, normalize_platform_id

    return get_source(normalize_platform_id(platform)) or {}


@lru_cache(maxsize=256)
def list_key_of(platform: str, rank_type: Optional[str]) -> Optional[str]:
    """把中文榜名（或 list_key 本身）换回注册表里的 list_key。

    `ranking_books.rank_type` 存的是中文榜名（"月票榜"），而适配器路由表的键是
    list_key（"yuepiao"）——少这一步，起点/飞卢的榜单口径就永远只能拿到平台默认值。
    """
    name = str(rank_type or "").strip()
    if not name:
        return None
    for item in _source_def(platform).get("lists") or []:
        if name in (item.get("list_key"), item.get("name"), item.get("rank_type")):
            return str(item.get("list_key") or "") or None
    return None


def _adapter_label(platform: str, list_key: Optional[str]) -> str:
    mod_name = _ADAPTER_MODULES.get(platform)
    if not mod_name or not list_key:
        return ""
    try:
        mod = importlib.import_module(f"app.services.ranking_sources.{mod_name}")
        routes = getattr(mod, "_LIST_ROUTES", {}) or {}
        label = (routes.get(list_key) or {}).get("heat_label")
        return str(label or "").strip()
    except Exception:
        # 适配器导入失败不该让榜单接口挂掉；退回平台默认口径
        return ""


@lru_cache(maxsize=256)
def heat_label_of(platform: str, rank_type: Optional[str]) -> str:
    """这本书的 heat 是什么单位。取不到就返回空串，调用方不许自己填「在读」。"""
    from app.services.ranking_sources.registry import normalize_platform_id

    norm = normalize_platform_id(platform)
    label = _adapter_label(norm, list_key_of(norm, rank_type))
    if label:
        return label
    return str(_source_def(norm).get("heat_label") or "").strip()
