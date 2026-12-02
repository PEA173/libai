"""
热梗推荐服务 — 对接学习引擎数据，实现动态推荐评分
基于开发指令文档第三·五节：学习引擎的分析结论直接控制推荐内容、频率和时机
"""

import json
import logging
from typing import List, Dict, Any, Optional
from datetime import datetime, timedelta
from dataclasses import dataclass

from app.core.database import get_standalone_db

logger = logging.getLogger(__name__)


@dataclass
class MemeScored:
    """带动态评分的热梗"""
    id: str
    title: str
    heat: int
    source: str
    rank: int
    genre_tags: List[str]
    suitability_score: float
    usage_suggestion: str
    raw_sources: List[str]
    collected_at: str
    status: str
    # 动态评分字段
    accept_rate: float = 0.0      # 历史采纳率
    genre_fit: float = 0.0        # 题材匹配度
    recency_score: float = 0.0    # 时效性分数
    final_score: float = 0.0      # 综合推荐分


class MemeRecommendService:
    """
    热梗推荐服务

    核心逻辑（来自开发指令文档）：
    1. 从 meme_usage_log 读取历史数据计算采纳率
    2. 按题材过滤匹配
    3. 综合多维度评分排序
    4. 检查频率配额
    """

    # 综合评分权重
    WEIGHTS = {
        "suitability": 0.25,   # 适配分
        "accept_rate": 0.30,   # 采纳率
        "genre_fit": 0.25,     # 题材匹配
        "recency": 0.20,       # 时效性
    }

    # 频率控制：每章最多推荐数
    MAX_RECOMMENDATIONS_PER_CHAPTER = 5

    async def get_recommendations(
        self,
        genre: Optional[str] = None,
        chapter_context: Optional[str] = None,
        limit: int = 10,
    ) -> List[MemeScored]:
        """
        获取推荐热梗列表

        Args:
            genre: 目标题材
            chapter_context: 当前章节上下文（用于相关性提升）
            limit: 返回数量

        Returns:
            按综合评分排序的热梗列表
        """
        db = await get_standalone_db("crawler")
        try:
            # 1. 获取所有候选热梗
            all_memes = await self._load_all_memes(db)

            if not all_memes:
                return []

            # 2. 计算各维度评分
            scored_memes = []
            for meme in all_memes:
                scored = await self._score_meme(db, meme, genre)
                scored_memes.append(scored)

            # 3. 按题材过滤（如果有指定题材）
            if genre:
                scored_memes = [
                    m for m in scored_memes
                    if self._genre_matches(m.genre_tags, genre)
                ]

            # 4. 上下文相关性提升
            if chapter_context:
                for m in scored_memes:
                    relevance = self._calc_context_relevance(m, chapter_context)
                    m.final_score += relevance * 0.1

            # 5. 按综合分排序
            scored_memes.sort(key=lambda x: x.final_score, reverse=True)

            return scored_memes[:limit]
        finally:
            await db.close()

    async def _load_all_memes(self, db) -> List[Dict[str, Any]]:
        """加载所有有效热梗"""
        cursor = await db.execute(
            """
            SELECT * FROM memes
            WHERE status IN ('pending', 'favorited')
            ORDER BY heat DESC
            LIMIT 500
            """
        )
        rows = await cursor.fetchall()
        results = []
        for row in rows:
            row_dict = dict(row)
            for key in ("genre_tags", "raw_sources"):
                raw = row_dict.get(key, "[]")
                if isinstance(raw, str):
                    try:
                        row_dict[key] = json.loads(raw)
                    except json.JSONDecodeError:
                        row_dict[key] = []
                else:
                    row_dict[key] = list(raw) if raw else []
            results.append(row_dict)
        return results

    async def _score_meme(
        self,
        db,
        meme: Dict[str, Any],
        target_genre: Optional[str] = None,
    ) -> MemeScored:
        """计算单个热梗的多维度评分"""
        meme_id = meme.get("id", "")

        # 1. 适配分（已有）
        suitability = meme.get("suitability_score", 0.5)

        # 2. 采纳率（从 usage_log 统计）
        accept_rate = await self._calc_accept_rate(db, meme_id)

        # 3. 题材匹配度
        genre_fit = 0.5  # 默认
        if target_genre:
            genre_fit = self._calc_genre_fit(meme.get("genre_tags", []), target_genre)

        # 4. 时效性（越新越高）
        recency = self._calc_recency(meme.get("collected_at", ""))

        # 综合评分
        final_score = (
            suitability * self.WEIGHTS["suitability"]
            + accept_rate * self.WEIGHTS["accept_rate"]
            + genre_fit * self.WEIGHTS["genre_fit"]
            + recency * self.WEIGHTS["recency"]
        )

        return MemeScored(
            id=meme_id,
            title=meme.get("title", ""),
            heat=meme.get("heat", 0),
            source=meme.get("source", ""),
            rank=meme.get("rank", 0),
            genre_tags=meme.get("genre_tags", []),
            suitability_score=suitability,
            usage_suggestion=meme.get("usage_suggestion", ""),
            raw_sources=meme.get("raw_sources", []),
            collected_at=meme.get("collected_at", ""),
            status=meme.get("status", "pending"),
            accept_rate=accept_rate,
            genre_fit=genre_fit,
            recency_score=recency,
            final_score=final_score,
        )

    async def _calc_accept_rate(self, db, meme_id: str) -> float:
        """
        计算热梗的历史采纳率

        采纳率 = accept 次数 / (accept + dismiss 次数)
        """
        cursor = await db.execute(
            """
            SELECT action, COUNT(*) as cnt
            FROM meme_usage_log
            WHERE meme_id = ?
            GROUP BY action
            """,
            (meme_id,),
        )
        rows = await cursor.fetchall()

        accept_count = 0
        dismiss_count = 0
        for row in rows:
            if row[0] == "accept":
                accept_count = row[1]
            elif row[0] == "dismiss":
                dismiss_count = row[1]

        total = accept_count + dismiss_count
        if total == 0:
            return 0.5  # 无数据时给中间值

        return accept_count / total

    def _calc_genre_fit(self, meme_genres: List[str], target_genre: str) -> float:
        """计算题材匹配度"""
        if not meme_genres or not target_genre:
            return 0.5

        target_lower = target_genre.lower()
        for genre in meme_genres:
            if target_lower in genre.lower():
                return 1.0

        # 部分匹配（如 "都市" 匹配 "都市脑洞"）
        for genre in meme_genres:
            if target_lower[:2] in genre.lower():
                return 0.7

        return 0.3

    def _genre_matches(self, meme_genres: List[str], target_genre: str) -> bool:
        """检查题材是否匹配"""
        return self._calc_genre_fit(meme_genres, target_genre) > 0.3

    def _calc_recency(self, collected_at: str) -> float:
        """
        计算时效性分数

        越新的热梗分数越高，7天后衰减到0.1
        """
        if not collected_at:
            return 0.5

        try:
            if collected_at.endswith("Z"):
                collected_at = collected_at[:-1] + "+00:00"
            collected = datetime.fromisoformat(collected_at)
            now = datetime.now()
            delta_hours = (now - collected).total_seconds() / 3600

            # 24小时内满分，7天后衰减到0.1
            if delta_hours <= 24:
                return 1.0
            elif delta_hours <= 168:  # 7天
                return 1.0 - (delta_hours - 24) / (168 - 24) * 0.9
            else:
                return 0.1
        except Exception:
            return 0.5

    def _calc_context_relevance(self, meme: MemeScored, context: str) -> float:
        """计算与当前上下文的相关性"""
        if not context:
            return 0.5

        context_lower = context.lower()
        title_lower = meme.title.lower()

        # 标题关键词出现在上下文中
        if title_lower in context_lower:
            return 1.0

        # 部分匹配
        for keyword in title_lower[:4]:
            if keyword in context_lower:
                return 0.7

        return 0.3

    async def record_accept(
        self,
        meme_id: str,
        novel_id: Optional[str] = None,
        chapter_id: Optional[str] = None,
        context: Optional[str] = None,
    ) -> bool:
        """记录采纳行为"""
        db = await get_standalone_db("crawler")
        try:
            await db.execute(
                """
                INSERT INTO meme_usage_log (meme_id, action, novel_id, chapter_id, context)
                VALUES (?, 'accept', ?, ?, ?)
                """,
                (meme_id, novel_id or "", chapter_id or "", context or ""),
            )
            await db.commit()
            logger.info(f"[MemeRecommend] 记录采纳: meme_id={meme_id}")
            return True
        except Exception as e:
            logger.error(f"[MemeRecommend] 记录采纳失败: {e}")
            return False
        finally:
            await db.close()

    async def record_dismiss(
        self,
        meme_id: str,
        reason: Optional[str] = None,
    ) -> bool:
        """记录忽略行为"""
        db = await get_standalone_db("crawler")
        try:
            await db.execute(
                """
                INSERT INTO meme_usage_log (meme_id, action, context)
                VALUES (?, 'dismiss', ?)
                """,
                (meme_id, reason or ""),
            )
            await db.commit()
            logger.info(f"[MemeRecommend] 记录忽略: meme_id={meme_id}")
            return True
        except Exception as e:
            logger.error(f"[MemeRecommend] 记录忽略失败: {e}")
            return False
        finally:
            await db.close()

    async def get_user_frequency_preference(self, user_id: str = "default") -> Dict[str, Any]:
        """
        获取用户频率偏好

        根据历史采纳/忽略数据，动态调整推荐频率
        """
        db = await get_standalone_db("crawler")
        try:
            # 统计最近30天的采纳/忽略数据
            thirty_days_ago = (datetime.now() - timedelta(days=30)).isoformat()

            cursor = await db.execute(
                """
                SELECT action, COUNT(*) as cnt
                FROM meme_usage_log
                WHERE created_at >= ?
                GROUP BY action
                """,
                (thirty_days_ago,),
            )
            rows = await cursor.fetchall()

            accept_count = 0
            dismiss_count = 0
            for row in rows:
                if row[0] == "accept":
                    accept_count = row[1]
                elif row[0] == "dismiss":
                    dismiss_count = row[1]

            total = accept_count + dismiss_count
            accept_rate = accept_count / total if total > 0 else 0.5

            # 基于采纳率调整频率
            # 采纳率高 → 增加推荐频率
            # 采纳率低 → 减少推荐频率
            if accept_rate > 0.7:
                frequency_correction = +1  # 每章多推1个
            elif accept_rate < 0.3:
                frequency_correction = -1  # 每章少推1个
            else:
                frequency_correction = 0

            return {
                "accept_count": accept_count,
                "dismiss_count": dismiss_count,
                "accept_rate": round(accept_rate, 2),
                "frequency_correction": frequency_correction,
            }
        finally:
            await db.close()


# 单例
meme_recommend_service = MemeRecommendService()
