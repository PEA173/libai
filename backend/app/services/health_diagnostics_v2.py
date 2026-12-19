"""
health_diagnostics_v2.py — 梨白「系统健康诊断 2.0」分层探针与分级自愈引擎

设计原则（与 Muse 联合定稿）：
1. 四态诚实模型：ok / warning / error / incomplete，任何超时或异常一律记 incomplete，绝不静默记 ok；
2. 分层并发扫描：
   - L0 秒级快速体检（数据目录可写、核心库完整性与 WAL 体积/锁、全文索引漂移、磁盘空间、
     默认模型与功能映射悬空、供应商账本一致性、本地缓存真实态、本地模型引擎）；
   - L1 按需深度探针（密钥池冷却与近 24h 401/403/429 统计、最新备份完整性、更新服务可达性、
     技能库体检聚合、后台端口/孤儿进程核对）；
3. 修复三档分流 + 修后复核：
   - L1 安全自动修（可进批量一键修复，改动配置前自动备份，修完重跑复查）；
   - L2 高风险确认修（不进批量修复，逐项弹窗说明后果）；
   - L3 只诊断 + 直达按钮；
4. 界面文案纪律：全人话呈现，不暴露 Redis / Ollama / FTS / blockmap / latest.yml / start-all.ps1 等内部词。
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import sqlite3
import time
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import aiosqlite
import httpx

from app.core.config import settings
from app.core.paths import DATABASE_PATH, DATA_DIR

logger = logging.getLogger(__name__)

_DISK_PRESSURE_MB = 500
_WAL_WARN_MB = 50.0
_CORE_TABLES = ("novels", "chapters", "characters", "settings", "outlines")


def _make_issue(
    *,
    issue_id: str,
    level: str,
    layer: str,
    tier: str,
    title: str,
    detail: str,
    cause: str,
    impact: str,
    evidence: str = "",
    fixable: bool = False,
    fix_action: Optional[str] = None,
    fix_label: str = "",
    needs_input: bool = False,
    goto: Optional[str] = None,
    guide: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "id": issue_id,
        "level": level,
        "layer": layer,
        "tier": tier,
        "title": title,
        "detail": detail,
        "cause": cause,
        "impact": impact,
        "evidence": evidence,
        "fixable": fixable,
        "fix_action": fix_action,
        "fix_label": fix_label or ("一键修复" if fixable else ""),
        "needs_input": needs_input,
        "goto": goto,
        "guide": guide,
    }


async def _run_probe(
    check_id: str,
    title: str,
    layer: str,
    fn: Callable[[], Awaitable[Tuple[str, str, List[Dict[str, Any]]]]],
    timeout_s: float,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    t0 = time.perf_counter()
    try:
        status, summary_text, issues = await asyncio.wait_for(fn(), timeout=timeout_s)
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return (
            {
                "id": check_id,
                "title": title,
                "layer": layer,
                "status": status,
                "elapsed_ms": elapsed_ms,
                "summary": summary_text,
            },
            issues,
        )
    except asyncio.TimeoutError:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        issue = _make_issue(
            issue_id=f"{check_id}_timeout",
            level="incomplete",
            layer=layer,
            tier="L3",
            title=f"「{title}」本次未能按时完成",
            detail=f"该项检测超过 {timeout_s:.0f} 秒未返回结果，当前无法确认其是否正常。",
            cause="后台组件正忙、磁盘响应较慢或网络波动。",
            impact="该项暂未计入正常，不影响其他项目的检测结果。",
            evidence=f"耗时 {elapsed_ms}ms（上限 {int(timeout_s * 1000)}ms）",
            guide="请稍等片刻后点击「重新检测」再次确认。",
        )
        return (
            {
                "id": check_id,
                "title": title,
                "layer": layer,
                "status": "incomplete",
                "elapsed_ms": elapsed_ms,
                "summary": "本次检测超时未完成",
            },
            [issue],
        )
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - t0) * 1000)
        logger.warning("[HealthV2] 探针 %s 执行异常: %s", check_id, exc)
        issue = _make_issue(
            issue_id=f"{check_id}_error",
            level="incomplete",
            layer=layer,
            tier="L3",
            title=f"「{title}」检测未完成",
            detail="执行该项体检时发生内部异常，未能拿到有效结果。",
            cause="本地文件状态异常或运行环境暂时不可读。",
            impact="该项暂标记为未完成，避免掩盖真实隐患。",
            evidence="检测过程未能拿到完整响应",
            guide="请稍后重试；若反复出现，可打开日志目录查看近期记录。",
        )
        return (
            {
                "id": check_id,
                "title": title,
                "layer": layer,
                "status": "incomplete",
                "elapsed_ms": elapsed_ms,
                "summary": "检测过程异常未完成",
            },
            [issue],
        )


# ==================== L0 秒级快速探针 ====================

async def _check_data_dir_writable() -> Tuple[str, str, List[Dict[str, Any]]]:
    def _probe_write() -> Tuple[bool, str]:
        data_root = Path(DATA_DIR)
        data_root.mkdir(parents=True, exist_ok=True)
        probe = data_root / f".health_write_probe_{os.getpid()}.tmp"
        try:
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return True, str(data_root)
        except Exception as exc:
            return False, str(exc)

    ok, info = await asyncio.to_thread(_probe_write)
    if ok:
        return "ok", "数据目录读写正常", []
    return (
        "error",
        "数据目录无写入权限",
        [
            _make_issue(
                issue_id="data_dir_readonly",
                level="error",
                layer="L0",
                tier="L3",
                title="创作数据目录无法写入",
                detail="软件尝试在本地数据目录写入临时校验文件时被系统拒绝。",
                cause="软件可能被装在受系统写保护的目录，或文件夹被设为只读/被安全软件拦截。",
                impact="章节自动保存、模型配置修改与本地备份都会失败。",
                evidence="临时校验文件写入被系统拒绝",
                needs_input=True,
                guide="请检查安装目录权限，或将软件重新安装到普通用户可写目录（如 D:\\梨白）。",
            )
        ],
    )


async def _check_core_database() -> Tuple[str, str, List[Dict[str, Any]]]:
    issues: List[Dict[str, Any]] = []
    if not DATABASE_PATH.exists():
        issues.append(
            _make_issue(
                issue_id="app_db_missing",
                level="error",
                layer="L0",
                tier="L1",
                title="核心作品库尚未初始化",
                detail="存放小说、章节与角色的核心数据文件不存在。",
                cause="数据文件被移动或软件尚未完成初始化。",
                impact="书架与章节编辑功能将无法正常工作。",
                fixable=True,
                fix_action="init_db",
                fix_label="初始化数据表",
            )
        )
        return "error", "核心数据文件缺失", issues

    async with aiosqlite.connect(str(DATABASE_PATH), timeout=2.0) as db:
        cur = await db.execute("PRAGMA quick_check")
        rows = await cur.fetchall()
        check_vals = [str(r[0]) for r in rows if r]
        if not check_vals or any(v.lower() != "ok" for v in check_vals):
            issues.append(
                _make_issue(
                    issue_id="app_db_corrupt",
                    level="error",
                    layer="L0",
                    tier="L3",
                    title="核心作品库完整性校验未通过",
                    detail="核心数据文件存在损坏迹象，可能出现章节打不开或保存异常。",
                    cause="多由异常断电、磁盘坏道或强行结束进程引起。",
                    impact="影响作品读取与写入安全；为防止作品丢失，系统不会自动清空或覆盖作品库。",
                    evidence="完整性校验发现异常记录",
                    fixable=False,
                    fix_action=None,
                    needs_input=True,
                    guide="请先打开日志与数据目录手动备份作品文件，再通过安全备份进行恢复。",
                )
            )
            return "error", "完整性校验未通过", issues

        cur_tbl = await db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {r[0] for r in await cur_tbl.fetchall()}
        missing = [t for t in _CORE_TABLES if t not in tables]
        if missing:
            issues.append(
                _make_issue(
                    issue_id="db_tables_missing",
                    level="warning",
                    layer="L0",
                    tier="L1",
                    title="核心作品库缺少必要结构表",
                    detail="部分核心数据表尚未创建完整。",
                    cause="版本升级未完全执行或历史数据残留。",
                    impact="部分作品管理功能可能报错。",
                    evidence=f"缺失表数量：{len(missing)}",
                    fixable=True,
                    fix_action="init_db",
                    fix_label="补齐缺失数据表",
                )
            )

    wal_path = Path(f"{DATABASE_PATH}-wal")
    if wal_path.is_file():
        wal_mb = wal_path.stat().st_size / (1024 * 1024)
        if wal_mb >= _WAL_WARN_MB:
            issues.append(
                _make_issue(
                    issue_id="db_wal_bloated",
                    level="warning",
                    layer="L0",
                    tier="L1",
                    title="作品库临时日志文件偏大",
                    detail=f"未合并的写入日志已累积至 {wal_mb:.1f} MB，可能拖慢打开与保存速度。",
                    cause="长时间高频写入后尚未完成日志合并。",
                    impact="占用额外磁盘空间并增加异常断电时的数据风险。",
                    evidence=f"日志体积：{wal_mb:.1f} MB（阈值 {_WAL_WARN_MB:.0f} MB）",
                    fixable=True,
                    fix_action="wal_checkpoint",
                    fix_label="合并并释放日志",
                )
            )

    if any(i["level"] == "error" for i in issues):
        return "error", "发现严重数据异常", issues
    if issues:
        return "warning", "发现需优化项", issues
    return "ok", "核心作品库完整正常", []


async def _check_fts_consistency() -> Tuple[str, str, List[Dict[str, Any]]]:
    if not DATABASE_PATH.exists():
        return "ok", "等待作品库初始化", []
    async with aiosqlite.connect(str(DATABASE_PATH), timeout=2.0) as db:
        cur = await db.execute("SELECT COUNT(*) FROM chapters")
        chapter_count = int((await cur.fetchone())[0])
        try:
            cur2 = await db.execute("SELECT COUNT(*) FROM chapters_fts")
            fts_count = int((await cur2.fetchone())[0])
        except Exception:
            fts_count = -1

    if chapter_count == 0:
        return "ok", "暂无章节，索引正常", []
    if fts_count <= 0:
        return (
            "warning",
            "全文搜索索引为空",
            [
                _make_issue(
                    issue_id="fts_index_empty",
                    level="warning",
                    layer="L0",
                    tier="L1",
                    title="全文搜索索引尚未建立",
                    detail=f"当前已有 {chapter_count} 个章节，但全文检索索引为空。",
                    cause="索引尚未首次构建或此前同步被中断。",
                    impact="全局搜索正文关键词时可能查不到已有章节。",
                    evidence=f"章节 {chapter_count} 条 / 索引 {max(fts_count, 0)} 条",
                    fixable=True,
                    fix_action="rebuild_fts",
                    fix_label="重建全文索引",
                )
            ],
        )
    drift = abs(chapter_count - fts_count)
    if chapter_count >= 10 and drift / chapter_count > 0.12:
        return (
            "warning",
            "全文搜索索引与章节数量不一致",
            [
                _make_issue(
                    issue_id="fts_index_drift",
                    level="warning",
                    layer="L0",
                    tier="L1",
                    title="全文搜索索引存在缺漏",
                    detail=f"正文共有 {chapter_count} 章，检索索引仅记录 {fts_count} 条。",
                    cause="批量导入或异常退出后部分章节未同步进索引。",
                    impact="搜索正文时可能漏掉近期新增或修改的章节。",
                    evidence=f"章节 {chapter_count} 条 / 索引 {fts_count} 条（偏差 {drift} 条）",
                    fixable=True,
                    fix_action="rebuild_fts",
                    fix_label="重建全文索引",
                )
            ],
        )
    return "ok", f"全文索引同步正常（{fts_count} 条）", []


async def _check_disk_space() -> Tuple[str, str, List[Dict[str, Any]]]:
    usage = shutil.disk_usage(str(settings.data_path))
    free_mb = usage.free / (1024 ** 2)
    free_gb = free_mb / 1024.0
    if free_mb < _DISK_PRESSURE_MB:
        return (
            "warning",
            f"磁盘剩余空间紧张（{free_mb:.0f} MB）",
            [
                _make_issue(
                    issue_id="disk_low",
                    level="warning",
                    layer="L0",
                    tier="L1",
                    title="磁盘剩余空间不足",
                    detail=f"数据所在磁盘仅剩 {free_mb:.0f} MB 可用空间。",
                    cause="磁盘空间接近耗尽或本地缓存/日志占用过多。",
                    impact="可能导致作品保存失败、配置无法落盘或更新下载中断。",
                    evidence=f"剩余 {free_mb:.0f} MB（建议保留至少 {_DISK_PRESSURE_MB} MB）",
                    fixable=True,
                    fix_action="cleanup_cache",
                    fix_label="清理临时缓存与旧日志",
                )
            ],
        )
    return "ok", f"磁盘空间充足（剩余 {free_gb:.1f} GB）", []


async def _check_model_default_and_mapping() -> Tuple[str, str, List[Dict[str, Any]]]:
    from app.core.llm_helper import load_model_config

    cfg = load_model_config()
    models = cfg.get("models") or []
    if not models:
        return (
            "warning",
            "尚未配置可用模型",
            [
                _make_issue(
                    issue_id="model_config_empty",
                    level="warning",
                    layer="L0",
                    tier="L3",
                    title="尚未配置任何 AI 模型",
                    detail="当前模型列表为空，AI 写作、大纲与分析能力暂不可用。",
                    cause="尚未连接模型提供商，或原有配置被全部清空。",
                    impact="所有依赖 AI 的创作功能均无法发起调用。",
                    needs_input=True,
                    goto="/ai/models",
                    guide="请前往「模型配置」连接至少一家模型提供商并拉取可用模型。",
                )
            ],
        )

    id_map = {str(m.get("id") or ""): m for m in models if isinstance(m, dict) and m.get("id")}
    default_id = str(cfg.get("defaultModelId") or "").strip()
    issues: List[Dict[str, Any]] = []

    if default_id and default_id not in id_map:
        issues.append(
            _make_issue(
                issue_id="default_model_dangling",
                level="error",
                layer="L0",
                tier="L1",
                title="默认模型指向已删除的条目",
                detail="当前默认模型记录已经不存在，继续对话或写作时可能直接报错。",
                cause="删除模型或提供商后，默认模型指针未能同步切换。",
                impact="新开对话与快捷写作可能因找不到默认模型而失败。",
                evidence=f"当前默认指向：{default_id}",
                fixable=True,
                fix_action="fix_dangling_model_refs",
                fix_label="自动切回可用默认模型",
            )
        )
    elif default_id and id_map[default_id].get("enabled") is False:
        issues.append(
            _make_issue(
                issue_id="default_model_disabled",
                level="warning",
                layer="L0",
                tier="L1",
                title="当前默认模型处于停用状态",
                detail=f"默认模型「{id_map[default_id].get('name') or default_id}」已被关闭。",
                cause="该模型或所属提供商的开关被关闭。",
                impact="自动调用默认模型时可能回退失败或提示不可用。",
                fixable=True,
                fix_action="fix_dangling_model_refs",
                fix_label="切换至已启用的模型",
            )
        )

    mapping = cfg.get("featureModelMapping") or {}
    if isinstance(mapping, dict):
        dangling_feats = [
            k for k, v in mapping.items()
            if isinstance(v, str) and v.strip() and v.strip() not in id_map
        ]
        if dangling_feats:
            issues.append(
                _make_issue(
                    issue_id="feature_mapping_dangling",
                    level="warning",
                    layer="L0",
                    tier="L1",
                    title="部分功能路由指向已删除模型",
                    detail=f"共有 {len(dangling_feats)} 项功能专属模型配置指向已失效的旧模型。",
                    cause="此前绑定的模型已被删除或替换。",
                    impact="对应功能可能无法按预期路由到正确模型。",
                    evidence=f"失效项数：{len(dangling_feats)}",
                    fixable=True,
                    fix_action="fix_dangling_model_refs",
                    fix_label="清理失效功能绑定",
                )
            )

    if any(i["level"] == "error" for i in issues):
        return "error", "默认模型引用异常", issues
    if issues:
        return "warning", "模型路由存在需清理项", issues
    return "ok", f"模型配置与路由正常（{len(models)} 个模型）", []


def _referenced_provider_ids(models: List[Dict[str, Any]]) -> set[str]:
    """统一收集所有被模型引用的提供商标识（覆盖 providerId / provider / 规范化标识，防止误删）。"""
    from app.core import model_provider_store as mps

    refs: set[str] = set()
    for m in models:
        if not isinstance(m, dict):
            continue
        for k in ("providerId", "provider"):
            v = str(m.get(k) or "").strip().lower()
            if v:
                refs.add(v)
        canon = str(mps.canonical_provider_id(m.get("provider") or "", m.get("baseUrl") or "") or "").strip().lower()
        if canon:
            refs.add(canon)
    return refs


async def _check_provider_ledger_consistency() -> Tuple[str, str, List[Dict[str, Any]]]:
    from app.core.llm_helper import load_model_config
    from app.core import model_provider_store as mps

    cfg = load_model_config()
    providers = [p for p in mps.provider_list(cfg) if isinstance(p, dict)]
    models = [m for m in (cfg.get("models") or []) if isinstance(m, dict)]
    issues: List[Dict[str, Any]] = []

    # 1. 大小写重复 ID
    by_lower_id: Dict[str, List[str]] = defaultdict(list)
    for p in providers:
        pid = str(p.get("id") or "").strip()
        if pid:
            by_lower_id[pid.lower()].append(pid)
    dup_ids = [vals for vals in by_lower_id.values() if len(vals) > 1]
    if dup_ids:
        issues.append(
            _make_issue(
                issue_id="provider_duplicate_case_id",
                level="warning",
                layer="L0",
                tier="L3",
                title="存在大小写重复的提供商记录",
                detail=f"检测到 {len(dup_ids)} 组仅大小写不同的重复提供商，可能导致切换或删除异常。",
                cause="历史版本迁移或手动录入导致同一提供商出现两条记录。",
                impact="模型分组显示混乱，或删除某一家时出现残留。",
                evidence="、".join("/".join(g) for g in dup_ids[:3]),
                needs_input=True,
                goto="/ai/models",
                guide="请前往「模型配置」保留有模型的一条，删除多余的空条目。",
            )
        )

    # 2. 0 模型且 0 密钥的空壳云端提供商（三路归属核对，绝不误伤被引用的提供商）
    local_family = {"ollama", "local", "local-engine", "llama_server", "strata"}
    model_pids = _referenced_provider_ids(models)
    empty_shells: List[str] = []
    for p in providers:
        pid = str(p.get("id") or "").strip()
        pname = str(p.get("name") or "").strip()
        if not pid or pid.lower() in local_family:
            continue
        keys = p.get("apiKeys") or []
        has_key = any(isinstance(k, dict) and (k.get("key") or k.get("encryptedKey") or k.get("maskedKey")) for k in keys)
        is_ref = pid.lower() in model_pids or (pname != "" and pname.lower() in model_pids)
        if not has_key and not is_ref:
            empty_shells.append(pname or pid)
    if empty_shells:
        issues.append(
            _make_issue(
                issue_id="provider_empty_shells",
                level="warning",
                layer="L0",
                tier="L1",
                title="存在无模型、无密钥的空壳提供商",
                detail=f"检测到 {len(empty_shells)} 家空壳提供商（{'、'.join(empty_shells[:3])}）。",
                cause="取消连接或清空模型后留下的空配置项。",
                impact="让模型配置列表显得杂乱，并可能触发误判。",
                evidence="、".join(empty_shells[:5]),
                fixable=True,
                fix_action="prune_empty_providers",
                fix_label="清理空壳提供商",
            )
        )

    if issues:
        return "warning", f"发现 {len(issues)} 项账本一致性提示", issues
    return "ok", f"提供商账本一致（{len(providers)} 家）", []


async def _check_cache_service() -> Tuple[str, str, List[Dict[str, Any]]]:
    """缓存判定走 health_state 单一真源（与状态详情同口径）：
    未显式配置外部缓存时，进程内回退实测可用即正常（信息级，不进问题列表、不推启动按钮），
    开发态与打包态同口径；只有显式配置了外部缓存却连不上/端口冲突才 warning。"""
    from app.services.health_state import get_cache_state

    state = await get_cache_state()
    if not state["is_problem"]:
        return "ok", state["summary"], []
    if state["issue_id"] == "cache_port_conflict":
        return (
            "warning",
            state["summary"],
            [
                _make_issue(
                    issue_id="cache_port_conflict",
                    level="warning",
                    layer="L0",
                    tier="L3",
                    title="外部缓存服务连接受阻",
                    detail="你配置的外部缓存端口已被占用或访问凭据不匹配，当前已自动回退为进程内缓存。",
                    cause="本机已有其他服务占用该端口，或缓存服务使用了不同配置启动。",
                    impact="不影响作品保存，但重启软件后临时缓存会清空。",
                    guide="如不再需要外部缓存，可移除相关配置后重启软件；如需启用，请关闭冲突服务后重启软件。",
                )
            ],
        )
    if state["issue_id"] == "cache_in_process_failed":
        return (
            "warning",
            state["summary"],
            [
                _make_issue(
                    issue_id="cache_in_process_failed",
                    level="warning",
                    layer="L0",
                    tier="L3",
                    title="缓存不可用",
                    detail="进程内缓存实测写入/读回失败，临时检索缓存当前不可用。",
                    cause="运行环境内存状态异常。",
                    impact="不影响作品正文存储，但部分临时缓存会失效。",
                    guide="请重启软件后重新检测；若反复出现，可打开日志目录查看近期记录。",
                )
            ],
        )
    return (
        "warning",
        state["summary"],
        [
            _make_issue(
                issue_id="redis_down",
                level="warning",
                layer="L0",
                tier="L1",
                title="外部缓存服务连不上",
                detail="你配置的外部缓存服务当前未运行，软件已自动回退为进程内缓存。",
                cause="开机后缓存服务未自动拉起或被手动关闭。",
                impact="重启软件后部分临时检索缓存会清空，不影响作品正文存储。",
                fixable=True,
                fix_action="start_redis",
                fix_label="启动外部缓存服务",
            )
        ],
    )


async def _check_local_engine() -> Tuple[str, str, List[Dict[str, Any]]]:
    """本地引擎判定走 health_state 单一真源（与状态详情同口径）：
    纯云端用户（未选中/未启用/无已下载本地模型）引擎未启动是信息级，
    不进问题列表、不推启动按钮；真在用本地模型却未响应才 warning。"""
    from app.services.health_state import get_local_engine_state

    state = await get_local_engine_state()
    if not state["is_problem"]:
        return "ok", state["summary"], []
    reasons = "；".join(state["intent"].get("reasons") or [])
    return (
        "warning",
        state["summary"],
        [
            _make_issue(
                issue_id="ollama_down",
                level="warning",
                layer="L0",
                tier="L1",
                title="本地模型引擎尚未启动",
                detail=f"本地模型引擎已安装但当前未运行（{reasons}）。" if reasons else "本地模型引擎已安装但当前未运行。",
                cause="引擎尚未被唤醒，或此前启动后已退出。",
                impact="离线本地模型当前不可用；云端模型不受影响。",
                fixable=True,
                fix_action="start_ollama",
                fix_label="拉起本地模型引擎",
            )
        ],
    )


# ==================== L1 深度探针（按需触发） ====================

async def _check_key_pool_and_recent_errors() -> Tuple[str, str, List[Dict[str, Any]]]:
    issues: List[Dict[str, Any]] = []
    pool_checked = False
    journal_checked = False
    # 1. 扫描密钥池冷却态
    cooled_pools: List[str] = []
    try:
        from app.core.key_rotator import get_key_pool_manager
        status_map = get_key_pool_manager().get_all_pools_status() or {}
        pool_checked = True
        for pool_url, pool_info in status_map.items():
            keys = pool_info.get("keys") if isinstance(pool_info, dict) else []
            # 只看启用密钥：禁用条目状态恒为 normal，混进来会让「启用全冷却」永远判不出；
            # permission（403）与 cooldown/invalid 同属不可用，一并计。
            enabled_keys = [
                k for k in keys
                if isinstance(k, dict) and k.get("enabled", True)
            ]
            if enabled_keys and all(
                k.get("status") in ("cooldown", "invalid", "permission", "exhausted")
                for k in enabled_keys
            ):
                cooled_pools.append(str(pool_url))
    except Exception as exc:
        logger.warning("[HealthV2] 读取密钥池状态失败: %s", exc)

    if cooled_pools:
        issues.append(
            _make_issue(
                issue_id="key_pool_all_cooled",
                level="error",
                layer="L1",
                tier="L1",
                title="部分服务商密钥已全部进入冷却",
                detail=f"共有 {len(cooled_pools)} 组云端接口的全部可用密钥处于冷却或失效状态。",
                cause="接口连续返回鉴权拒绝或频率超限，触发了自动保护冷却。",
                impact="对应提供商旗下的模型当前无法响应对话与写作请求。",
                evidence=f"受影响接口组数：{len(cooled_pools)}",
                fixable=True,
                fix_action="reset_cooled_keys",
                fix_label="解除密钥冷却标记",
                goto="/ai/models",
            )
        )

    # 2. 扫描近 24 小时推理日志中的鉴权/限流频次
    err_counts = {"auth": 0, "rate": 0}
    try:
        from app.core.inference_journal import get_journal_dir
        jdir = get_journal_dir()
        journal_checked = True
        if jdir.is_dir():
            today = datetime.now().strftime("%Y-%m-%d")
            yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
            for day_name in (today, yesterday):
                p = jdir / f"{day_name}.jsonl"
                if not p.is_file():
                    continue
                for line in p.read_text(encoding="utf-8", errors="replace").splitlines()[-400:]:
                    if '"status": "ok"' in line or '"status":"ok"' in line:
                        continue
                    if "401" in line or "403" in line:
                        err_counts["auth"] += 1
                    elif "429" in line:
                        err_counts["rate"] += 1
    except Exception as exc:
        logger.warning("[HealthV2] 扫描近 24h 推理错误失败: %s", exc)

    if not pool_checked or not journal_checked:
        issues.append(
            _make_issue(
                issue_id="key_pool_probe_incomplete",
                level="incomplete",
                layer="L1",
                tier="L3",
                title="密钥池与近期调用记录未能完整读取",
                detail="部分密钥运行状态或历史调用日志暂时无法读取。",
                cause="本地状态尚未就绪或日志文件正在写入。",
                impact="无法完全确认云端密钥近期是否存在隐性故障。",
                guide="请稍后重新点击「深度检查」再试一次。",
            )
        )
        return "incomplete", "部分密钥状态未能读取", issues

    if err_counts["auth"] >= 3:
        issues.append(
            _make_issue(
                issue_id="recent_auth_failures",
                level="warning",
                layer="L1",
                tier="L3",
                title="近期多次出现模型鉴权失败",
                detail=f"近 24 小时内检测到 {err_counts['auth']} 次云端接口鉴权被拒。",
                cause="密钥已过期、余额不足、账号权限受限或接口地址不匹配。",
                impact="AI 生成和续写会反复报错或长时间无响应。",
                evidence=f"近 24 小时鉴权被拒 {err_counts['auth']} 次",
                needs_input=True,
                goto="/ai/models",
                guide="请前往「模型配置」检查报错服务商的密钥有效性、额度与连通性测试。",
            )
        )
    elif err_counts["rate"] >= 5:
        issues.append(
            _make_issue(
                issue_id="recent_rate_limits",
                level="warning",
                layer="L1",
                tier="L3",
                title="近期频繁触发模型频率限制",
                detail=f"近 24 小时内触发了 {err_counts['rate']} 次服务商限流。",
                cause="单把密钥并发请求过多或服务商免费额度限速。",
                impact="批量写作或多步任务速度变慢甚至中断。",
                evidence=f"近 24 小时限流 {err_counts['rate']} 次",
                needs_input=True,
                goto="/ai/models",
                guide="可在「模型配置」为该提供商添加多把密钥开启自动轮换，或切换高配额模型。",
            )
        )

    if any(i["level"] == "error" for i in issues):
        return "error", "存在失效或全冷却密钥", issues
    if issues:
        return "warning", "近期存在云端调用异常", issues
    return "ok", "密钥池与近期调用记录正常", []


async def _check_backup_integrity() -> Tuple[str, str, List[Dict[str, Any]]]:
    def _inspect() -> Tuple[str, str, List[Dict[str, Any]]]:
        from app.services.backup_health_service import BackupHealthService
        report = BackupHealthService.check_backup_health() or {}
        reports = report.get("reports") or []
        usable = [r for r in reports if r.get("latest_stamp")]
        latest = min(usable, key=lambda r: r.get("age_days") if r.get("age_days") is not None else 1e9, default={})
        if not latest:
            return (
                "warning",
                "尚未生成本地数据备份",
                [
                    _make_issue(
                        issue_id="backup_missing",
                        level="warning",
                        layer="L1",
                        tier="L1",
                        title="尚未创建本地作品备份",
                        detail="当前未检测到任何历史备份快照。",
                        cause="刚安装软件或尚未执行过备份。",
                        impact="遇到异常断电或误删时缺少可快速回滚的安全副本。",
                        fixable=True,
                        fix_action="trigger_backup",
                        fix_label="立即创建安全备份",
                    )
                ],
            )
        _root = Path(str(latest.get("path") or ""))
        _stamp = str(latest.get("latest_stamp") or "")
        db_file = str(_root / _stamp / "data" / "app.db") if _stamp else ""
        if not db_file or not Path(str(db_file)).is_file():
            return (
                "incomplete",
                "未定位到可核验的备份文件",
                [
                    _make_issue(
                        issue_id="backup_unverifiable",
                        level="incomplete",
                        layer="L1",
                        tier="L1",
                        title="最新备份文件暂时无法校验完整性",
                        detail="检测到备份记录，但未能读取对应的备份文件实体。",
                        cause="备份目录已被移动、外接磁盘未挂载或备份未完整落盘。",
                        impact="暂无法确认当前备份是否可用于恢复。",
                        fixable=True,
                        fix_action="trigger_backup",
                        fix_label="立即重新生成健康备份",
                    )
                ],
            )
        if str(db_file).endswith(".db"):
            # 严格以只读 URI 模式打开备份库，绝不修改备份文件本身
            uri = Path(str(db_file)).resolve().as_uri() + "?mode=ro"
            conn = sqlite3.connect(uri, uri=True)
            try:
                res = conn.execute("PRAGMA quick_check").fetchone()
                if not res or str(res[0]).lower() != "ok":
                    return (
                        "error",
                        "最新备份文件校验损坏",
                        [
                            _make_issue(
                                issue_id="backup_corrupt",
                                level="error",
                                layer="L1",
                                tier="L1",
                                title="最近一份本地备份文件已损坏",
                                detail="对最新备份库执行只读完整性校验时未通过。",
                                cause="备份写入时被打断或磁盘异常。",
                                impact="一旦需要恢复数据，该份备份将无法使用。",
                                fixable=True,
                                fix_action="trigger_backup",
                                fix_label="立即重新生成健康备份",
                            )
                        ],
                    )
            finally:
                conn.close()
        return "ok", "本地备份校验正常", []

    return await asyncio.to_thread(_inspect)


async def _check_update_service() -> Tuple[str, str, List[Dict[str, Any]]]:
    url = "https://libai-feedback.915376513.workers.dev/updates/latest-meta"
    async with httpx.AsyncClient(timeout=4.5, follow_redirects=True) as client:
        resp = await client.get(url)
    if resp.status_code != 200:
        return (
            "warning",
            "在线更新服务暂时不可达",
            [
                _make_issue(
                    issue_id="update_service_unreachable",
                    level="warning",
                    layer="L1",
                    tier="L3",
                    title="在线更新通道暂时无法连通",
                    detail="当前无法连接到软件更新服务器获取最新版本信息。",
                    cause="本地网络受限、代理设置异常或更新服务短暂波动。",
                    impact="暂无法自动检查和下载软件新版本，不影响离线创作。",
                    guide="请检查网络连接或稍后再点击顶栏「检查更新」重试。",
                )
            ],
        )
    data = resp.json() if resp.content else {}
    latest_ver = str(data.get("version") or "").strip()
    return "ok", f"在线更新通道畅通（最新 v{latest_ver or '未知'}）", []


async def _check_skill_library() -> Tuple[str, str, List[Dict[str, Any]]]:
    from app.services.skill_auditor import audit_skills

    report = await asyncio.to_thread(audit_skills)
    err_skills = [s for s in (report.get("skills") or []) if s.get("status") == "error"]
    if err_skills:
        names = "、".join(str(s.get("id") or "") for s in err_skills[:3])
        return (
            "warning",
            f"发现 {len(err_skills)} 个异常技能文件",
            [
                _make_issue(
                    issue_id="skills_audit_errors",
                    level="warning",
                    layer="L1",
                    tier="L3",
                    title="部分创作技能存在格式或内容错误",
                    detail=f"技能体检发现 {len(err_skills)} 项异常（{names}）。",
                    cause="手动编辑或外部导入的技能文件缺少必填说明或格式损坏。",
                    impact="AI 助手在对应场景下可能无法正确加载这些技能。",
                    evidence=f"异常技能数：{len(err_skills)} / 总计 {report.get('total_skills', 0)}",
                    needs_input=True,
                    goto="/ai/skills",
                    guide="请进入「技能管理」检查并修复或移除异常的自定义技能。",
                )
            ],
        )
    return "ok", f"技能库体检通过（共 {report.get('total_skills', 0)} 项）", []


# ==================== 分层诊断总入口 ====================

async def _check_startup_routes_canary() -> Tuple[str, str, List[Dict[str, Any]]]:
    """3.0 L0：启动状态与延迟路由金丝雀（拦截 routes_ready=False / phase=degraded 整站 503）。"""
    from app.core import startup_state

    snap = startup_state.snapshot()
    phase = str(snap.get("phase") or "unknown")
    routes_ready = bool(snap.get("routes_ready"))
    elapsed = float(snap.get("elapsed_seconds") or 0.0)

    failed = [f for f in (snap.get("routes_failed") or []) if not f.get("optional")]
    if phase == "degraded" or failed:
        return "error", "部分功能模块启动异常（路由挂载降级）", [
            _make_issue(
                issue_id="startup_routes_degraded",
                level="error",
                layer="L0",
                tier="L3",
                title="部分后端功能模块未能正常启动",
                detail="启动阶段有功能模块挂载失败：" + ("；".join(str(f.get("module")) for f in failed) or "见日志") + "，可能导致部分页面提示服务不可用。",
                cause="后台路由挂载过程中出现未恢复异常，启动状态停留在降级态。",
                impact="受影响的页面（如本地引擎、灵感箱、上下文计量等）可能持续返回 503。",
                goto=None,
                guide="你已在健康页：看本页下方日志信息定位模块，重启软件后重新诊断。",
            )
        ]
    if not routes_ready:
        if elapsed > 60.0:
            return "error", f"功能路由长时间未就绪（已耗时 {int(elapsed)}s）", [
                _make_issue(
                    issue_id="startup_routes_stuck",
                    level="error",
                    layer="L0",
                    tier="L3",
                    title="功能路由长时间未就绪",
                    detail=f"软件已启动 {int(elapsed)} 秒，但延迟功能路由仍未完成加载。",
                    cause="某个扩展模块初始化卡顿或异常退出。",
                    impact="依赖扩展路由的界面可能持续报错或加载失败。",
                    goto=None,
                    guide="请重启软件以重新挂载扩展路由，重启后回到本页重新诊断。",
                )
            ]
        return "warning", f"功能路由仍在后台加载中（{int(elapsed)}s）", []
    return "ok", f"全部核心与扩展路由已就绪（阶段：{phase}）", []


async def _check_secondary_databases() -> Tuple[str, str, List[Dict[str, Any]]]:
    """3.0 L0：检查辅助业务库（novel_assistant.db / crawler.db）只读完整性。"""
    from app.core.paths import DATA_DIR

    checked: List[str] = []
    broken: List[str] = []
    for fname in ("novel_assistant.db", "crawler.db"):
        db_path = Path(DATA_DIR) / fname
        if not db_path.is_file():
            continue
        checked.append(fname)
        try:
            uri = f"file:{db_path.as_posix()}?mode=ro"
            async with aiosqlite.connect(uri, uri=True, timeout=3.0) as conn:
                async with conn.execute("PRAGMA quick_check") as cur:
                    row = await cur.fetchone()
                    if not row or str(row[0]).lower() != "ok":
                        broken.append(fname)
        except Exception as exc:
            logger.debug("[HealthV3] 辅助库 %s 检查异常: %s", fname, exc)
            broken.append(fname)

    if broken:
        return "warning", f"发现异常辅助库：{', '.join(broken)}", [
            _make_issue(
                issue_id="secondary_db_corrupt",
                level="warning",
                layer="L0",
                tier="L3",
                title="辅助数据库完整性异常",
                detail=f"检测到 {', '.join(broken)} 存在读写或校验异常。",
                cause="异常断电或磁盘写入中断。",
                impact="对应功能（对话记忆或榜单缓存）可能读取异常，不影响主作品正文。",
                goto=None,
                guide="可备份后移走损坏的辅助库文件，重启软件自动重建，再回本页重新诊断。",
            )
        ]
    if not checked:
        return "ok", "辅助库按需初始化（当前尚未生成）", []
    return "ok", f"辅助库校验正常（{', '.join(checked)}）", []


async def _check_embedded_ollama_binary() -> Tuple[str, str, List[Dict[str, Any]]]:
    """3.0 L0：校验内置本地推理程序（ollama.exe）完整性，杜绝打包漏带。"""
    import sys

    candidates: List[Path] = [
        Path(__file__).resolve().parents[2] / "bin" / "ollama.exe",
    ]
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend([
            exe_dir / "bin" / "ollama.exe",
            exe_dir.parent / "backend" / "bin" / "ollama.exe",
        ])
    found = next((c for c in candidates if c.is_file() and c.stat().st_size > 1024 * 1024), None)
    if found:
        size_mb = round(found.stat().st_size / (1024 * 1024), 1)
        return "ok", f"内置本地推理程序在位（{size_mb} MB）", []

    # 区分“未配置本地模型（纯云端，缺失可接受）”与“在用本地模型（缺失为 error）”：
    # 意图判定与 _check_local_engine 同真源（选中/启用/功能路由/已下载任一成立即算在用）。
    has_local_model = False
    try:
        from app.core.llm_helper import load_model_config
        from app.core.ollama_manager import get_manager
        from app.services.health_state import count_downloaded_local_models, local_engine_intent

        cfg = load_model_config() or {}
        downloaded = await asyncio.to_thread(
            count_downloaded_local_models, getattr(get_manager(), "models_dir", "")
        )
        has_local_model = bool(local_engine_intent(cfg, downloaded)["wanted"])
    except Exception as exc:
        logger.debug("[HealthV3] 读取本地模型配置失败: %s", exc)

    if not has_local_model:
        return "ok", "未启用本地模型（云端正常）", []

    return "error", "已配置本地模型，但未检测到内置推理程序文件", [
        _make_issue(
            issue_id="embedded_ollama_missing",
            level="error",
            layer="L0",
            tier="L3",
            title="未检测到内置离线推理程序",
            detail="已启用本地模型配置，但软件目录中未找到内置离线模型运行程序，一键启动本地模型将无法工作。",
            cause="安装包精简或杀毒软件误隔离了本地运行程序。",
            impact="离线本地模型无法启动，云端模型仍可正常使用。",
            goto="/ai/models",
            guide="请重新安装完整安装包或检查杀毒软件隔离区。",
        )
    ]


async def _check_sd_image_engine() -> Tuple[str, str, List[Dict[str, Any]]]:
    """3.0 L0：封面工坊本地生图服务二进制检查。"""
    try:
        from app.core.sd_server_runtime import find_sd_server_binary
        bin_path = find_sd_server_binary()
        if bin_path is not None:
            return "ok", f"本地生图服务程序在位（{bin_path.name}）", []
        return "warning", "未检测到本地生图服务程序（云端生图不受影响）", []
    except Exception as exc:
        logger.debug("[HealthV3] SD 生图引擎检查跳过: %s", exc)
        return "incomplete", "本地生图引擎状态暂未能读取", []


async def _check_dsh_kernel_templates() -> Tuple[str, str, List[Dict[str, Any]]]:
    """3.0 L0：检查智能体常驻内核配置模板是否完整。"""
    import sys

    repo_root = Path(__file__).resolve().parents[3]
    candidates = [
        repo_root / "dsh" / "lzh-plugin" / "profile-brain-full" / "cordis.patch.yml",
    ]
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend([
            exe_dir / "dsh" / "lzh-plugin" / "profile-brain-full" / "cordis.patch.yml",
            exe_dir / "_internal" / "dsh" / "lzh-plugin" / "profile-brain-full" / "cordis.patch.yml",
        ])
    if any(c.is_file() for c in candidates):
        return "ok", "梨白内核配置模板完整", []
    return "warning", "梨白内核配置模板缺失（已自动回落兼容模式）", []


async def _check_mcp_and_plugins() -> Tuple[str, str, List[Dict[str, Any]]]:
    """3.0 L1：汇总已配置的外部扩展服务（MCP）连接状态。"""
    try:
        from app.core.mcp_manager import mcp_manager
        servers = mcp_manager.list_servers() if hasattr(mcp_manager, "list_servers") else []
        if not servers:
            return "ok", "未配置外部扩展服务（按需添加）", []
        errored: List[str] = []
        evidence_parts: List[str] = []
        for s in servers:
            if isinstance(s, dict):
                name = str(s.get("name") or s.get("id") or "未命名服务")
                state = str(s.get("status") or s.get("state") or "").lower()
                last_err = str(s.get("last_error") or "").strip()
            else:
                name = str(getattr(s, "name", None) or getattr(s, "id", None) or "未命名服务")
                state = str(getattr(s, "state", None) or getattr(s, "status", None) or "").lower()
                last_err = str(getattr(s, "last_error", None) or "").strip()
            if state == "error" or last_err:
                errored.append(name)
                if last_err:
                    evidence_parts.append(f"{name}: {last_err[:80]}")
        if errored:
            return "warning", f"{len(errored)} 个外部扩展服务连接异常：{', '.join(errored[:3])}", [
                _make_issue(
                    issue_id="mcp_servers_error",
                    level="warning",
                    layer="L1",
                    tier="L3",
                    title="部分外部扩展服务连接异常",
                    detail=f"以下服务当前处于异常状态：{', '.join(errored[:5])}。",
                    cause="目标服务未启动、配置参数有误或网络不可达。",
                    impact="这些服务提供的扩展工具暂不可用，不影响核心写作功能。",
                    evidence="; ".join(evidence_parts[:3]),
                    goto="/settings/mcp",
                    guide="请前往扩展服务设置检查连接参数或重启对应服务。",
                )
            ]
        return "ok", f"已配置 {len(servers)} 个外部扩展服务，状态正常", []
    except Exception as exc:
        logger.debug("[HealthV3] MCP 状态检查跳过: %s", exc)
        return "incomplete", "外部扩展服务状态暂未能读取", []


async def _check_contracts_and_config_recovery() -> Tuple[str, str, List[Dict[str, Any]]]:
    """打包漏带批3 L0：产品合同在位 + 配置损坏回默认明示（D-01/D-16）。

    合同缺失 = 安装包漏带或文件被删，AI 身份/人格/网文认知整块没进模型，
    必须报 error 不许静默；配置损坏已回默认的，报 warning 并给出备份位置。
    """
    issues: List[Dict[str, Any]] = []
    status = "ok"
    summary_parts: List[str] = []

    from app.core.contracts import contracts_dir, missing_contract_files
    from app.core.paths import config_recovery_events
    from app.core.workbench_contract import default_contract_path

    missing = missing_contract_files()
    if not default_contract_path().is_file():
        missing = [*missing, "config/contracts/assistant_contract.default.md"]
    if missing:
        status = "error"
        summary_parts.append(f"产品合同缺失 {len(missing)} 份")
        issues.append(_make_issue(
            issue_id="contracts_missing",
            level="error",
            layer="L0",
            tier="L3",
            title="产品合同文件缺失",
            detail=("以下合同文件不存在或为空：" + "、".join(missing)
                    + "。AI 的身份边界、人格底色与网文认知没有注入，"
                      "对话质量会明显退化。"),
            cause="安装包打包时漏带合同目录，或安装目录内文件被删除/被杀毒软件隔离。",
            impact="AI 身份与创作准则整块缺失，熔炼与对话判断尺子失效。",
            evidence=f"合同目录：{contracts_dir()}",
            guide="请重新安装最新版梨白；若重装后仍缺失，把本页截图反馈给开发者。",
        ))
    else:
        summary_parts.append("产品合同完整")

    recoveries = config_recovery_events()
    if recoveries:
        if status == "ok":
            status = "warning"
        summary_parts.append(f"{len(recoveries)} 份配置损坏已回退默认")
        for event in recoveries[:5]:
            backup = event.get("backup")
            issues.append(_make_issue(
                issue_id="config_corrupt_recovered",
                level="warning",
                layer="L0",
                tier="L3",
                title="配置文件损坏，已回退默认设置",
                detail=(f"{event.get('path')} 内容损坏，软件已改用默认设置继续运行，"
                        "你之前的这部分配置暂时没有生效。"),
                cause="配置文件写入中断、磁盘异常或被外部程序改坏。",
                impact="对应设置回到默认值，需要重新配置一次。",
                evidence=(f"原文件已备份到：{backup}" if backup
                          else "原文件备份失败"),
                guide=("重新配置后即可正常使用；如需找回旧配置，"
                       "可把备份文件发给开发者协助恢复。"),
            ))
    return status, "；".join(summary_parts), issues


async def run_health_diagnostics_v2(mode: str = "fast") -> Dict[str, Any]:
    """执行健康诊断（2.0 + 3.0 第一批全角落核心探针）：mode='fast' 跑 L0；mode='deep' 并发跑 L0 + L1。"""
    normalized_mode = "deep" if str(mode or "").strip().lower() == "deep" else "fast"
    tasks = [
        _run_probe("startup_routes_canary", "启动与功能路由金丝雀", "L0", _check_startup_routes_canary, 2.0),
        _run_probe("data_dir_writable", "数据目录写权限", "L0", _check_data_dir_writable, 2.0),
        _run_probe("core_database", "核心作品库完整性", "L0", _check_core_database, 3.0),
        _run_probe("secondary_databases", "辅助业务库完整性", "L0", _check_secondary_databases, 2.5),
        _run_probe("fts_consistency", "全文搜索索引一致性", "L0", _check_fts_consistency, 2.5),
        _run_probe("disk_space", "磁盘剩余空间", "L0", _check_disk_space, 2.0),
        _run_probe("model_default_and_mapping", "默认模型与功能路由", "L0", _check_model_default_and_mapping, 2.5),
        _run_probe("provider_ledger_consistency", "模型提供商账本一致性", "L0", _check_provider_ledger_consistency, 2.5),
        _run_probe("cache_service", "本地缓存状态", "L0", _check_cache_service, 2.0),
        _run_probe("local_engine", "本地模型运行状态", "L0", _check_local_engine, 2.5),
        _run_probe("embedded_ollama_binary", "内置离线推理程序", "L0", _check_embedded_ollama_binary, 2.0),
        _run_probe("sd_image_engine", "封面本地生图引擎", "L0", _check_sd_image_engine, 2.0),
        _run_probe("dsh_kernel_templates", "梨白内核模板", "L0", _check_dsh_kernel_templates, 2.0),
        _run_probe("contracts_and_config", "产品合同与配置完整性", "L0", _check_contracts_and_config_recovery, 2.0),
    ]
    if normalized_mode == "deep":
        tasks.extend([
            _run_probe("key_pool_and_recent_errors", "云端密钥池与近期调用", "L1", _check_key_pool_and_recent_errors, 4.0),
            _run_probe("backup_integrity", "本地备份完整性", "L1", _check_backup_integrity, 4.0),
            _run_probe("update_service", "在线更新通道", "L1", _check_update_service, 5.0),
            _run_probe("skill_library", "创作技能库体检", "L1", _check_skill_library, 4.5),
            _run_probe("mcp_and_plugins", "外部扩展服务状态", "L1", _check_mcp_and_plugins, 3.5),
        ])

    results = await asyncio.gather(*tasks)
    checks: List[Dict[str, Any]] = []
    issues: List[Dict[str, Any]] = []
    summary = {"ok": 0, "warning": 0, "error": 0, "incomplete": 0}

    for check_rec, check_issues in results:
        checks.append(check_rec)
        st = check_rec.get("status", "incomplete")
        if st in summary:
            summary[st] += 1
        else:
            summary["incomplete"] += 1
        issues.extend(check_issues)

    # 顶部计数与问题列表同源：issue_counts 按问题条目计，信息级（ok）不进「发现的问题」；
    # summary 是逐项检查的四态计数（明细用），个别 warning 检查若无对应问题条目不算问题。
    issue_counts = {"error": 0, "warning": 0, "incomplete": 0}
    for issue in issues:
        lvl = issue.get("level")
        if lvl in issue_counts:
            issue_counts[lvl] += 1
    healthy = len(issues) == 0
    return {
        "success": True,
        "mode": normalized_mode,
        "healthy": healthy,
        "checked_at": datetime.now().isoformat(),
        "summary": summary,
        "issue_counts": issue_counts,
        "checks": checks,
        "issues": issues,
    }


# ==================== 新增 L1 安全自愈处理器 ====================

async def repair_wal_checkpoint() -> Dict[str, Any]:
    if not DATABASE_PATH.exists():
        return {"success": False, "message": "核心作品库尚未初始化"}
    async with aiosqlite.connect(str(DATABASE_PATH), timeout=5.0) as db:
        await db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        await db.commit()
    return {"success": True, "message": "已完成作品库写入日志合并并释放空间"}


async def repair_fix_dangling_model_refs() -> Dict[str, Any]:
    from app.core.llm_helper import load_model_config, save_model_config, model_config_file

    cfg_path = model_config_file()
    if cfg_path.is_file():
        bak = cfg_path.with_name(f"{cfg_path.name}.bak-health-{int(time.time())}")
        shutil.copy2(cfg_path, bak)

    cfg = load_model_config()
    models = [m for m in (cfg.get("models") or []) if isinstance(m, dict) and m.get("id")]
    id_map = {str(m["id"]): m for m in models}
    enabled_models = [m for m in models if m.get("enabled") is not False]
    changed = False

    default_id = str(cfg.get("defaultModelId") or "").strip()
    if not default_id or default_id not in id_map or id_map[default_id].get("enabled") is False:
        if enabled_models:
            cfg["defaultModelId"] = str(enabled_models[0]["id"])
            cfg["activeModelId"] = str(enabled_models[0]["id"])
            changed = True
        elif default_id and default_id not in id_map:
            cfg["defaultModelId"] = ""
            cfg["activeModelId"] = ""
            changed = True

    mapping = cfg.get("featureModelMapping")
    if isinstance(mapping, dict):
        cleaned = {k: v for k, v in mapping.items() if not (isinstance(v, str) and v.strip() and v.strip() not in id_map)}
        if len(cleaned) != len(mapping):
            cfg["featureModelMapping"] = cleaned
            changed = True

    if changed:
        try:
            save_model_config(cfg, allow_shrink=True)
        except Exception as exc:
            logger.error("[HealthV2] 修复模型指向落盘失败: %s", exc)
            return {"success": False, "message": "保存模型配置失败，请检查磁盘空间或权限"}
    return {"success": True, "message": "已自动清理失效的模型指向并保存配置备份"}


async def repair_prune_empty_providers() -> Dict[str, Any]:
    from app.core.llm_helper import load_model_config, save_model_config, model_config_file
    from app.core import model_provider_store as mps

    cfg_path = model_config_file()
    if cfg_path.is_file():
        bak = cfg_path.with_name(f"{cfg_path.name}.bak-health-{int(time.time())}")
        shutil.copy2(cfg_path, bak)

    cfg = load_model_config()
    models = [m for m in (cfg.get("models") or []) if isinstance(m, dict)]
    model_pids = _referenced_provider_ids(models)
    local_family = {"ollama", "local", "local-engine", "llama_server", "strata"}

    raw_providers = cfg.get(mps.PROVIDERS_KEY)
    removed = 0
    if isinstance(raw_providers, list):
        kept = []
        for p in raw_providers:
            if not isinstance(p, dict):
                continue
            pid = str(p.get("id") or "").strip()
            pname = str(p.get("name") or "").strip()
            keys = p.get("apiKeys") or []
            has_key = any(isinstance(k, dict) and (k.get("key") or k.get("encryptedKey") or k.get("maskedKey")) for k in keys)
            is_ref = pid.lower() in model_pids or (pname != "" and pname.lower() in model_pids)
            if pid and pid.lower() not in local_family and not has_key and not is_ref:
                removed += 1
                continue
            kept.append(p)
        cfg[mps.PROVIDERS_KEY] = kept

    if removed > 0:
        try:
            save_model_config(cfg, allow_shrink=True)
        except Exception as exc:
            logger.error("[HealthV2] 清理空壳提供商落盘失败: %s", exc)
            return {"success": False, "message": "保存提供商配置失败，请检查磁盘空间或权限"}
    return {"success": True, "message": f"已清理 {removed} 家无模型、无密钥的空壳提供商（已自动备份原配置）"}


async def repair_reset_cooled_keys() -> Dict[str, Any]:
    from app.core.key_rotator import get_key_pool_manager

    mgr = get_key_pool_manager()
    mgr.invalidate()
    return {"success": True, "message": "已重置全部密钥池冷却状态，下次调用将重新尝试"}


async def repair_trigger_backup() -> Dict[str, Any]:
    from app.services.backup_health_service import BackupHealthService

    res = await asyncio.to_thread(lambda: BackupHealthService.trigger_backup(light=True))
    if res and res.get("success"):
        return {"success": True, "message": "已成功创建新的本地安全备份"}
    return {"success": False, "message": str((res or {}).get("message") or "创建备份失败，请稍后重试")}


V2_REPAIR_HANDLERS: Dict[str, Callable[[], Awaitable[Dict[str, Any]]]] = {
    "wal_checkpoint": repair_wal_checkpoint,
    "fix_dangling_model_refs": repair_fix_dangling_model_refs,
    "prune_empty_providers": repair_prune_empty_providers,
    "reset_cooled_keys": repair_reset_cooled_keys,
    "trigger_backup": repair_trigger_backup,
}

# 修复动作 → (复核探针ID, 探针函数, 需确认已消除的目标问题ID集合)
# 按目标问题是否消失精准复核，避免因同组其他历史警告导致假阴性
REPAIR_VERIFY_CHECK: Dict[str, Tuple[str, Callable[[], Awaitable[Tuple[str, str, List[Dict[str, Any]]]]], set[str]]] = {
    "wal_checkpoint": ("core_database", _check_core_database, {"db_wal_bloated"}),
    "init_db": ("core_database", _check_core_database, {"app_db_missing", "db_tables_missing"}),
    "rebuild_fts": ("fts_consistency", _check_fts_consistency, {"fts_index_empty", "fts_index_drift"}),
    "cleanup_cache": ("disk_space", _check_disk_space, {"disk_low"}),
    "fix_dangling_model_refs": ("model_default_and_mapping", _check_model_default_and_mapping, {"default_model_dangling", "default_model_disabled", "feature_mapping_dangling"}),
    "prune_empty_providers": ("provider_ledger_consistency", _check_provider_ledger_consistency, {"provider_empty_shells"}),
    "reset_cooled_keys": ("key_pool_and_recent_errors", _check_key_pool_and_recent_errors, {"key_pool_all_cooled"}),
    "start_ollama": ("local_engine", _check_local_engine, {"ollama_down"}),
    "start_redis": ("cache_service", _check_cache_service, {"redis_down"}),
    "trigger_backup": ("backup_integrity", _check_backup_integrity, {"backup_missing", "backup_corrupt", "backup_unverifiable"}),
}
