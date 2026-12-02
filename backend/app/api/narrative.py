"""
叙事工程学 API 路由
基于 Ponytail YAGNI 哲学 + Matt Pocock 工程规范

端点：
- POST /api/narrative/yagni/check-setting - YAGNI 设定剪枝检查
- POST /api/narrative/yagni/check-character - YAGNI 角色复用检索
- POST /api/narrative/yagni/prune - YAGNI 叙事剪枝
- POST /api/narrative/term/register - 注册叙事术语
- POST /api/narrative/term/check-contradiction - 检查叙事矛盾
- POST /api/narrative/refactor/plan - 生成剧情重构计划
"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from typing import Optional, List, Dict
import json
import logging

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/narrative", tags=["叙事工程学"])


class YagniSettingCheckRequest(BaseModel):
    novel_id: int
    setting_name: str
    setting_category: str  # geography/power_system/faction/history/rule/other


class YagniCharacterCheckRequest(BaseModel):
    novel_id: int
    new_role: str
    personality: str = ""


class YagniPruneRequest(BaseModel):
    novel_id: int
    chapter_no: int
    content: str


class NarrativeTermRequest(BaseModel):
    novel_id: int
    term_name: str
    category: str  # character/item/location/realm/technique/other
    definition: str = ""
    rules: Dict = {}


class ContradictionCheckRequest(BaseModel):
    novel_id: int
    text: str
    chapter_no: int


class RefactorPlanRequest(BaseModel):
    novel_id: int
    target_chapter_no: int
    original_event: str
    new_event: str


# ==================== YAGNI 叙事减负门禁 ====================

@router.post("/yagni/check-setting")
async def check_setting_yagni(request: YagniSettingCheckRequest):
    """
    YAGNI 设定剪枝检查
    
    当作者录入新设定时，检查是否与现有设定重复或在近期剧情中不需要
    """
    from app.core.database import get_db
    from app.services.narrative_engine import NarrativeEngine
    
    db = await get_db()
    try:
        engine = NarrativeEngine(db)
        result = await engine.check_worldbuilding_yagni(
            request.novel_id, request.setting_name, request.setting_category
        )
        return {
            "code": 0,
            "message": "success",
            "data": {
                "is_redundant": result.is_redundant,
                "redundancy_score": result.redundancy_score,
                "reason": result.reason,
                "suggestions": result.suggestions
            }
        }
    except Exception as e:
        logger.error(f"YAGNI 设定检查失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.post("/yagni/check-character")
async def check_character_yagni(request: YagniCharacterCheckRequest):
    """
    YAGNI 角色复用检索
    
    检查是否有闲置角色可以替代新角色的创建
    """
    from app.core.database import get_db
    from app.services.narrative_engine import NarrativeEngine
    
    db = await get_db()
    try:
        engine = NarrativeEngine(db)
        result = await engine.find_character_reuse_opportunity(
            request.novel_id, request.new_role, request.personality
        )
        return {
            "code": 0,
            "message": "success",
            "data": result
        }
    except Exception as e:
        logger.error(f"YAGNI 角色检查失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.post("/yagni/prune")
async def prune_narrative(request: YagniPruneRequest):
    """
    YAGNI 极简叙事剪枝
    
    检测并裁剪冗长的过渡段落、华丽但空洞的描写
    """
    from app.core.database import get_db
    from app.services.narrative_engine import NarrativeEngine
    
    db = await get_db()
    try:
        engine = NarrativeEngine(db)
        result = await engine.prune_narrative_bloat(
            request.novel_id, request.chapter_no, request.content
        )
        return {
            "code": 0,
            "message": "success",
            "data": result
        }
    except Exception as e:
        logger.error(f"叙事剪枝失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


# ==================== 叙事术语契约 ====================

@router.post("/term/register")
async def register_term(request: NarrativeTermRequest):
    """
    注册叙事术语到契约表
    
    建立统一的叙事语言规范，防止命名漂移
    """
    from app.core.database import get_db
    from app.services.narrative_engine import NarrativeEngine, NarrativeTerm
    
    db = await get_db()
    try:
        engine = NarrativeEngine(db)
        term = NarrativeTerm(
            term_name=request.term_name,
            category=request.category,
            definition=request.definition,
            rules=request.rules
        )
        success = await engine.register_narrative_term(request.novel_id, term)
        return {
            "code": 0 if success else 1,
            "message": "success" if success else "注册失败",
            "data": {"registered": success}
        }
    except Exception as e:
        logger.error(f"注册术语失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.post("/term/check-contradiction")
async def check_contradiction(request: ContradictionCheckRequest):
    """
    检查文本中的叙事矛盾
    
    基于术语契约，检查是否违反已建立的叙事规则
    """
    from app.core.database import get_db
    from app.services.narrative_engine import NarrativeEngine
    
    db = await get_db()
    try:
        engine = NarrativeEngine(db)
        contradictions = await engine.check_narrative_contradiction(
            request.novel_id, request.text, request.chapter_no
        )
        return {
            "code": 0,
            "message": "success",
            "data": {
                "has_contradictions": len(contradictions) > 0,
                "count": len(contradictions),
                "contradictions": contradictions
            }
        }
    except Exception as e:
        logger.error(f"矛盾检查失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


# ==================== 剧情重构 RFC 引擎 ====================

@router.post("/refactor/plan")
async def generate_refactor_plan(request: RefactorPlanRequest):
    """
    生成剧情重构计划（RFC 报告）
    
    基于因果链追踪，分析修改历史章节的影响范围
    """
    from app.core.database import get_db
    from app.services.narrative_engine import NarrativeEngine
    
    db = await get_db()
    try:
        engine = NarrativeEngine(db)
        plan = await engine.generate_refactor_plan(
            request.novel_id,
            request.target_chapter_no,
            request.original_event,
            request.new_event
        )
        
        # 保存到数据库
        await db.execute("""
            INSERT INTO story_refactor_plans 
            (novel_id, target_chapter_no, original_event, new_event, 
             affected_chapters_json, conflict_count, repair_steps_json, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')
        """, (
            request.novel_id,
            request.target_chapter_no,
            request.original_event,
            request.new_event,
            json.dumps(plan.affected_chapters),
            len(plan.conflicts),
            json.dumps(plan.repair_steps, ensure_ascii=False)
        ))
        await db.commit()
        
        return {
            "code": 0,
            "message": "success",
            "data": {
                "target_chapter_no": plan.target_chapter_no,
                "original_event": plan.original_event,
                "new_event": plan.new_event,
                "affected_chapters": plan.affected_chapters,
                "affected_count": len(plan.affected_chapters),
                "conflicts": plan.conflicts,
                "conflict_count": len(plan.conflicts),
                "repair_steps": plan.repair_steps,
                "confidence_score": plan.confidence_score,
                "summary": self._generate_plan_summary(plan)
            }
        }
    except Exception as e:
        logger.error(f"生成重构计划失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


def _generate_plan_summary(plan) -> str:
    """生成计划摘要"""
    if not plan.affected_chapters and not plan.conflicts:
        return "✅ 此修改影响范围小，可安全执行"
    
    summary = f"⚠️ 此修改将影响 {len(plan.affected_chapters)} 个后续章节"
    if plan.conflicts:
        summary += f"，发现 {len(plan.conflicts)} 处叙事冲突"
    summary += f"。建议置信度: {plan.confidence_score:.0%}"
    return summary


@router.get("/refactor/plans/{novel_id}")
async def list_refactor_plans(novel_id: int):
    """获取小说的所有重构计划"""
    from app.core.database import get_db
    
    db = await get_db()
    try:
        async with db.execute("""
            SELECT id, target_chapter_no, original_event, new_event, 
                   conflict_count, status, created_at
            FROM story_refactor_plans 
            WHERE novel_id=? 
            ORDER BY created_at DESC
        """, (novel_id,)) as cursor:
            rows = await cursor.fetchall()
        
        plans = []
        for row in rows:
            plans.append({
                'id': row[0],
                'target_chapter_no': row[1],
                'original_event': row[2],
                'new_event': row[3],
                'conflict_count': row[4],
                'status': row[5],
                'created_at': row[6]
            })
        
        return {
            "code": 0,
            "message": "success",
            "data": plans
        }
    except Exception as e:
        logger.error(f"获取重构计划列表失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()


@router.get("/terms/{novel_id}")
async def list_narrative_terms(novel_id: int):
    """获取小说的所有叙事术语"""
    from app.core.database import get_db
    
    db = await get_db()
    try:
        async with db.execute("""
            SELECT id, term_name, category, definition, rules_json, created_at
            FROM narrative_terms 
            WHERE novel_id=? 
            ORDER BY category, term_name
        """, (novel_id,)) as cursor:
            rows = await cursor.fetchall()
        
        terms = []
        for row in rows:
            terms.append({
                'id': row[0],
                'term_name': row[1],
                'category': row[2],
                'definition': row[3],
                'rules': json.loads(row[4]) if row[4] else {},
                'created_at': row[5]
            })
        
        return {
            "code": 0,
            "message": "success",
            "data": terms
        }
    except Exception as e:
        logger.error(f"获取术语列表失败: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        await db.close()
