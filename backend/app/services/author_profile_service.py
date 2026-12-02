"""
V10 动态作者权重引擎服务（“作者实力评级”后端）

职责：
1. 通过 crawler 双轨检索（search_by_query）抓取作者的全部可见作品
2. 将作品写入 author_works_cache 缓存
3. 基于多维度模型（总字数 / 产出量 / 最佳排名 / 粉丝人气）计算作者信用权重
4. 将权重写入 author_profiles，3 天缓存复用

权重模型（V11 多维重构）：
- 基础分 1.0
- word_score  （≤ 3.0）：总字数对数维度（10万→1 / 100万→2 / 1000万→3）
- output_score（≤ 2.0）：作品数 + 完结数（完结权重更高）
- rank_score  （≤ 2.0）：最佳榜单排名（仅在确有榜单名次时计分，缺失不惩罚）
- pop_score   （≤ 3.0）：粉丝数 / 在读热度——金牌作家的关键信号
  → 修复旧版“旧作不在榜单→排名分为0→大神被归为新锐”的缺陷

设计约束：
- 仅操作 crawler.db（get_standalone_db("crawler")）
- 所有多表写操作包裹在原子事务中（aiosqlite 0.22 无原生 transaction()，
  使用本模块提供的 _aiosqlite_transaction 上下文管理器实现 BEGIN/COMMIT/ROLLBACK）
- 任何异常均降级为默认权重 1.0，绝不阻塞主推理链
"""
import math
from datetime import datetime, timedelta
from contextlib import asynccontextmanager
from typing import Optional

from loguru import logger

from app.core.database import get_standalone_db
from app.services.crawler_simple import crawler_manager


# 作者画像缓存有效期
_CACHE_TTL = timedelta(days=3)
# 权重边界
_WEIGHT_MIN = 1.0
_WEIGHT_MAX = 10.0
# 默认权重（爬取失败或无作品时降级）
_DEFAULT_WEIGHT = 1.0


def weight_to_tier(weight: float) -> str:
    """
    将作者信用权重（1.0~10.0）映射为直白的实力段位。
    供前端徽章与作者卡片直接展示，避免金牌作家被误标为“新锐”。
    """
    try:
        w = float(weight)
    except (TypeError, ValueError):
        w = _DEFAULT_WEIGHT
    if w >= 8.5:
        return "白金大神"
    if w >= 6.5:
        return "头部作者"
    if w >= 4.5:
        return "实力作者"
    if w >= 2.8:
        return "潜力作者"
    return "新锐作者"


@asynccontextmanager
async def _aiosqlite_transaction(db):
    """
    aiosqlite 0.22 无原生 transaction() 上下文管理器。
    此处提供原子事务封装，遵循 V10 原子性约束：
    任何异常立即 ROLLBACK 并向上抛出，保证 author_works_cache 与 author_profiles 的一致性。

    注意：get_standalone_db 返回的连接 isolation_level=None（autocommit），
    因此必须显式 BEGIN 才能开启事务。
    """
    await db.execute("BEGIN")
    try:
        yield
        await db.execute("COMMIT")
    except Exception:
        try:
            await db.execute("ROLLBACK")
        except Exception as rb_err:
            logger.error(f"[AuthorProfile] ROLLBACK 失败: {rb_err}")
        raise


class AuthorProfileService:
    """动态作者权重引擎：抓取作品缓存 → 计算信用权重 → 持久化画像"""

    @staticmethod
    async def fetch_and_cache_author_profile(author_name: str, platform: str) -> dict:
        """
        获取（或刷新）指定作者在指定平台的信用画像。

        流程：
        1. 命中 3 天缓存 → 直接返回 author_profiles 记录
        2. 未命中 → 调用 crawler_manager.search_by_query 抓取作品
        3. 写入 author_works_cache
        4. 三维公式计算权重 → 写入 author_profiles

        返回字段：calculated_weight / works_count / total_word_count /
                  max_rank_achieved / completed_works
        任何异常降级返回默认权重 1.0 的画像 dict。
        """
        if not author_name:
            return AuthorProfileService._default_profile(author_name or "", platform)

        db = None
        try:
            db = await get_standalone_db("crawler")

            # ===== 1. 3 天缓存检查 =====
            cached = await AuthorProfileService._load_cached_profile(db, author_name, platform)
            if cached is not None:
                logger.debug(f"[AuthorProfile] 命中缓存: {author_name}@{platform} weight={cached['calculated_weight']}")
                return cached

            # ===== 2. 调用 crawler 双轨检索作者作品 =====
            books: list[dict] = []
            try:
                books = await crawler_manager.search_by_query(platform, author_name, "author")
            except Exception as e:
                logger.warning(f"[AuthorProfile] crawler 检索失败，降级默认权重: {author_name}@{platform} -> {e}")
                books = []

            # 过滤掉空作者的作品（避免噪音）
            books = [b for b in books if b and b.get("author")]

            # ===== 3. 计算聚合指标 + 权重 =====
            works_count = len(books)
            total_word_count = sum(int(b.get("word_count", 0) or 0) for b in books)
            completed_count = sum(1 for b in books if b.get("status") == "已完结")
            ranks = [int(b.get("current_rank", 999) or 999) for b in books if b.get("current_rank")]
            # max_rank_achieved = 最佳（数值最小）排名，无则 999
            max_rank_achieved = min(ranks) if ranks else 999
            # 人气信号（防御性取值：不同爬虫返回的字段名可能不同）
            fans_count = max(
                (int(b.get("fans_count", 0) or b.get("fans", 0) or 0) for b in books),
                default=0,
            )
            max_heat = max(
                (int(b.get("heat", 0) or b.get("read_count", 0) or 0) for b in books),
                default=0,
            )

            weight = AuthorProfileService.compute_weight_from_stats(
                total_word_count, max_rank_achieved, works_count, completed_count,
                fans_count=fans_count, max_heat=max_heat,
            )

            # ===== 4. 原子事务：写 works_cache + 写 author_profiles =====
            async with _aiosqlite_transaction(db):
                # 4.1 写入作品缓存（UPSERT）
                for b in books:
                    try:
                        work_id = f"{platform}_{b.get('platform_book_id', '') or b.get('title', '')}"
                        await db.execute(
                            """INSERT INTO author_works_cache
                               (id, author_name, title, platform, category, status,
                                word_count, current_rank, synopsis, cover_url, last_cached_at)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                               ON CONFLICT(id) DO UPDATE SET
                                 title=excluded.title,
                                 category=excluded.category,
                                 status=excluded.status,
                                 word_count=excluded.word_count,
                                 current_rank=excluded.current_rank,
                                 synopsis=excluded.synopsis,
                                 cover_url=excluded.cover_url,
                                 last_cached_at=excluded.last_cached_at""",
                            (
                                work_id,
                                author_name,
                                b.get("title", ""),
                                platform,
                                b.get("category", ""),
                                b.get("status", ""),
                                int(b.get("word_count", 0) or 0),
                                int(b.get("current_rank", 999) or 999),
                                b.get("synopsis", ""),
                                b.get("cover_url", ""),
                            )
                        )
                    except Exception as e:
                        logger.warning(f"[AuthorProfile] 写入 author_works_cache 单条失败: {e}")
                        continue

                # 4.2 写入作者画像（UPSERT）
                await db.execute(
                    """INSERT INTO author_profiles
                       (author_name, platform, calculated_weight, works_count,
                        total_word_count, max_rank_achieved, completed_works, last_updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                       ON CONFLICT(author_name, platform) DO UPDATE SET
                         calculated_weight=excluded.calculated_weight,
                         works_count=excluded.works_count,
                         total_word_count=excluded.total_word_count,
                         max_rank_achieved=excluded.max_rank_achieved,
                         completed_works=excluded.completed_works,
                         last_updated_at=excluded.last_updated_at""",
                    (author_name, platform, weight, works_count,
                     total_word_count, max_rank_achieved, completed_count)
                )

            logger.info(
                f"[AuthorProfile] 画像刷新完成: {author_name}@{platform} "
                f"weight={weight:.2f} works={works_count} words={total_word_count} "
                f"best_rank={max_rank_achieved} completed={completed_count}"
            )

            return {
                "author_name": author_name,
                "platform": platform,
                "calculated_weight": weight,
                "tier": weight_to_tier(weight),
                "works_count": works_count,
                "total_word_count": total_word_count,
                "max_rank_achieved": max_rank_achieved,
                "completed_works": completed_count,
            }
        except Exception as e:
            logger.error(f"[AuthorProfile] 获取作者画像失败，降级默认权重: {author_name}@{platform} -> {e}")
            return AuthorProfileService._default_profile(author_name, platform)
        finally:
            if db is not None:
                try:
                    await db.close()
                except Exception as exc:
                    logger.debug("[author_profile_service] Suppressed: %s", exc)

    @staticmethod
    def compute_weight_from_stats(total_words: int, max_rank: int,
                                 works_count: int, completed_count: int,
                                 fans_count: int = 0, max_heat: int = 0) -> float:
        """
        多维作者信用权重计算（V11）——可被画像服务与 /search-author 共用。

        维度（基础分 1.0，总上限 10.0）：
          - word_score  ≤ 3.0：总字数对数——<1万→0 / 10万→1 / 100万→2 / 1000万→3
          - output_score≤ 2.0：作品数*0.25 + 完结数*0.35（完结更值钱）
          - rank_score  ≤ 2.0：仅当确有榜单名次(1~1000)时计分；top10≈2 / 250名≈1 / 500名后=0
                         缺失榜单名次记 0（中性，不惩罚旧作不在榜的大神）
          - pop_score   ≤ 3.0：优先粉丝数（1千→1 / 1万→2 / 10万→3），无粉丝则用在读热度
                         （1万→1 / 10万→2 / 100万→3）——金牌作家的核心信号
        """
        total_words = max(0, int(total_words or 0))
        works_count = max(0, int(works_count or 0))
        completed_count = max(0, int(completed_count or 0))
        fans_count = max(0, int(fans_count or 0))
        max_heat = max(0, int(max_heat or 0))

        # 1) 字数产出（对数）
        word_score = min(3.0, max(0.0, math.log10(total_words + 1) - 4.0))

        # 2) 产出量（完结权重更高）
        output_score = min(2.0, works_count * 0.25 + completed_count * 0.35)

        # 3) 排名（仅真实榜单名次时计分，缺失不惩罚）
        if max_rank and 1 <= int(max_rank) <= 1000:
            rank_score = max(0.0, min(2.0, (500 - int(max_rank)) / 250.0))
        else:
            rank_score = 0.0

        # 4) 人气/粉丝（金牌作家的关键信号）
        if fans_count > 0:
            pop_score = min(3.0, max(0.0, math.log10(fans_count + 1) - 2.0))
        elif max_heat > 0:
            pop_score = min(3.0, max(0.0, math.log10(max_heat + 1) - 3.0))
        else:
            pop_score = 0.0

        weight = 1.0 + word_score + output_score + rank_score + pop_score
        return max(_WEIGHT_MIN, min(_WEIGHT_MAX, weight))

    @staticmethod
    def _calculate_weight(total_words: int, max_rank: int,
                          works_count: int, completed_count: int) -> float:
        """兼容旧调用方的三参入口，内部委托新的多维模型（无人气信号）。"""
        return AuthorProfileService.compute_weight_from_stats(
            total_words, max_rank, works_count, completed_count
        )

    @staticmethod
    async def _load_cached_profile(db, author_name: str, platform: str) -> Optional[dict]:
        """读取 author_profiles，若 last_updated_at 在 3 天内则返回缓存画像，否则返回 None"""
        try:
            async with db.execute(
                """SELECT calculated_weight, works_count, total_word_count,
                          max_rank_achieved, completed_works, last_updated_at
                   FROM author_profiles
                   WHERE author_name = ? AND platform = ?""",
                (author_name, platform)
            ) as cursor:
                row = await cursor.fetchone()
            if not row:
                return None
            last_updated = row[5]
            last_dt: Optional[datetime] = None
            if last_updated:
                for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
                    try:
                        last_dt = datetime.strptime(str(last_updated), fmt)
                        break
                    except ValueError:
                        continue
            # 无法解析时间则视为缓存失效，重新抓取
            if last_dt is None:
                return None
            if (datetime.utcnow() - last_dt) < _CACHE_TTL:
                return {
                    "author_name": author_name,
                    "platform": platform,
                    "calculated_weight": float(row[0] or _DEFAULT_WEIGHT),
                    "tier": weight_to_tier(float(row[0] or _DEFAULT_WEIGHT)),
                    "works_count": int(row[1] or 0),
                    "total_word_count": int(row[2] or 0),
                    "max_rank_achieved": int(row[3] or 999),
                    "completed_works": int(row[4] or 0),
                }
            return None
        except Exception as e:
            logger.warning(f"[AuthorProfile] 读取缓存画像失败: {e}")
            return None

    @staticmethod
    def _default_profile(author_name: str, platform: str) -> dict:
        """降级默认画像：权重 1.0，零作品"""
        return {
            "author_name": author_name,
            "platform": platform,
            "calculated_weight": _DEFAULT_WEIGHT,
            "tier": weight_to_tier(_DEFAULT_WEIGHT),
            "works_count": 0,
            "total_word_count": 0,
            "max_rank_achieved": 999,
            "completed_works": 0,
        }
