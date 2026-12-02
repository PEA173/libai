"""
创作方法论引擎 P6 — 事件驱动触发器（系统自动路径）

定位：创作事件（章节保存）→ 0 token Guard 信号 → 满足条件才调**既有** methodology service。
它是薄编排层，只做四件事：
    1. 读现有 Guard（conflict_delta）信号
    2. 判定是否值得触发、路由到哪个方法（P6-B 维度路由）
    3. 以 origin=system_auto 调用现有 methodology service
    4. 全程异常隔离——LLM 超时/限流绝不影响章节保存

它**不是**第二套分析系统：
- 不写新 LLM prompt（复用各 service 的 instructions）
- 不复制解析/落库/升级链逻辑
- 不经过 Agent tool registry（系统行为，与 Agent WRITE 路径彻底分离）
- 成本幂等由各 service 层的 input_fingerprint 保证（同一次创作状态只消耗一次 LLM）

P6-A：矛盾分析（≥2 维推进信号）。
P6-B：维度路由扩展——矛盾未触发时，恰好 1 维变化按维度派给
      认知轨迹 / 立场画像 / 社会切片；**每次保存事件最多 1 次 LLM**（预算上限）。
"""

import logging
from typing import Any, Dict

from app.services.guards.conflict_delta_guard import run_conflict_delta_check
from app.services.methodology._shared import sha16
from app.services.methodology.cognition_event_service import detect_cognition_events
from app.services.methodology.contradiction_service import analyze_contradiction_text
from app.services.methodology.cognition_service import analyze_cognition
from app.services.methodology.social_strata_service import analyze_strata
from app.services.methodology.stakeholder_service import analyze_stakeholder

logger = logging.getLogger(__name__)

# 同一 fingerprint 的自动分析在途去重：自动保存 4s 一次，同内容连续保存时
# 第一个任务还没写完库、第二个任务查库可能查不到——用进程内集合挡住并发重复
_INFLIGHT: set = set()

# 社会切片触发的第二道门（P6-B）：power/conflict_shape 词表含大量个人战力词
# （突破至/晋升为），纯个人升级不该触发「社会结构」分析——文本需出现组织/群体词
_ORG_LEXICON = (
    "商会", "商行", "衙门", "官府", "帮派", "帮会", "家族", "宗门", "门派", "朝廷",
    "工会", "公会", "行会", "教派", "教会", "皇朝", "王朝", "王国", "钱庄", "镖局",
    "山寨", "部落", "氏族", "军营", "舰队", "船队", "议会", "学院", "书院", "组织",
)


def evaluate_conflict_signal(text: str, chapter_no: int = 1) -> Dict[str, Any]:
    """
    0 token 判定：本章矛盾推进信号是否值得触发深度分析。

    触发条件（与外部评审 P6-A 一致）：
    - conflict_delta status == pass（≥2 维推进信号，0 token 启发式）
    - 文本长度足以让启发式判定可靠（guard 内部 <200 字会返回 warning）

    Returns:
        {"should_trigger": bool, "status": str, "changed_dimensions": [...],
         "verdict": str, "reason": str}
    """
    guard_result = run_conflict_delta_check(text, chapter_no)
    metrics = guard_result.get("metrics") or {}
    changed = list(metrics.get("changed_dimensions") or [])
    status = guard_result.get("status", "")
    should = status == "pass" and len(changed) >= 2
    return {
        "should_trigger": should,
        "status": status,
        "changed_dimensions": changed,
        "verdict": metrics.get("verdict", ""),
        "reason": guard_result.get("summary", ""),
    }


async def _run_auto_analysis(
    label: str, fingerprint: str, service_coro, novel_id: str, project_id: str,
    text: str, chapter_no: int,
) -> Dict[str, Any]:
    """
    系统自动路径公共骨架：在途去重 + 调 service(origin=system_auto) + 异常隔离。
    service_coro 为零参协程（由调用方绑定好全部参数）。
    """
    try:
        if fingerprint in _INFLIGHT:
            logger.info("[MethodologyTrigger] 同一创作状态的分析在途，跳过并发触发")
            return {"triggered": False, "reason": "in-flight", "llm_calls": 0}

        _INFLIGHT.add(fingerprint)
        try:
            result = await service_coro
            return {
                "triggered": not result.get("skipped", False),
                "skipped": result.get("skipped", False),
                "fingerprint": result.get("fingerprint"),
                "llm_calls": 0 if result.get("skipped") else 1,
            }
        finally:
            _INFLIGHT.discard(fingerprint)
    except Exception as e:  # noqa: BLE001 — 系统自动路径必须吞掉一切异常保护保存流程
        logger.warning(
            "[MethodologyTrigger] 自动%s失败（不影响章节保存）: %s", label, e
        )
        if fingerprint:
            _INFLIGHT.discard(fingerprint)
        return {"triggered": False, "reason": f"error: {e}", "llm_calls": 0}


def _inflight_fp(methodology_type: str, scope_ref: str, text: str) -> str:
    """进程内在途去重指纹（与 service 层 fingerprint 同构，仅用于并发窗口去重）"""
    return f"{methodology_type}|chapter|{scope_ref}|{sha16((text or '').strip())}"


async def auto_analyze_contradiction(
    novel_id: str, project_id: str, text: str, chapter_no: int
) -> Dict[str, Any]:
    """
    系统自动路径：以 origin=system_auto 执行矛盾分析（P6-A）。

    - fingerprint 命中（service 层 SKIP 或在途去重）直接返回，0 LLM
    - 任何异常只记 warning，绝不向上抛（章节保存必须不受影响）
    """
    scope_ref = str(chapter_no or 1)
    return await _run_auto_analysis(
        "矛盾分析", _inflight_fp("contradiction", scope_ref, text),
        analyze_contradiction_text(
            context_text=text,
            scope="chapter",
            scope_ref=scope_ref,
            novel_id=str(novel_id or ""),
            project_id=str(project_id or ""),
            chapter_from=chapter_no or None,
            chapter_to=chapter_no or None,
            persist=True,
            origin="system_auto",
        ),
        str(novel_id or ""), str(project_id or ""), text, chapter_no,
    )


async def auto_analyze_cognition(
    novel_id: str, project_id: str, text: str, chapter_no: int
) -> Dict[str, Any]:
    """系统自动路径（P6-B）：cognition 维变化 → 认知轨迹分析"""
    scope_ref = str(chapter_no or 1)
    return await _run_auto_analysis(
        "认知轨迹分析", _inflight_fp("cognition", scope_ref, text),
        analyze_cognition(
            context_text=text,
            novel_id=str(novel_id or ""),
            project_id=str(project_id or ""),
            persist=True,
            origin="system_auto",
            scope_ref=scope_ref,
        ),
        str(novel_id or ""), str(project_id or ""), text, chapter_no,
    )


async def auto_analyze_stakeholder(
    novel_id: str, project_id: str, text: str, chapter_no: int
) -> Dict[str, Any]:
    """系统自动路径（P6-B）：relation 维变化 → 立场画像分析"""
    scope_ref = str(chapter_no or 1)
    return await _run_auto_analysis(
        "立场画像分析", _inflight_fp("stakeholder", scope_ref, text),
        analyze_stakeholder(
            context_text=text,
            novel_id=str(novel_id or ""),
            project_id=str(project_id or ""),
            updated_chapter=chapter_no or None,
            persist=True,
            origin="system_auto",
            scope_ref=scope_ref,
        ),
        str(novel_id or ""), str(project_id or ""), text, chapter_no,
    )


async def auto_analyze_strata(
    novel_id: str, project_id: str, text: str, chapter_no: int
) -> Dict[str, Any]:
    """系统自动路径（P6-B）：power/conflict_shape 维变化且出现组织词 → 社会切片分析"""
    scope_ref = str(chapter_no or 1)
    return await _run_auto_analysis(
        "社会切片分析", _inflight_fp("strata", scope_ref, text),
        analyze_strata(
            context_text=text,
            novel_id=str(novel_id or ""),
            project_id=str(project_id or ""),
            persist=True,
            origin="system_auto",
            scope_ref=scope_ref,
        ),
        str(novel_id or ""), str(project_id or ""), text, chapter_no,
    )


async def auto_detect_cognition_events(
    novel_id: str, project_id: str, text: str, chapter_no: int
) -> Dict[str, Any]:
    """系统自动路径（P6-E）：认知事件候选检测（只产候选不写轨迹，用户确认后入轨迹）"""
    scope_ref = str(chapter_no or 1)
    return await _run_auto_analysis(
        "认知事件检测", _inflight_fp("cog_event", scope_ref, text),
        detect_cognition_events(
            context_text=text,
            novel_id=str(novel_id or ""),
            project_id=str(project_id or ""),
            chapter_no=chapter_no,
            origin="system_auto",
            scope_ref=scope_ref,
        ),
        str(novel_id or ""), str(project_id or ""), text, chapter_no,
    )


async def auto_analyze_chapter_methodology(
    novel_id: str, project_id: str, text: str, chapter_no: int
) -> Dict[str, Any]:
    """
    P6-B 统一路由 + P6-E 认知事件检测（每次保存事件**至多消耗 1 次 LLM**）：

    - ≥2 维推进信号（guard pass）→ 矛盾分析（P6-A，优先级最高）
    - 恰好 1 维变化（guard warning）→ 按维度路由：
        cognition                     → 认知轨迹（人物成长是长篇核心痛点，词表特异性高）
        relation                      → 立场画像（结盟/决裂/背叛=立场事件）
        power/conflict_shape + 组织词 → 社会切片（组织词门挡纯个人战力变化）
    - 以上路由**未消耗 LLM** 时 → P6-E 认知事件候选检测（GPT 校准 7.1：
      「信条→行动→现实反馈」却未形成认知事件的闭环缺口；只产候选不写轨迹，
      内部 0 token 预检：文本命中已建模角色名才调 LLM，四要素证据链不齐不产候选）
    - 0 维空转 / 文本过短 → 候选检测内部预检兜底，仍 0 LLM
    """
    signal = evaluate_conflict_signal(text, chapter_no)
    if signal["should_trigger"]:
        return {"method": "contradiction", **await auto_analyze_contradiction(
            novel_id, project_id, text, chapter_no
        )}

    changed = list(signal.get("changed_dimensions") or [])
    if len(changed) == 1:
        dim = changed[0]
        if dim == "cognition":
            return {"method": "cognition", **await auto_analyze_cognition(
                novel_id, project_id, text, chapter_no
            )}
        if dim == "relation":
            return {"method": "stakeholder", **await auto_analyze_stakeholder(
                novel_id, project_id, text, chapter_no
            )}
        if dim in ("power", "conflict_shape") and any(w in (text or "") for w in _ORG_LEXICON):
            return {"method": "strata", **await auto_analyze_strata(
                novel_id, project_id, text, chapter_no
            )}

    # P6-E：上述路由均未消耗 LLM（0 维/无匹配方法），候选检测使用本次预算
    return {"method": "cognition_event", **await auto_detect_cognition_events(
        novel_id, project_id, text, chapter_no
    )}


def schedule_auto_methodology_analysis(
    background_tasks, novel_id: str, project_id: str, text: str, chapter_no: int
) -> None:
    """
    章节保存端点的挂点（P6-B 统一入口）：把自动分析排入 FastAPI BackgroundTasks。

    - 保存响应不被 LLM 阻塞（I9/I10）
    - 信号判定与维度路由在 background task 内执行（0 token，微秒级）
    """
    background_tasks.add_task(
        auto_analyze_chapter_methodology,
        str(novel_id or ""), str(project_id or ""), text, chapter_no,
    )
