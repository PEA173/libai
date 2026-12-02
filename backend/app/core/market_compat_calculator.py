"""
P2-B: 市场兼容指数计算器 — 对比大纲 genre/tags 与榜单热门 tags，计算 Jaccard 兼容度。

数据源:
- 大纲: OutlineManager.current_outline() → genre, style, tags
- 榜单: category_trends 表的 predicted_wind_json.predicted_trends.rising_genres
- 榜单: ranking_books 表前 30 名的 tags 统计

计算逻辑:
1. outline_keywords = set(genre.split() + style.split() + tags)
2. market_keywords = set(rising_genres + top_tags)
3. 兼容指数 = |交集| / |并集| (Jaccard)
4. 安全阈值: >= 0.3 为安全
"""
import json
import logging
from typing import Set, List
from pydantic import BaseModel, Field, field_validator

logger = logging.getLogger(__name__)

SAFE_THRESHOLD = 0.3


class MarketCompatResult(BaseModel):
    """市场兼容指数计算结果模型"""

    score: float = Field(default=0.0, ge=0.0, le=1.0, description="Jaccard 兼容指数 (0.0-1.0)")
    outline_keywords: List[str] = Field(default_factory=list, description="大纲关键词集合")
    market_keywords: List[str] = Field(default_factory=list, description="市场热门关键词集合")
    missing_tags: List[str] = Field(default_factory=list, description="大纲缺少但市场热门的标签")
    is_safe: bool = Field(default=False, description="兼容指数是否 >= 安全阈值")

    @field_validator("score", mode="before")
    @classmethod
    def clamp_score(cls, v):
        try:
            v = float(v)
        except (TypeError, ValueError):
            return 0.0
        return max(0.0, min(1.0, v))


def calculate_jaccard(set_a: Set[str], set_b: Set[str]) -> float:
    """
    计算两个集合的 Jaccard 相似度指数。

    Returns:
        |A ∩ B| / |A ∪ B|，空集时返回 0.0
    """
    union = set_a | set_b
    if not union:
        return 0.0
    intersection = set_a & set_b
    return len(intersection) / len(union)


class MarketCompatCalculator:
    """
    市场兼容指数计算器（无状态）。

    使用方式:
        calc = MarketCompatCalculator()
        result = await calc.calculate(novel_id=1)
    """

    async def calculate(self, novel_id: int) -> MarketCompatResult:
        """
        计算指定小说的市场兼容指数。

        Args:
            novel_id: 小说 ID

        Returns:
            MarketCompatResult: 兼容指数计算结果
        """
        try:
            outline_kw = await self._get_outline_keywords(novel_id)
            market_kw = await self._get_market_keywords()

            score = calculate_jaccard(outline_kw, market_kw)
            missing = sorted(market_kw - outline_kw)

            return MarketCompatResult(
                score=score,
                outline_keywords=sorted(outline_kw),
                market_keywords=sorted(market_kw),
                missing_tags=missing,
                is_safe=score >= SAFE_THRESHOLD,
            )
        except Exception as e:
            logger.error(f"[MarketCompat] 计算失败 novel_id={novel_id}: {e}")
            return MarketCompatResult(
                score=0.0,
                outline_keywords=[],
                market_keywords=[],
                missing_tags=[],
                is_safe=False,
            )

    async def _get_outline_keywords(self, novel_id: int) -> Set[str]:
        """从大纲提取关键词集合"""
        keywords: Set[str] = set()
        try:
            from app.services.proseforge.outline.outline_manager import OutlineManager
            manager = OutlineManager(novel_id=novel_id)
            outline = await manager.current_outline()
            if not outline:
                return keywords

            genre = outline.get("genre", "")
            style = outline.get("style", "")
            tags = outline.get("tags", [])

            if genre:
                keywords.update(genre.split())
            if style:
                keywords.update(style.split())
            if isinstance(tags, list):
                keywords.update(str(t) for t in tags if t)
        except Exception as e:
            logger.warning(f"[MarketCompat] 获取大纲关键词失败: {e}")

        return keywords

    async def _get_market_keywords(self) -> Set[str]:
        """从榜单数据提取热门关键词集合"""
        keywords: Set[str] = set()
        try:
            from app.core.database import get_standalone_db
            db = await get_standalone_db("app")
            try:
                # 1. 从 category_trends 获取预测崛起流派
                cursor = await db.execute(
                    "SELECT predicted_wind_json FROM category_trends "
                    "ORDER BY analysis_date DESC LIMIT 5"
                )
                rows = await cursor.fetchall()
                for row in rows:
                    try:
                        wind = json.loads(row[0]) if row[0] else {}
                        trends = wind.get("predicted_trends", {})
                        rising = trends.get("rising_genres", [])
                        if isinstance(rising, list):
                            keywords.update(str(g) for g in rising if g)
                    except (json.JSONDecodeError, TypeError):
                        continue

                # 2. 从 ranking_books 获取前 30 名的 tags
                cursor = await db.execute(
                    "SELECT tags FROM ranking_books "
                    "WHERE rank <= 30 ORDER BY rank LIMIT 30"
                )
                rows = await cursor.fetchall()
                for row in rows:
                    try:
                        tags = json.loads(row[0]) if row[0] else []
                        if isinstance(tags, list):
                            keywords.update(str(t) for t in tags if t)
                    except (json.JSONDecodeError, TypeError):
                        continue
            finally:
                await db.close()
        except Exception as e:
            logger.warning(f"[MarketCompat] 获取市场关键词失败: {e}")

        return keywords


# 全局单例
_market_calc = MarketCompatCalculator()


async def market_check_compatibility(novel_id: int) -> dict:
    """
    Agent 工具函数: 检查市场兼容度。

    参数:
        novel_id: 小说 ID

    返回:
        兼容度计算结果
    """
    result = await _market_calc.calculate(novel_id)
    return result.model_dump()
