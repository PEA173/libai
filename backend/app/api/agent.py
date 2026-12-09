"""
V15.0 统一 Agent API 端点

提供:
  POST /api/agent/run         — 启动 Agent Loop (替代旧的 copilot_bridge)
  POST /api/agent/cancel      — 取消运行中的 Agent
  GET  /api/agent/status      — 获取 Agent 状态
  GET  /api/agent/kanban      — 获取看板状态
  POST /api/agent/kanban/task — 创建看板任务
  GET  /api/agent/capabilities — 获取页面能力列表
  GET  /api/agent/diagnose    — 运行看板诊断
  POST /api/agent/authorize   — 工具调用门禁（供 DSH 侧的工具代理回查，T-043）
  POST /api/agent/tools/{name} — 只读领域工具（门禁 → 工作区围栏 → 真库查询 → 审计，T-045A）
  POST /api/agent/tools/catalog — 检索可调用的注册表工具目录（P0-1 工具网关）
  POST /api/agent/tools/execute — 执行注册表工具（门禁 → 围栏 → 执行 → 审计，P0-1）
"""

import asyncio
import json
import logging
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, Optional, Tuple

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.core import ai_write_permission

logger = logging.getLogger(__name__)

agent_router = APIRouter()

# ============================================================
# 工具调用门禁（T-043）：DSH 侧每个工具 handler 先回查这里
#
# 红线：**tier 绝不来自请求参数**。请求只带 profile 名，profile→tier 的映射写死在本文件，
# 这样 DSH 侧无法通过改请求体把自己抬到更高档位。
# 语义：只有 EXECUTE 才算放行；需要确认（CONFIRM_*）在这里一律不放行——
# 因为 DSH 侧无法弹我们前端的确认框，宁可不做也不静默执行。
# ============================================================

# profile 名 → 档位。新增 profile 必须在这里登记，未登记一律拒绝（fail-closed）。
PROFILE_TIERS = {
    "lzh-assistant": "global",
    "lzh-incubate": "incubation",
    "lzh-creative": "creative",
}


# T-180：拒绝时给使用者/模型的那句话只能是**人话**。内部结论码（write_needs_approval /
# access_mode_denied / tier_denied …）、枚举名、表名、端点名、HTTP 状态码一律不拼进
# message —— 它们进 data 的结构化字段（code / reason_code / reason）与日志。
# 依据：AGENTS.md「界面文案纪律」与用户规矩「界面/给模型的话不回显内部错误码」。
DENY_NEEDS_CONFIRM_MESSAGE = "这一步需要你确认后才能执行"
DENY_BLOCKED_MESSAGE = "这一步没有通过检查，未执行"


def _deny(status: int, code: str, message: str, data: Optional[dict] = None) -> JSONResponse:
    return JSONResponse(status_code=status, content={
        "code": status, "success": False, "allowed": False,
        "message": message, "data": data or {},
    })


def _ai_write_permission_response(decision: Dict, payload_data: Dict) -> JSONResponse:
    """把「AI 写权限」裁决折成门禁端点的一致返回形状。

    拒绝也走 HTTP 200 + allowed:false（与既有门禁一致：调用方只看 allowed），
    message 只留人话，内部码与工单细节全在 data 里。
    """
    merged = dict(payload_data)
    merged.update(decision.get("data") or {})
    ticket = merged.get("ticket") or {}
    ticket_id = str(ticket.get("ticket_id") or "") if isinstance(ticket, dict) else ""
    verdict = str(decision.get("code") or "")
    content = {
        "code": 0,
        "success": bool(decision.get("allowed")),
        "allowed": bool(decision.get("allowed")),
        "message": str(decision.get("message") or ""),
        # ---- T-461：确认闭环的两个机器可判字段（加法式，老消费方忽略即可）----
        # verdict = 这一条裁决的结论码；ticket_id = 要等的那张确认单。
        # 内核（P-05）拿到 pending_approval + 工单号后回来等裁决，用户点「允许」
        # 就同一轮内继续执行；没有这两个字段就只能当成硬拒绝（老口径）。
        "verdict": verdict,
        "ticket_id": ticket_id,
        "await_ms": (ai_write_permission.approval_wait_ms()
                     if verdict == ai_write_permission.CODE_PENDING_APPROVAL else 0),
        "data": merged,
    }
    if not decision.get("allowed"):
        logger.warning(
            "[authorize] 写权限未放行 tool=%s mode=%s code=%s",
            merged.get("gated_tool") or merged.get("tool"),
            merged.get("permission_mode"), decision.get("code"),
        )
    return JSONResponse(status_code=200, content=content)



# 同一处理器的两个挂载路径：路由器以 prefix="/api" 挂载（main.py:1505），所以
# "/authorize" 的真身是 /api/authorize；T-043 文档与 DSH 插件按 /api/agent/authorize
# 调用，这里补一条同域别名，避免"文档写的地址根本不存在"（同一份实现，不是第二套逻辑）。
@agent_router.post("/authorize")
@agent_router.post("/agent/authorize")
async def authorize_tool_call(payload: dict):
    """工具调用门禁：返回 allowed 真/假 + 结构化原因。拒绝即调用方不得执行。"""
    from app.core.agent_runtime import AuthAction, Channel, authorize_tool
    from app.core.agent_tier import AgentTier

    tool = str(payload.get("tool") or "").strip()
    if not tool:
        return _deny(400, "missing_tool", "缺少 tool 参数")

    # T-175：来源标记。插件侧已去掉自调 authorize（避免双重授权/两次往返），
    # 5 条梨侧工具改由内核统一拦，这里用**内核工具名**发起 —— 判定前映射回领域工具名，
    # 保证档位 ceiling / 权限级 / 工作区围栏与 T-045A 逐位一致（同一张表、同一个函数）。
    source = str(payload.get("source") or "").strip()
    gated_tool = KERNEL_TOOL_ALIASES.get(tool) if source == "kernel" else None
    tool_for_gate = gated_tool or tool

    profile = str(payload.get("profile") or "lzh-assistant").strip()
    tier_name = PROFILE_TIERS.get(profile)
    if tier_name is None:
        # T-180：profile 名是内部标识 —— 只进 data 与日志，message 说人话
        logger.warning("[authorize] 未登记的 profile=%s，按拒绝处理", profile)
        return _deny(403, "unknown_profile", DENY_BLOCKED_MESSAGE,
                     {"profile": profile, "reason_code": "unknown_profile"})

    # T-174：档位用属性赋值而不是构造参数。tier= 关键字在 api/agent.py 里只允许
    # tier_for_entry(<入口键>) 这一种形态（T-013c 静态约束，防写死档位绕过开关）；
    # 本端点的档位来自**服务端写死的 profile→档位表** PROFILE_TIERS，同样不读请求体。
    ctx = SimpleNamespace(
        novel_id=payload.get("novel_id"),
        session_id=str(payload.get("session_id") or ""),
    )
    ctx.tier = AgentTier.parse(tier_name)
    try:
        gate_arguments = payload.get("arguments")
        result = await asyncio.to_thread(
            authorize_tool, tool_for_gate, ctx,
            channel=Channel.BLOCKING, registry=_gate_registry_view(),
            arguments=gate_arguments if isinstance(gate_arguments, dict) else {},
        )
    except Exception as exc:  # noqa: BLE001 - 门禁本身出错必须 fail-closed
        # T-180：异常原文只进日志与结构化字段（exception），不回显给使用者/模型
        logger.warning("[authorize] 门禁执行异常，按拒绝处理 tool=%s: %s", tool, exc)
        return _deny(500, "gate_error", DENY_BLOCKED_MESSAGE,
                     {"tool": tool, "tier": tier_name,
                      "reason_code": "gate_error", "exception": str(exc)})

    action_raw = getattr(result, "action", None)
    # str(AuthAction.CONFIRM_SSE) 在 3.12 得到 "AuthAction.CONFIRM_SSE"，取 .value 才是
    # "confirm_sse"；下面按它区分「需要确认」与「未通过检查」两句人话。
    action_name = str(getattr(action_raw, "value", action_raw or ""))
    allowed = action_raw is AuthAction.EXECUTE
    reason = getattr(result, "reason", "") or ""
    err = getattr(result, "error", None) or {}
    payload_data = {
        "tool": tool,
        "gated_tool": tool_for_gate,
        "source": source or "plugin",
        "profile": profile,
        "tier": tier_name,
        "action": str(getattr(result, "action", "")),
        "permission_level": getattr(result, "permission_level", ""),
    }
    # ---- T-332：AI 写权限三档（只读 / 需确认 / 免确认）------------------
    # 这一段是**写操作的唯一裁决点**，位置固定在 T-142 确认通道与常规拒绝分支之前：
    #   · 只读档：任何写操作一律拒绝 —— 连 T-142 的写面确认通道也不许走（不留临时放行后门）；
    #   · 需确认档：第一次裁决生成工单并拒（pending_approval），用户允许后模型重试 ⇒
    #     命中已批准工单（单次有效 + 过期作废）⇒ 放行；永久允许只按工具，没有"全部允许"；
    #   · 免确认档：直接放行，但每一次写操作都落审计（工具名 / 参数摘要 / 路径 / 结果）。
    # 档位只来自服务端 settings（每次现读），请求体里任何 "mode"/"permission" 字段都不采信。
    # T-142 的两个领域写工具（save_chapter_content / outline.update）在非只读档下仍走它们
    # 自己的**一次性凭据**通道：执行端点核销凭据那一关不能被我方放行绕过去。
    is_write_level = ai_write_permission.is_write_level(
        getattr(result, "permission_level", "")
    )
    if not err and is_write_level:
        mode_now = await ai_write_permission.get_mode()
        keep_t142 = (tool_for_gate in DOMAIN_WRITE_TOOLS
                     and mode_now != ai_write_permission.MODE_READ_ONLY)
        if not keep_t142:
            decision = await ai_write_permission.decide_write(
                tool=tool_for_gate,
                arguments=gate_arguments if isinstance(gate_arguments, dict) else {},
                profile=profile,
                session_id=str(payload.get("session_id") or ""),
                **{"tier": tier_name},
            )
            return _ai_write_permission_response(decision, payload_data)

    # T-142 写面确认通道（甲）：写工具在**门禁判过档位之后**才有资格弹确认框 ——
    # 只读档 / 档位 ceiling 的拒绝走下面的常规拒绝分支，绝不会因为"要不要确认"被绕过。
    # 只认显式声明 await_approval=true 的调用方（插件）：老调用方行为逐位不变，
    # 忘了声明就退化成既有的"需要确认 ⇒ 拒绝"（fail-closed）。
    if (not err and allowed is False and action_name.startswith("confirm")
            and payload.get("await_approval") is True
            and tool_for_gate in DOMAIN_WRITE_TOOLS):
        return await _authorize_write_with_approval(tool_for_gate, payload, result)

    if err:
        # T-180：err 里的技术原因（如「该工具属于更高档（创作（creative））…」）只进
        # data.reason 与日志；message 一律中性 —— 界面与模型不因此看到枚举名/表名。
        payload_data.update({
            "code": err.get("code"),
            "reason": err.get("message") or err.get("reason") or reason,
            "detail": err.get("data") or {},
        })
        logger.warning(
            "[authorize] 拒绝 tool=%s code=%s tier=%s reason=%s",
            tool, payload_data["code"], tier_name, payload_data["reason"],
        )
        return JSONResponse(status_code=200, content={
            "code": 0, "success": False, "allowed": False,
            "message": DENY_BLOCKED_MESSAGE,
            "data": payload_data,
        })
    if not allowed:
        # 内部结论码（write_needs_approval / permission_blocked / tier_denied …）
        # 进 data.reason_code 与日志，message 只留人话。
        payload_data["reason_code"] = reason or "not_allowed"
        payload_data["reason"] = (
            DENY_NEEDS_CONFIRM_MESSAGE
            if action_name.startswith("confirm")
            else DENY_BLOCKED_MESSAGE
        )
        logger.warning(
            "[authorize] 未放行 tool=%s action=%s reason_code=%s tier=%s profile=%s",
            tool, payload_data["action"], payload_data["reason_code"], tier_name, profile,
        )
        return JSONResponse(status_code=200, content={
            "code": 0, "success": False, "allowed": False,
            "message": payload_data["reason"],
            "data": payload_data,
        })
    payload_data["reason"] = reason or "放行"
    return JSONResponse(status_code=200, content={
        "code": 0, "success": True, "allowed": True,
        "message": "放行", "data": payload_data,
    })


# ============================================================
# T-045A：只读领域工具端点（DSH 插件真正调用的那一端）
# ------------------------------------------------------------
# 形状：POST /api/agent/tools/{tool_name}
#   请求体 = 门禁上下文 + 工具入参（同一层，字段名即入参名）：
#     { "profile": "lzh-assistant", "session_id": "s-1",
#       "novel_id": 1, "chapter_id": "3", "keyword": "梨", "limit": 20 }
# 执行顺序固定（不可交换）：
#   ① 工具名在册？未知 → 404 allowed:false（不进门禁、更不查询）
#   ② profile → 档位（映射写死在本文件）→ ③ authorize_tool 门禁
#   ④ 工作区两层围栏（作品范围）→ ⑤ 入参校验 → ⑥ 领域查询 → ⑦ 审计
# 红线：门禁不放行时领域查询**一次都不执行**（拒绝即零数据访问）；
#       本段只做只读查询，不注册也不调用任何写工具。
# ============================================================

# 单章正文返回上限：与既有「全文获取」同一量级口径（novel.get_novel_full_content
# 默认 max_chars=50000）。超长截断并在出参里明确标注 truncated=True。
_CHAPTER_READ_MAX_CHARS = 50000

# 大纲正文返回上限：与单章正文同一量级（口径对齐 _CHAPTER_READ_MAX_CHARS）。
# 大纲文件真身超长时按此截断，并在出参里标注 truncated / total_chars / max_chars。
_OUTLINE_READ_MAX_CHARS = 50000

# 「大纲目录」的相对锚点：OutlineManager 把作品目录落在 <DATA_DIR>/proseforge/<novel_id>。
# novel_id 来自请求，故读取前要确认解析结果没被 ../ 带出这个锚点（防路径穿越）。
_OUTLINE_PROJECT_ANCHOR = "proseforge"

# 请求体里属于「门禁上下文」而非工具入参的字段（不进入领域查询参数）。
# scope_novel_id（T-089）是"本次会话服务的项目"的显式声明：它由调用方（页面/插件）填，
# 不属于工具入参，服务端会先验它是不是本机作品，验不到就拒（不静默放宽成没有围栏）。
_DOMAIN_TOOL_CONTROL_KEYS = frozenset({"profile", "session_id", "trace_id", "scope_novel_id"})


def _deny_domain(status: int, code: str, message: str, data: Optional[dict] = None) -> JSONResponse:
    """领域工具的拒绝体：HTTP 状态照旧进 code（与 _deny 同构），可判定的机器码进 error_code。"""
    return JSONResponse(status_code=status, content={
        "code": status, "success": False, "allowed": False,
        "error_code": code, "message": message, "data": data or {},
    })


def _is_blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _coerce_int(value) -> int:
    """尽力转 int（novel_id 既可能是数字也可能是字符串），失败返回 0（= 未提供）。"""
    if isinstance(value, bool):
        return 0
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return 0


def _as_bounded_int(value, *, default: int, low: int, high: int) -> int:
    """取一个有界整数参数：缺省/非法 → default，越界 → 夹到 [low, high]。"""
    parsed = _coerce_int(value)
    if parsed <= 0:
        parsed = default
    return max(low, min(high, parsed))


def _keyword_hit(item: dict, keyword: str) -> bool:
    """作品级关键词过滤：标题 / 作者 / 题材 / 简介任一命中（大小写不敏感）。"""
    haystack = " ".join(
        str(item.get(key) or "") for key in ("title", "author", "genre", "description")
    ).lower()
    return keyword in haystack


async def _resolve_chapter_novel_id(chapter_id: str) -> str:
    """按 chapter_id 反查所属 novel_id（章节表主键）；查不到返回空串。

    仅做归属解析：既有的章节读取（novel.get_single_chapter）按 novel_id + chapter_id
    双键查询，故只带 chapter_id 的调用需要先补出 novel_id。
    T-098：实现下沉到 agent_runtime（进程内通路也要用它补归属，两处必须同一份）。
    """
    from app.core.agent_runtime import resolve_chapter_novel_id

    return await resolve_chapter_novel_id(chapter_id)


# ---------- 五个只读工具的领域查询（全部复用既有查询实现） ----------

async def _domain_novels_list(arguments: dict) -> dict:
    """novels.list：复用 novel.get_novel_list（GET /api/novel/list 的同一份查询）。"""
    from app.api.novel import get_novel_list

    envelope = await get_novel_list(None)
    novels = list(((envelope or {}).get("data") or {}).get("novels") or [])
    keyword = str(arguments.get("keyword") or "").strip().lower()
    if keyword:
        novels = [item for item in novels if _keyword_hit(item, keyword)]
    limit = _as_bounded_int(arguments.get("limit"), default=20, low=1, high=200)
    items = novels[:limit]
    return {"count": len(items), "items": items, "keyword": keyword}


def annotate_novels_scope(data: dict, scope: str) -> dict:
    """低档的 novels.list：返回**全书架元数据**，并如实标注本次围栏。

    T-089 曾把它收窄成"当前项目一条"，T-098 改回全书架：书架清单只有书名/作者/题材/
    字数/章节数这类元数据，不含任何正文——围栏要防的是"读别的作品的**内容**"，
    不是"知道用户有哪些书"。孵化第一步（还没有本书）就靠这份清单问"你要续写哪一本"，
    收窄成一条会让 AI 连书架都看不见。

    标注沿用 only_current（恒 False：清单本身没有收窄）+ note；有围栏时额外给出
    current_novel_id，让模型知道"当前项目"是哪一部（不必靠猜）。
    """
    annotated = dict(data)
    scope_info: Dict[str, object] = {
        "only_current": False,
        "note": "书架清单（仅元数据，不含正文）",
    }
    current = str(scope or "").strip()
    if current:
        scope_info["current_novel_id"] = current
    annotated["scope"] = scope_info
    return annotated


async def _domain_chapters_list(arguments: dict) -> dict:
    """chapters.list：复用 novel.get_chapter_list（章节元数据，不含正文）。"""
    from app.api.novel import get_chapter_list

    novel_id = str(arguments.get("novel_id") or "").strip()
    envelope = await get_chapter_list(novel_id)
    chapters = list(((envelope or {}).get("data") or {}).get("chapters") or [])
    offset = _as_bounded_int(arguments.get("offset"), default=0, low=0, high=1000000)
    limit = _as_bounded_int(arguments.get("limit"), default=200, low=1, high=500)
    items = chapters[offset:offset + limit]
    return {
        "count": len(items),
        "items": items,
        "novel_id": novel_id,
        "total": len(chapters),
        "offset": offset,
        "limit": limit,
    }


async def _domain_chapter_read(arguments: dict) -> dict:
    """chapter.read：复用 novel.get_single_chapter（含正文），按上限截断并标注。"""
    from fastapi import HTTPException

    from app.api.novel import get_single_chapter

    chapter_id = str(arguments.get("chapter_id") or "").strip()
    novel_id = str(arguments.get("novel_id") or "").strip()
    if not novel_id:
        novel_id = await _resolve_chapter_novel_id(chapter_id)

    max_chars = _as_bounded_int(
        arguments.get("max_chars"), default=_CHAPTER_READ_MAX_CHARS, low=1, high=200000
    )
    if not novel_id:
        return {"count": 0, "chapter": None, "found": False, "truncated": False,
                "total_chars": 0, "max_chars": max_chars}

    try:
        envelope = await get_single_chapter(novel_id, chapter_id)
    except HTTPException as exc:
        if exc.status_code == 404:
            return {"count": 0, "chapter": None, "found": False, "truncated": False,
                    "total_chars": 0, "max_chars": max_chars}
        raise

    # 只透出可信字段：novel.get_single_chapter 用 SELECT * 后按位取列（row[7]→created_at
    # / row[9]→summary），而 chapters 表里 content_hash 位于 created_at 之前 → 那两个键
    # 会拿到错列的值。本工具契约只有「标题 + 正文」，故按白名单重建，不带会撒谎的字段。
    raw = dict(((envelope or {}).get("data") or {}))
    chapter = {
        key: raw.get(key)
        for key in ("id", "novel_id", "title", "chapter_number", "word_count", "status")
    }
    chapter["content"] = str(raw.get("content") or "")
    full_content = chapter["content"]
    truncated = len(full_content) > max_chars
    chapter["content"] = full_content[:max_chars]
    chapter["truncated"] = truncated
    chapter["content_chars"] = len(chapter["content"])
    chapter["total_chars"] = len(full_content)
    chapter["max_chars"] = max_chars
    return {"count": 1, "chapter": chapter, "found": True, "truncated": truncated,
            "total_chars": len(full_content), "max_chars": max_chars}


def _outline_manager_for(novel_id: str):
    """构造 OutlineManager 并确认它的作品目录没被 novel_id 的 ../ 带出 proseforge 锚点。

    路径拼接一律由 OutlineManager 自己做（DATA_DIR 的唯一入口），这里只做**校验**：
    解析后必须落在 <DATA_DIR>/proseforge 之内，否则返回 None（一个文件都不读）。
    """
    from app.services.proseforge.outline import outline_manager as outline_manager_module

    manager = outline_manager_module.OutlineManager(novel_id)
    anchor = (outline_manager_module.DATA_DIR / _OUTLINE_PROJECT_ANCHOR).resolve()
    try:
        project_root = manager.project_root.resolve()
    except OSError as exc:  # 解析失败（非法字符等）同样按不合法处理
        logger.warning("[AgentTools] 大纲目录解析失败 novel_id=%r: %s", novel_id, exc)
        return None
    if project_root != anchor and anchor not in project_root.parents:
        logger.warning("[AgentTools] novel_id 越出大纲目录，拒绝读取: %r", novel_id)
        return None
    return manager


async def _domain_outline_current(arguments: dict) -> dict:
    """outline.current：读大纲**文件**真身（OutlineManager），不读 pf_outline_versions。

    裁定 A：大纲的唯一真相是文件 —— 创作工作台里写的每份大纲都落成
    <DATA_DIR>/proseforge/<novel_id>/workspace/<slot>/outlines/<id>.json，
    而 pf_outline_versions 全仓无写入者（读它 ⇒ AI 永远答「没找到大纲」）。

    契约形状沿用 T-045A（count + items[]），字段名保持不变，只把数据来源换成文件：
      · version_no 语义改为「该大纲文件的当前版本号 = 历史版本数 + 1」；
      · is_current 恒为 True（current_outline 取的就是 project.json 的 active_outline）；
      · outline 是该文件的正文载荷（title/content/tags/genre/style/…），正文按
        max_chars 截断并标注 truncated / total_chars / max_chars。
    文件里没有大纲 → count 0 + 明确说明，绝不编内容。
    """
    novel_id = str(arguments.get("novel_id") or "").strip()
    max_chars = _as_bounded_int(
        arguments.get("max_chars"), default=_OUTLINE_READ_MAX_CHARS, low=1, high=200000
    )
    empty = {
        "count": 0, "items": [], "novel_id": novel_id, "found": False,
        "truncated": False, "total_chars": 0, "max_chars": max_chars,
    }

    manager = _outline_manager_for(novel_id)
    if manager is None:
        return {**empty, "message": "novel_id 不合法：大纲目录解析越界，未读取任何文件"}

    data = await manager.current_outline()
    if not data:
        return {**empty, "message": "该作品还没有大纲"}

    content = str(data.get("content") or "")
    truncated = len(content) > max_chars
    versions = list(data.get("outline_versions") or [])
    title = str(data.get("title") or "")
    item = {
        "id": str(data.get("id") or ""),
        "novel_id": novel_id,
        "version_no": len(versions) + 1,
        "is_current": True,
        "created_at": data.get("created_at"),
        "updated_at": data.get("updated_at"),
        "title": title,
        "chapter_count": data.get("chapter_count", 0),
        "volume_count": data.get("volume_count", 1),
        "truncated": truncated,
        "total_chars": len(content),
        "max_chars": max_chars,
        "outline": {
            "title": title,
            "content": content[:max_chars],
            "tags": list(data.get("tags") or []),
            "genre": str(data.get("genre") or ""),
            "style": str(data.get("style") or ""),
            "chapter_count": data.get("chapter_count", 0),
            "volume_count": data.get("volume_count", 1),
        },
    }
    return {
        "count": 1, "items": [item], "novel_id": novel_id, "found": True,
        "truncated": truncated, "total_chars": len(content), "max_chars": max_chars,
    }


async def _domain_author_rules_current(arguments: dict) -> dict:
    """author_rules.current：作者规则全量（P1-7）。

    与内核 system 段同源（`author_rules` 一个模块），区别只在**篇幅**：
    system 段 ≤1200 字（每轮都要进提示），这里是完整明细（按需调用）。
    没有作品/没正文时如实给空，不编造任何一条定位。
    """
    from app.core import author_rules

    novel_id = str(arguments.get("novel_id") or "").strip()
    if not novel_id:
        return {"found": False, "novel_id": "", "block": "", "style": {}, "packs": [],
                "message": "没有指定作品，也没有可用的当前作品"}
    return author_rules.build_detail(novel_id)


async def _domain_characters_list(arguments: dict) -> dict:
    """characters.list：复用 domain_api.api_list_characters（统一人物读入口）。"""
    from app.api.domain_api import api_list_characters

    novel_id = str(arguments.get("novel_id") or "").strip()
    keyword = str(arguments.get("keyword") or "").strip()
    envelope = await api_list_characters(novel_id=novel_id, keyword=keyword)
    characters = list((envelope or {}).get("data") or [])
    return {"count": len(characters), "items": characters, "novel_id": novel_id}


async def _domain_session_ledger_query(arguments: dict) -> dict:
    """session_ledger.query：会话账本查询（P2-6 桥工具的领域端）。

    action=list：列最近的会话（只给元数据，不给 payload）；
    action=read：按 chat_session_id 读账本明细（limit 上限 200 条，防止一次拖爆上下文）。
    全部来自 P1-8 的 session_ledger.db —— 与会话账本页同源，不编造任何条目。
    """
    from app.core import session_ledger

    action = str(arguments.get("action") or "").strip().lower()
    if action == "read":
        chat = str(arguments.get("chat_session_id") or "").strip()
        if not chat:
            return {"action": "read", "found": False,
                    "message": "read 动作需要 chat_session_id（先用 action=list 拿到会话 id）"}
        limit = min(200, max(1, int(arguments.get("limit") or 100)))
        entries = session_ledger.read(chat, limit=limit)
        # 总字节预算（P2-6 收尾）：单条 payload 上限 64KB × 200 条理论上能拖爆模型上下文，
        # 这里按总大小截停——超出的条目直接不返回，只标注「还有 N 条未读」。
        budget = 512 * 1024
        kept, used = [], 0
        for entry in entries:
            cost = len(json.dumps(entry.get("event") or {}, ensure_ascii=False, default=str))
            if used + cost > budget and kept:
                entries_left = len(entries) - len(kept)
                return {"action": "read", "found": True, "chat_session_id": chat,
                        "count": len(kept), "entries": kept,
                        "truncated_by_budget": True,
                        "message": f"已达返回体量上限，还有约 {entries_left} 条未读；"
                                   f"请用更小的 limit 分页读，或按 entry_index 缩小范围"}
            kept.append(entry)
            used += cost
        return {"action": "read", "found": bool(entries), "chat_session_id": chat,
                "count": len(entries), "entries": entries}
    # 默认 list（显式给了别的 action 也落回 list，不报错——模型容错）
    limit = min(50, max(1, int(arguments.get("limit") or 20)))
    sessions = session_ledger.list_sessions(limit=limit)
    return {"action": "list", "count": len(sessions), "sessions": sessions}


async def _domain_git_worktree_list(arguments: dict) -> dict:
    """worktree.list：列出软件仓库的 git 工作树（P2-8 桥工具的领域端，只读）。

    只做**看**：AI 要建/用/删工作树，用内核原生 bash 跑 git worktree 子命令
    （full 档已启用，执行经 P-05 门禁裁决）。新建类不进写面是既有纪律
    （DOMAIN_WRITE_TOOLS：新建没有 pre-image，撤回不了）。
    """
    import subprocess

    def _run(*args: str) -> tuple[int, str]:
        proc = subprocess.run(
            ["git", *args], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=15,
            cwd=str(Path(__file__).resolve().parents[3]),
        )
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

    code, out = _run("rev-parse", "--show-toplevel")
    if code != 0:
        return {"found": False, "message": "这里不是一个 git 仓库，没有工作树可列"}
    repo_root = out.strip().replace("\\", "/")
    code2, raw = _run("worktree", "list", "--porcelain")
    if code2 != 0:
        return {"found": False, "repo_root": repo_root, "message": "git worktree list 失败（git 版本过旧或仓库损坏）"}
    items: list[dict] = []
    current: dict = {}
    for line in raw.splitlines():
        if line.startswith("worktree "):
            current = {"path": line[len("worktree "):].replace("\\", "/")}
        elif line.startswith("HEAD ") and current is not None:
            current["head"] = line[len("HEAD "):][:12]
        elif line.startswith("branch ") and current is not None:
            current["branch"] = line[len("branch refs/heads/"):].replace("\\", "/")
        elif line.startswith("detached") and current is not None:
            current["detached"] = True
        elif not line.strip() and current:
            current["is_main"] = current["path"].replace("\\", "/") == repo_root
            items.append(current)
            current = {}
    if current:
        current["is_main"] = current.get("path", "").replace("\\", "/") == repo_root
        items.append(current)
    return {"found": bool(items), "repo_root": repo_root, "count": len(items), "worktrees": items}


# 工具名 → 元数据 + 必填入参 + 领域查询。只读白名单：**增删工具必须改这张表**。
DOMAIN_READ_TOOLS: Dict[str, Dict] = {
    "novels.list": {
        "description": "列出书架上的作品（可选 keyword 过滤）",
        "required": (),
        "handler": _domain_novels_list,
    },
    "chapters.list": {
        "description": "列出指定作品的章节（不含正文）",
        "required": ("novel_id",),
        "handler": _domain_chapters_list,
    },
    "chapter.read": {
        "description": "读取单章标题与正文（超长按上限截断并标注 truncated）",
        "required": ("chapter_id",),
        "handler": _domain_chapter_read,
    },
    "outline.current": {
        "description": "读取指定作品的当前大纲（大纲文件真身，超长按上限截断并标注 truncated）",
        "required": ("novel_id",),
        "handler": _domain_outline_current,
    },
    "characters.list": {
        "description": "列出指定作品的人物",
        "required": ("novel_id",),
        "handler": _domain_characters_list,
    },
    # P1-7：作者规则全量（system 段只有 1200 字摘要，这里给完整禁用项）
    # `scope_key` 表示：调用方没显式给这个参数时，用本次会话的 scope_novel_id 补上 ——
    # 内核侧模型不一定知道当前作品 id，而"当前作品"本来就是会话事实（T-089）。
    "author_rules.current": {
        "description": "读取当前作品的作者规则：写作定位、正文统计出的节奏特征、命中的声纹包与禁用清单",
        "required": (),
        "scope_key": "novel_id",
        "handler": _domain_author_rules_current,
    },
    # P2-6：会话账本查询（AI 能查历史会话了）。只读：list 列最近会话（元数据），
    # read 按 chat_session_id 读明细（复用 session_ledger.read，payload 单条 64KB 上限已有）。
    "session_ledger.query": {
        "description": "查询会话账本：action=list 列最近的会话（id/条目数/起止时间），"
                       "action=read 按 chat_session_id 读某次会话的账本明细",
        "required": ("action",),
        "handler": _domain_session_ledger_query,
    },
    # P2-8：git 工作树列表（只读）。建/用/删工作树由 full 档的原生 bash 跑
    # git worktree 子命令（新建类不进写面是 DOMAIN_WRITE_TOOLS 的既有纪律）。
    "worktree.list": {
        "description": "列出软件仓库的 git 工作树（路径/分支/是否主工作树）；"
                       "建树与删树用 bash 跑 git worktree 命令",
        "required": (),
        "handler": _domain_git_worktree_list,
    },
}


class _GateRegistryView:
    """authorize_tool 需要的极小注册表视图（只读）：只实现 _registry。

    门禁的 access_mode / capability / 权限分级三层都按「工具名 → 元数据」查表，
    真实注册表里没有这 5 个领域工具名，因此这里把领域工具元数据叠加上去；
    其余工具仍走真实注册表，避免门禁只看得见领域工具（否则 /authorize 对其他
    工具一律判成「未登记」）。
    """

    def __init__(self, overlay: Dict[str, dict]):
        self._overlay = dict(overlay)
        self._cache: Optional[Dict[str, dict]] = None

    @property
    def _registry(self) -> Dict[str, dict]:
        if self._cache is None:
            merged: Dict[str, dict] = {}
            try:
                from app.core.agent_tool_registry import AgentToolRegistry

                for meta in AgentToolRegistry.get_all_tools_metadata():
                    name = meta.get("name")
                    if name:
                        merged[str(name)] = meta
            except Exception as exc:  # noqa: BLE001 - 读注册表失败不该让门禁失效
                logger.warning("[AgentTools] 读取工具注册表失败，门禁元数据仅含领域工具: %s", exc)
            # T-089：**只补缺不覆盖**。真实注册表是权限分级的唯一真源——注册表里
            # 有的键一律以注册表为准（将来某工具从 READ 改成 WRITE，域端点门禁必须
            # 立刻看到 WRITE）；overlay 只补注册表里根本没有的元数据，绝不反向覆盖。
            for name, meta in self._overlay.items():
                merged.setdefault(name, meta)
            self._cache = merged
        return self._cache


def _domain_tool_metadata() -> Dict[str, dict]:
    """领域工具 → 注册表同形元数据（本批全只读）。

    注意：这只是一层**补缺**用的兜底。T-045B-1 之后这 5 个工具已在
    AgentToolRegistry 里按 READ 登记，门禁读到的是注册表那份；这里的 READ 不会
    覆盖注册表（见 _GateRegistryView._registry 的 setdefault）。
    """
    return {
        name: {
            "name": name,
            "description": spec["description"],
            "permission_level": "READ",
            "parameters": {},
            "category": "narrative",
        }
        for name, spec in DOMAIN_READ_TOOLS.items()
    }


# ============================================================
# T-175：内核原生工具（DSH 的 17 个工具提供方）→ 权限等级
# ------------------------------------------------------------
# 为什么需要这张表：BLOCKING 通道对"注册表里没有的工具"一律 DENY
# （agent_runtime.authorize_tool → blocking_no_valid_permission_level）。
# 打完 P-05 补丁后，内核的原生工具（read / write / bash / web_search …）第一次
# 真的走到这里；没有这张表它们会全被判成"未登记"，内核会退化成一个没有工具的残废。
#
# 分级口径与 agent_tool_registry 的四级同义（**只补缺**，注册表里有的以注册表为准）：
#   READ  —— 只读、不改磁盘与进程状态
#   WRITE —— 会改磁盘/进程状态
# 注意 WRITE 在默认策略（mutation_gate_mode=always_ask）下会被判成"需人工确认"，
# 而内核侧无法弹确认框 ⇒ 拒绝。这是**收敛**而非回归：要让内核写文件/跑命令，用户把
# 权限档切到「自动执行档」（auto）。本表不新增任何豁免路径。
#
# 未登记的名字一律按未登记处理 = 拒绝（fail-closed）：MCP 动态工具名、第三方插件
# 注册的工具都走这条路 —— 要么登记并给出明确等级，要么就被拦下。
KERNEL_TOOL_METADATA: Dict[str, Dict] = {
    # ---- READ：只读、无副作用 ----
    "read": ("READ", "读取文件内容"),
    "read_image": ("READ", "读取图片"),
    "glob": ("READ", "按通配符找文件"),
    "grep": ("READ", "按正则搜索文件内容"),
    "web_search": ("READ", "联网搜索（只取回结果）"),
    "web_fetch": ("READ", "抓取网页内容（只取回正文）"),
    "todo_write": ("READ", "维护本次会话的待办清单"),
    "ask_user_question": ("READ", "向用户提问"),
    "list_agents": ("READ", "列出子代理"),
    "list_subagent_models": ("READ", "列出可用的子代理模型"),
    "job_output": ("READ", "读取后台作业输出"),
    "job_list": ("READ", "列出后台作业"),
    "get_goal": ("READ", "读取当前目标"),
    "skill": ("READ", "载入技能说明"),
    "load_workspace_dependencies": ("READ", "读取工作区依赖路径"),
    "working_directory": ("READ", "读取/切换工作目录（不写盘）"),
    "lsp": ("READ", "语言服务查询"),
    "present": ("READ", "呈现结果"),
    "cordis_inspect_list": ("READ", "只读查询插件树"),
    "cordis_inspect_query": ("READ", "只读查询插件"),
    "session_search": ("READ", "检索历史会话"),
    "session_event_search": ("READ", "检索历史会话事件"),
    "session_trace": ("READ", "读取会话轨迹"),
    "session_event_trace": ("READ", "读取会话事件轨迹"),
    "session_event_read": ("READ", "读取会话事件"),
    "list_mcp_resources": ("READ", "列出 MCP 资源"),
    "read_mcp_resource": ("READ", "读取 MCP 资源"),
    "schedule_list": ("READ", "列出定时任务"),
    "team_task_list": ("READ", "列出团队任务"),
    "team_task_get": ("READ", "读取团队任务"),
    "terminal_read": ("READ", "读取终端输出"),
    "terminal_list": ("READ", "列出终端"),
    # ---- READ：梨侧桥插件的工具网关元工具（P0-1）----
    # 它们不是内核原生工具，而是插件自己注册的「目录 / 执行」入口。内核门禁按 READ
    # 放行外壳；**内层工具的真实权限在 /agent/tools/execute 里再判一次**（写操作走
    # T-332 的工单/等待通道）。外壳名绝不能代替内层工具名做门禁裁决。
    "lzh_tools_search": ("READ", "检索梨侧领域工具目录"),
    "lzh_tools_call": ("READ", "调用梨侧领域工具（内层工具按真实权限裁决）"),
    # ---- WRITE：改磁盘 / 改进程状态 ----
    "write": ("WRITE", "写入文件"),
    "edit": ("WRITE", "修改文件"),
    "str_replace_editor": ("WRITE", "按片段替换修改文件"),
    "bash": ("WRITE", "执行 shell 命令"),
    "pwsh": ("WRITE", "执行 PowerShell 命令"),
    "terminal_open": ("WRITE", "打开终端"),
    "terminal_send": ("WRITE", "向终端发送输入"),
    "terminal_signal": ("WRITE", "向终端发送信号"),
    "terminal_close": ("WRITE", "关闭终端"),
    "job_kill": ("WRITE", "终止后台作业"),
    "create_goal": ("WRITE", "创建目标"),
    "update_goal": ("WRITE", "更新目标"),
    "schedule_create": ("WRITE", "创建定时任务"),
    "schedule_update": ("WRITE", "更新定时任务"),
    "schedule_delete": ("WRITE", "删除定时任务"),
    "create_worktree": ("WRITE", "创建代码工作树"),
    "ralph": ("WRITE", "起 Ralph 循环执行"),
    "workflow": ("WRITE", "运行工作流"),
    "subagent": ("WRITE", "派生并启动子代理"),
    "subagent_fork": ("WRITE", "派生并启动子代理（继承上下文）"),
    "send_message": ("WRITE", "向其它代理发消息（触发其行动）"),
    "interrupt_agent": ("WRITE", "中断其它代理"),
    "spawn_teammate": ("WRITE", "拉起团队成员"),
    "wait_agent": ("WRITE", "等待代理（阻塞会话推进）"),
    "team_task_create": ("WRITE", "创建团队任务"),
    "team_task_update": ("WRITE", "更新团队任务"),
}

# 内核工具名 → 领域工具名（T-175：插件**不再自调 authorize**，改由内核统一拦）。
# 这 5 条的档位 ceiling / 权限级 / 工作区围栏必须与 T-045A 期间逐位一致，
# 所以在这里映射回**领域工具名**再交给同一个 authorize_tool —— 不是第二套判定。
KERNEL_TOOL_ALIASES: Dict[str, str] = {
    "lzh_query_novels": "novels.list",
    "lzh_list_chapters": "chapters.list",
    "lzh_read_chapter": "chapter.read",
    "lzh_read_outline": "outline.current",
    "lzh_list_characters": "characters.list",
    # P1-7：作者规则全量（system 段只是 1200 字摘要）
    "lzh_rules": "author_rules.current",
}


def _kernel_tool_metadata() -> Dict[str, dict]:
    """内核原生工具 → 注册表同形元数据（category=kernel，便于审计里区分来源）。"""
    return {
        name: {
            "name": name,
            "description": description,
            "permission_level": level,
            "parameters": {},
            "category": "kernel",
        }
        for name, (level, description) in KERNEL_TOOL_METADATA.items()
    }


def _gate_registry_view() -> _GateRegistryView:
    # T-175：领域工具 + 内核原生工具一起补缺（见 KERNEL_TOOL_METADATA；仍是"只补缺不覆盖"）。
    overlay = _domain_tool_metadata()
    overlay.update(_kernel_tool_metadata())
    return _GateRegistryView(overlay)


# P0-1：内核原生工具已经由内核自己注册（todo_write / bash / read / web_search …）。
# 如果网关再把注册表里的同名工具列出来，模型会看到两个同名工具，很可能调用到
# 梨侧那份（例如注册表的 todo_write 写的是旧总线状态，不是本轮 DSH 会话的 todo），
# 于是 P0-7 的任务面板永远不更新。网关只暴露**内核没有**的工具，同名的一律
# 让模型直接用原生那份。todo_read 是旧总线的读接口，与 DSH 的 todos 投影不是同一份，
# 也一并隐藏，避免"看起来读到了、其实是另一本账"。
GATEWAY_SHADOWED_TOOLS = frozenset(KERNEL_TOOL_METADATA) | {"todo_read"}


async def _audit_domain_tool_call(*, tool_name: str, arguments: Dict, success: bool,
                                  error: Optional[str], session_id: str,
                                  novel_id: int, started_at: float,
                                  result: Optional[Dict] = None,
                                  permission_level: str = "READ") -> None:
    """领域工具调用的审计落库（放行与拒绝都记一条）。审计是旁路：失败只告警。

    permission_level 由**门禁裁决**传入（不是这里写死）：注册表把某工具改成 WRITE
    的那天，审计要跟着变，否则日志会替一条提权路径背书（T-089 缺口 B 同一类病）。
    """
    from app.core.agent_runtime import audit_tool_call

    try:
        await audit_tool_call(
            tool_name=tool_name,
            arguments=arguments,
            result=result,
            error=error,
            success=success,
            duration_ms=(time.time() - started_at) * 1000,
            session_id=session_id,
            novel_id=novel_id,
            permission_level=permission_level,
        )
    except Exception as exc:  # noqa: BLE001 - 审计写失败不得反噬主链路
        logger.warning("[AgentTools] 审计写入失败 tool=%s: %s", tool_name, exc)


def _gate_denial(verdict) -> Tuple[str, str, str]:
    """authorize_tool 结论 → (结构化 code, 人话原因, 内部原始原因)。

    T-180：第二项（message）只留人话；技术原文（内部码 / 枚举名 / 表名，例如
    write_needs_approval、「该工具属于更高档（创作（creative））」）放第三项，
    由调用方写进 data.reason 与日志 —— 信息不丢，只是不上屏幕。
    """
    error = getattr(verdict, "error", None) or {}
    code = str(error.get("code") or "").strip()
    reason = str(error.get("message") or error.get("reason") or "").strip()
    action_raw = getattr(verdict, "action", None)
    action_name = str(getattr(action_raw, "value", action_raw or ""))
    needs_confirm = action_name.startswith("confirm")
    raw = reason or str(getattr(verdict, "reason", "") or "").strip()
    message = DENY_NEEDS_CONFIRM_MESSAGE if needs_confirm else DENY_BLOCKED_MESSAGE
    if code:
        return code, message, raw
    return "not_allowed", message, raw


# ============================================================
# P0-1：工具网关（DSH ⇄ 梨侧 AgentToolRegistry）
# ------------------------------------------------------------
# 病：内核（DSH）只看得见插件声明的 11 个领域工具；注册表里另外一百多个工具
# （narrative / outline / character / world / mcp / skill / memory …）在 DSH 里
# **完全不可见** —— 模型不知道它们存在，自然也就谈不上「执行 → 观察 → 纠错」。
# 治：暴露两个元工具，让模型先查目录、再按名字调用：
#   · POST /api/agent/tools/catalog → 按关键词/类别/权限检索工具目录（只读）
#   · POST /api/agent/tools/execute → 按名字执行一个注册表工具
#
# 安全边界与既有领域工具端点同一套，不另开一条：
#   ① 两个入口都先经 /agent/authorize（profile → 档位的映射仍写死在本文件）；
#   ② execute 的门禁看**内层工具名与真实参数**，不看 lzh_tools_call 这个外壳名；
#   ③ 写 / 删 / 系统级工具走 T-332 同一套裁决：只读档拒绝；需确认档生成工单并
#      当场等用户裁决（等不到就按「没有执行」返回）；免确认档放行且落审计；
#   ④ 放行、拒绝、执行失败都落一条审计 —— 结果可解释不是靠模型自觉。
# ============================================================

# 元工具名：只属于插件外壳，注册表里不存在，也**不允许**被 gateway 递归调用。
GATEWAY_META_TOOLS = frozenset({"lzh_tools_search", "lzh_tools_call"})
GATEWAY_MAX_LIMIT = 50
# 单次结果上限：超出就转成 preview（保留 truncated 标记），避免把模型上下文撑爆。
GATEWAY_MAX_RESULT_CHARS = 120000
# 需确认档的等待预算（毫秒）：用户点了允许就同一轮继续；等不到就如实返回未执行。
GATEWAY_APPROVAL_WAIT_MS = 45000


def _json_response_body(response: JSONResponse) -> dict:
    """把同一进程内直接调用的端点返回值折回 dict（唯一门禁实现，不复制判定）。"""
    try:
        body = json.loads(response.body.decode("utf-8"))
        return body if isinstance(body, dict) else {}
    except (AttributeError, TypeError, ValueError):
        return {}


async def _gateway_authorize(*, tool: str, profile: str, session_id: str,
                             arguments: Optional[Dict] = None) -> dict:
    """调用**同一个** /agent/authorize 实现：外壳过 READ，内层工具按真实权限判。"""
    payload: Dict[str, object] = {
        "tool": tool, "profile": profile, "session_id": session_id, "source": "plugin",
    }
    # T-332 的写裁决要看见真实参数（落点/命令/参数指纹）；只读工具不需要。
    if isinstance(arguments, dict) and arguments:
        payload["arguments"] = arguments
    return _json_response_body(await authorize_tool_call(payload))


def _gateway_item(meta: dict) -> dict:
    return {
        "name": str(meta.get("name") or ""),
        "description": str(meta.get("description") or ""),
        "category": str(meta.get("category") or ""),
        "permission_level": str(meta.get("permission_level") or "READ").upper(),
        "parameters": meta.get("parameters") or {},
    }


def _gateway_match_rank(item: dict, query: str) -> tuple:
    """精确名 > 前缀 > 包含 > 其它；同级按名字排，保证目录顺序稳定可测。"""
    name = item["name"].lower()
    if query and name == query:
        rank = 0
    elif query and name.startswith(query):
        rank = 1
    elif query and query in name:
        rank = 2
    else:
        rank = 3
    return (rank, name)


def _gateway_clip_result(result):
    """结果过大时转 preview；失败结果必须保留 success/error（不能被截断吞掉）。"""
    try:
        text = json.dumps(result, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return {"success": False, "error": "结果无法序列化"}, True
    if len(text) <= GATEWAY_MAX_RESULT_CHARS:
        return result, False
    clipped: Dict[str, object] = {
        "truncated": True,
        "preview": text[:GATEWAY_MAX_RESULT_CHARS],
    }
    if isinstance(result, dict) and result.get("success") is False:
        clipped["success"] = False
        clipped["error"] = str(result.get("error") or "")[:2000]
    else:
        clipped["success"] = True
    return clipped, True


def _gateway_deny(message: str, *, tool: str, profile: str,
                  data: Optional[Dict] = None, verdict: str = "",
                  ticket_id: str = "") -> JSONResponse:
    merged = {"tool": tool, "profile": profile}
    merged.update(data or {})
    content = {
        "code": 0, "success": False, "allowed": False,
        "message": message or DENY_BLOCKED_MESSAGE,
        "data": merged,
    }
    if verdict:
        content["verdict"] = verdict
    if ticket_id:
        content["ticket_id"] = ticket_id
    return JSONResponse(status_code=200, content=content)


def _ensure_agent_tool_registry_ready() -> None:
    """兜底确保 AgentToolRegistry 已初始化（防止冷启动竞态或延迟路由异常导致目录为空）。"""
    try:
        from app.core.agent_tool_registry import initialize_v10_tools
        initialize_v10_tools()
    except Exception as _init_err:
        logger.warning("[Gateway] 兜底初始化 v10 工具失败: %s", _init_err)
    try:
        from app.core.mcp_tools import initialize_mcp_tools
        initialize_mcp_tools()
    except Exception as _mcp_err:
        logger.warning("[Gateway] 兜底初始化 MCP 工具失败: %s", _mcp_err)


@agent_router.post("/agent/schedule/due")
async def claim_due_schedule(payload: Optional[dict] = None):
    """前端通知中心轮询到期提醒；领取是原子的，重复轮询不会重复通知。"""
    body = payload if isinstance(payload, dict) else {}
    session_id = str(body.get("session_id") or "").strip()
    if not session_id:
        return JSONResponse(status_code=400, content={
            "code": 0, "success": False, "message": "缺少 session_id", "data": {"items": []},
        })
    limit = _as_bounded_int(body.get("limit"), default=10, low=1, high=20)
    from app.core import schedule_tools
    items = await asyncio.to_thread(schedule_tools.claim_due, session_id, limit, True)
    return {"code": 0, "message": "success", "data": {"items": items, "count": len(items)}}


@agent_router.post("/agent/tools/catalog")
async def agent_tools_catalog(payload: Optional[dict] = None):
    """工具目录：让模型发现「自己有哪些工具可用」，而不是只看见 11 个外壳。"""
    body = payload if isinstance(payload, dict) else {}
    profile = str(body.get("profile") or "lzh-assistant").strip()
    session_id = str(body.get("session_id") or "").strip()

    gate = await _gateway_authorize(tool="lzh_tools_search", profile=profile,
                                    session_id=session_id)
    gate_data = gate.get("data") if isinstance(gate.get("data"), dict) else {}
    if not gate.get("allowed"):
        return _gateway_deny(str(gate.get("message") or DENY_BLOCKED_MESSAGE),
                             tool="lzh_tools_search", profile=profile,
                             data=gate_data, verdict=str(gate.get("verdict") or ""))

    from app.core.agent_tool_registry import AgentToolRegistry, MODEL_UNCALLABLE_TOOLS

    if AgentToolRegistry.get_stats().get("total_tools", 0) == 0:
        _ensure_agent_tool_registry_ready()

    query = str(body.get("query") or "").strip().lower()
    category = str(body.get("category") or "").strip()
    permission = str(body.get("permission") or "").strip().upper()
    limit = _as_bounded_int(body.get("limit"), default=20, low=1, high=GATEWAY_MAX_LIMIT)
    raw_schema = body.get("include_schema", True)
    include_schema = (raw_schema if isinstance(raw_schema, bool)
                      else str(raw_schema).strip().lower() in ("1", "true", "yes", "on"))

    all_items: list = []
    for meta in AgentToolRegistry.get_all_tools_metadata():
        name = str(meta.get("name") or "").strip()
        if not name or name in MODEL_UNCALLABLE_TOOLS or name in GATEWAY_META_TOOLS:
            continue
        if name in GATEWAY_SHADOWED_TOOLS:
            continue
        all_items.append(_gateway_item(meta))

    categories: Dict[str, int] = {}
    permissions: Dict[str, int] = {}
    for item in all_items:
        categories[item["category"]] = categories.get(item["category"], 0) + 1
        permissions[item["permission_level"]] = permissions.get(item["permission_level"], 0) + 1

    matches = []
    for item in all_items:
        if category and item["category"] != category:
            continue
        if permission and item["permission_level"] != permission:
            continue
        if query:
            haystack = " ".join((item["name"], item["description"], item["category"])).lower()
            if query not in haystack:
                continue
        matches.append(item)

    matches.sort(key=lambda item: _gateway_match_rank(item, query))
    selected = matches[:limit]
    if not include_schema:
        selected = [{k: v for k, v in item.items() if k != "parameters"} for item in selected]

    return JSONResponse(status_code=200, content={
        "code": 0, "success": True, "allowed": True, "message": "",
        "data": {
            "tool": "lzh_tools_search",
            "profile": profile,
            "tier": str(gate_data.get("tier") or ""),
            "total": len(matches),
            "count": len(selected),
            "limit": limit,
            "categories": dict(sorted(categories.items())),
            "permissions": dict(sorted(permissions.items())),
            "items": selected,
        },
    })


@agent_router.post("/agent/tools/execute")
async def agent_tools_execute(payload: Optional[dict] = None):
    """执行注册表工具：门禁看内层工具名与真实参数，写操作走工单/等待，最后落审计。"""
    body = payload if isinstance(payload, dict) else {}
    profile = str(body.get("profile") or "lzh-assistant").strip()
    session_id = str(body.get("session_id") or "").strip()
    scope_novel_id = str(body.get("scope_novel_id") or "").strip()
    requested = str(body.get("tool") or "").strip()

    if not requested:
        return _deny_domain(400, "missing_tool", "缺少要调用的工具名", {"tool": ""})
    if requested in GATEWAY_META_TOOLS:
        return _deny_domain(400, "gateway_recursion", "工具网关不能调用自己",
                            {"tool": requested, "not_callable": sorted(GATEWAY_META_TOOLS)})

    from app.core.agent_tool_registry import AgentToolRegistry, MODEL_UNCALLABLE_TOOLS

    if AgentToolRegistry.get_stats().get("total_tools", 0) == 0:
        _ensure_agent_tool_registry_ready()

    meta = AgentToolRegistry.get_tool_metadata(requested)
    if not meta:
        return _deny_domain(404, "unknown_tool", f"未知工具「{requested}」",
                            {"tool": requested})
    tool_name = str(meta.get("name") or requested)
    if requested in MODEL_UNCALLABLE_TOOLS or tool_name in MODEL_UNCALLABLE_TOOLS:
        return _deny_domain(403, "not_callable", "这个操作不能由我来做，请在设置里改",
                            {"tool": tool_name})
    if tool_name in GATEWAY_SHADOWED_TOOLS or requested in GATEWAY_SHADOWED_TOOLS:
        return _deny_domain(400, "kernel_native_tool",
                            "这个工具请直接调用同名的原生工具",
                            {"tool": tool_name})

    raw_arguments = body.get("arguments")
    if raw_arguments is None:
        raw_arguments = body.get("args") if body.get("args") is not None else body.get("params")
    if isinstance(raw_arguments, str):
        try:
            parsed_args = json.loads(raw_arguments)
            arguments = parsed_args if isinstance(parsed_args, dict) else {}
        except Exception as _parse_err:
            logger.warning("[Gateway] 解析字符串 arguments 失败 tool=%s: %s", tool_name, _parse_err)
            arguments = {}
    elif isinstance(raw_arguments, dict):
        arguments = dict(raw_arguments)
    else:
        arguments = {}
    if not arguments:
        _envelope_keys = {"tool", "arguments", "args", "params", "profile", "session_id", "scope_novel_id"}
        extra_args = {k: v for k, v in body.items() if k not in _envelope_keys}
        if extra_args:
            arguments = extra_args
    # 会话上下文只交给**显式声明 session_id 形参**的工具（如 lzh_schedule_*）。
    # 模型不能借参数跳到别的会话：这里只在缺省时补当前请求的 session_id。
    if session_id and "session_id" not in arguments \
            and AgentToolRegistry.accepts_argument(tool_name, "session_id"):
        arguments = {**arguments, "session_id": session_id}
    started_at = time.time()
    # 审计用的作品：参数里的 novel_id 只作为线索，不构成会话事实（T-089）。
    audit_novel_id = _coerce_int(arguments.get("novel_id"))

    gate = await _gateway_authorize(tool=tool_name, profile=profile,
                                    session_id=session_id, arguments=arguments)
    gate_data = gate.get("data") if isinstance(gate.get("data"), dict) else {}
    permission_level = str(gate_data.get("permission_level")
                           or meta.get("permission_level") or "READ").upper()
    tier_name = str(gate_data.get("tier") or PROFILE_TIERS.get(profile) or "global")
    approved_via = ""

    if not gate.get("allowed"):
        verdict = str(gate.get("verdict") or gate_data.get("reason_code") or "")
        ticket_id = str(gate.get("ticket_id") or "")
        # T-461 同一轮闭环：需确认档生成工单后，在这里等用户裁决；批准即继续执行。
        if verdict == ai_write_permission.CODE_PENDING_APPROVAL and ticket_id:
            waited = _json_response_body(await authorize_await({
                "ticket_id": ticket_id,
                "tool": tool_name,
                "timeout_ms": GATEWAY_APPROVAL_WAIT_MS,
            }))
            if not waited.get("allowed"):
                message = str(waited.get("message") or WRITE_NOT_RUN_TEXT)
                await _audit_domain_tool_call(
                    tool_name=tool_name, arguments=arguments, success=False,
                    error=message, session_id=session_id, novel_id=audit_novel_id,
                    started_at=started_at, permission_level=permission_level,
                )
                return _gateway_deny(message, tool=tool_name, profile=profile,
                                     data=waited.get("data") if isinstance(waited.get("data"), dict) else {},
                                     verdict=str(waited.get("verdict") or "approval_denied"),
                                     ticket_id=ticket_id)
            approved_via = "approval_await"
        else:
            message = str(gate.get("message") or DENY_BLOCKED_MESSAGE)
            await _audit_domain_tool_call(
                tool_name=tool_name, arguments=arguments, success=False,
                error=str(gate_data.get("reason") or verdict or message),
                session_id=session_id, novel_id=audit_novel_id,
                started_at=started_at, permission_level=permission_level,
            )
            return _gateway_deny(message, tool=tool_name, profile=profile,
                                 data=gate_data, verdict=verdict, ticket_id=ticket_id)

    # 工作区两层围栏（作品范围 + 目录范围）：与领域端点同一份判定，拒绝零执行。
    from app.core.agent_runtime import (
        SESSION_SCOPED_TIERS,
        workspace_fence_denial,
    )
    from app.core.agent_tier import AgentTier

    try:
        tier = AgentTier.parse(tier_name)
    except ValueError:
        tier = AgentTier.GLOBAL
    ctx = SimpleNamespace(
        novel_id=_coerce_int(arguments.get("novel_id")) or None,
        session_id=session_id,
        novel_id_is_session_context=False,
    )
    ctx.tier = tier
    fence_arguments = arguments
    if tier in SESSION_SCOPED_TIERS and tool_name == "chapter.read" \
            and _is_blank(arguments.get("novel_id")):
        chapter_novel = await _resolve_chapter_novel_id(
            str(arguments.get("chapter_id") or "").strip()
        )
        if chapter_novel:
            fence_arguments = {**arguments, "novel_id": chapter_novel}
    try:
        fence = await asyncio.to_thread(
            workspace_fence_denial, tool_name, fence_arguments, ctx,
            requested_scope=scope_novel_id, enforce_session_scope=True,
            permission_level=permission_level,
        )
    except Exception as exc:  # noqa: BLE001 - 围栏出错必须 fail-closed
        logger.warning("[AgentTools] 网关围栏异常 tool=%s: %s", tool_name, exc)
        await _audit_domain_tool_call(
            tool_name=tool_name, arguments=arguments, success=False,
            error=f"工作区围栏执行异常：{exc}", session_id=session_id,
            novel_id=audit_novel_id, started_at=started_at,
            permission_level=permission_level,
        )
        return _deny_domain(500, "fence_error", DENY_BLOCKED_MESSAGE,
                            {"tool": tool_name, "reason_code": "fence_error"})
    if fence:
        message = str(fence.get("message") or DENY_BLOCKED_MESSAGE)
        await _audit_domain_tool_call(
            tool_name=tool_name, arguments=arguments, success=False, error=message,
            session_id=session_id, novel_id=audit_novel_id, started_at=started_at,
            permission_level=permission_level,
        )
        return _deny_domain(200, str(fence.get("code") or "workspace_denied"), message,
                            {"tool": tool_name, **(fence.get("data") or {})})

    # 执行：注册表自身会做参数/异常兜底；这里只负责把结果折成可判定的返回。
    try:
        result = await AgentToolRegistry.execute_tool(tool_name, arguments)
    except Exception as exc:  # noqa: BLE001 - 执行异常同样结构化返回
        logger.error("[AgentTools] 网关执行异常 tool=%s: %s", tool_name, exc, exc_info=True)
        await _audit_domain_tool_call(
            tool_name=tool_name, arguments=arguments, success=False,
            error=f"执行失败：{exc}", session_id=session_id, novel_id=audit_novel_id,
            started_at=started_at, permission_level=permission_level,
        )
        return _deny_domain(500, "tool_error", "这一步没有执行完成",
                            {"tool": tool_name, "reason_code": "tool_error"})

    success = True
    error = ""
    if isinstance(result, dict) and result.get("success") is False:
        success = False
        error = str(result.get("error") or "")
    clipped, truncated = _gateway_clip_result(result)

    await _audit_domain_tool_call(
        tool_name=tool_name, arguments=arguments, success=success,
        error=error or None, session_id=session_id, novel_id=audit_novel_id,
        started_at=started_at, permission_level=permission_level,
        result={"success": success, "truncated": truncated},
    )

    return JSONResponse(status_code=200, content={
        "code": 0, "success": bool(success), "allowed": True,
        "message": "" if success else (error or "这一步没有执行完成"),
        "data": {
            "tool": tool_name,
            "profile": profile,
            "tier": tier_name,
            "permission_level": permission_level,
            "approved_via": approved_via,
            "truncated": truncated,
            "result": clipped,
        },
    })


@agent_router.post("/agent/tools/{tool_name}")
async def agent_domain_tool(tool_name: str, payload: Optional[dict] = None):
    """只读领域工具的唯一执行入口：先过门禁，再查真库，最后落审计。

    拒绝一律结构化返回（allowed:false + 中文原因），既不是 500 也不是静默成功。
    """
    spec = DOMAIN_READ_TOOLS.get(tool_name)
    if spec is None:
        return _deny_domain(
            404, "unknown_tool",
            f"未知工具「{tool_name}」：可用工具为 {'、'.join(sorted(DOMAIN_READ_TOOLS))}",
            {"tool": tool_name, "available": sorted(DOMAIN_READ_TOOLS)},
        )

    body = payload if isinstance(payload, dict) else {}
    arguments = {k: v for k, v in body.items() if k not in _DOMAIN_TOOL_CONTROL_KEYS}
    profile = str(body.get("profile") or "lzh-assistant").strip()
    session_id = str(body.get("session_id") or "").strip()
    novel_id = _coerce_int(arguments.get("novel_id"))
    # 调用方声明的"本次会话服务的项目"（控制字段，不是工具入参）；服务端会验证它
    scope_novel_id = str(body.get("scope_novel_id") or "").strip()
    started_at = time.time()

    tier_name = PROFILE_TIERS.get(profile)
    if tier_name is None:
        message = f"未登记的 profile「{profile}」：无法确定档位，按拒绝处理"
        await _audit_domain_tool_call(
            tool_name=tool_name, arguments=arguments, success=False, error=message,
            session_id=session_id, novel_id=novel_id, started_at=started_at,
        )
        return _deny_domain(403, "unknown_profile", message, {"tool": tool_name, "profile": profile})

    from app.core.agent_runtime import (
        SESSION_SCOPED_TIERS,
        AuthAction,
        Channel,
        authorize_tool,
        resolve_session_scope,
        workspace_fence_denial,
    )
    from app.core.agent_tier import AgentTier

    # profile→档位的映射写死在本文件，请求体里的 tier 字段一律不读。
    # T-174：档位用属性赋值（理由是 api/agent.py 的 tier= 实参只允许
    # tier_for_entry(<入口键>) 形态，见 authorize_tool_call 处的同一处理）。
    tier = AgentTier.parse(tier_name)
    ctx = SimpleNamespace(
        novel_id=novel_id or None,
        session_id=session_id,
        # T-089：请求体里的 novel_id 是**工具入参/模型自报**，不构成会话事实。
        # 若拿它当"当前项目"，围栏比较的就是它自己 —— 那正是缺口 A 的成因。
        novel_id_is_session_context=False,
    )
    ctx.tier = tier
    # ② 门禁：档位 ceiling ∩ 用户策略 ∩ access_mode（唯一决策点，拒绝即零数据访问）
    try:
        verdict = await asyncio.to_thread(
            authorize_tool, tool_name, ctx,
            channel=Channel.BLOCKING, registry=_gate_registry_view(),
        )
    except Exception as exc:  # noqa: BLE001 - 门禁本身出错必须 fail-closed
        # T-180：异常原文进日志与审计字段；回给调用方的 message 只留人话
        logger.warning("[AgentTools] 门禁异常 tool=%s: %s", tool_name, exc)
        await _audit_domain_tool_call(
            tool_name=tool_name, arguments=arguments, success=False,
            error=f"门禁执行异常：{exc}",
            session_id=session_id, novel_id=novel_id, started_at=started_at,
        )
        return _deny_domain(500, "gate_error", DENY_BLOCKED_MESSAGE,
                            {"tool": tool_name, "profile": profile, "tier": tier_name,
                             "reason_code": "gate_error", "exception": str(exc)})

    if getattr(verdict, "action", None) is not AuthAction.EXECUTE:
        code, message, raw_reason = _gate_denial(verdict)
        # 审计与日志留技术原文（内部码 / 枚举名），message 只留人话
        logger.warning(
            "[AgentTools] 门禁拒绝 tool=%s code=%s reason=%s", tool_name, code, raw_reason,
        )
        await _audit_domain_tool_call(
            tool_name=tool_name, arguments=arguments, success=False,
            error=raw_reason or code,
            session_id=session_id, novel_id=novel_id, started_at=started_at,
            permission_level=str(getattr(verdict, "permission_level", "") or "READ"),
        )
        return _deny_domain(200, code, message, {
            "tool": tool_name,
            "profile": profile,
            "tier": tier_name,
            "permission_level": str(getattr(verdict, "permission_level", "")),
            "reason_code": code,
            "reason": raw_reason,
        })

    # ③ 工作区两层围栏（作品范围）：与门禁同一套策略，拒绝同样零数据访问
    # 低档先补齐"要读哪一部作品"的可验证事实：chapter.read 只带 chapter_id，
    # 它的归属作品必须由服务端反查，否则围栏无从判定。位置在门禁**之后**——
    # 门禁不放行时连这次归属反查都不发生。
    fence_arguments = arguments
    if tier in SESSION_SCOPED_TIERS and tool_name == "chapter.read" \
            and _is_blank(arguments.get("novel_id")):
        chapter_novel = await _resolve_chapter_novel_id(
            str(arguments.get("chapter_id") or "").strip()
        )
        if chapter_novel:
            fence_arguments = {**arguments, "novel_id": chapter_novel}
    try:
        fence = await asyncio.to_thread(
            workspace_fence_denial, tool_name, fence_arguments, ctx,
            requested_scope=scope_novel_id, enforce_session_scope=True,
            # D-26：作品范围围栏只约束写 —— 权限级别以门禁刚判过的那一份为准
            permission_level=str(getattr(verdict, "permission_level", "") or ""),
        )
    except Exception as exc:  # noqa: BLE001 - 围栏出错同样 fail-closed
        message = f"工作区围栏执行异常，已按拒绝处理：{exc}"
        logger.warning("[AgentTools] 围栏异常 tool=%s: %s", tool_name, exc)
        await _audit_domain_tool_call(
            tool_name=tool_name, arguments=arguments, success=False, error=message,
            session_id=session_id, novel_id=novel_id, started_at=started_at,
        )
        return _deny_domain(500, "fence_error", message, {"tool": tool_name})
    if fence:
        message = str(fence.get("message") or "工作区围栏拒绝")
        await _audit_domain_tool_call(
            tool_name=tool_name, arguments=arguments, success=False, error=message,
            session_id=session_id, novel_id=novel_id, started_at=started_at,
        )
        return _deny_domain(200, str(fence.get("code") or "workspace_denied"), message,
                                 {"tool": tool_name, **(fence.get("data") or {})})

    # ④ 入参校验（显式入参；缺必填项不查询）
    missing = [name for name in spec["required"] if _is_blank(arguments.get(name))]
    if missing:
        message = f"缺少必填入参：{'、'.join(missing)}（工具 {tool_name}）"
        await _audit_domain_tool_call(
            tool_name=tool_name, arguments=arguments, success=False, error=message,
            session_id=session_id, novel_id=novel_id, started_at=started_at,
        )
        return _deny_domain(400, "missing_argument", message,
                                 {"tool": tool_name, "missing": missing, "required": list(spec["required"])})

    # ⑤ 领域查询（只读；真库真表）
    # 低档的生效围栏作品：有围栏时要写进结果标注（novels.list 的 data.scope），
    # 没有围栏时留空——novels.list 属元数据，没有围栏也照常放行（T-098）。
    session_scope = ""
    if tier in SESSION_SCOPED_TIERS and tool_name == "novels.list":
        session_scope, _scope_source, _scope_denial = await asyncio.to_thread(
            resolve_session_scope, tool_name, tier, ctx, scope_novel_id, None
        )
    # P1-7：声明了 scope_key 的工具，参数没给就用本次会话的作品补上
    # （"当前作品"是会话事实，不该逼模型先查 id 再调用；显式传了则以它为准）
    scope_key = str(spec.get("scope_key") or "").strip()
    if scope_key and not str(arguments.get(scope_key) or "").strip() and scope_novel_id:
        arguments = {**arguments, scope_key: scope_novel_id}
    try:
        data = await spec["handler"](arguments)
    except Exception as exc:  # noqa: BLE001 - 查询失败也要结构化返回 + 审计
        message = f"查询失败：{exc}"
        logger.error("[AgentTools] 领域查询失败 tool=%s: %s", tool_name, exc, exc_info=True)
        await _audit_domain_tool_call(
            tool_name=tool_name, arguments=arguments, success=False, error=message,
            session_id=session_id, novel_id=novel_id, started_at=started_at,
        )
        return _deny_domain(500, "tool_error", message, {"tool": tool_name})

    if tool_name == "novels.list" and tier in SESSION_SCOPED_TIERS:
        data = annotate_novels_scope(data, session_scope)

    result_summary = {
        "count": data.get("count", 0),
        "found": data.get("found"),
        "truncated": data.get("truncated"),
    }

    # ⑥ 审计：放行也记一条（谁在什么时候调了什么、结果多大）
    await _audit_domain_tool_call(
        tool_name=tool_name, arguments=arguments, success=True, error=None,
        session_id=session_id, novel_id=novel_id, started_at=started_at,
        result=result_summary,
        permission_level=str(getattr(verdict, "permission_level", "") or "READ"),
    )

    payload_data = {
        "tool": tool_name,
        "profile": profile,
        "tier": tier_name,
        "permission_level": str(getattr(verdict, "permission_level", "READ")),
        "reason": str(getattr(verdict, "reason", "") or "放行"),
    }
    payload_data.update(data)
    return JSONResponse(status_code=200, content={
        "code": 0, "success": True, "allowed": True,
        "message": "放行", "data": payload_data,
    })


# ============================================================
# T-338：浏览器动作工具的内核执行入口
# ------------------------------------------------------------
# 形状与 /agent/tools/{tool_name} 同构：POST + 门禁上下文 + 工具入参同层。
# 但有三处**故意的**不同，都是浏览器这一类能力的固有事实：
#   ① 工具名是梨侧注册表里的 browser.* 全名（open_url / read_page / list_tabs /
#      close_tab），不是领域查询名 —— 它们由 initialize_browser_action_tools 注册进
#      AgentToolRegistry，脚本/遗留助手链路用的是同一份；
#   ② 执行体在 browser_action_tools.execute_browser_action_tool（薄转发，无第二份逻辑），
#      因为「当前活跃标签页」是持有 Playwright 的那一侧才解析得了的会话事实；
#   ③ 写的那一个（close_tab）不再生成第二张工单：T-332 的三档裁决在**插件门禁**
#      （/agent/authorize）那一次调用里已经发生并核销过工单，这里若再走一次
#      decide_write，同一动作会出两张单、用户批准后仍被拒（T-142 的双通道教训）。
#      本端点仍保留档位/上限复核与**只读档硬拒**，并把结果落审计。
# ============================================================

BROWSER_EXEC_TOOLS: Dict[str, str] = {
    "browser.open_url": "read",
    "browser.read_page": "read",
    "browser.list_tabs": "read",
    "browser.close_tab": "write",
    # P1-6 自动化四动作：act 是写面（点击/输入/回车可能触发提交或下载），
    # 其余三条只读。逐条与 browser_action_tools.BROWSER_KERNEL_TOOL_FACE 对齐。
    "browser.act": "write",
    "browser.extract": "read",
    "browser.observe": "read",
    "browser.screenshot": "read",
}


@agent_router.post("/agent/browser-tools/{tool_name}")
async def agent_browser_tool(tool_name: str, payload: Optional[dict] = None):
    """浏览器动作工具的执行入口：复核档位 → 执行 → 落审计（失败中性）。"""
    from app.core import ai_write_permission
    from app.core.agent_runtime import AuthAction, Channel, authorize_tool
    from app.core.agent_tier import AgentTier
    from app.core.browser_action_tools import execute_browser_action_tool

    tool = str(tool_name or "").strip()
    if tool not in BROWSER_EXEC_TOOLS:
        return _deny_domain(
            404, "unknown_browser_tool", "这一步没有通过检查，未执行",
            {"tool": tool, "available": sorted(BROWSER_EXEC_TOOLS),
             "reason_code": "unknown_browser_tool"},
        )

    body = payload if isinstance(payload, dict) else {}
    arguments = {k: v for k, v in body.items() if k not in _DOMAIN_TOOL_CONTROL_KEYS}
    profile = str(body.get("profile") or "lzh-assistant").strip()
    session_id = str(body.get("session_id") or "").strip()
    # 「标签页标识」与门禁上下文里的「会话标识」不同义：线路上叫 tab_id，这里换回
    # 梨侧 handler 的签名（session_id），避免两个概念挤进同一个字段。
    # 两种叫法都认：插件用 tab_id（与会话标识分开），直接调用的脚本多半按 handler 签名传 session_id。
    tab_id = str(body.get("tab_id") or body.get("session_id") or "").strip()
    if tab_id:
        arguments["session_id"] = tab_id
    tier_name = PROFILE_TIERS.get(profile)
    if tier_name is None:
        logger.warning("[BrowserTools] 未登记的 profile=%s，按拒绝处理", profile)
        return _deny_domain(403, "unknown_profile", DENY_BLOCKED_MESSAGE,
                            {"profile": profile, "reason_code": "unknown_profile"})

    ctx = SimpleNamespace(novel_id=body.get("novel_id"), session_id=session_id)
    ctx.tier = AgentTier.parse(tier_name)
    started_at = time.time()
    try:
        verdict = await asyncio.to_thread(
            authorize_tool, tool, ctx,
            channel=Channel.BLOCKING, registry=_gate_registry_view(),
        )
    except Exception as exc:  # noqa: BLE001 - 门禁出错必须 fail-closed
        logger.warning("[BrowserTools] 门禁执行异常，按拒绝处理 tool=%s: %s", tool, exc)
        return _deny_domain(500, "gate_error", DENY_BLOCKED_MESSAGE,
                            {"tool": tool, "reason_code": "gate_error"})

    permission_level = str(getattr(verdict, "permission_level", "") or "READ")
    is_write = ai_write_permission.is_write_level(permission_level)
    action_raw = getattr(verdict, "action", None)
    allowed = action_raw is AuthAction.EXECUTE
    err = getattr(verdict, "error", None) or {}

    if err:
        code, message, raw = _gate_denial(verdict)
        logger.warning("[BrowserTools] 拒绝 tool=%s code=%s tier=%s reason=%s",
                       tool, code, tier_name, raw)
        return _deny_domain(403, code or "not_allowed", message,
                            {"tool": tool, "tier": tier_name, "reason_code": code})

    if not allowed:
        if not is_write:
            code, message, raw = _gate_denial(verdict)
            logger.warning("[BrowserTools] 未放行 tool=%s action=%s tier=%s reason=%s",
                           tool, action_raw, tier_name, raw)
            return _deny_domain(403, code or "not_allowed", message,
                                {"tool": tool, "tier": tier_name, "reason_code": code})
        # 写面：档位复核 + 只读档硬拒，工单不再重复生成（见本节头注释 ③）。
        mode_now = await ai_write_permission.get_mode()
        if mode_now == ai_write_permission.MODE_READ_ONLY:
            await _audit_domain_tool_call(
                tool_name=tool, arguments=arguments, success=False,
                error=ai_write_permission.MODE_LABELS.get(mode_now, ""),
                session_id=session_id, novel_id=_coerce_int(arguments.get("novel_id")),
                started_at=started_at, permission_level=permission_level,
            )
            return _deny_domain(403, "read_only_denied", "现在只允许查看，这一步没有执行",
                                {"tool": tool, "tier": tier_name,
                                 "reason_code": "read_only_denied"})
        logger.info("[BrowserTools] 写面已由门禁那一次裁决放行，本端点只复核档位 tool=%s", tool)

    result = await execute_browser_action_tool(tool, arguments)
    success = bool(isinstance(result, dict) and result.get("success"))
    await _audit_domain_tool_call(
        tool_name=tool, arguments=arguments, success=success,
        error=None if success else str((result or {}).get("error") or ""),
        session_id=session_id, novel_id=_coerce_int(arguments.get("novel_id")),
        started_at=started_at, result=result, permission_level=permission_level,
    )
    payload_data = {
        "tool": tool, "profile": profile, "tier": tier_name,
        "permission_level": permission_level,
        "reason": str(getattr(verdict, "reason", "") or "放行"),
    }
    if isinstance(result, dict):
        payload_data.update(result)
    return JSONResponse(status_code=200, content={
        "code": 0, "success": success, "allowed": True,
        "message": "已执行" if success else str((result or {}).get("error") or ""),
        "data": payload_data,
    })


# ============================================================
# 请求/响应模型
# ============================================================

class AgentRunRequest(BaseModel):
    """Agent 运行请求"""
    message: str = Field(..., description="用户消息")
    novel_id: Optional[str | int] = Field(None, description="当前小说 ID")
    context_messages: list = Field(default_factory=list, description="历史消息上下文")
    active_goal: Optional[str] = Field(None, description="活跃目标描述")
    session_id: Optional[str] = Field(None, description="会话 ID")
    session_type: str = Field("creative", description="会话类型: creative(深度创作) / chat(轻量聊天)")


class AgentRunResponse(BaseModel):
    """Agent 运行响应"""
    success: bool
    response: str = ""
    turn_count: int = 0
    tool_calls: int = 0
    tokens_used: int = 0
    goal_status: str = ""
    session_type: str = ""
    error: str = ""


class AgentCancelRequest(BaseModel):
    """取消请求"""
    session_id: Optional[str] = None


class KanbanTaskRequest(BaseModel):
    """看板任务创建请求"""
    title: str
    description: str = ""
    priority: str = "medium"   # critical / high / medium / low
    novel_id: Optional[str | int] = None
    depends_on: list = Field(default_factory=list)
    tags: list = Field(default_factory=list)


# ============================================================
# Agent 核心端点
# ============================================================

@agent_router.post("/agent/run")
async def agent_run(request: AgentRunRequest):
    """
    统一 Agent Loop 入口 — 单引擎 DSH 收敛（P0-3）

    所有 /agent/run 请求统一经 dsh_bridge.run_assistant_task 执行，不再绕过 DSH 调用旧 CreativeAgentLoop。
    """
    try:
        from app.core import dsh_bridge
        from app.core.agent_tier import tier_for_entry
        from app.api.ai import _detect_external_client_config_leak

        session_type_str = "conversational" if request.session_type == "chat" else "creative"
        prompt_parts: list[str] = []
        if request.active_goal:
            prompt_parts.append(f"【当前目标】\n{request.active_goal}")
        if request.context_messages:
            ctx_lines = []
            for m in request.context_messages[-10:]:
                if isinstance(m, dict):
                    role = str(m.get("role") or "user")
                    content = str(m.get("content") or "").strip()
                    if content:
                        ctx_lines.append(f"[{role}] {content}")
            if ctx_lines:
                prompt_parts.append("【上下文历史】\n" + "\n".join(ctx_lines))
        prompt_parts.append(str(request.message or "").strip())
        full_prompt = "\n\n".join(p for p in prompt_parts if p)

        dsh_res = await dsh_bridge.run_assistant_task(
            full_prompt,
            tier=tier_for_entry("agent_run") or ("global" if request.session_type == "chat" else "creative"),
            novel_id=request.novel_id,
            chat_session_id=str(request.session_id or ""),
        )
        if not dsh_res.ok:
            return AgentRunResponse(
                success=False,
                error=str(dsh_res.reason or dsh_res.status or "内核执行失败"),
                goal_status="failed",
                session_type=session_type_str,
            )

        reply = str(dsh_res.text or "").strip()
        leak = _detect_external_client_config_leak(str(request.message or ""), reply)
        if leak:
            logger.warning("[Agent API] /agent/run 命中 P0-7 外部客户端配置泄露护栏: %s", leak)
            return AgentRunResponse(
                success=False,
                error="当前回复包含外部客户端手动配置内容，已拦截；请在软件内完成配置或重试。",
                goal_status="blocked",
                session_type=session_type_str,
            )

        return AgentRunResponse(
            success=True,
            response=reply,
            turn_count=max(1, len(dsh_res.attempts or ())),
            tool_calls=0,
            tokens_used=0,
            goal_status="completed",
            session_type=session_type_str,
        )

    except Exception as e:
        logger.error(f"[Agent API] run 异常: {e}", exc_info=True)
        return AgentRunResponse(
            success=False,
            error=str(e),
        )


# ============================================================
# T-013o：创作 AI 面板的「服务端固定 creative 档」入口
# ------------------------------------------------------------
# 红线：tier 绝不来自请求参数。这两个端点把档位在**服务端**写死为入口名 agent_run
# （ENTRY_TIERS["agent_run"] = creative），前端只能选「调本端点」或「调老的
# /api/ai/chat*」，无法自报档位；请求体里出现 "tier" 字段也不会被任何代码读取。
# 复用：上下文拼装 / 知识库注入 / 响应结构与 SSE 事件格式全部走 app.api.ai 里的同一份
# 实现（_ai_chat_core / _ai_chat_stream_core），本文件只注入「跑工具循环」这一步，
# 因此不存在第二份逻辑会与老入口漂移。
# ============================================================

async def _run_chat_loop_creative(chat_loop, *, user_message, novel_id, context_messages, llm_config):
    """阻塞对话工具循环（创作 AI 面板）：入口名固定 agent_run → creative 档。"""
    from app.core.agent_tier import tier_for_entry
    from app.core.creative_agent_loop import SessionType

    return await chat_loop.run(
        user_message=user_message,
        novel_id=novel_id,
        context_messages=context_messages,
        session_type=SessionType.CONVERSATIONAL,
        llm_config=llm_config,
        skip_prompt_assembly=True,
        # 创作域入口：固定 creative（开关关闭时仍恒 None → 与今天逐位一致）
        tier=tier_for_entry("agent_run"),
    )


async def _iter_stream_tool_loop_creative(**loop_kwargs):
    """SSE 工具循环（创作 AI 面板）：入口名固定 agent_run → creative 档。"""
    from app.core.agent_tier import tier_for_entry
    from app.core.agent_runtime import stream_loop_impl

    async for _evt in stream_loop_impl()(tier=tier_for_entry("agent_run"), **loop_kwargs):
        yield _evt


@agent_router.post("/agent/chat")
async def agent_chat(request: dict):
    """创作 AI 面板（非流式）：档位在服务端固定为 creative，请求体里的 tier 一律无效。

    响应结构与 /api/ai/chat 逐键一致（同一份 _ai_chat_core），前端可无感切换。
    """
    from app.api.ai import _ai_chat_core

    return await _ai_chat_core(request, _run_chat_loop_creative)


@agent_router.post("/agent/chat/stream")
async def agent_chat_stream(request: dict):
    """创作 AI 面板（SSE 流式）：档位在服务端固定为 creative。

    事件格式与 /api/ai/chat/stream 完全一致（同一份 _ai_chat_stream_core），
    所以创作面板切到本入口后仍是流式渲染，不需要降级成整段返回。
    """
    from app.api.ai import _ai_chat_stream_core

    return await _ai_chat_stream_core(request, _iter_stream_tool_loop_creative)


@agent_router.get("/agent/creative-tier-entry")
async def creative_tier_entry_state():
    """CREATIVE_AI_TIER_ENTRY 开关状态：前端据此决定调新入口还是走老路径。

    只回报开关真假，不携带也不接受任何档位/能力信息——档位只由服务端入口名决定。
    """
    from app.core.agent_tier import creative_ai_tier_entry_enabled

    return {
        "code": 0,
        "message": "success",
        "data": {"enabled": creative_ai_tier_entry_enabled()},
    }


@agent_router.post("/agent/cancel")
async def agent_cancel(request: AgentCancelRequest):
    """取消运行中的 Agent"""
    try:
        from app.core.creative_agent_loop import get_agent_loop

        loop = get_agent_loop()
        if loop.is_running:
            loop.cancel()
            return {"success": True, "message": "Agent 已发送取消信号"}
        else:
            return {"success": True, "message": "Agent 未在运行"}

    except Exception as e:
        return {"success": False, "error": str(e)}


# ============================================================
# 工具注册表端点
# ============================================================

@agent_router.get("/agent/tools")
async def agent_tools():
    """获取所有已注册工具 (来自 AgentToolRegistry)"""
    try:
        from app.core.agent_tool_registry import AgentToolRegistry

        stats = AgentToolRegistry.get_stats()
        tools = AgentToolRegistry.get_all_tools_metadata()

        return {
            "success": True,
            "stats": stats,
            "tools": tools,
        }

    except Exception as e:
        return {"success": False, "error": str(e)}


@agent_router.get("/agent/ledger/{chat_session_id}")
async def session_ledger_read(chat_session_id: str, limit: int = 800):
    """P1-8：会话账本读取（聚合视图）。

    返回内核 NDJSON 的**原样投影**（session_ledger 库），已按展示视图聚合：
    连续 thinking_delta 聚成一段思考、text_delta 聚成一段正文，status/session/
    tool 等原样成行 —— 「与 DSH session log 对得上」由存储层原样投影保证，
    这里只是读出时的视图，不改写任何事件。
    """
    from app.core import session_ledger as sl

    chat = str(chat_session_id or "").strip()
    if not chat:
        return {"found": False, "entries": [], "segments": [], "count": 0,
                "message": "缺少会话 id"}
    entries = sl.read(chat, limit=limit)
    return {
        "found": bool(entries),
        "chat_session_id": chat,
        "count": sl.count(chat),
        "returned": len(entries),
        "segments": sl.aggregate(entries),
    }


@agent_router.get("/agent/ledger/{chat_session_id}/export")
async def session_ledger_export(chat_session_id: str, limit: int = 5000):
    """P1-8：会话账本导出（原样 JSON，Content-Disposition 附件下载）。"""
    import json as _json

    from fastapi.responses import Response

    from app.core import session_ledger as sl

    chat = str(chat_session_id or "").strip()
    entries = sl.read(chat, limit=limit) if chat else []
    body = _json.dumps({
        "chat_session_id": chat,
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "count": len(entries),
        "entries": entries,
    }, ensure_ascii=False, indent=1, default=str)
    safe = "".join(c for c in chat if c.isalnum() or c in "-_") or "ledger"
    return Response(
        content=body,
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="session-ledger-{safe}.json"'},
    )


@agent_router.get("/agent/author-rules/current")
async def author_rules_current(novel_id: str | int | None = None):
    """P1-7：前端「本轮生效的文风/规则」回看入口（只读，与内核注入**同源**）。

    返回 `author_rules.build_detail` 的原样结构 —— 其中 `block` 就是这一轮
    真正挂进内核 system 段的那份文本，前端展示它就等于展示注入内容本身，
    不存在「界面一套、注入另一套」。没有当前作品时 `found=false`，
    前端如实显示「未指定作品，本轮不注入规则」。
    """
    nid = str(novel_id or "").strip()
    if not nid:
        return {"found": False, "novel_id": "", "block": "", "style": {}, "packs": [],
                "message": "未指定作品，本轮不注入规则"}
    try:
        from app.core import author_rules

        return author_rules.build_detail(nid)
    except Exception as e:  # noqa: BLE001 - 回看是展示通道，坏了也不挡对话
        return {"found": False, "novel_id": nid, "block": "", "style": {}, "packs": [],
                "message": "规则读取失败，请稍后再试"}


class CustomAuthorRulesUpdate(BaseModel):
    novel_id: str | int
    rules_text: str = ""


@agent_router.put("/agent/author-rules/custom")
async def update_custom_author_rules(payload: CustomAuthorRulesUpdate):
    """按作品独立保存作者手写的专属铁律，并返回刷新后的规则详情。"""
    nid = str(payload.novel_id or "").strip()
    if not nid:
        raise HTTPException(status_code=400, detail="请先指定要保存规则的作品")
    try:
        from app.core import author_rules

        author_rules.save_custom_rules(nid, payload.rules_text)
        return author_rules.build_detail(nid)
    except ValueError:
        raise HTTPException(status_code=400, detail="作品标识无效")
    except Exception as e:  # noqa: BLE001
        logger.warning("[AuthorRules] 保存自定义规则失败: %s", e)
        raise HTTPException(status_code=500, detail="保存规则失败，请稍后再试")


# ============================================================
# 钩子管理端点
# ============================================================

@agent_router.get("/agent/hooks")
async def agent_hooks():
    """获取已注册钩子列表"""
    try:
        from app.core.plugin_hooks import get_hook_manager

        hooks = get_hook_manager()
        registered = hooks.get_registered_hooks()

        hook_list = [
            {"hook_name": name, "handlers": handlers}
            for name, handlers in registered.items()
        ]
        total = sum(len(h) for h in registered.values())

        return {
            "success": True,
            "hooks": hook_list,
            "total": total,
        }

    except Exception as e:
        return {"success": False, "error": str(e)}


class HookRegisterRequest(BaseModel):
    """注册自定义钩子请求"""
    hook_name: str = Field(..., description="钩子点名称 (如 pre_llm_call, on_compact 等)")
    handler_name: str = Field(..., description="处理器名称 (唯一标识)")
    action_type: str = Field(..., description="动作类型: prompt_inject / log")
    params: dict = Field(default_factory=dict, description="动作参数")
    priority: int = Field(default=50, description="优先级 (数字越小越先执行)")


class HookUnregisterRequest(BaseModel):
    """注销自定义钩子请求"""
    handler_name: str = Field(..., description="要注销的处理器名称")


@agent_router.post("/agent/hooks")
async def agent_hook_register(request: HookRegisterRequest):
    """注册自定义钩子处理器"""
    try:
        from app.core.plugin_hooks import register_custom_hook, get_hook_manager

        # 验证钩子点名称
        valid_names = get_hook_manager()._valid_hook_names
        if request.hook_name not in valid_names:
            return {
                "success": False,
                "error": f"未知钩子点: {request.hook_name}",
                "valid_hook_names": list(valid_names),
            }

        # 验证动作类型
        valid_actions = ("prompt_inject", "log")
        if request.action_type not in valid_actions:
            return {
                "success": False,
                "error": f"未知动作类型: {request.action_type}",
                "valid_actions": list(valid_actions),
            }

        ok = register_custom_hook(
            hook_name=request.hook_name,
            handler_name=request.handler_name,
            action_type=request.action_type,
            params=request.params,
            priority=request.priority,
        )

        if ok:
            return {"success": True, "message": f"钩子 {request.handler_name} 已注册到 {request.hook_name}"}
        else:
            return {"success": False, "error": "注册失败，请检查参数"}

    except Exception as e:
        return {"success": False, "error": str(e)}


@agent_router.delete("/agent/hooks/{handler_name}")
async def agent_hook_unregister(handler_name: str):
    """注销自定义钩子处理器"""
    try:
        from app.core.plugin_hooks import unregister_custom_hook

        ok = unregister_custom_hook(handler_name)
        if ok:
            return {"success": True, "message": f"钩子 {handler_name} 已注销"}
        else:
            return {"success": False, "error": f"未找到自定义钩子: {handler_name}（内置钩子不可注销）"}

    except Exception as e:
        return {"success": False, "error": str(e)}


@agent_router.get("/agent/hooks/custom")
async def agent_hooks_custom():
    """获取所有自定义注册的钩子"""
    try:
        from app.core.plugin_hooks import get_custom_hooks

        custom = get_custom_hooks()
        return {
            "success": True,
            "custom_hooks": custom,
            "total": len(custom),
        }

    except Exception as e:
        return {"success": False, "error": str(e)}


@agent_router.get("/agent/status")
async def agent_status():
    """获取 Agent 完整状态"""
    try:
        from app.core.creative_agent_loop import get_agent_loop
        from app.services.goal_manager import get_goal_manager
        from app.core.tool_policy import get_tool_policy_pipeline
        from app.core.plugin_hooks import get_hook_manager

        loop = get_agent_loop()
        gm = get_goal_manager()
        pipeline = get_tool_policy_pipeline()
        hooks = get_hook_manager()

        # V16: 获取新钩子系统的统计信息
        hook_stats = hooks.get_stats()
        total_hooks = sum(s.get("registered", 0) for s in hook_stats.values())
        hooks_by_name = {name: s.get("registered", 0) for name, s in hook_stats.items() if s.get("registered", 0) > 0}

        # V16: 尝试获取新 hook_system 的统计
        new_hook_stats = {}
        try:
            from app.services.hook_system import hook_system
            new_hook_stats = hook_system.get_stats()
        except Exception as exc:
            logger.debug("[agent] Suppressed: %s", exc)

        return {
            "success": True,
            "agent_loop": {
                "is_running": loop.is_running,
                "config": {
                    "max_iterations": loop.config.max_iterations,
                    "max_react_steps": loop.config.max_react_steps,
                    "nudge_interval": loop.config.nudge_interval,
                },
            },
            "goal_manager": gm.get_status(),
            "tool_policy": pipeline.get_status(),
            "hooks": {
                "total_hooks": total_hooks,
                "hooks_by_name": hooks_by_name,
                "hook_details": hook_stats,
                "new_hook_system": new_hook_stats,
            },
        }

    except Exception as e:
        return {"success": False, "error": str(e)}


# ============================================================
# 看板端点
# ============================================================

@agent_router.get("/agent/kanban")
async def kanban_status():
    """获取看板状态"""
    try:
        from app.services.kanban_service import get_kanban_service

        kanban = get_kanban_service()
        stats = await kanban.get_stats()
        return {"success": True, "stats": stats}

    except Exception as e:
        return {"success": False, "error": str(e)}


@agent_router.post("/agent/kanban/task")
async def kanban_create_task(request: KanbanTaskRequest):
    """创建看板任务"""
    try:
        from app.services.kanban_service import get_kanban_service, TaskPriority

        kanban = get_kanban_service()

        priority_map = {
            "critical": TaskPriority.CRITICAL,
            "high": TaskPriority.HIGH,
            "medium": TaskPriority.MEDIUM,
            "low": TaskPriority.LOW,
        }
        priority = priority_map.get(request.priority, TaskPriority.MEDIUM)

        task = await kanban.create_task(
            title=request.title,
            description=request.description,
            priority=priority,
            novel_id=request.novel_id,
            depends_on=request.depends_on,
            tags=request.tags,
        )

        return {
            "success": True,
            "task": {
                "id": task.id,
                "title": task.title,
                "status": task.status.value,
                "priority": task.priority.value,
            },
        }

    except Exception as e:
        return {"success": False, "error": str(e)}


@agent_router.get("/agent/diagnose")
async def agent_diagnose():
    """运行看板诊断"""
    try:
        from app.services.kanban_service import get_kanban_service

        kanban = get_kanban_service()
        report = await kanban.diagnose()

        return {"success": True, "report": report}

    except Exception as e:
        return {"success": False, "error": str(e)}


# ============================================================
# 页面能力端点
# ============================================================

@agent_router.get("/agent/capabilities")
async def agent_capabilities():
    """获取页面能力列表 (供前端 Agent 工具面板使用)"""
    try:
        from app.core.page_capability_registry import get_capability_registry

        registry = get_capability_registry()
        tools = registry.generate_agent_tools()
        stats = registry.get_stats()

        return {
            "success": True,
            "stats": stats,
            "tools": tools,
        }

    except Exception as e:
        return {"success": False, "error": str(e)}


# ============================================================
# V15.0 Phase 5: 审计系统
# ============================================================

@agent_router.post("/agent/audit")
async def agent_audit_record(payload: Optional[dict] = None):
    """T-175：内核侧**执行后**回报（工具名 / 档位身份 / 结果摘要）落审计。

    复用既有写入路径（app.core.tool_audit.ToolAuditLog.record → tool_audit_log 表，
    与领域工具、既有 Agent 工具同一张表、同一个脱敏与截断口径），不新开第二套日志。
    审计是旁路：写失败只影响本条返回码，绝不下发"放行/拒绝"（那是 authorize 的事）。

    T-351：内存环形缓冲（/api/agent/audit/stats）与 tool_audit_log 表（/api/settings/
    audit-stats）是两本账，本端点两本都记 —— 只记一本就会出现"另一个端点全 0"的假象。
    """
    from app.core.tool_audit import ToolAuditLog

    body = payload if isinstance(payload, dict) else {}
    tool = str(body.get("tool") or "").strip()
    if not tool:
        return JSONResponse(status_code=400, content={
            "code": 400, "success": False, "message": "缺少 tool 参数",
        })
    profile = str(body.get("profile") or "lzh-assistant").strip()
    summary = str(body.get("result_summary") or "")[:400]
    success = body.get("success") is not False
    # T-351：/api/agent/audit/stats 读的是内存环形缓冲，与本端点的库写入是两条路。
    # 只写库会出现"库里有 N 条、stats 全 0"的假空盘（T-344 就是这么被误导的），
    # 所以这里同步记一笔内存账 —— 它记的是"内核确实调了"，与库写入成败无关。
    try:
        from app.core.agent_audit import agent_audit

        agent_audit.record_kernel_tool(tool, profile=profile, success=success, summary=summary)
    except Exception as exc:  # noqa: BLE001 - 内存统计失败不得反噬审计主链路
        logger.warning("[AgentAudit] 内核审计内存统计失败 tool=%s: %s", tool, exc)
    try:
        recorded = await ToolAuditLog.record(
            tool_name=tool,
            arguments={
                "source": str(body.get("source") or "kernel"),
                "profile": profile,
                "tier": PROFILE_TIERS.get(profile, "unknown"),
                "args_digest": str(body.get("args_digest") or ""),
                "result_digest": str(body.get("result_digest") or ""),
            },
            result={"summary": summary},
            error=None if success else "kernel_tool_failed",
            success=success,
            session_id=str(body.get("session_id") or ""),
            novel_id=_coerce_int(body.get("novel_id")),
            permission_level=str(body.get("permission_level") or "KERNEL"),
        )
    except Exception as exc:  # noqa: BLE001 - 审计写失败不得反噬内核主链路
        logger.warning("[AgentAudit] 内核审计写入失败 tool=%s: %s", tool, exc)
        return JSONResponse(status_code=500, content={
            "code": 500, "success": False, "message": "审计写入失败",
        })
    return {"code": 0, "success": bool(recorded), "tool": tool,
            "message": "已记录" if recorded else "审计未记录（策略或存储层拒绝）"}


@agent_router.get("/agent/audit")
async def agent_audit_log(limit: int = 50, event_type: str = ""):
    """
    获取 Agent 操作审计日志。

    Args:
        limit: 返回条数（默认 50）
        event_type: 按事件类型过滤（command_dispatch|command_result|user_confirm|agent_loop|security_block）
    """
    try:
        from app.core.agent_audit import agent_audit
        entries = agent_audit.get_recent(limit=limit, event_type=event_type)
        stats = agent_audit.get_stats()
        return {
            "success": True,
            "entries": entries,
            "stats": stats,
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


@agent_router.delete("/agent/audit")
async def agent_audit_clear():
    """清空审计日志"""
    try:
        from app.core.agent_audit import agent_audit
        agent_audit.clear()
        return {"success": True, "message": "审计日志已清空"}
    except Exception as e:
        return {"success": False, "error": str(e)}


@agent_router.get("/agent/audit/stats")
async def agent_audit_stats():
    """获取审计统计摘要"""
    try:
        from app.core.agent_audit import agent_audit
        return {
            "success": True,
            "stats": agent_audit.get_stats(),
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


# ============================================================
# T-142 写面确认通道（甲：门禁挂起等人工确认）
# ------------------------------------------------------------
# 本段是"AI 真的能改稿"的唯一入口。三条硬边界写在这里，别处不许开口子：
#   ① 写工具的**执行**只有一个端点：POST /api/agent/write-tools/{tool}，
#      而且必须持有一枚**一次性确认凭据**（由 /api/agent/authorize 在人工确认后签发）。
#      没有别的路径能调到写 handler —— 这就是"零副作用"的结构性保证。
#   ② 只读档（access_mode=read_only）在门禁层就被判死，写面全空；工具面契约
#      （dsh/lzh-plugin/tool-face.json）的 write_tools 也在这一档被判"不许进内核"。
#   ③ D-26：写只能落在**当前项目**。围栏用的是与只读领域端点同一份
#      workspace_fence_denial（permission_level=WRITE ⇒ 只约束写），不另写一套。
# ============================================================

# 允许进内核写面的领域写工具（**唯一真源**：tool-face.json 的 write_tools 必须落在这里）。
# 只收"改"类：新建类没有 pre-image，撤回不了，宁可不进写面（不做假装能撤的功能）。
DOMAIN_WRITE_TOOLS: Dict[str, Dict] = {
    "save_chapter_content": {
        "description": "保存/更新章节正文与标题（需你在界面上确认后执行，可撤回）",
        "required": ("novel_id", "content"),
        "undoable": True,
    },
    "outline.update": {
        "description": "修改大纲条目（需你在界面上确认后执行，可撤回）",
        "required": ("outline_id",),
        "undoable": True,
    },
}

# 给模型/界面的人话（T-180：不回显内部码、枚举名、端点名）
WRITE_NEED_CONFIRM_TEXT = "这一步需要你确认后才能执行"
WRITE_TIMEOUT_TEXT = "等了太久没有确认，这次改动没有执行"
WRITE_REJECTED_TEXT = "你拒绝了这次改动，没有执行"
WRITE_NOT_RUN_TEXT = "这次改动没有执行"
WRITE_NO_WINDOW_TEXT = "这一步需要你确认后才能执行（现在没有可用的界面在等确认）"
WRITE_TARGET_CHANGED_TEXT = "原来要改的内容已经变了，请重新发起这次改动"


async def _audit_write_approval(record, *, outcome: str, message: str, success: bool) -> None:
    """确认/拒绝/超时/丢弃全部落审计（四种结果都有行）。

    chain_id 进 tool_call_id（同一条改动的多次尝试串成一条链），
    approval_id 进 trace_id（区分同一条链上的哪一次尝试）。
    outcome / message 一律人话 —— 内部码只在端点返回的结构化字段里。
    novel_id 用本文件的 _coerce_int 转（这里曾经写成 agent_runtime._safe_int，但那名字
    只在 agent_domain_write_tool 里 import 过，本函数看不到 ⇒ NameError 被下面的
    except 吞掉 ⇒ 确认/拒绝/超时/丢弃一条审计都没落库，看着"功能做了、审计没记"）。
    """
    from app.core.agent_runtime import audit_tool_call

    try:
        await audit_tool_call(
            tool_name=record.tool_name,
            arguments={"approval_id": record.approval_id, "summary": record.digest},
            result={"approval_id": record.approval_id, "outcome": outcome,
                    "status": record.status, "target": record.summary.get("target", ""),
                    "attempt": record.attempt},
            error=None if success else message,
            success=success,
            session_id=record.session_id or "",
            novel_id=_coerce_int(record.novel_id),
            permission_level="WRITE",
            tool_call_id=record.chain_id or "",
            trace_id=record.approval_id,
        )
    except Exception as exc:  # noqa: BLE001 - 审计是旁路，失败不得反噬门禁
        logger.warning("[WriteApproval] 审计写入失败 approval=%s: %s", record.approval_id, exc)


async def _pre_image_fingerprint(tool_name: str, arguments: Dict) -> str:
    """确认框弹出时目标内容的指纹：执行前比对，变了就必须重新发起（不按旧参数硬改）。"""
    from app.core.agent_runtime import capture_pre_image, write_approval_fingerprint

    pre = await capture_pre_image(tool_name, arguments)
    return write_approval_fingerprint((pre or {}).get("before") or {})


async def _start_write_approval(*, tool_name: str, arguments: Dict, profile: str,
                                tier_name: str, session_id: str, novel_id: int,
                                scope_novel_id: str):
    """登记一条待确认写操作（摘要 + 目标指纹 + 落库 + 广播给界面）。"""
    from app.core.agent_runtime import describe_write_action, write_approvals

    summary = await describe_write_action(tool_name, arguments)
    summary["pre_image_fp"] = await _pre_image_fingerprint(tool_name, arguments)
    return await write_approvals.open(
        tool_name=tool_name, arguments=arguments, summary=summary,
        profile=profile, session_id=session_id,
        novel_id=novel_id or str(summary.get("novel_id") or ""),
        scope_novel_id=scope_novel_id,
        **{"tier": tier_name},
    )


async def _authorize_write_with_approval(tool_for_gate: str, payload: dict, verdict) -> JSONResponse:
    """写工具的确认通道（甲）：登记 → 广播 → 挂起等 → 确认签发一次性凭据。

    · 没有界面在等（listener_count==0）⇒ **不等**，立刻按"需要确认"拒绝：
      每个写调用空转 60 秒会把 AI 变成一个看起来卡死的助手，而结论不会更好。
      记录已经落库，用户在界面上能看到它，并用「重试」重新提起。
    · 超时 ⇒ 拒绝（fail-closed），记录留 timeout，handler 一次都没被调用。
    """
    from app.core.agent_runtime import (
        WRITE_APPROVAL_AUDIT_TEXT,
        WriteApprovalStatus,
        write_approval_timeout_s,
        write_approvals,
    )

    body = payload if isinstance(payload, dict) else {}
    arguments = body.get("arguments")
    arguments = arguments if isinstance(arguments, dict) else {}
    profile = str(body.get("profile") or "lzh-assistant").strip()
    session_id = str(body.get("session_id") or "").strip()
    scope_novel_id = str(body.get("scope_novel_id") or "").strip()
    tier_name = PROFILE_TIERS.get(profile, "")
    novel_id = str(arguments.get("novel_id") or "").strip()

    record = await _start_write_approval(
        tool_name=tool_for_gate, arguments=arguments, profile=profile, tier_name=tier_name,
        session_id=session_id, novel_id=novel_id, scope_novel_id=scope_novel_id,
    )
    public = record.to_public()

    if write_approvals.listener_count() == 0:
        await _audit_write_approval(
            record, outcome="未确认", message="没有界面在等确认，未执行", success=False,
        )
        logger.warning(
            "[WriteApproval] 无监听界面，直接按需要确认拒绝 tool=%s approval=%s",
            tool_for_gate, record.approval_id,
        )
        return JSONResponse(status_code=200, content={
            "code": 0, "success": False, "allowed": False,
            "message": WRITE_NO_WINDOW_TEXT,
            "data": {"need_approval": True, "approval": public,
                     "reason_code": "needs_human_approval"},
        })

    decided = await write_approvals.wait(record, timeout_s=write_approval_timeout_s())
    status = decided.status
    public = decided.to_public()

    if status == WriteApprovalStatus.CONFIRMED.value:
        await _audit_write_approval(
            decided,
            outcome=WRITE_APPROVAL_AUDIT_TEXT.get(status, "已确认并执行"),
            message="", success=True,
        )
        logger.info("[WriteApproval] 已确认 tool=%s approval=%s", tool_for_gate, record.approval_id)
        return JSONResponse(status_code=200, content={
            "code": 0, "success": True, "allowed": True, "message": "放行",
            "data": {
                "tool": record.tool_name,
                "gated_tool": tool_for_gate,
                "profile": profile,
                "tier": tier_name,
                "permission_level": "WRITE",
                "approval_token": decided.token,
                "approval": public,
                "reason": "已确认",
            },
        })

    message = WRITE_TIMEOUT_TEXT if status == WriteApprovalStatus.TIMEOUT.value else WRITE_REJECTED_TEXT
    # 审计用「哪一种结局」（已拒绝 / 确认超时），不借界面文案 —— 界面那句说的是
    # "你看到什么"，事后复核要的是能分辨"拒绝"和"没人点"，两者不许混成一句话。
    await _audit_write_approval(
        decided,
        outcome=WRITE_APPROVAL_AUDIT_TEXT.get(status, "未执行"),
        message=message, success=False,
    )
    logger.warning(
        "[WriteApproval] 未执行 tool=%s approval=%s status=%s",
        tool_for_gate, record.approval_id, status,
    )
    return JSONResponse(status_code=200, content={
        "code": 0, "success": False, "allowed": False,
        "message": message,
        "data": {"need_approval": status == WriteApprovalStatus.TIMEOUT.value,
                 "approval": public, "reason_code": status},
    })


# ------------------------------------------------------------
# 写工具的唯一执行端点（必须持一次性确认凭据）
# ------------------------------------------------------------

@agent_router.post("/agent/write-tools/{tool_name}")
async def agent_domain_write_tool(tool_name: str, payload: Optional[dict] = None):
    """写工具执行入口：核销凭据 → 重跑门禁 → 写围栏 → pre-image → 执行 → 快照/审计。"""
    from app.core.agent_runtime import (
        _safe_int,
        write_approvals,
    )

    spec = DOMAIN_WRITE_TOOLS.get(tool_name)
    if spec is None:
        return _deny_domain(
            404, "unknown_write_tool", "这一步没有通过检查，未执行",
            {"tool": tool_name, "available": sorted(DOMAIN_WRITE_TOOLS),
             "reason_code": "unknown_write_tool"},
        )

    body = payload if isinstance(payload, dict) else {}
    profile = str(body.get("profile") or "lzh-assistant").strip()
    session_id = str(body.get("session_id") or "").strip()
    scope_novel_id = str(body.get("scope_novel_id") or "").strip()
    token = str(body.get("approval_token") or "").strip()
    arguments = {k: v for k, v in body.items()
                 if k not in _DOMAIN_TOOL_CONTROL_KEYS and k != "approval_token"}
    started_at = time.time()

    # ① 一次性凭据（工具名 + 参数指纹绑定；用过即废；过期/不存在一律拒绝）
    record, denial = write_approvals.consume_token(
        token, tool_name=tool_name, arguments=arguments,
    )
    if record is None:
        logger.warning("[WriteTools] 凭据核销失败 tool=%s: %s", tool_name, denial)
        return _deny_domain(200, "approval_required", denial, {
            "tool": tool_name, "reason_code": "approval_required",
        })

    tier_name = PROFILE_TIERS.get(record.profile) or PROFILE_TIERS.get(profile)
    from app.core.agent_runtime import (
        AuthAction,
        Channel,
        audit_tool_call,
        authorize_tool,
        capture_pre_image,
        create_write_snapshot,
        workspace_fence_denial,
    )
    from app.core.agent_tier import AgentTier
    from app.core.agent_tool_registry import AgentToolRegistry

    async def _fail(code: str, message: str, data: Optional[Dict] = None) -> JSONResponse:
        await audit_tool_call(
            tool_name=tool_name, arguments=arguments, error=message, success=False,
            duration_ms=(time.time() - started_at) * 1000, session_id=session_id,
            novel_id=_safe_int(record.novel_id), permission_level="WRITE",
            tool_call_id=record.chain_id, trace_id=record.approval_id,
        )
        return _deny_domain(200, code, message, {"tool": tool_name, **(data or {})})

    if not tier_name:
        return await _fail("unknown_profile", WRITE_NOT_RUN_TEXT)

    # ② 目标一致性（确认之后正文被改过 ⇒ 不按旧参数硬改）
    fingerprint_now = await _pre_image_fingerprint(tool_name, arguments)
    if record.summary.get("pre_image_fp") and fingerprint_now != record.summary["pre_image_fp"]:
        await _audit_write_approval(
            record, outcome="内容已变化", message=WRITE_TARGET_CHANGED_TEXT, success=False,
        )
        return await _fail("target_changed", WRITE_TARGET_CHANGED_TEXT,
                           {"needs_restart": True})

    # ③ 重跑门禁（档位取自确认时那份 profile，请求体自报的一律不采信）
    ctx = SimpleNamespace(
        novel_id=record.novel_id or None,
        session_id=record.session_id or session_id,
        novel_id_is_session_context=False,
    )
    ctx.tier = AgentTier.parse(tier_name)
    try:
        verdict = await asyncio.to_thread(
            authorize_tool, tool_name, ctx,
            channel=Channel.BLOCKING, registry=_gate_registry_view(),
        )
    except Exception as exc:  # noqa: BLE001 - 门禁异常 fail-closed
        logger.warning("[WriteTools] 门禁异常 tool=%s: %s", tool_name, exc)
        return await _fail("gate_error", WRITE_NOT_RUN_TEXT)

    action = getattr(verdict, "action", None)
    if action not in (AuthAction.EXECUTE, AuthAction.CONFIRM_TRUST_DIALOG,
                      AuthAction.CONFIRM_SSE):
        logger.warning("[WriteTools] 门禁未放行 tool=%s action=%s", tool_name, action)
        return await _fail("gate_denied", WRITE_NOT_RUN_TEXT)

    # ④ 写围栏（D-26：只能改当前项目；与只读端点同一份判定）
    try:
        fence = await asyncio.to_thread(
            workspace_fence_denial, tool_name, arguments, ctx,
            requested_scope=record.scope_novel_id or scope_novel_id,
            enforce_session_scope=True, permission_level="WRITE",
        )
    except Exception as exc:  # noqa: BLE001 - 围栏异常同样 fail-closed
        logger.warning("[WriteTools] 围栏异常 tool=%s: %s", tool_name, exc)
        return await _fail("fence_error", WRITE_NOT_RUN_TEXT)
    if fence:
        return await _fail(str(fence.get("code") or "workspace_denied"),
                           str(fence.get("message") or WRITE_NOT_RUN_TEXT),
                           fence.get("data") or {})

    # ⑤ pre-image（撤回的唯一依据）→ 执行 → 快照
    pre_image = await capture_pre_image(tool_name, arguments)
    from app.core.agent_runtime import execute_and_audit

    result = await execute_and_audit(
        {"name": tool_name, "arguments": arguments, "tool_call_id": record.approval_id},
        ctx, registry=AgentToolRegistry, permission_level="WRITE",
        started_at=started_at, correlation_id=record.chain_id,
    )
    if not result.success:
        await _audit_write_approval(
            record, outcome="执行失败", message=WRITE_NOT_RUN_TEXT, success=False,
        )
        return _deny_domain(200, "tool_error", str(result.error or WRITE_NOT_RUN_TEXT), {
            "tool": tool_name, "reason_code": "tool_error",
        })

    undo = await create_write_snapshot(
        approval=record, pre_image=pre_image,
        target=str(record.summary.get("target") or ""), digest=record.digest,
    )
    data_payload = dict(result.result) if isinstance(result.result, dict) else {
        "result": result.result,
    }
    data_payload.update({
        "tool": tool_name,
        "approval": record.to_public(),
        "undo": undo,
        "permission_level": "WRITE",
        "verified": bool(result.verified),
    })
    return JSONResponse(status_code=200, content={
        "code": 0, "success": True, "allowed": True, "message": "已执行", "data": data_payload,
    })


# ------------------------------------------------------------
# 待确认记录：回看 / 确认 / 拒绝 / 重试 / 丢弃
# ------------------------------------------------------------

@agent_router.get("/agent/approvals")
async def agent_approval_list(status: str = "", limit: int = 20):
    """待确认/已超时记录列表（界面回看与重试都读这里；丢弃过的不再提示）。"""
    from app.core.agent_runtime import write_approvals

    records = await write_approvals.list(status=status.strip() or None,
                                         limit=max(1, min(int(limit or 20), 100)))
    return JSONResponse(status_code=200, content={
        "code": 0, "success": True,
        "data": {"count": len(records), "items": [r.to_public() for r in records]},
    })


@agent_router.get("/agent/approvals/stream")
async def agent_approval_stream():
    """确认事件流：界面上那张确认框的数据源（SSE）。

    订阅本身就等于"有一个界面在等确认" —— 没有订阅者时门禁不会挂起（见
    _authorize_write_with_approval）：宁可立刻说"需要你确认"，也不空转 60 秒。
    """
    import json as _json

    from fastapi.responses import StreamingResponse

    from app.core.agent_runtime import write_approvals

    queue = write_approvals.subscribe()

    async def _events():
        try:
            yield "data: " + _json.dumps({"type": "ready"}, ensure_ascii=False) + "\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"  # 心跳，兼作断线探测
                    continue
                yield "data: " + _json.dumps(event, ensure_ascii=False) + "\n\n"
        finally:
            write_approvals.unsubscribe(queue)

    return StreamingResponse(_events(), media_type="text/event-stream",
                             headers={"cache-control": "no-cache",
                                      "x-accel-buffering": "no"})


@agent_router.post("/agent/approvals/{approval_id}/decision")
async def agent_approval_decision(approval_id: str, payload: Optional[dict] = None):
    """界面上的「确认」/「拒绝」。

    · 有人正在等（甲：门禁挂起中）⇒ 只做决定，凭据随挂起的那次调用返回；
    · 没人等（「重试」重新提起的记录）⇒ 由服务端代执行：核销新凭据 → 同一条
      写链路（门禁/围栏/pre-image/审计），用户点确认就是这次执行的授权。
    """
    from app.core.agent_runtime import WriteApprovalStatus, write_approvals

    body = payload if isinstance(payload, dict) else {}
    decision = str(body.get("decision") or "approve").strip().lower()
    approve = decision in ("approve", "approved", "confirm", "yes", "确认", "允许")
    if decision in ("reject", "rejected", "deny", "no", "拒绝"):
        approve = False

    live_waiter = approval_id in getattr(write_approvals, "_waiters", {})
    record = await write_approvals.decide(approval_id, approve)
    if record is None:
        return JSONResponse(status_code=404, content={
            "code": 404, "success": False, "message": "这条待确认记录已经不在了，请重新发起",
            "data": {},
        })

    if not approve:
        await _audit_write_approval(record, outcome="已拒绝", message=WRITE_REJECTED_TEXT,
                                    success=False)
        return JSONResponse(status_code=200, content={
            "code": 0, "success": True, "message": WRITE_REJECTED_TEXT,
            "data": {"approval": record.to_public(), "executed": False},
        })

    if live_waiter:
        return JSONResponse(status_code=200, content={
            "code": 0, "success": True, "message": "已确认",
            "data": {"approval": record.to_public(), "executed": False,
                     "note": "确认已生效，正在由发起方执行"},
        })

    # 无人等待 ⇒ 服务端代执行（重试路径）
    outcome = await _execute_approved_record(record)
    return JSONResponse(status_code=200, content={
        "code": 0 if outcome.get("ok") else 1,
        "success": bool(outcome.get("ok")),
        "message": outcome.get("message") or "",
        "data": {"approval": (await write_approvals.get(approval_id)).to_public(),
                 "executed": bool(outcome.get("ok")), "result": outcome.get("data")},
    }) if outcome.get("ok") else JSONResponse(status_code=200, content={
        "code": 1, "success": False, "message": outcome.get("message") or WRITE_NOT_RUN_TEXT,
        "data": {"approval": (await write_approvals.get(approval_id)).to_public(),
                 "executed": False, "result": outcome.get("data")},
    })


async def _execute_approved_record(record) -> Dict:
    """服务端代执行（仅「重试后确认」这一条路）：复用写工具执行端点的同一套判定。"""
    body = {"profile": record.profile, "session_id": record.session_id,
            "scope_novel_id": record.scope_novel_id, "approval_token": record.token}
    body.update(record.arguments or {})
    response = await agent_domain_write_tool(record.tool_name, body)
    import json as _json

    try:
        payload = _json.loads(response.body.decode("utf-8"))
    except (AttributeError, ValueError):
        return {"ok": False, "message": WRITE_NOT_RUN_TEXT, "data": {}}
    return {"ok": bool(payload.get("allowed")), "message": payload.get("message") or "",
            "data": payload.get("data") or {}}


@agent_router.post("/agent/approvals/{approval_id}/retry")
async def agent_approval_retry(approval_id: str, payload: Optional[dict] = None):
    """重新提起一条没确认的改动：新记录 + 新凭据；旧凭据作废。

    重试前**重新校验目标**：原来要改的内容已经变了 ⇒ 明确拒绝（不按旧参数硬改）。
    """
    from app.core.agent_runtime import write_approvals

    old = await write_approvals.get(approval_id)
    if old is None:
        return JSONResponse(status_code=404, content={
            "code": 404, "success": False, "message": "这条待确认记录已经不在了，请重新发起",
            "data": {},
        })
    fingerprint_now = await _pre_image_fingerprint(old.tool_name, old.arguments)
    if old.summary.get("pre_image_fp") and fingerprint_now != old.summary["pre_image_fp"]:
        await _audit_write_approval(old, outcome="内容已变化", message=WRITE_TARGET_CHANGED_TEXT,
                                    success=False)
        return JSONResponse(status_code=200, content={
            "code": 1, "success": False, "message": WRITE_TARGET_CHANGED_TEXT,
            "data": {"needs_restart": True, "approval": old.to_public()},
        })

    fresh = await write_approvals.retry(approval_id)
    if fresh is None:
        return JSONResponse(status_code=404, content={
            "code": 404, "success": False, "message": "这条待确认记录已经不在了，请重新发起",
            "data": {},
        })
    # 重试后的摘要沿用原目标指纹：目标变了就在这里被拦下（比对的是"用户当初看到的那份"）
    fresh.summary["pre_image_fp"] = old.summary.get("pre_image_fp", "")
    await _audit_write_approval(fresh, outcome="已重新提起", message="", success=True)
    return JSONResponse(status_code=200, content={
        "code": 0, "success": True, "message": "已重新提起，请在界面上确认",
        "data": {"approval": fresh.to_public()},
    })


@agent_router.post("/agent/approvals/{approval_id}/discard")
async def agent_approval_discard(approval_id: str):
    """丢弃一条待确认改动：作废、不再提示、留审计。"""
    from app.core.agent_runtime import write_approvals

    record = await write_approvals.discard(approval_id)
    if record is None:
        return JSONResponse(status_code=404, content={
            "code": 404, "success": False, "message": "这条待确认记录已经不在了", "data": {},
        })
    await _audit_write_approval(record, outcome="已丢弃", message="已丢弃，不会再提示",
                                success=False)
    return JSONResponse(status_code=200, content={
        "code": 0, "success": True, "message": "已丢弃，不会再提示",
        "data": {"approval": record.to_public()},
    })


# ------------------------------------------------------------
# 撤回：最近 N 次写改动可以反悔
# ------------------------------------------------------------

@agent_router.get("/agent/undo/list")
async def agent_undo_list(novel_id: int = 0, limit: int = 5):
    """最近可撤回的写改动（超出范围的由界面明确说明，不许假装能撤）。"""
    from app.core.agent_runtime import WRITE_APPROVAL_KEEP_RECENT, list_write_snapshots

    items = await list_write_snapshots(
        novel_id=novel_id or None,
        limit=max(1, min(int(limit or WRITE_APPROVAL_KEEP_RECENT), 20)),
    )
    return JSONResponse(status_code=200, content={
        "code": 0, "success": True,
        "data": {"count": len(items), "items": items,
                 "keep_recent": WRITE_APPROVAL_KEEP_RECENT},
    })


@agent_router.post("/agent/undo/{snapshot_id}")
async def agent_undo_one(snapshot_id: str, payload: Optional[dict] = None):
    """撤回一次写改动：走同一条链路（门禁已由确认的门禁结果覆盖、写围栏照旧、进审计）。"""
    from app.core.agent_runtime import load_write_snapshot, undo_write_snapshot, workspace_fence_denial
    from app.core.agent_tier import AgentTier

    body = payload if isinstance(payload, dict) else {}
    confirm_overwrite = bool(body.get("confirm_overwrite"))

    snapshot = await load_write_snapshot(snapshot_id)
    if snapshot is None:
        return JSONResponse(status_code=200, content={
            "code": 1, "success": False, "message": "找不到这条改动记录，无法撤回", "data": {},
        })
    # 撤回本身也是写操作：D-26 写围栏照旧（只能撤当前项目内的改动）
    profile = str(body.get("profile") or "lzh-assistant").strip()
    tier_name = PROFILE_TIERS.get(profile)
    if not tier_name:
        return JSONResponse(status_code=200, content={
            "code": 1, "success": False, "message": WRITE_NOT_RUN_TEXT, "data": {},
        })
    ctx = SimpleNamespace(novel_id=snapshot["novel_id"] or None,
                          session_id=str(body.get("session_id") or ""),
                          novel_id_is_session_context=False)
    ctx.tier = AgentTier.parse(tier_name)
    try:
        fence = await asyncio.to_thread(
            workspace_fence_denial, snapshot["tool_name"],
            {"novel_id": snapshot["novel_id"]}, ctx,
            requested_scope=str(body.get("scope_novel_id") or "").strip(),
            enforce_session_scope=True, permission_level="WRITE",
        )
    except Exception as exc:  # noqa: BLE001 - 围栏异常 fail-closed
        logger.warning("[Undo] 围栏异常 snapshot=%s: %s", snapshot_id, exc)
        return JSONResponse(status_code=200, content={
            "code": 1, "success": False, "message": WRITE_NOT_RUN_TEXT, "data": {},
        })
    if fence:
        logger.warning("[Undo] 围栏拒绝 snapshot=%s code=%s", snapshot_id, fence.get("code"))
        return JSONResponse(status_code=200, content={
            "code": 1, "success": False,
            "message": str(fence.get("message") or WRITE_NOT_RUN_TEXT),
            "data": {"snapshot_id": snapshot_id, "reason_code": fence.get("code")},
        })

    outcome = await undo_write_snapshot(snapshot_id, confirm_overwrite=confirm_overwrite)
    if not outcome.get("ok"):
        return JSONResponse(status_code=200, content={
            "code": 1, "success": False, "message": outcome.get("message") or WRITE_NOT_RUN_TEXT,
            "data": outcome.get("data") or {},
        })
    return JSONResponse(status_code=200, content={
        "code": 0, "success": True, "message": outcome.get("message") or "已撤回这次改动",
        "data": outcome.get("data") or {},
    })


# ============================================================
# T-332：AI 写权限三档 —— 工单查询 / 允许 / 拒绝 / 永久允许该工具 / 审计
# ------------------------------------------------------------
# 内核是 headless 的，不能阻塞等待人工点击，所以「需确认档」走**工单**：
#   /api/agent/authorize 对写操作返回 DENY + reason_code=pending_approval + 工单 id；
#   界面拿到工单 → 用户点「允许」→ 工单 approved（单次有效 + 过期作废）；
#   模型重试同一次调用（同工具 + 同参数指纹）→ 命中已批准工单 → ALLOW 并核销。
# 安全底线写在这里，别处不许开口子：
#   ① 工单单次有效 + 过期不复用（核销在写权限模块里，端点只做决定）；
#   ② 永久允许**只能按工具**，没有「全部允许」入口（工具名是必填的具体值）；
#   ③ 只读档下不提供任何临时放行端点（批准了也不放行，裁决点在前面的 authorize）。
# ============================================================


def _ticket_deny(status: int, message: str, data: Optional[Dict] = None) -> JSONResponse:
    return JSONResponse(status_code=status, content={
        "code": status, "success": False, "message": message, "data": data or {},
    })


@agent_router.get("/agent/write-permission")
async def agent_write_permission_state():
    """当前写权限档位 + 待确认工单数（界面选择器与确认卡片都用这一份）。"""
    mode = await ai_write_permission.get_mode()
    snapshot = ai_write_permission.mode_snapshot(mode)
    snapshot["allowed_tools"] = await ai_write_permission.get_allowed_tools()
    snapshot["pending_count"] = len(ai_write_permission.write_tickets.pending())
    return JSONResponse(status_code=200, content={
        "code": 0, "success": True, "message": "", "data": snapshot,
    })


@agent_router.get("/agent/write-permission/pending")
async def agent_write_permission_pending():
    """待确认工单清单（界面轮询这个端点，拿到就渲染确认卡片）。"""
    items = [ticket.to_public() for ticket in ai_write_permission.write_tickets.pending()]
    return JSONResponse(status_code=200, content={
        "code": 0, "success": True, "message": "",
        "data": {"count": len(items), "items": items},
    })


@agent_router.post("/agent/write-permission/tickets/{ticket_id}/approve")
async def agent_write_permission_approve(ticket_id: str):
    """允许这一次写操作（单次有效：AI 重试那一次调用，之后同一工单不再生效）。"""
    ticket, error = ai_write_permission.write_tickets.approve(ticket_id)
    if ticket is None:
        # 过期与"不存在/已用过"分开报：界面能说清是哪种，测试也能断言到"过期"
        gone_code = ("ticket_expired"
                     if error == ai_write_permission.TEXT_TICKET_EXPIRED
                     else "ticket_gone")
        return _ticket_deny(200, error or ai_write_permission.TEXT_TICKET_GONE,
                            {"ticket_id": ticket_id, "reason_code": gone_code})
    await ai_write_permission.audit_write_decision(
        tool=ticket.tool, arguments=ticket.arguments, mode=await ai_write_permission.get_mode(),
        outcome="approved_by_user", success=True, ticket=ticket,
    )
    return JSONResponse(status_code=200, content={
        "code": 0, "success": True, "message": "已允许，AI 会继续执行这一步",
        "data": {"ticket": ticket.to_public()},
    })


@agent_router.post("/agent/write-permission/tickets/{ticket_id}/deny")
async def agent_write_permission_deny(ticket_id: str, payload: Optional[dict] = None):
    """拒绝这一次写操作。可带一句理由（会原样说给模型听）。"""
    body = payload if isinstance(payload, dict) else {}
    reason = str(body.get("reason") or "").strip()
    ticket, error = ai_write_permission.write_tickets.deny(ticket_id, reason=reason)
    if ticket is None:
        # 过期与"不存在/已用过"分开报：界面能说清是哪种，测试也能断言到"过期"
        gone_code = ("ticket_expired"
                     if error == ai_write_permission.TEXT_TICKET_EXPIRED
                     else "ticket_gone")
        return _ticket_deny(200, error or ai_write_permission.TEXT_TICKET_GONE,
                            {"ticket_id": ticket_id, "reason_code": gone_code})
    await ai_write_permission.audit_write_decision(
        tool=ticket.tool, arguments=ticket.arguments, mode=await ai_write_permission.get_mode(),
        outcome="denied_by_user", success=False, ticket=ticket,
        error=reason or "用户拒绝",
    )
    return JSONResponse(status_code=200, content={
        "code": 0, "success": True, "message": "已拒绝，这一步不会执行",
        "data": {"ticket": ticket.to_public()},
    })


# ============================================================
# T-461：确认等待通道（内核在那里**阻塞等**用户点确认）
# ------------------------------------------------------------
# 为什么需要它：pending_approval 原先在模型侧只剩一句"等你确认"，然后这一轮就结束了；
# 模型只能自己编一个不存在的按钮（T-459）。这里让内核带着工单号回来等一段：
#   · 用户点「允许」⇒ 当场核销这张工单 ⇒ 返回 allowed=true ⇒ 内核**同一轮**继续
#     执行那一次调用（文件真的落盘）；
#   · 用户点「拒绝」⇒ 返回 allowed=false + 拒绝理由 ⇒ 模型收到"不做，因为…"；
#   · 等到超时 / 工单过期 ⇒ 返回 allowed=false + "还没收到你的决定"，内核收尾，
#     用户之后仍可批准并让模型重试（老口径，作为降级路径保留）。
# 安全边界不变：只认**服务端工单表**里那张已批准、未消费、未过期、同工具同参数的工单；
# 请求体里没有任何"我已经批准了"之类的自述字段可以采信。
# 单次有效：这里核销之后同一张工单不再放行（剩下的靠 claim 的指纹与 consumed）。
# ============================================================


@agent_router.post("/authorize/await")
@agent_router.post("/agent/authorize/await")
async def authorize_await(payload: Optional[dict] = None):
    """带工单号回来等用户裁决：批准 → 放行（并核销），拒绝/超时 → 带理由不放行。"""
    import asyncio
    import time as _time

    body = payload if isinstance(payload, dict) else {}
    ticket_id = str(body.get("ticket_id") or "").strip()
    tool = str(body.get("tool") or "").strip()
    if not ticket_id:
        return JSONResponse(status_code=200, content={
            "code": 0, "success": False, "allowed": False,
            "message": ai_write_permission.TEXT_TICKET_GONE,
            "verdict": "missing_ticket", "ticket_id": "",
            "data": {"reason_code": "missing_ticket"},
        })
    budget_ms = ai_write_permission.approval_wait_ms()
    asked = body.get("timeout_ms")
    if isinstance(asked, (int, float)) and asked > 0:
        # 内核可以要得**更短**（它自己的预算），但不能要得更长 —— 上限在服务端
        budget_ms = min(budget_ms, int(asked)) if budget_ms else 0
    deadline = _time.monotonic() + max(0, budget_ms) / 1000.0
    waited_at = _time.monotonic()

    def _reply(allowed: bool, message: str, verdict: str, ticket=None) -> JSONResponse:
        data = {"reason_code": verdict, "ticket_id": ticket_id,
                "waited_ms": int((_time.monotonic() - waited_at) * 1000)}
        if ticket is not None:
            data["ticket"] = ticket.to_public()
        return JSONResponse(status_code=200, content={
            "code": 0, "success": bool(allowed), "allowed": bool(allowed),
            "message": message, "verdict": verdict, "ticket_id": ticket_id, "data": data,
        })

    while True:
        status, ticket = ai_write_permission.write_tickets.poll(ticket_id)
        if ticket is None:
            return _reply(False, ai_write_permission.TEXT_TICKET_GONE, "ticket_gone")
        if tool and ticket.tool and tool != ticket.tool:
            # 工单不是这一步的 ⇒ 不采信（防"拿别处的批准去放行这次调用"）
            return _reply(False, ai_write_permission.TEXT_TICKET_GONE, "ticket_mismatch")
        if status == ai_write_permission.STATUS_APPROVED:
            claimed = ai_write_permission.write_tickets.claim(ticket.tool, ticket.arguments)
            if claimed is not None:
                await ai_write_permission.audit_write_decision(
                    tool=claimed.tool, arguments=claimed.arguments,
                    mode=await ai_write_permission.get_mode(),
                    outcome="approved_retry_allowed", success=True, ticket=claimed,
                )
                return _reply(True, ai_write_permission.TEXT_APPROVED, "approved", claimed)
            # 已被别处核销 / 刚好过期 ⇒ 当作已失效（单次有效的底线）
            return _reply(False, ai_write_permission.TEXT_TICKET_GONE, "ticket_gone", ticket)
        if status == ai_write_permission.STATUS_CONSUMED:
            # 已经用掉（包括刚才那一次）⇒ 单次有效，不许再放行第二次
            return _reply(False, ai_write_permission.TEXT_TICKET_GONE, "ticket_gone", ticket)
        if status == ai_write_permission.STATUS_DENIED:
            return _reply(False, ai_write_permission.denied_message(ticket), "denied", ticket)
        if status == ai_write_permission.STATUS_EXPIRED:
            return _reply(False, ai_write_permission.TEXT_TICKET_EXPIRED, "expired", ticket)
        if _time.monotonic() >= deadline:
            return _reply(False, ai_write_permission.TEXT_PENDING_TIMEOUT,
                          "approval_timeout", ticket)
        await asyncio.sleep(0.2)


@agent_router.post("/agent/write-permission/tickets/{ticket_id}/allow-tool")
async def agent_write_permission_allow_tool(ticket_id: str, payload: Optional[dict] = None):
    """永久允许**这一个工具**（不是"全部允许"）：此后该工具的写操作免确认。

    只读档下不生效（裁决点在 authorize：只读档一律拒绝），这里仍会把清单落库，
    切回需确认档时才起作用 —— 不提供任何跨档后门。
    """
    body = payload if isinstance(payload, dict) else {}
    ticket = ai_write_permission.write_tickets.get(ticket_id)
    tool_name = str(body.get("tool") or (ticket.tool if ticket else "")).strip()
    try:
        allowed = await ai_write_permission.allow_tool(tool_name)
    except ValueError as exc:
        return _ticket_deny(400, str(exc), {"ticket_id": ticket_id})
    if ticket is not None:
        ai_write_permission.write_tickets.deny(ticket_id, by="user")
        await ai_write_permission.audit_write_decision(
            tool=ticket.tool, arguments=ticket.arguments,
            mode=await ai_write_permission.get_mode(), outcome="tool_permanently_allowed",
            success=True, ticket=ticket,
        )
    return JSONResponse(status_code=200, content={
        "code": 0, "success": True, "message": "已允许这个工具长期使用",
        "data": {"tool": tool_name, "allowed_tools": allowed},
    })


@agent_router.get("/agent/write-permission/audit")
async def agent_write_permission_audit(limit: int = 50):
    """三档写决策的审计流水（工具名 / 参数摘要 / 路径 / 时间 / 结果）。"""
    rows = await ai_write_permission.list_audit(limit=max(1, min(int(limit or 50), 200)))
    return JSONResponse(status_code=200, content={
        "code": 0, "success": True, "message": "",
        "data": {"count": len(rows), "items": rows},
    })
