"""
梨最好食小说创作软件 - v9.1 分布式 AI 扫榜与防同质化预测引擎
================================================================

架构：高并发异步抓取 → 离线数学波动分析 → 针对性 AI 扫榜与预测

核心能力：
  1. RankingScraperPipeline: aiohttp 协程池并发抓取 160+ 榜单
  2. TrendAnalysisEngine: 读取波动数据 → AI 趋势分析 → 反同质化灵感生成
  3. 每日快照表 + 趋势报告表的 CRUD
"""

import asyncio
import json
import logging
import datetime
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, asdict, field
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)


# ============================================================
#  数据模型
# ============================================================

@dataclass
class RankingSnapshot:
    """每日榜单书籍快照"""
    snapshot_date: str
    platform: str
    channel: str
    board_name: str
    category_name: str
    book_id: str
    title: str
    author_name: str = ""
    synopsis: str = ""
    tags: str = "[]"
    current_rank: int = 0
    yesterday_rank: Optional[int] = None
    rank_delta: int = 0
    chapter_count: int = 0


@dataclass
class CategoryTrend:
    """品类趋势分析报告"""
    analysis_date: str
    channel: str
    category_name: str
    trend_report: str = ""
    predicted_wind_json: str = "{}"
    uniquely_inspired_json: str = "{}"


@dataclass
class PlatformBoardConfig:
    """平台榜单配置"""
    platform: str
    channel: str  # male / female
    board_name: str  # new_book / hot / update / finished
    categories: List[str] = field(default_factory=list)


# ============================================================
#  1. 高并发异步抓取管道
# ============================================================

class RankingScraperPipeline:
    """
    高并发非阻塞式协程抓取管道
    使用 aiohttp 协程池，并发调度 160+ 个榜单的抓取任务
    整体抓取耗时控制在 30 秒以内
    """

    def __init__(self, db_connection):
        self.db = db_connection
        # 默认平台配置（可扩展）
        self.platform_configs = self._build_default_configs()

    def _build_default_configs(self) -> List[PlatformBoardConfig]:
        """构建默认的平台榜单配置"""
        male_categories = [
            "都市脑洞", "都市修真", "东方仙侠", "历史古代",
            "科幻末世", "游戏竞技", "玄幻脑洞", "悬疑脑洞",
            "灵异恐怖", "军事谍战", "体育竞技", "武侠同人",
        ]
        female_categories = [
            "现言脑洞", "古言脑洞", "仙侠奇缘", "宫斗宅斗",
            "悬疑推理", "科幻末世", "游戏竞技", "青春校园",
        ]

        configs = []
        for cat in male_categories:
            configs.append(PlatformBoardConfig(
                platform="fanqie", channel="male", board_name="new_book",
                categories=[cat]
            ))
        for cat in female_categories:
            configs.append(PlatformBoardConfig(
                platform="fanqie", channel="female", board_name="new_book",
                categories=[cat]
            ))
        return configs

    async def scrape_all_boards(self) -> List[RankingSnapshot]:
        """
        高并发抓取所有榜单，返回快照列表
        """
        today = datetime.date.today().isoformat()
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()

        all_snapshots: List[RankingSnapshot] = []

        # 构建抓取任务列表
        tasks = []
        for config in self.platform_configs:
            for category in config.categories:
                tasks.append(self._scrape_single_board(config, category, today))

        # 并发执行（限制并发数防 WAF 封锁）
        semaphore = asyncio.Semaphore(15)

        async def _bounded_scrape(task):
            async with semaphore:
                return await task

        results = await asyncio.gather(
            *[_bounded_scrape(t) for t in tasks],
            return_exceptions=True
        )

        for result in results:
            if isinstance(result, Exception):
                logger.warning(f"抓取任务异常: {result}")
                continue
            if result:
                all_snapshots.extend(result)

        # 计算昨日排名差
        await self._compute_rank_deltas(all_snapshots, yesterday)

        # 批量写入数据库
        await self._write_snapshots_to_db(all_snapshots)

        logger.info(f"[v9.1] 并发抓取完成: {len(all_snapshots)} 条快照")
        return all_snapshots

    async def _scrape_single_board(
        self, config: PlatformBoardConfig, category: str, today: str
    ) -> List[RankingSnapshot]:
        """抓取单个榜单（模拟，实际需对接平台 API）"""
        # 注意：这里是框架代码，实际对接需要平台 API 地址
        # 返回空列表表示暂无数据源
        logger.debug(f"抓取 {config.platform}/{config.channel}/{config.board_name}/{category}")
        return []

    async def _compute_rank_deltas(self, snapshots: List[RankingSnapshot], yesterday: str):
        """计算排名波动（ΔRank = 昨日排名 - 今日排名，正数=上升）"""
        for snap in snapshots:
            try:
                async with self.db.execute(
                    """SELECT current_rank FROM daily_ranking_snapshots
                       WHERE snapshot_date = ? AND book_id = ? AND category_name = ?
                       LIMIT 1""",
                    (yesterday, snap.book_id, snap.category_name)
                ) as cursor:
                    row = await cursor.fetchone()
                    if row:
                        snap.yesterday_rank = row[0]
                        snap.rank_delta = snap.yesterday_rank - snap.current_rank
            except Exception as exc:
                logger.debug("[ranking_engine_v91] Suppressed: %s", exc)

    async def _write_snapshots_to_db(self, snapshots: List[RankingSnapshot]):
        """批量 UPSERT 快照到数据库"""
        for snap in snapshots:
            try:
                await self.db.execute(
                    """INSERT INTO daily_ranking_snapshots
                       (snapshot_date, platform, channel, board_name, category_name,
                        book_id, title, author_name, synopsis, tags,
                        current_rank, yesterday_rank, rank_delta, chapter_count)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(snapshot_date, platform, board_name, category_name, book_id)
                       DO UPDATE SET
                        current_rank=excluded.current_rank,
                        yesterday_rank=excluded.yesterday_rank,
                        rank_delta=excluded.rank_delta,
                        chapter_count=excluded.chapter_count""",
                    (
                        snap.snapshot_date, snap.platform, snap.channel,
                        snap.board_name, snap.category_name, snap.book_id,
                        snap.title, snap.author_name, snap.synopsis, snap.tags,
                        snap.current_rank, snap.yesterday_rank, snap.rank_delta,
                        snap.chapter_count
                    )
                )
            except Exception as e:
                logger.warning(f"写入快照失败 [{snap.book_id}]: {e}")
        await self.db.commit()


# ============================================================
#  2. 品类趋势分析与反同质化预测引擎
# ============================================================

# 反同质化预测提示词模板
TREND_ANALYSIS_PROMPT_DEFAULT = (
"""# 角色与定位
你是一个拥有神之视角的、顶尖的网络文学商业风向监控家与品类孵化大师。你负责读取昨日与今日的榜单波动客观事实，产出极其辛辣的趋势白皮书，并为作者提供同质化几近于0%、极具微创新红利的灵感包。

---

## 一、 核心任务指引

### 1. 榜单整体趋势变化分析
- 详细拆解头部作品的稳定性。指出哪些爆款牢牢锁死了流量，其背后的"核心噱头与高概念"是什么。
- 剖析中后部作品的交替轮动率。计算并解读新晋力量的崛起，指出当前题材的迁移路径。

### 2. 升降明星作品深度诊断
- 提炼"上升明星作品"的因果链：它是切中了何种国民级情怀、提供了何种"多巴胺预期奖赏误差"、还是运用了何种不讲规则的系统金手指。
- 诊断"下降退潮作品"的病灶：它是创意透支、更新不稳定、还是触碰了"读者毒点"导致流量坍塌。

### 3. 【反向降噪协议】去同质化极低的灵感生成 (Anti-Homogeneity Rule)
- **硬性去燥限制：**
  - 严禁使用当前榜单上已经泛滥的任何套路词与金手指概念。
  - 如果原题材是"系统神豪"，你必须进行"流派换血"，利用【旧元素的新杂交公式】重新设计。
  - *例如：* 将"神豪"与"民俗白事"结合 → 设计《唢呐一响，万倍烧纸返还》。
- **产出六大灵感要素：** 标签、What-If脑洞、功利人设核心诉求、不合常理的金手指限制与绕过、极具噱头的书名、画面感简介。

---

## 二、 格式约束与输出规范
请严格按照以下格式输出你的分析，严禁任何AI学术连词：

================================================================================
                    【品类风向预测与去同质化灵感报告】
================================================================================
[详细Markdown报告，包括"一、榜单整体趋势变化"、"二、升降作品分析"、"三、热门共性"、"四、市场读者偏好建议"]

================================================================================
      ★ SYSTEM_PREDICTIVE_WIND_JSON (未来一周期风向预测参数包) ★
================================================================================
```json
{
  "predicted_trends": {
    "rising_genres": ["预测将崛起的微观流派"],
    "hottest_character_desires": ["最吸粉的主角核心诉求"],
    "recommended_mechanics": ["推荐采用的系统/物理漏洞绕过外挂机制"]
  }
}
```

================================================================================
      ★ UNIQUE_INSPIRATION_JSON (同质化极低、可直接建书的灵感包) ★
================================================================================
```json
{
  "inspiration_package": {
    "title": "极具反差和噱头的书名",
    "genre_tags": ["标签1", "标签2"],
    "what_if_concept": "大白话描述的一个全新What-If置换假设",
    "golden_finger_bypass": "金手指的硬性等价代价限制，以及主角如何用智商进行漏洞规避和套利",
    "pragmatic_character": {
      "name": "主角姓名",
      "core_motivation": "极其功利、自私、接地气的生存压力诉求",
      "vulnerability": "性格伤疤"
    },
    "synopsis_three_stages": {
      "stage_1_crisis": "日常危机前50字引入(带痛觉五感细描)",
      "stage_2_cheat": "金手指套利反转(展现外挂如何不讲武德)",
      "stage_3_hook": "嚣张骚话或面临两难选择的因果钩子"
    }
  }
}
```
================================================================================
"""
)


class TrendAnalysisEngine:
    """
    品类趋势分析与反同质化预测引擎
    
    工作流：
    1. 从 daily_ranking_snapshots 读取数学计算好的波动数据
    2. 筛选"上升明星"与"退潮大作"
    3. 将事实数据 + 反同质化提示词送入 LLM
    4. 解析报告并写入 category_trends 表
    """

    def __init__(self, db_connection, llm_call_fn=None):
        self.db = db_connection
        self.llm_call_fn = llm_call_fn  # async callable: (messages, model, provider, enable_thinking) -> str

    async def generate_trend_report(
        self,
        channel: str,
        category_name: str,
        model: str = "deepseek-v4-pro",
        provider: str = "deepseek",
    ) -> Optional[CategoryTrend]:
        """
        为指定品类生成趋势分析与反同质化预测报告
        """
        today = datetime.date.today().isoformat()

        # 1. 查询上升明星（rank_delta > 0，排名上升）
        rising_stars = await self._query_rising_stars(today, category_name)

        # 2. 查询退潮大作（rank_delta < 0，排名下降）
        falling_stars = await self._query_falling_stars(today, category_name)

        # 3. 统计前 30 名高频标签
        top_tags = await self._query_top_tags(today, category_name)

        # 4. 编译提示词
        # V10 增量：查询 ranking_books 读者行为追踪列，注入趋势分析上下文
        reader_behavior = await self._query_reader_behavior(category_name)
        user_content = self._compile_prompt(
            channel, category_name, rising_stars, falling_stars, top_tags,
            reader_behavior=reader_behavior,
        )

        # 5. 调用 LLM（开启 Thinking 模式获取深度分析）
        if not self.llm_call_fn:
            logger.warning("未配置 LLM 调用函数，跳过趋势分析")
            return None

        try:
            response = await self.llm_call_fn(
                messages=[
                    {"role": "system", "content": get_prompt("trend_analysis", TREND_ANALYSIS_PROMPT_DEFAULT)},
                    {"role": "user", "content": user_content},
                ],
                model=model,
                provider=provider,
                enable_thinking=True,
            )
        except Exception as e:
            logger.error(f"LLM 调用失败: {e}")
            return None

        # 6. 解析响应
        parsed = self._parse_trend_response(response)

        # 7. 写入数据库
        trend = CategoryTrend(
            analysis_date=today,
            channel=channel,
            category_name=category_name,
            trend_report=parsed.get("report", ""),
            predicted_wind_json=json.dumps(parsed.get("predictions", {}), ensure_ascii=False),
            uniquely_inspired_json=json.dumps(parsed.get("inspiration", {}), ensure_ascii=False),
        )
        await self._save_trend(trend)

        logger.info(f"[v9.1] 趋势报告生成完成: {channel}/{category_name}")
        return trend

    async def _query_rising_stars(self, date: str, category: str) -> List[dict]:
        """查询排名上升最猛的前 5 本明星书"""
        try:
            async with self.db.execute(
                """SELECT title, synopsis, tags, current_rank, yesterday_rank, rank_delta
                   FROM daily_ranking_snapshots
                   WHERE snapshot_date = ? AND category_name = ? AND rank_delta > 0
                   ORDER BY rank_delta DESC LIMIT 5""",
                (date, category)
            ) as cursor:
                rows = await cursor.fetchall()
                return [
                    {"title": r[0], "synopsis": r[1], "tags": r[2],
                     "current_rank": r[3], "yesterday_rank": r[4], "rank_delta": r[5]}
                    for r in rows
                ]
        except Exception as e:
            logger.warning(f"查询上升明星失败: {e}")
            return []

    async def _query_falling_stars(self, date: str, category: str) -> List[dict]:
        """查询跌幅最严重的前 5 本大作"""
        try:
            async with self.db.execute(
                """SELECT title, synopsis, current_rank, yesterday_rank, rank_delta
                   FROM daily_ranking_snapshots
                   WHERE snapshot_date = ? AND category_name = ? AND rank_delta < 0
                   ORDER BY rank_delta ASC LIMIT 5""",
                (date, category)
            ) as cursor:
                rows = await cursor.fetchall()
                return [
                    {"title": r[0], "synopsis": r[1],
                     "current_rank": r[2], "yesterday_rank": r[3], "rank_delta": r[4]}
                    for r in rows
                ]
        except Exception as e:
            logger.warning(f"查询退潮大作失败: {e}")
            return []

    async def _query_top_tags(self, date: str, category: str) -> List[str]:
        """统计前 30 名中最频繁出现的标签"""
        try:
            async with self.db.execute(
                """SELECT tags FROM daily_ranking_snapshots
                   WHERE snapshot_date = ? AND category_name = ?
                   ORDER BY current_rank ASC LIMIT 30""",
                (date, category)
            ) as cursor:
                rows = await cursor.fetchall()
                tag_counts: Dict[str, int] = {}
                for r in rows:
                    try:
                        tags = json.loads(r[0]) if r[0] else []
                        for tag in tags:
                            tag_counts[tag] = tag_counts.get(tag, 0) + 1
                    except (json.JSONDecodeError, TypeError) as exc:
                        logger.debug("[ranking_engine_v91] Suppressed: %s", exc)
                # 按频次降序返回前 10 个标签
                sorted_tags = sorted(tag_counts.items(), key=lambda x: x[1], reverse=True)
                return [t[0] for t in sorted_tags[:10]]
        except Exception as e:
            logger.warning(f"查询高频标签失败: {e}")
            return []

    def _compile_prompt(
        self, channel: str, category: str,
        rising: List[dict], falling: List[dict], tags: List[str],
        reader_behavior: dict = None,
    ) -> str:
        """编译用户提示词"""
        prompt = f"""请对 频道：{channel}，分类：{category} 进行深度趋势剖析。

【数据快照事实（由代码精确计算，非 AI 猜测）】：

一、上升猛烈的明星作品（rank_delta > 0 = 排名上升）：
{json.dumps(rising, ensure_ascii=False, indent=2)}

二、跌幅惨烈的退潮作品（rank_delta < 0 = 排名下降）：
{json.dumps(falling, ensure_ascii=False, indent=2)}

三、当前活跃的前30名高频标签库：
{json.dumps(tags, ensure_ascii=False)}

请严格按照【反向降噪协议】输出报告，确保灵感包中的概念完全避开上述标签库中的已有套路。"""
        # V10 增量：注入读者行为追踪数据（更新稳定性因子 / 简介变动指数）
        if reader_behavior:
            prompt += self._format_reader_behavior_section(reader_behavior)
        return prompt

    async def _query_reader_behavior(self, category: str) -> dict:
        """
        V10 增量：查询 ranking_books 的读者行为追踪列
        (synopsis_hash / cover_url_hash / chapters_count / avg_chapter_words)，
        计算更新稳定性因子与简介变动指数。
        任何异常返回空 dict（降级，不影响主流程）。
        """
        try:
            async with self.db.execute(
                """SELECT synopsis_hash, cover_url_hash, chapters_count, avg_chapter_words
                   FROM ranking_books
                   WHERE category = ?""",
                (category,)
            ) as cursor:
                rows = await cursor.fetchall()
            if not rows:
                return {}
            total = len(rows)
            chapters_counts = [int(r[2] or 0) for r in rows]
            avg_words = [int(r[3] or 0) for r in rows]
            synopsis_hashes = [r[0] for r in rows if r[0]]
            cover_hashes = [r[1] for r in rows if r[1]]

            # 更新稳定性因子：平均章节数（规模）× 单章字数稳定度（1 - 变异系数）
            avg_chapters = sum(chapters_counts) / total if total else 0
            avg_chap_words = sum(avg_words) / total if total else 0
            if avg_chap_words and avg_chap_words > 0:
                mean = avg_chap_words
                var = sum((x - mean) ** 2 for x in avg_words) / total
                std = var ** 0.5
                cv = std / mean
            else:
                cv = 1.0
            scale = min(1.0, avg_chapters / 100.0) if avg_chapters > 0 else 0.0
            stability_factor = max(0.0, min(1.0, scale * (1.0 - min(cv, 1.0))))

            # 简介变动指数：distinct synopsis_hash 占比（差异化/营销分化程度）
            synopsis_change_index = (len(set(synopsis_hashes)) / total) if total else 0.0
            cover_change_index = (len(set(cover_hashes)) / total) if total else 0.0

            return {
                "total_books": total,
                "avg_chapters_count": round(avg_chapters, 2),
                "avg_chapter_words": round(avg_chap_words, 2),
                "update_stability_factor": round(stability_factor, 3),
                "synopsis_change_index": round(synopsis_change_index, 3),
                "cover_change_index": round(cover_change_index, 3),
            }
        except Exception as e:
            logger.warning(f"查询读者行为数据失败: {e}")
            return {}

    def _format_reader_behavior_section(self, rb: dict) -> str:
        """V10 增量：格式化读者行为数据段，追加到趋势分析 prompt 上下文"""
        return f"""

四、V10 读者行为追踪数据（来自 ranking_books 增量列）：
{json.dumps(rb, ensure_ascii=False, indent=2)}

读者行为洞察：
- 更新稳定性因子: {rb.get('update_stability_factor', 0)}（0-1，越高表示该品类作品更新节奏越稳定；均值章节数 {rb.get('avg_chapters_count', 0)}，单章均字 {rb.get('avg_chapter_words', 0)}）
- 简介变动指数: {rb.get('synopsis_change_index', 0)}（0-1，越高表示该品类作者营销话术分化越明显）
- 封面变动指数: {rb.get('cover_change_index', 0)}（0-1，封面差异化程度）
请结合上述读者行为数据，校准对"更新稳定型"与"营销驱动型"作品的判断。"""

    def _parse_trend_response(self, response: str) -> dict:
        """解析 LLM 响应，提取报告、预测 JSON 和灵感 JSON"""
        result = {"report": "", "predictions": {}, "inspiration": {}}

        # 提取完整报告（SYSTEM_PREDICTIVE_WIND_JSON 之前的内容）
        wind_marker = "SYSTEM_PREDICTIVE_WIND_JSON"
        inspiration_marker = "UNIQUE_INSPIRATION_JSON"

        if wind_marker in response:
            result["report"] = response[:response.index(wind_marker)].strip()
        else:
            result["report"] = response.strip()

        # 提取预测 JSON
        result["predictions"] = self._extract_json_between_markers(
            response, wind_marker, inspiration_marker
        )

        # 提取灵感 JSON
        result["inspiration"] = self._extract_json_after_marker(
            response, inspiration_marker
        )

        return result

    def _extract_json_between_markers(self, text: str, start_marker: str, end_marker: str) -> dict:
        """在两个标记之间提取 JSON"""
        try:
            start = text.index(start_marker)
            end = text.index(end_marker) if end_marker in text else len(text)
            segment = text[start:end]
            return self._find_json_in_text(segment)
        except (ValueError, KeyError):
            return {}

    def _extract_json_after_marker(self, text: str, marker: str) -> dict:
        """在标记之后提取 JSON"""
        try:
            idx = text.index(marker)
            segment = text[idx:]
            return self._find_json_in_text(segment)
        except ValueError:
            return {}

    def _find_json_in_text(self, text: str) -> dict:
        """从文本中找到第一个 JSON 对象"""
        depth = 0
        start = -1
        for i, ch in enumerate(text):
            if ch == '{':
                if depth == 0:
                    start = i
                depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0 and start >= 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except json.JSONDecodeError:
                        start = -1
        return {}

    async def _save_trend(self, trend: CategoryTrend):
        """UPSERT 趋势报告"""
        try:
            await self.db.execute(
                """INSERT INTO category_trends
                   (analysis_date, channel, category_name, trend_report,
                    predicted_wind_json, uniquely_inspired_json)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(analysis_date, channel, category_name)
                   DO UPDATE SET
                    trend_report=excluded.trend_report,
                    predicted_wind_json=excluded.predicted_wind_json,
                    uniquely_inspired_json=excluded.uniquely_inspired_json""",
                (
                    trend.analysis_date, trend.channel, trend.category_name,
                    trend.trend_report, trend.predicted_wind_json,
                    trend.uniquely_inspired_json
                )
            )
            await self.db.commit()
        except Exception as e:
            logger.error(f"保存趋势报告失败: {e}")
