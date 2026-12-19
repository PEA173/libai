# -*- coding: utf-8 -*-
"""PUA 字符映射的唯一真源（2026-12-19 字符映射事故收敛）。

事故证据（沙箱实测）：
- 仓库根 ``pua_mapping_dynamic.json`` 与 ``pua_mapping_locked.json`` 一致：
  U+E4C5=去、U+E4B1=夫、U+E442=士、U+E41F=十；
- ``backend/pua_mapping_dynamic.json`` 是旧一代副本：U+E4C5=夫（与
  U+E4B1=夫 撞码）、U+E442=十，且缺 儿/些/M/o/等/一 等条目；
- 各加载器各读各的副本、且只有爬虫叠加锁定表，榜单输出层 / 字形引擎 /
  下载器都不叠加锁定表，于是「让我去考试」在入库时被错解成「让我夫考试」
  后，存量是正常汉字「夫」，输出层原样透传，任何一处单点修都堵不住。

本模块收敛三件事，所有面板/服务只许走这里，不许再各拼路径、各读副本：
1. ``load_pua_mapping()``：合并全部已知副本（低优先→高优先），最后强制
   叠加锁定表 + 硬编码锁定汉字（锁定文件缺失的打包环境也不能丢）；
2. ``load_locked_mapping()``：锁定表唯一入口；
3. ``clean_ranking_text()``：PUA 解密 + ``reconcile_text_encoding_artifacts``
   纠偏的共享清洗，直读 ``ranking_books`` 的旁路消费者统一调用它，
   而不是各面板各打词组补丁。

写入侧同样收敛：``primary_dynamic_mapping_path()`` 是动态表唯一主写路径
（仓库根；打包环境回落数据目录），``save_dynamic_mapping()`` 写前强制
叠加锁定表，杜绝自动学习把锁定值冲掉。
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

# 锁定汉字硬编码兜底：与 pua_mapping_locked.json 中用户确认的汉字项逐字一致，
# 且与静态位置表 PUA_CHARSET（E4C4=者/E4C5=去、E4B1=夫）及仓库根动态表三方一致。
# 只放锁定文件里已有的汉字项；T/O 等 ASCII 锁定项只走锁定文件，避免与
# 字形裁决表（E413=D）在这里再打一架——锁定文件在场时仍以锁定文件为准。
CANONICAL_LOCKED_HANZI: Dict[str, str] = {
    "\ue4c5": "去",  # 让我去考试（旧 backend 副本错值：夫）
    "\ue4b1": "夫",  # 夫妇/大夫/功夫的夫，与去是两个码点
    "\ue442": "士",  # 战士（旧 backend 副本错值：十）
    "\ue41f": "十",  # 十万，与士是两个码点
}

_PUA_START, _PUA_END = 0xE000, 0xF8FF


def _backend_dir() -> Path:
    # backend/app/services/pua_mapping.py -> backend/
    return Path(__file__).resolve().parent.parent.parent


def _repo_root() -> Path:
    return _backend_dir().parent


def _data_dir() -> Optional[Path]:
    env = os.environ.get("LIZUI_DATA_DIR", "").strip()
    if env:
        return Path(env)
    return _backend_dir() / "data"


def _bundled_dir() -> Optional[Path]:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        p = Path(meipass) / "bundled_data"
        if p.exists():
            return p
    return None


def dynamic_mapping_candidates() -> List[Path]:
    """动态表全部已知副本，按优先级从低到高排列（合并时后者覆盖前者）。

    顺序依据：backend/ 副本是已证实的旧一代错表，优先级最低；
    数据目录副本可能是打包环境的学习落点，居中；仓库根是爬虫/字形引擎
    的主写路径且与锁定表一致，最高；bundled_data 是打包时从仓库根
    拷贝的同一份（libai-backend.spec），与仓库根同级、排最后兜底。
    无论哪份胜出，锁定表最后强制叠加，错副本冲不掉锁定值。
    """
    paths: List[Path] = [_backend_dir() / "pua_mapping_dynamic.json"]
    data = _data_dir()
    if data is not None:
        paths.append(data / "pua_mapping_dynamic.json")
    paths.append(_repo_root() / "pua_mapping_dynamic.json")
    bundled = _bundled_dir()
    if bundled is not None:
        paths.append(bundled / "pua_mapping_dynamic.json")
    # 去重保序（数据目录可能与 backend/data 重合等）
    seen, out = set(), []
    for p in paths:
        key = str(p)
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def locked_mapping_candidates() -> List[Path]:
    """锁定表候选（低→高）：backend/ 副本、数据目录、仓库根、bundled。"""
    paths: List[Path] = [_backend_dir() / "pua_mapping_locked.json"]
    data = _data_dir()
    if data is not None:
        paths.append(data / "pua_mapping_locked.json")
    paths.append(_repo_root() / "pua_mapping_locked.json")
    bundled = _bundled_dir()
    if bundled is not None:
        paths.append(bundled / "pua_mapping_locked.json")
    seen, out = set(), []
    for p in paths:
        key = str(p)
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def primary_dynamic_mapping_path() -> Path:
    """动态表唯一主写路径：仓库根可写时写仓库根，否则写数据目录。

    历史上 font_sync_reconciler 用 parent.parent.parent 拼出 backend/
    副本（注释却写「根目录」），与爬虫/字形引擎写的仓库根分叉成两份
    不一致的表——这正是本次事故的源头之一。所有写入统一走这里。
    """
    root_path = _repo_root() / "pua_mapping_dynamic.json"
    if root_path.parent.exists() and os.access(root_path.parent, os.W_OK):
        return root_path
    data = _data_dir() or (_backend_dir() / "data")
    return data / "pua_mapping_dynamic.json"


def _read_json_dict(path: Path) -> Dict[str, str]:
    try:
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items() if v is not None}
    except Exception as exc:  # noqa: BLE001 - 单份副本损坏不能阻断整表
        logger.debug("[PuaMapping] 读取 %s 失败: %s", path, exc)
    return {}


def load_locked_mapping() -> Dict[str, str]:
    """锁定表：合并全部副本后叠加硬编码锁定汉字（最高优先级）。"""
    locked: Dict[str, str] = {}
    for path in locked_mapping_candidates():
        locked.update(_read_json_dict(path))
    # 硬编码汉字最后叠加：锁定文件缺失/被旧副本污染时也不能丢；
    # 同时补齐十进制/十六进制别名键，与锁定文件既有格式一致。
    for char, value in CANONICAL_LOCKED_HANZI.items():
        locked[char] = value
        locked[str(ord(char))] = value
        locked[hex(ord(char))] = value
    return locked


def load_pua_mapping() -> Dict[str, str]:
    """合并全部动态副本 + 静态缓存表，最后强制叠加锁定表。"""
    mapping: Dict[str, str] = {}
    # 静态表（若存在）作底
    mapping.update(_read_json_dict(_repo_root() / "pua_mapping_cache.json"))
    for path in dynamic_mapping_candidates():
        mapping.update(_read_json_dict(path))
    mapping.update(load_locked_mapping())
    return mapping


def save_dynamic_mapping(mapping: Dict[str, str]) -> Path:
    """写动态表唯一入口：写前强制叠加锁定表，落主写路径。"""
    merged = dict(mapping or {})
    merged.update(load_locked_mapping())
    path = primary_dynamic_mapping_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)
    _clear_cache()
    return path


# ---- 带 mtime 指纹的缓存（输出层高频调用，不能每次读盘） ----
_cache: Optional[Dict[str, str]] = None
_cache_sig: str = ""
_cache_time: float = 0.0
_CACHE_TTL = 60.0


def _files_signature() -> str:
    parts = []
    for path in dynamic_mapping_candidates() + locked_mapping_candidates():
        try:
            st = path.stat()
            parts.append(f"{path}:{int(st.st_mtime)}:{st.st_size}")
        except OSError:
            parts.append(f"{path}:missing")
    return "|".join(parts)


def _clear_cache() -> None:
    global _cache, _cache_sig, _cache_time
    _cache = None
    _cache_sig = ""
    _cache_time = 0.0


def get_pua_mapping_cached() -> Dict[str, str]:
    global _cache, _cache_sig, _cache_time
    now = time.time()
    if _cache is not None and (now - _cache_time) < _CACHE_TTL:
        return _cache
    sig = _files_signature()
    if _cache is not None and sig == _cache_sig:
        _cache_time = now
        return _cache
    _cache = load_pua_mapping()
    _cache_sig = sig
    _cache_time = now
    return _cache


def clean_ranking_text(text: Optional[str]) -> str:
    """榜单文本共享清洗：PUA 解密（锁定表优先）+ 形近错字纠偏。

    所有能调取榜单书籍的面板最终都应过这一份逻辑：走
    ``book_info_to_response`` 的已由 ranking._decrypt_pua_text 转调这里；
    直读 ranking_books 的旁路（搜索/多榜洞察/熔炼市场证据/拆书查库等）
    在行→文本边界调用这里。存量已错解成正常汉字（如夫）时靠纠偏表
    的语境规则兜底，正常词（夫妇/大夫/功夫…）不误伤。
    """
    if not text:
        return text or ""
    mapping = get_pua_mapping_cached()
    out: List[str] = []
    for char in str(text):
        if _PUA_START <= ord(char) <= _PUA_END:
            hit = mapping.get(char) or mapping.get(f"U+{ord(char):04X}")
            if hit:
                out.append(hit)
                continue
            # 静态位置表降级（372 字，与锁定汉字一致）
            try:
                from app.services.novel_downloader import decode_pua_char

                fallback = decode_pua_char(ord(char))
                if fallback != char and fallback != "□":
                    out.append(fallback)
                    continue
            except Exception as exc:  # noqa: BLE001
                logger.debug("[PuaMapping] 静态表降级忽略: %s", exc)
            out.append("□")
        else:
            out.append(char)
    decoded = "".join(out)
    try:
        from app.services.font_sync_reconciler import reconcile_text_encoding_artifacts

        decoded = reconcile_text_encoding_artifacts(decoded)
    except Exception as exc:  # noqa: BLE001 - 纠偏失败不能阻断榜单输出
        logger.debug("[PuaMapping] 纠偏忽略: %s", exc)
    return decoded
