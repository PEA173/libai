# -*- coding: utf-8 -*-
"""Aris P5 · 成长中心 API（巩固 / 补全 / 成长评估）。

照 memory_center 风格：router 前缀 /ai/growth-center，同步逻辑走
asyncio.to_thread，模块懒导入。本文件只提供 router，**不注册
main.py**（集成由协调者做）。

缺口检测的作者档案/实体/伏笔 provider 属 P1/P2，未接线前接口如实
回 skipped；胶囊/记忆两类走 P0 默认 provider。回放运行接受录制
回复 {case_id: text}，真模型回放由协调者注入被测函数后另接。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from fastapi import APIRouter, Body

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ai/growth-center", tags=["成长中心"])


# ------------------------------------------------------------ 巩固
@router.post("/consolidation/run")
async def growth_consolidation_run(body: Optional[dict] = Body(None)):
    """手动触发一轮每日巩固（幂等），返回巩固报告。"""
    from app.core import memory_consolidation as cons

    trigger = str((body or {}).get("trigger") or "manual")
    report = await asyncio.to_thread(cons.run_daily_consolidation, trigger=trigger)
    return {"report": report}


@router.get("/consolidation/reports")
async def growth_consolidation_reports(limit: int = 20):
    from app.core import memory_consolidation as cons

    return {"reports": await asyncio.to_thread(cons.list_reports, limit=limit)}


@router.get("/consolidation/reports/{report_id}")
async def growth_consolidation_report(report_id: str):
    from app.core import memory_consolidation as cons

    report = await asyncio.to_thread(cons.get_report, report_id)
    return {"report": report}


@router.get("/consolidation/conflicts")
async def growth_consolidation_conflicts():
    """未裁决冲突建议（巩固只建议 supersede，等作者裁决）。"""
    from app.core import memory_consolidation as cons

    return {"conflicts": await asyncio.to_thread(cons.unresolved_conflicts)}


# ------------------------------------------------------------ 缺口与假设
@router.get("/gaps")
async def growth_gaps(question_limit: int = 3):
    """缺口清单 + 高价值问题（限量）。P1/P2 provider 未接线时明示 skipped。"""
    from app.core import memory_completion as comp

    result = await asyncio.to_thread(comp.detect_gaps)
    questions = comp.generate_questions(result["gaps"], limit=question_limit)
    return {**result, "questions": questions}


@router.post("/hypotheses/generate")
async def growth_hypotheses_generate():
    """按当前缺口生成补全假设（只有自带依据的缺口才生成，不编造）。"""
    from app.core import memory_completion as comp

    def _run():
        gaps = comp.detect_gaps()["gaps"]
        return comp.generate_hypotheses(gaps)

    return {"hypotheses": await asyncio.to_thread(_run)}


@router.get("/hypotheses")
async def growth_hypotheses(status: str = ""):
    from app.core import memory_completion as comp

    return {"hypotheses": await asyncio.to_thread(
        comp.list_hypotheses, status=status)}


@router.post("/hypotheses/{hypothesis_id}/accept")
async def growth_hypothesis_accept(hypothesis_id: str,
                                   body: Optional[dict] = Body(None)):
    """作者接受假设 → 转正式条目（确认前不作事实召回）。"""
    from app.core import growth_evaluation as growth
    from app.core import memory_completion as comp

    edited = str((body or {}).get("statement") or "")
    hyp = await asyncio.to_thread(
        comp.accept_hypothesis, hypothesis_id, edited_statement=edited)
    if hyp and hyp.get("status") == "accepted":
        await asyncio.to_thread(
            growth.record_growth_event, "hypothesis_accepted",
            scope_key=str(hyp.get("scope_key") or "global"),
            detail=hypothesis_id)
    return {"hypothesis": hyp}


@router.post("/hypotheses/{hypothesis_id}/reject")
async def growth_hypothesis_reject(hypothesis_id: str):
    from app.core import growth_evaluation as growth
    from app.core import memory_completion as comp

    hyp = await asyncio.to_thread(comp.reject_hypothesis, hypothesis_id)
    if hyp and hyp.get("status") == "rejected":
        await asyncio.to_thread(
            growth.record_growth_event, "hypothesis_rejected",
            scope_key=str(hyp.get("scope_key") or "global"),
            detail=hypothesis_id)
    return {"hypothesis": hyp}


# ------------------------------------------------------------ 指标 / 回放 / 报告
@router.get("/metrics")
async def growth_metrics():
    """验收指标；缺数据的指标 value=null 并注明暂无数据。"""
    from app.core import growth_evaluation as growth

    return {"metrics": await asyncio.to_thread(growth.compute_metrics)}


@router.get("/replay/cases")
async def growth_replay_cases():
    from app.core import growth_evaluation as growth

    return {"cases": growth.list_replay_cases()}


@router.post("/replay/run")
async def growth_replay_run(body: Optional[dict] = Body(None)):
    """对录制回复跑回放断言。body: {responses: {case_id: text}}。

    无 responses 时明示未运行（真模型回放需协调者注入被测函数）。
    """
    from app.core import growth_evaluation as growth

    responses = (body or {}).get("responses") or {}
    if not isinstance(responses, dict) or not responses:
        return {
            "replay": None,
            "note": "未运行：请提供 responses 录制回复，或由协调者注入被测函数跑真模型回放。",
            "cases": growth.list_replay_cases(),
        }
    replay = await asyncio.to_thread(
        growth.run_replay_on_responses,
        {str(k): str(v) for k, v in responses.items()})
    return {"replay": replay}


@router.post("/report/generate")
async def growth_report_generate(body: Optional[dict] = Body(None)):
    """生成每周成长报告（指标 + 版本变化摘要）并落表。"""
    from app.core import growth_evaluation as growth

    period = str((body or {}).get("period_label") or "")
    changes = (body or {}).get("version_changes") or None
    report = await asyncio.to_thread(
        growth.generate_weekly_growth_report,
        period_label=period, version_changes=changes)
    return {"report": report}


@router.get("/reports")
async def growth_reports(limit: int = 10):
    from app.core import growth_evaluation as growth

    return {"reports": await asyncio.to_thread(
        growth.list_growth_reports, limit=limit)}
