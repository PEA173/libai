"""
P0-003 上下文预算显式化 - 预算查询 API

不改变 ContextBuilder 核心, 仅暴露真实计算结果
"""
from fastapi import APIRouter, Query
from typing import Optional
import logging

logger = logging.getLogger(__name__)

router = APIRouter(tags=["上下文预算"])

# 预算口径的唯一真源：窗口只认模型声明的 contextWindow，认不到就是「未知」
from app.core.context_limits import resolve_context_budget, usage_percent

@router.get("/api/context/budget")
async def get_context_budget(
    novel_id: Optional[str] = Query(None),
    chapter_id: Optional[str] = Query(None),
    model_id: Optional[str] = Query(None, description="当前模型 id；留空则用 Active 模型"),
    provider: Optional[str] = Query(None, description="模型所属 provider；留空则取模型配置里的"),
):
    """
    获取当前上下文预算状态
    计算: 已使用 = 章节内容 + 角色/世界观等装配内容估算
    剩余 = 可用上限(窗口 − 预留) - 已用
    压缩状态 = compressor 是否已触发

    上下文窗口口径（T-214 起，T-219 加兜底）：上限 = 当前模型窗口 − 输出预留。
    窗口按「模型声明 → models.dev 目录 → 内置目录」四级查（见 core/context_limits.py），
    四级都查不到时 context_limit / remaining / usage_pct 一律返回 null，limit_source 为
    "unknown" —— 界面据此显示「未知」，不拿 1M 兜底数字冒充真实上限。
    limit_source 同时告诉界面这个数字哪来的：model:<id> / catalog:models.dev / catalog:builtin。
    """
    try:
        # 直接以函数方式调用时（测试/内部），FastAPI 的 Query 默认值不会注入成 None，
        # 那会变成一串 "Query(...)" 被当成 provider —— 这里统一收敛成「空就是没传」。
        _model_id = model_id if isinstance(model_id, str) and model_id.strip() else None
        _provider = provider if isinstance(provider, str) and provider.strip() else None
        budget = resolve_context_budget(_model_id, provider=_provider)
        context_limit = budget.limit
        window = budget.window
        reserved = budget.reserved
        limit_source = budget.source

        used = 0
        details = {}
        # 若提供了 novel_id, 尝试计算实际上下文占用 (轻量估算)
        _novel_id_raw = str(novel_id).strip() if novel_id is not None and not isinstance(novel_id, type(Query(None))) else ""
        if _novel_id_raw:
            try:
                from app.services.context_assembly_service import context_assembly_service, ContextAssemblyRequest
                parsed_novel_id = int(_novel_id_raw) if _novel_id_raw.isdigit() else _novel_id_raw
                req = ContextAssemblyRequest(novel_id=parsed_novel_id, chapter_id=chapter_id, user_instruction="预算探针")
                result = await context_assembly_service.assemble(req)
                used = result.total_tokens
                details = {
                    "sections": len(result.sections),
                    "truncated": result.truncated,
                    "section_types": [s.type for s in result.sections],
                }
            except Exception as e:
                logger.debug(f"[ContextBudget] 装配估算失败: {e}")
                used = 0

        # 上限已是「窗口 − 预留」，剩余里不再二次扣 reserved（否则预留被扣两遍）
        remaining = max(0, context_limit - used) if context_limit is not None else None
        usage_pct = usage_percent(used, context_limit)
        over_limit = bool(context_limit) and used > context_limit
        # 压缩状态: 基于阈值判断；上限未知时状态也是未知（不给假绿灯）
        if usage_pct is None:
            status = "unknown"
        elif usage_pct >= 90:
            status = "critical"
        elif usage_pct >= 75:
            status = "warning"
        elif usage_pct >= 60:
            status = "notice"
        else:
            status = "normal"

        # auto_clear 开关 (复用 settings 表或默认 true)
        auto_clear = True
        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db("app")
            try:
                cur = await db.execute("SELECT value FROM settings WHERE key='auto_clear_context'")
                row = await cur.fetchone()
                if row and row[0] is not None:
                    auto_clear = row[0] in ("true", "1", "True", "TRUE")
            finally:
                await db.close()
        except Exception as exc:
            logger.debug("[context_budget] Suppressed: %s", exc)

        return {
            "success": True,
            "data": {
                # 可用上限 = 模型窗口 − 预留；未识别到模型窗口时为 null
                "context_limit": context_limit,
                # 模型自己声明的窗口（界面据此说「当前模型窗口 X」）
                "window": window,
                # 窗口是否识别到：false 时上面两个数字都不可展示
                "window_known": budget.known,
                # 数字来源：model:<id> = 模型配置声明；catalog:models.dev / catalog:builtin
                # = 目录兜底；unknown = 没识别到模型窗口
                "limit_source": limit_source,
                "reserved": reserved,
                "used": used,
                "remaining": remaining,
                "usage_pct": usage_pct,
                "over_limit": over_limit,
                "compression_status": status,
                "auto_clear": auto_clear,
                "details": details,
            }
        }
    except Exception as e:
        logger.error(f"[ContextBudget] 查询失败: {e}")
        return {"success": False, "msg": str(e), "data": None}


@router.get("/api/context/lightweight")
async def get_lightweight_context(
    novel_id: str = Query(..., description="小说ID"),
    chapter_id: Optional[str] = Query(None, description="当前章节ID"),
):
    """P0-002 轻量四件套查询 (人物+世界观+摘要+最近5章)"""
    try:
        from app.services.context_assembly_service import assemble_lightweight_context
        parsed_nid = int(novel_id) if str(novel_id).isdigit() else novel_id
        pack = await assemble_lightweight_context(parsed_nid, chapter_id)
        return {
            "success": True,
            "data": {
                "characters": pack.characters,
                "world": pack.world,
                "summary": pack.summary,
                "recent_chapters": pack.recent_chapters,
                "recent_count": len(pack.recent_chapters),
                "total_chars": pack.total_chars,
                "truncated": pack.truncated,
                "prompt": pack.to_prompt(),
            }
        }
    except Exception as e:
        logger.error(f"[Lightweight] 查询失败: {e}")
        return {"success": False, "msg": str(e)}
