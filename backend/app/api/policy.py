"""
梨最好食小说创作软件 - Enhancement Policy API 路由
提供小说增强策略的增删改查功能
"""

import json
import logging
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core.database import get_standalone_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/policy", tags=["增强策略"])


# ---------- 请求/响应模型 ----------

class EnhancementPolicy(BaseModel):
    """增强策略数据模型"""
    novel_id: str = Field(..., description="小说ID")
    chapter_title_format: str = Field(default="第{number}章 {title}", description="章节标题格式")
    point_of_view: str = Field(default="third", description="人称视角: first/third")
    forbidden_phrases: List[str] = Field(default_factory=list, description="禁用词列表")
    preferred_style: str = Field(default="", description="偏好文风")
    max_ai_assist_level: str = Field(default="polish", description="AI辅助级别: polish/continue/ghostwrite")
    genre: str = Field(default="", description="题材")
    tone: str = Field(default="balanced", description="语气: light/serious/humorous/balanced")


class PolicyResponse(BaseModel):
    """策略响应模型"""
    novel_id: str
    chapter_title_format: str
    point_of_view: str
    forbidden_phrases: List[str]
    preferred_style: str
    max_ai_assist_level: str
    genre: str
    tone: str
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


# ---------- 辅助函数 ----------

def _parse_forbidden_phrases(value: str | None) -> List[str]:
    """安全解析禁用词 JSON 字符串"""
    if not value:
        return []
    try:
        parsed = json.loads(value)
        if isinstance(parsed, list):
            return [str(item) for item in parsed if item]
        return []
    except (json.JSONDecodeError, TypeError):
        return []


def _row_to_policy(row: tuple) -> dict:
    """将数据库行转换为策略字典"""
    return {
        "novel_id": row[1],
        "chapter_title_format": row[2] or "第{number}章 {title}",
        "point_of_view": row[3] or "third",
        "forbidden_phrases": _parse_forbidden_phrases(row[4]),
        "preferred_style": row[5] or "",
        "max_ai_assist_level": row[6] or "polish",
        "genre": row[7] or "",
        "tone": row[8] or "balanced",
        "created_at": row[9],
        "updated_at": row[10],
    }


async def _get_policy_by_novel_id(novel_id: str) -> Optional[dict]:
    """根据小说ID查询策略（内部辅助函数）"""
    db = await get_standalone_db()
    try:
        async with db.execute(
            "SELECT * FROM enhancement_policies WHERE novel_id=?",
            (novel_id,),
        ) as cursor:
            row = await cursor.fetchone()
            if row:
                return _row_to_policy(row)
            return None
    finally:
        await db.close()


async def _ensure_novel_exists(novel_id: str) -> bool:
    """检查小说是否存在"""
    db = await get_standalone_db()
    try:
        async with db.execute(
            "SELECT id FROM novels WHERE id=?",
            (novel_id,),
        ) as cursor:
            row = await cursor.fetchone()
            return row is not None
    finally:
        await db.close()


# ---------- 路由 ----------

@router.get("/{novel_id}")
async def get_policy(novel_id: str):
    """
    获取小说增强策略
    - 如果策略不存在，返回默认策略（不自动创建）
    """
    policy = await _get_policy_by_novel_id(novel_id)
    if policy:
        return {
            "code": 0,
            "message": "success",
            "data": policy,
        }

    # 返回默认策略
    return {
        "code": 0,
        "message": "success",
        "data": {
            "novel_id": novel_id,
            "chapter_title_format": "第{number}章 {title}",
            "point_of_view": "third",
            "forbidden_phrases": [],
            "preferred_style": "",
            "max_ai_assist_level": "polish",
            "genre": "",
            "tone": "balanced",
            "created_at": None,
            "updated_at": None,
        },
    }


@router.post("")
async def create_or_update_policy(request: EnhancementPolicy):
    """
    创建或更新小说增强策略
    - 如果已存在则更新，不存在则创建
    """
    # 检查小说是否存在
    if not await _ensure_novel_exists(request.novel_id):
        raise HTTPException(status_code=404, detail="小说不存在")

    db = await get_standalone_db()
    try:
        now = datetime.now().isoformat()
        forbidden_json = json.dumps(request.forbidden_phrases, ensure_ascii=False)

        # 检查是否已存在
        async with db.execute(
            "SELECT id FROM enhancement_policies WHERE novel_id=?",
            (request.novel_id,),
        ) as cursor:
            existing = await cursor.fetchone()

        if existing:
            # 更新
            await db.execute(
                """
                UPDATE enhancement_policies SET
                    chapter_title_format=?,
                    point_of_view=?,
                    forbidden_phrases=?,
                    preferred_style=?,
                    max_ai_assist_level=?,
                    genre=?,
                    tone=?,
                    updated_at=?
                WHERE novel_id=?
                """,
                (
                    request.chapter_title_format,
                    request.point_of_view,
                    forbidden_json,
                    request.preferred_style,
                    request.max_ai_assist_level,
                    request.genre,
                    request.tone,
                    now,
                    request.novel_id,
                ),
            )
            logger.info(f"[EnhancementPolicy] 更新策略: novel_id={request.novel_id}")
        else:
            # 创建
            await db.execute(
                """
                INSERT INTO enhancement_policies
                (novel_id, chapter_title_format, point_of_view, forbidden_phrases,
                 preferred_style, max_ai_assist_level, genre, tone, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    request.novel_id,
                    request.chapter_title_format,
                    request.point_of_view,
                    forbidden_json,
                    request.preferred_style,
                    request.max_ai_assist_level,
                    request.genre,
                    request.tone,
                    now,
                    now,
                ),
            )
            logger.info(f"[EnhancementPolicy] 创建策略: novel_id={request.novel_id}")

        await db.commit()

        # 返回最新数据
        policy = await _get_policy_by_novel_id(request.novel_id)
        return {
            "code": 0,
            "message": "success",
            "data": policy,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"保存增强策略失败: {e}")
        raise HTTPException(status_code=500, detail=f"保存增强策略失败: {str(e)}")
    finally:
        await db.close()


@router.delete("/{novel_id}")
async def delete_policy(novel_id: str):
    """
    删除小说增强策略
    """
    db = await get_standalone_db()
    try:
        async with db.execute(
            "SELECT id FROM enhancement_policies WHERE novel_id=?",
            (novel_id,),
        ) as cursor:
            existing = await cursor.fetchone()

        if not existing:
            return {
                "code": 0,
                "message": "策略不存在，无需删除",
                "data": {"deleted": False},
            }

        await db.execute(
            "DELETE FROM enhancement_policies WHERE novel_id=?",
            (novel_id,),
        )
        await db.commit()
        logger.info(f"[EnhancementPolicy] 删除策略: novel_id={novel_id}")

        return {
            "code": 0,
            "message": "success",
            "data": {"deleted": True, "novel_id": novel_id},
        }
    except Exception as e:
        logger.error(f"删除增强策略失败: {e}")
        raise HTTPException(status_code=500, detail=f"删除增强策略失败: {str(e)}")
    finally:
        await db.close()


@router.get("/{novel_id}/system-prompt")
async def get_policy_system_prompt(novel_id: str):
    """
    获取策略转换后的 System Prompt（供 AI 调用使用）
    - 将策略规则转换为可直接注入 LLM 的 system prompt
    """
    policy = await _get_policy_by_novel_id(novel_id)
    if not policy:
        return {
            "code": 0,
            "message": "success",
            "data": {
                "system_prompt": "",
                "has_policy": False,
            },
        }

    # 构建 system prompt
    parts = []

    # 人称视角
    pov_map = {
        "first": "第一人称（我/我们）",
        "third": "第三人称（他/她/他们）",
    }
    pov_desc = pov_map.get(policy["point_of_view"], "第三人称")
    parts.append(f"【人称视角】必须使用 {pov_desc} 进行叙述，严禁切换视角。")

    # 语气
    tone_map = {
        "light": "轻松愉快",
        "serious": "严肃庄重",
        "humorous": "幽默诙谐",
        "balanced": "平衡自然",
    }
    tone_desc = tone_map.get(policy["tone"], "平衡自然")
    parts.append(f"【语气风格】整体语气应保持 {tone_desc}，贯穿全文。")

    # 题材
    if policy["genre"]:
        parts.append(f"【题材定位】本作品属于 {policy['genre']} 题材，请遵循该题材的惯例和读者期待。")

    # 偏好文风
    if policy["preferred_style"]:
        parts.append(f"【文风偏好】{policy['preferred_style']}")

    # 禁用词
    if policy["forbidden_phrases"]:
        forbidden_str = "、".join(policy["forbidden_phrases"])
        parts.append(f"【禁用词汇】严禁使用以下词汇或短语：{forbidden_str}")

    # AI 辅助级别
    level_map = {
        "polish": "仅润色（优化表达，不改变内容）",
        "continue": "续写（基于上下文扩展内容）",
        "ghostwrite": "代写（根据大纲生成完整内容）",
    }
    level_desc = level_map.get(policy["max_ai_assist_level"], "仅润色")
    parts.append(f"【AI辅助级别】当前允许 {level_desc}。")

    # 章节标题格式
    parts.append(f"【章节标题格式】{policy['chapter_title_format']}")

    system_prompt = "\n\n".join(parts)

    return {
        "code": 0,
        "message": "success",
        "data": {
            "system_prompt": system_prompt,
            "has_policy": True,
            "policy": policy,
        },
    }
