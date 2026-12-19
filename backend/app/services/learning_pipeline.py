"""
learning_pipeline.py - 战略层级抽样的智能分析流水线

对于百万字级长篇小说，利用本地 FTS5 全文索引实现
"本地免费快速追索 + 关键帧深度榨取"的超轻量分析管线。

流程：
1. 快速扫描，获取轻量级章节目录（不拉取正文）
2. 战略重采样（黄金前10章 + 付费转化点 + 分卷高潮 + 结尾）
3. FTS5 逆向伏笔追索（毫秒级全文检索定位埋线章）
4. 精准大模型榨取（仅对抽样的 35~50 章调用 LLM）
5. 叙事工程学入库（foreshadowings / character_relationships / learning_book_cards）

设计原则：
- Pydantic 强校验所有 LLM JSON 输出（Rule 3）
- 原子事务包裹多表写入（Rule 2）
- 防御性编程：所有 API 数据使用前类型检查（Rule 6）
- 错误处理：异步操作 try-catch，不静默失败（Rule 9）
"""

import json
import re
import time
import logging
from typing import List, Dict, Any, Optional

from pydantic import BaseModel, Field, ValidationError

from app.services.novel_database import NovelDatabase
from app.services.character_name_validator import is_valid_character_name
from app.core.llm_helper import call_llm

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════
# Pydantic Schema: LLM 输出强校验（代码规范 Rule 3: 禁止直接用原始 Dict）
# ═══════════════════════════════════════════════════════════════════════

class ForeshadowingItem(BaseModel):
    """伏笔条目"""
    title: str = Field(..., description="伏笔名称")
    description: str = Field("", description="伏笔描述")
    category: str = Field("mainline", description="分类: mainline/subplot/worldview")
    plant_chapter: str = Field("", description="埋设章节号")
    resolve_chapter: str = Field("", description="回收章节号")
    status: str = Field("planted", description="状态: planted/resolved/abandoned")


class CharacterRelationItem(BaseModel):
    """人物关系条目"""
    source_character: str = Field(..., description="源角色名")
    target_character: str = Field(..., description="目标角色名")
    relation_type: str = Field("", description="关系类型: 盟友/敌人/师徒/恋人/...")
    description: str = Field("", description="关系描述")


class WorldviewElement(BaseModel):
    """世界观设定条目"""
    name: str = Field(..., description="设定名称")
    type: str = Field("other", description="类型: power_system/geography/faction/rule/history/other")
    description: str = Field("", description="设定描述")


class ChapterAnalysis(BaseModel):
    """单章分析结果（Pydantic 强校验）"""
    foreshadowings: List[ForeshadowingItem] = Field(default_factory=list)
    character_relations: List[CharacterRelationItem] = Field(default_factory=list)
    worldview_elements: List[WorldviewElement] = Field(default_factory=list)
    summary: str = Field("", description="本章叙事要素摘要")


# ═══════════════════════════════════════════════════════════════════════
# 核心服务
# ═══════════════════════════════════════════════════════════════════════

class LearningPipelineService:
    """
    百万字小说战略拆书流水线服务。

    通过战略抽样选择黄金 10% 章节，仅对这些章节调用 LLM 深度榨取，
    将百万字小说的解构成本缩减 90% 以上。

    用法：
        service = LearningPipelineService()
        result = await service.run_learn_pipeline(novel_id="xxx")
    """

    def __init__(self):
        self._ndb = NovelDatabase()

    async def run_learn_pipeline(
        self,
        novel_id: str,
        paywall_chapter: int = 100,
        trace_keywords: Optional[List[str]] = None,
        max_sample_chapters: int = 50,
    ) -> Dict[str, Any]:
        """
        执行战略拆书流水线。

        Args:
            novel_id: 小说 ID（NovelDatabase 中的 string ID）
            paywall_chapter: 付费墙章节号，默认 100
            trace_keywords: FTS5 逆向追索的关键词列表
            max_sample_chapters: 最大抽样章节数，默认 50

        Returns:
            分析报告 dict
        """
        start_time = time.time()

        try:
            # ── 1. 获取小说信息和轻量级章节目录 ──
            novel_info = await self._ndb.get_novel(novel_id)
            if not novel_info:
                return {"success": False, "msg": f"未找到小说 {novel_id}，请先下载。"}

            chapters = await self._ndb.get_chapters_list(novel_id)
            total_chapters = len(chapters)
            if total_chapters == 0:
                return {"success": False, "msg": "未找到章节数据，请先下载。"}

            novel_title = novel_info.get("title", "")
            logger.info(
                f"[LearnPipeline] 开始分析小说 '{novel_title}': 共 {total_chapters} 章"
            )

            # ── 2. 战略章节重采样（Selecting the Golden 10%） ──
            sampled_chapters = self._strategic_sampling(
                chapters, total_chapters, paywall_chapter
            )

            # ── 3. FTS5 逆向伏笔追索 ──
            if trace_keywords is None:
                trace_keywords = []

            fts_added = await self._fts_reverse_trace(
                novel_id, trace_keywords, sampled_chapters
            )

            # 去重、排序、限制数量
            sampled_chapters = sorted(list(set(sampled_chapters)))
            if len(sampled_chapters) > max_sample_chapters:
                logger.info(
                    f"[LearnPipeline] 抽样章节数 {len(sampled_chapters)} 超过上限 "
                    f"{max_sample_chapters}，截断"
                )
                sampled_chapters = sampled_chapters[:max_sample_chapters]

            logger.info(
                f"[LearnPipeline] 最终抽样 {len(sampled_chapters)}/{total_chapters} 章 "
                f"(FTS追索新增 {fts_added} 章)"
            )

            # ── 4. 精准大模型榨取 ──
            all_foreshadowings: List[Dict[str, Any]] = []
            all_relations: List[Dict[str, Any]] = []
            all_worldview: List[Dict[str, Any]] = []
            chapter_reports: List[Dict[str, Any]] = []
            failed_chapters: List[int] = []

            for ch_num in sampled_chapters:
                try:
                    chapter_data = await self._ndb.get_chapter(novel_id, ch_num)
                    if not chapter_data:
                        failed_chapters.append(ch_num)
                        continue

                    analysis = await self._analyze_chapter(chapter_data, novel_info)

                    if not analysis:
                        failed_chapters.append(ch_num)
                    if analysis:
                        chapter_reports.append(
                            {
                                "chapter_number": ch_num,
                                "title": chapter_data.get("title", ""),
                                "summary": analysis.summary,
                                "foreshadowings_count": len(analysis.foreshadowings),
                                "relations_count": len(analysis.character_relations),
                            }
                        )

                        # 防御性：确保列表不为 None（Rule 6）
                        for fs in analysis.foreshadowings:
                            all_foreshadowings.append(
                                {
                                    "novel_id": novel_id,
                                    "title": fs.title,
                                    "description": fs.description,
                                    "category": fs.category,
                                    "plant_chapter": fs.plant_chapter or str(ch_num),
                                    "resolve_chapter": fs.resolve_chapter,
                                    "status": fs.status,
                                }
                            )

                        for rel in analysis.character_relations:
                            all_relations.append(
                                {
                                    "source": rel.source_character,
                                    "target": rel.target_character,
                                    "type": rel.relation_type,
                                    "description": rel.description,
                                    "chapter": str(ch_num),
                                }
                            )

                        for wv in analysis.worldview_elements:
                            all_worldview.append(
                                {
                                    "name": wv.name,
                                    "type": wv.type,
                                    "description": wv.description,
                                }
                            )

                except Exception as e:
                    logger.error(f"[LearnPipeline] 章节 {ch_num} 分析失败: {e}")
                    failed_chapters.append(ch_num)
                    continue

            # ── 5. 入库（原子事务） ──
            saved_count = await self._save_results(
                novel_id,
                novel_info,
                all_foreshadowings,
                all_relations,
                all_worldview,
                chapter_reports,
            )

            elapsed = round(time.time() - start_time, 2)
            # 全军覆没不许报成功（批2D 前每章都失败也 success=True + 「战略分析完成」）
            all_failed = bool(sampled_chapters) and len(chapter_reports) == 0
            fail_note = (
                f"其中 {len(failed_chapters)} 章分析失败（第"
                + "、".join(str(c) for c in failed_chapters[:10])
                + ("章等" if len(failed_chapters) > 10 else "章")
                + "），未产出结果。"
            ) if failed_chapters else ""

            return {
                "success": not all_failed,
                "failed_chapters": failed_chapters,
                "analyzed_chapters_count": len(chapter_reports),
                "novel_id": novel_id,
                "novel_title": novel_title,
                "total_chapters": total_chapters,
                "sampled_chapters_count": len(sampled_chapters),
                "sampled_chapters": sampled_chapters,
                "foreshadowings_found": len(all_foreshadowings),
                "character_relations_found": len(all_relations),
                "worldview_elements_found": len(all_worldview),
                "saved_records": saved_count,
                "elapsed_seconds": elapsed,
                "msg": (
                    f"分析未完成：抽样 {len(sampled_chapters)} 章全部失败，没有产出。{fail_note}"
                    if all_failed else
                    f"分析完成：抽样 {len(sampled_chapters)} 章，成功分析 {len(chapter_reports)} 章，"
                    f"提取伏笔 {len(all_foreshadowings)} 条、人物关系 {len(all_relations)} 条，"
                    f"耗时 {elapsed}s。{fail_note}"
                ),
            }

        except Exception as e:
            logger.error(f"[LearnPipeline] 流水线执行失败: {e}", exc_info=True)
            return {
                "success": False,
                "novel_id": novel_id,
                "msg": f"分析流水线执行失败: {e}",
                "elapsed_seconds": round(time.time() - start_time, 2),
            }

    # ─── 战略重采样 ──────────────────────────────────────────────────

    def _strategic_sampling(
        self, chapters: List[Dict[str, Any]], total: int, paywall: int
    ) -> List[int]:
        """
        战略章节重采样选择器：从百万字中选出黄金 10% 章节。

        A. 黄金前 10 章（开局与金手指基调）
        B. 上架付费转化点（免费末尾 3 章 + 收费前 5 章）
        C. 分卷高潮检测（每约 70 章收尾的 5 章）
        D. 最新大结局/收尾前 10 章
        """
        sampled: List[int] = []

        # 防御性：确保 chapters 不为空（Rule 6）
        if not chapters:
            return sampled

        # A. 黄金前 10 章
        for ch in chapters[:10]:
            ch_num = ch.get("chapter_number")
            if ch_num is not None:
                sampled.append(ch_num)

        # B. 上架付费转化点
        paywall_range = range(
            max(1, paywall - 3), min(total, paywall + 5)
        )
        sampled.extend(list(paywall_range))

        # C. 分卷高潮检测（每约 70 章收尾的 5 章）
        arc_size = 70
        for arc_idx in range(1, (total // arc_size) + 1):
            arc_end = arc_idx * arc_size
            arc_range = range(
                max(1, arc_end - 4), min(total, arc_end + 1)
            )
            sampled.extend(list(arc_range))

        # D. 最新大结局/收尾前 10 章
        if total > 10:
            for ch in chapters[-10:]:
                ch_num = ch.get("chapter_number")
                if ch_num is not None:
                    sampled.append(ch_num)

        return sampled

    # ─── FTS5 逆向追索 ──────────────────────────────────────────────

    async def _fts_reverse_trace(
        self,
        novel_id: str,
        keywords: List[str],
        current_samples: List[int],
    ) -> int:
        """
        FTS5 逆向伏笔追索：在本地毫秒级检索包含核心伏笔的章节，
        将其强制加入采样队列。
        """
        added = 0
        current_set = set(current_samples)

        for kw in keywords:
            try:
                matched = await self._ndb.search_fts_chapters(novel_id, kw, limit=3)
                # 防御性：确保 matched 是列表（Rule 6）
                if not isinstance(matched, list):
                    continue
                for m in matched:
                    ch_num = m.get("chapter_number")
                    if ch_num is not None and ch_num not in current_set:
                        current_samples.append(ch_num)
                        current_set.add(ch_num)
                        added += 1
            except Exception as e:
                logger.warning(
                    f"[LearnPipeline] FTS追索关键词 '{kw}' 失败: {e}"
                )

        return added

    # ─── LLM 深度榨取 ───────────────────────────────────────────────

    async def _analyze_chapter(
        self, chapter_data: Dict[str, Any], novel_info: Dict[str, Any]
    ) -> Optional[ChapterAnalysis]:
        """调用 LLM 分析单个章节，返回 Pydantic 校验后的结构化结果。"""
        content = chapter_data.get("content", "")
        if not content or len(content) < 100:
            return None

        title = chapter_data.get("title", "")
        book_title = novel_info.get("title", "")
        author = novel_info.get("author", "")
        ch_num = chapter_data.get("chapter_number", "")

        prompt = f"""分析以下小说章节，提取叙事工程要素。

书名：{book_title}
作者：{author}
章节号：{ch_num}
章节标题：{title}

章节正文（前4000字）：
{content[:4000]}

请以严格 JSON 格式输出，包含以下结构：
{{
  "foreshadowings": [
    {{
      "title": "伏笔名称（简短）",
      "description": "伏笔描述（什么线索，为何重要）",
      "category": "mainline|subplot|worldview",
      "plant_chapter": "埋设章节号",
      "resolve_chapter": "回收章节号（如未回收则留空）",
      "status": "planted|resolved|abandoned"
    }}
  ],
  "character_relations": [
    {{
      "source_character": "角色A名",
      "target_character": "角色B名",
      "relation_type": "盟友|敌人|师徒|恋人|竞争|亲属|其他",
      "description": "关系描述"
    }}
  ],
  "worldview_elements": [
    {{
      "name": "设定名称",
      "type": "power_system|geography|faction|rule|history|other",
      "description": "设定描述"
    }}
  ],
  "summary": "本章叙事要素摘要（100字以内）"
}}

注意：
1. 只提取本章明确出现的要素，不要推测
2. 如果某类要素本章没有，对应数组留空 []
3. 伏笔的 plant_chapter 填写当前章节号 {ch_num}"""

        try:
            response = await call_llm(
                messages=[{"role": "user", "content": prompt}],
                temperature=0.3,
                max_tokens=2000,
                use_cache=True,
                feature_domain="learning",
            )

            if not response:
                return None

            json_str = self._extract_json(response)
            if not json_str:
                logger.warning(
                    f"[LearnPipeline] LLM 返回无法解析的 JSON: {response[:200]}"
                )
                return None

            data = json.loads(json_str)
            return ChapterAnalysis(**data)

        except json.JSONDecodeError as e:
            logger.warning(f"[LearnPipeline] JSON 解析失败: {e}")
            return None
        except ValidationError as e:
            logger.warning(f"[LearnPipeline] Pydantic 校验失败: {e}")
            return None
        except Exception as e:
            logger.error(f"[LearnPipeline] LLM 分析异常: {e}")
            return None

    def _extract_json(self, text: str) -> Optional[str]:
        """从 LLM 响应中提取 JSON 字符串（兼容代码块包裹和裸 JSON）。"""
        if not text:
            return None
        text = text.strip()

        # 尝试直接解析
        if text.startswith("{") and text.endswith("}"):
            return text

        # 尝试从 ```json ... ``` 代码块中提取
        match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
        if match:
            return match.group(1)

        # 尝试找到第一个 { 和最后一个 }
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            return text[start : end + 1]

        return None

    # ─── 入库（原子事务） ───────────────────────────────────────────

    async def _save_results(
        self,
        novel_id: str,
        novel_info: Dict[str, Any],
        foreshadowings: List[Dict[str, Any]],
        relations: List[Dict[str, Any]],
        worldview: List[Dict[str, Any]],
        chapter_reports: List[Dict[str, Any]],
    ) -> int:
        """
        将分析结果写入 app.db（原子事务包裹多表写入，Rule 2）。

        写入目标：
        - novels: 确保 novel 记录存在（外键约束）
        - characters + character_relationships: 人物关系图谱
        - foreshadowings: 伏笔表
        - learning_book_cards: 学习卡片（含结构分析摘要）
        """
        saved = 0

        try:
            from app.core.database import get_standalone_db

            db = await get_standalone_db("app")

            try:
                # ── 原子事务开始 ──
                await db.execute("BEGIN")

                # 1. 确保 novel 存在于 app.db（避免外键约束失败）
                await db.execute(
                    """
                    INSERT OR IGNORE INTO novels (id, title, author, description)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        novel_id,
                        novel_info.get("title", ""),
                        novel_info.get("author", ""),
                        novel_info.get("description", ""),
                    ),
                )

                # 2. 写入伏笔
                for fs in foreshadowings:
                    await db.execute(
                        """
                        INSERT INTO foreshadowings
                            (novel_id, title, description, category, plant_chapter,
                             resolve_chapter, status, priority)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            novel_id,
                            fs.get("title", ""),
                            fs.get("description", ""),
                            fs.get("category", "mainline"),
                            fs.get("plant_chapter", ""),
                            fs.get("resolve_chapter", ""),
                            fs.get("status", "planted"),
                            0,
                        ),
                    )
                    saved += 1

                # 3. 写入角色 + 人物关系
                # 收集所有唯一角色名，创建角色记录并缓存 ID
                char_cache: Dict[str, int] = {}

                # 预加载已有的角色
                cursor = await db.execute(
                    "SELECT id, name FROM characters WHERE novel_id = ?",
                    (novel_id,),
                )
                existing_chars = await cursor.fetchall()
                for row in existing_chars:
                    char_cache[row["name"]] = row["id"]

                for rel in relations:
                    source_name = rel.get("source", "").strip()
                    target_name = rel.get("target", "").strip()
                    if not source_name or not target_name:
                        continue
                    if not is_valid_character_name(source_name) or not is_valid_character_name(target_name):
                        continue

                    # 创建源角色（如不存在）
                    if source_name not in char_cache:
                        cursor = await db.execute(
                            """
                            INSERT INTO characters (novel_id, name, description)
                            VALUES (?, ?, ?)
                            """,
                            (
                                novel_id,
                                source_name,
                                f"由学习流水线自动提取（章节 {rel.get('chapter', '')}）",
                            ),
                        )
                        char_cache[source_name] = cursor.lastrowid

                    # 创建目标角色（如不存在）
                    if target_name not in char_cache:
                        cursor = await db.execute(
                            """
                            INSERT INTO characters (novel_id, name, description)
                            VALUES (?, ?, ?)
                            """,
                            (
                                novel_id,
                                target_name,
                                f"由学习流水线自动提取（章节 {rel.get('chapter', '')}）",
                            ),
                        )
                        char_cache[target_name] = cursor.lastrowid

                    # 写入关系
                    await db.execute(
                        """
                        INSERT INTO character_relationships
                            (novel_id, source_character_id, target_character_id,
                             relation_type, affinity_score, description)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            novel_id,
                            char_cache[source_name],
                            char_cache[target_name],
                            rel.get("type", ""),
                            0,
                            rel.get("description", ""),
                        ),
                    )
                    saved += 1

                # 4. 写入学习卡片（包含结构分析摘要 + 人物关系 + 世界观）
                book_title = novel_info.get("title", "")
                author = novel_info.get("author", "")

                _lc = await db.execute("PRAGMA table_info(learning_book_cards)")
                if "novel_id" not in [r["name"] for r in await _lc.fetchall()]:
                    await db.execute(
                        "ALTER TABLE learning_book_cards ADD COLUMN novel_id TEXT DEFAULT ''")
                await db.execute(
                    """
                    INSERT INTO learning_book_cards
                        (novel_id, book_title, author, chapter_title, structure_analysis,
                         character_arcs, writing_techniques)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        novel_id,
                        book_title,
                        author,
                        f"战略抽样分析（{len(chapter_reports)}章）",
                        json.dumps(chapter_reports, ensure_ascii=False),
                        json.dumps(relations, ensure_ascii=False),
                        json.dumps(worldview, ensure_ascii=False),
                    ),
                )
                saved += 1

                # ── 原子事务提交 ──
                await db.execute("COMMIT")
                logger.info(
                    f"[LearnPipeline] 入库完成: {saved} 条记录 "
                    f"(伏笔 {len(foreshadowings)} / 关系 {len(relations)} / 卡片 1)"
                )

            except Exception as e:
                # 事务回滚（Rule 2: 中途失败必须 ROLLBACK）
                await db.execute("ROLLBACK")
                logger.error(f"[LearnPipeline] 入库失败，已回滚: {e}")
                raise
            finally:
                await db.close()

        except Exception as e:
            logger.error(f"[LearnPipeline] 数据库连接失败: {e}")

        return saved


# ═══════════════════════════════════════════════════════════════════════
# Agent 工具入口：顶层包装函数
# ═══════════════════════════════════════════════════════════════════════

async def run_learn_pipeline(task_id: int) -> Dict[str, Any]:
    """
    Agent 工具入口：启动学习流水线。
    
    注意：此函数供 AgentToolRegistry 注册使用。
    实际的 novel_id 需要从任务上下文中获取。
    
    Args:
        task_id: 学习任务ID（当前为占位参数，实际应关联到具体小说）
    
    Returns:
        分析结果字典
    """
    # TODO: 从 task_id 关联到实际的 novel_id
    # 当前实现：返回提示信息，引导使用 API 端点
    return {
        "success": False,
        "msg": "学习流水线请通过 API 端点调用：POST /api/novel/{novel_id}/learn-pipeline",
        "task_id": task_id,
    }
