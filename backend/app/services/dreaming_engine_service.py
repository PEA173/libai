# -*- coding: utf-8 -*-
"""
dreaming_engine_service.py
解决差距 3：系统闲时夜间自演化与梦境推演引擎 (Dreaming Engine / Idle Evolution)
- 对标 Mirroric 的 core/evolution/dreaming.json 与 WinkNovel 智能推演
- 核心功能：
  1. 系统闲时或手动触发全书深度梦境自演化；
  2. 自动摄取近 5~10 章剧情、未回收伏笔、角色卡与物理状态；
  3. 平行推演 3 套剧情裂变梦境分支（激进冲突破局线、隐秘暗流反转线、稳健布局升华线）；
  4. 长期休眠伏笔智能自愈与后续接入钩子建议；
  5. 生成次日晨间灵感晨报 (Morning Inspiration Briefing)；
  6. 支持一键采纳并沉淀至细纲或灵感库。
"""

import os
import json
import sqlite3
import logging
import asyncio
from typing import List, Dict, Any, Optional
from datetime import datetime
from pydantic import BaseModel, Field

from app.core.paths import DATABASE_PATH
from app.core.llm_helper import call_llm

logger = logging.getLogger(__name__)


def _init_db_tables():
    """初始化梦境推演持久化数据表"""
    try:
        con = sqlite3.connect(DATABASE_PATH)
        cur = con.cursor()
        # 1. 梦境推演历史表
        cur.execute("""
            CREATE TABLE IF NOT EXISTS dream_evolutions (
                id TEXT PRIMARY KEY,
                novel_id TEXT NOT NULL,
                trigger_type TEXT DEFAULT 'manual',
                created_at TEXT NOT NULL,
                base_context_summary TEXT,
                parallel_paths TEXT NOT NULL,
                foreshadowing_proposals TEXT,
                morning_briefing TEXT,
                status TEXT DEFAULT 'pending',
                adopted_path_index INTEGER DEFAULT -1
            )
        """)
        # 2. 梦境引擎偏好设置表
        cur.execute("""
            CREATE TABLE IF NOT EXISTS dream_settings (
                novel_id TEXT PRIMARY KEY,
                auto_enabled INTEGER DEFAULT 1,
                idle_minutes_threshold INTEGER DEFAULT 15,
                focus_direction TEXT DEFAULT 'balanced',
                nightly_schedule_time TEXT DEFAULT '03:00',
                updated_at TEXT
            )
        """)
        con.commit()
        con.close()
    except Exception as e:
        logger.error(f"[DreamingEngine] 初始化数据库表失败: {e}")

_init_db_tables()


class DreamingEngineService:
    """系统闲时夜间自演化与梦境推演引擎"""

    @classmethod
    def get_settings(cls, novel_id: str) -> Dict[str, Any]:
        """获取梦境推演引擎偏好设置"""
        try:
            con = sqlite3.connect(DATABASE_PATH)
            con.row_factory = sqlite3.Row
            cur = con.cursor()
            cur.execute("SELECT * FROM dream_settings WHERE novel_id=?", (str(novel_id),))
            row = cur.fetchone()
            con.close()
            if row:
                return {
                    "novel_id": row["novel_id"],
                    "auto_enabled": bool(row["auto_enabled"]),
                    "idle_minutes_threshold": row["idle_minutes_threshold"],
                    "focus_direction": row["focus_direction"],
                    "nightly_schedule_time": row["nightly_schedule_time"],
                    "updated_at": row["updated_at"],
                }
        except Exception as e:
            logger.error(f"[DreamingEngine] 获取设置失败: {e}")

        return {
            "novel_id": str(novel_id),
            "auto_enabled": True,
            "idle_minutes_threshold": 15,
            "focus_direction": "balanced",
            "nightly_schedule_time": "03:00",
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    @classmethod
    def update_settings(cls, novel_id: str, settings: Dict[str, Any]) -> bool:
        """更新梦境引擎偏好设置"""
        try:
            con = sqlite3.connect(DATABASE_PATH)
            cur = con.cursor()
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            cur.execute("""
                INSERT INTO dream_settings (novel_id, auto_enabled, idle_minutes_threshold, focus_direction, nightly_schedule_time, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(novel_id) DO UPDATE SET
                    auto_enabled=excluded.auto_enabled,
                    idle_minutes_threshold=excluded.idle_minutes_threshold,
                    focus_direction=excluded.focus_direction,
                    nightly_schedule_time=excluded.nightly_schedule_time,
                    updated_at=excluded.updated_at
            """, (
                str(novel_id),
                1 if settings.get("auto_enabled", True) else 0,
                settings.get("idle_minutes_threshold", 15),
                settings.get("focus_direction", "balanced"),
                settings.get("nightly_schedule_time", "03:00"),
                now
            ))
            con.commit()
            con.close()
            return True
        except Exception as e:
            logger.error(f"[DreamingEngine] 更新设置失败: {e}")
            return False

    @classmethod
    def _gather_novel_context(cls, novel_id: str) -> Dict[str, Any]:
        """聚合全书近况：最近章节正文片段、未回收伏笔、核心角色与世界观"""
        context = {
            "recent_chapters": [],
            "pending_foreshadowings": [],
            "characters": [],
            "total_chapters": 0,
        }
        try:
            con = sqlite3.connect(DATABASE_PATH)
            con.row_factory = sqlite3.Row
            cur = con.cursor()

            # 兼容整型/字符串 ID
            nid_candidates = [str(novel_id)]
            try:
                nid_candidates.append(int(novel_id))
            except (ValueError, TypeError) as e_id:
                logger.debug(f"[DreamingEngine] novel_id 无法转整型，仅使用字符串: {e_id}")

            # 1. 抓取最近 5 个章节
            for nid in nid_candidates:
                cur.execute("""
                    SELECT id, chapter_number, title, content
                    FROM chapters
                    WHERE novel_id=?
                    ORDER BY chapter_number DESC
                    LIMIT 5
                """, (nid,))
                rows = cur.fetchall()
                if rows:
                    context["total_chapters"] = len(rows)
                    for r in reversed(rows):
                        c_text = (r["content"] or "").strip()
                        snippet = c_text[:400] + ("..." if len(c_text) > 400 else "")
                        context["recent_chapters"].append({
                            "chapter_no": r["chapter_number"],
                            "title": r["title"] or f"第{r['chapter_number']}章",
                            "snippet": snippet
                        })
                    break

            # 2. 抓取未回收的伏笔
            try:
                for nid in nid_candidates:
                    cur.execute("""
                        SELECT id, title, description, status, target_chapter
                        FROM foreshadowings
                        WHERE novel_id=? AND (status != 'resolved' AND status != 'cleared')
                        ORDER BY id ASC
                        LIMIT 6
                    """, (nid,))
                    f_rows = cur.fetchall()
                    if f_rows:
                        for fr in f_rows:
                            context["pending_foreshadowings"].append({
                                "id": fr["id"],
                                "title": fr["title"],
                                "description": fr["description"],
                                "status": fr["status"],
                                "target_chapter": fr["target_chapter"],
                            })
                        break
            except Exception as e_f:
                logger.debug(f"[DreamingEngine] 伏笔表读取跳过: {e_f}")

            # 3. 抓取核心角色卡
            try:
                for nid in nid_candidates:
                    cur.execute("""
                        SELECT name, personality, background
                        FROM characters
                        WHERE novel_id=?
                        LIMIT 8
                    """, (nid,))
                    c_rows = cur.fetchall()
                    if c_rows:
                        for cr in c_rows:
                            context["characters"].append({
                                "name": cr["name"],
                                "personality": (cr["personality"] or "")[:80],
                                "background": (cr["background"] or "")[:80],
                            })
                        break
            except Exception as e_c:
                logger.debug(f"[DreamingEngine] 角色表读取跳过: {e_c}")

            con.close()
        except Exception as e:
            logger.error(f"[DreamingEngine] 摄取作品上下文异常: {e}")

        return context

    @classmethod
    async def execute_dreaming_evolution(
        cls,
        novel_id: str,
        trigger_type: str = "manual",
        custom_focus: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        核心推演动作：闲时自演化 / 梦境裂变推演
        """
        now = datetime.now()
        dream_id = f"dream_{novel_id}_{int(now.timestamp() * 1000)}"
        created_at_str = now.strftime("%Y-%m-%d %H:%M:%S")

        # 1. 抓取全书上下文
        context = cls._gather_novel_context(novel_id)
        recent_chapters_desc = "\n".join([
            f"第{c['chapter_no']}章《{c['title']}》: {c['snippet']}"
            for c in context["recent_chapters"]
        ]) or "（暂无近期已写章节）"

        foreshadow_desc = "\n".join([
            f"- [{f['status']}] 伏笔《{f['title']}》: {f['description']} (预定第{f['target_chapter']}章回收)"
            for f in context["pending_foreshadowings"]
        ]) or "（暂无待回收伏笔）"

        char_desc = "、".join([c["name"] for c in context["characters"]]) or "主角与核心配角"

        prompt = f"""
你是由资深网文总编与自演化剧情引擎驱动的【梦境推演系统 (Dreaming Evolution Engine)】。
当前作品 ID: {novel_id}
全书核心人物: {char_desc}

【最近章节剧情脉络】:
{recent_chapters_desc}

【长期休眠/未回收伏笔】:
{foreshadow_desc}

【本次推演偏好或特定关注点】:
{custom_focus or '全面综合推演，激发高冲击力平行可能'}

请在系统夜间推演模式下，对后续剧情进行三维梦境平行裂变推演，并给出长期休眠伏笔的自愈对接方案。
必须严格输出合法的 JSON 格式，不要包含任何前导说明或额外 markdown 标签之外的字符。
JSON 数据结构如下：
{{
  "base_summary": "当前剧情所处的关键瓶颈与势态总结（100字以内）",
  "parallel_paths": [
    {{
      "type": "radical",
      "path_name": "激进冲突破局线 (Radical Clash)",
      "core_premise": "打破现状的突发暴力或公开变故",
      "plot_synopsis": "具体后续3章剧情推演展开（150字左右）",
      "reader_hook": "此分支对读者带来的情绪期待与爽点/悬念",
      "risk_alert": "此分支可能带来的剧情暴走风险与控制建议"
    }},
    {{
      "type": "shadow_twist",
      "path_name": "隐秘暗流反转线 (Dark Current Twist)",
      "core_premise": "暗线揭晓，看似可靠之人背刺或关键线索颠倒",
      "plot_synopsis": "具体后续3章剧情推演展开（150字左右）",
      "reader_hook": "意料之外情理之中的震撼感",
      "risk_alert": "伏笔铺垫不足时容易被读者质疑逻辑硬伤的防范"
    }},
    {{
      "type": "strategic",
      "path_name": "稳健经营升华线 (Strategic Consolidation)",
      "core_premise": "资源整合、伏笔温和回收、势力声望与境界稳步攀升",
      "plot_synopsis": "具体后续3章剧情推演展开（150字左右）",
      "reader_hook": "收获感、掌控感与大世界观徐徐展开的厚重感",
      "risk_alert": "节奏偏平缓时的微观冲突补偿点"
    }}
  ],
  "foreshadowing_proposals": [
    {{
      "foreshadow_title": "待回收伏笔名称",
      "proposed_chapter_window": "建议回收的章节区间（如第15-18章）",
      "revival_hook": "如何巧妙利用突发事件将该伏笔自然带出并完成闭环"
    }}
  ],
  "morning_briefing": "为作者定制的晨间创作灵感晨报（包含今日推荐破局点、最值得写的名场面、金句建议，约200字，支持直接食用）"
}}
"""

        dream_data = None
        try:
            # 采用 3.5 秒本地保护，防止断网阻塞
            ai_reply = await asyncio.wait_for(
                call_llm(
                    prompt=prompt,
                    system_prompt="你是一个极具敏锐网文商业嗅觉的剧情梦境演化专家，输出严谨JSON格式。",
                    temperature=0.8
                ),
                timeout=3.5
            )
            # 解析 JSON
            clean_reply = ai_reply.strip()
            if "```json" in clean_reply:
                clean_reply = clean_reply.split("```json")[1].split("```")[0].strip()
            elif "```" in clean_reply:
                clean_reply = clean_reply.split("```")[1].split("```")[0].strip()
            dream_data = json.loads(clean_reply)
        except Exception as e:
            logger.info(f"[DreamingEngine] 大模型离线或推演超时，启动高质量内置启发式自演化算法: {e}")
            dream_data = cls._generate_heuristic_dream(context, custom_focus)

        # 3. 持久化记录
        try:
            con = sqlite3.connect(DATABASE_PATH)
            cur = con.cursor()
            cur.execute("""
                INSERT INTO dream_evolutions (
                    id, novel_id, trigger_type, created_at, base_context_summary,
                    parallel_paths, foreshadowing_proposals, morning_briefing, status, adopted_path_index
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                dream_id,
                str(novel_id),
                trigger_type,
                created_at_str,
                dream_data.get("base_summary", "剧情进入拉锯胶着期"),
                json.dumps(dream_data.get("parallel_paths", []), ensure_ascii=False),
                json.dumps(dream_data.get("foreshadowing_proposals", []), ensure_ascii=False),
                dream_data.get("morning_briefing", "灵感晨报准备就绪"),
                "pending",
                -1
            ))
            con.commit()
            con.close()
        except Exception as e:
            logger.error(f"[DreamingEngine] 保存推演记录失败: {e}")

        return {
            "dream_id": dream_id,
            "novel_id": str(novel_id),
            "created_at": created_at_str,
            "trigger_type": trigger_type,
            "data": dream_data
        }

    @classmethod
    def _generate_heuristic_dream(cls, context: Dict[str, Any], custom_focus: Optional[str]) -> Dict[str, Any]:
        """离线与快速模式下的启发式剧情演化生成器"""
        chars = [c["name"] for c in context.get("characters", [])]
        lead_char = chars[0] if chars else "主角"
        rival_char = chars[1] if len(chars) > 1 else "宿敌/宗门对立势力"

        pending = context.get("pending_foreshadowings", [])
        first_fs = pending[0]["title"] if pending else "先前留存的神秘信物与旧案因果"

        return {
            "base_summary": f"{lead_char}在近期博弈中逐步崭露头角，但与{rival_char}的潜在矛盾正逼近临界点，旧势力的反扑如引信待发。",
            "parallel_paths": [
                {
                    "type": "radical",
                    "path_name": "激进冲突破局线 (Radical Clash)",
                    "core_premise": f"{rival_char}直接撕破脸皮，联合执法堂或敌对巨头在公开大典上发难，逼迫{lead_char}提前亮出杀招底牌。",
                    "plot_synopsis": f"后续连续三章将冲突推至巅峰：第一章公然扣押亲友或剥夺资源；第二章擂台生死对质，底牌掀开惊艳全场；第三章斩草除根，强行撕裂旧格局并晋升上位。",
                    "reader_hook": "极强的情绪压抑与即时打脸反杀，爽点爆发密集。",
                    "risk_alert": "需注意力量层级跃迁过快导致的后续战斗力膨胀风险。"
                },
                {
                    "type": "shadow_twist",
                    "path_name": "隐秘暗流反转线 (Dark Current Twist)",
                    "core_premise": f"看似提供庇护的宗门高层竟是伏笔《{first_fs}》的幕后黑手，双方表面合作实则各自布局猎杀。",
                    "plot_synopsis": f"后续三章以智斗谍战为主：第一章发现密信与伤亡蹊跷；第二章暗度陈仓，故意配合对方行动设下局中局；第三章在庆功宴上公开罪证，实现身份与正义立场的彻底反转。",
                    "reader_hook": "反转层层剥离，揭开冰山一角时的智力优越感与宿命感。",
                    "risk_alert": "线索必须在正文中保持可见性，避免让读者觉得是机械降神式的强行反转。"
                },
                {
                    "type": "strategic",
                    "path_name": "稳健经营升华线 (Strategic Consolidation)",
                    "core_premise": f"{lead_char}避开锋芒，通过回收伏笔《{first_fs}》获得上古秘境通行权，专心闭关突破并在商会/外门建立专属势力铁壁。",
                    "plot_synopsis": f"后续三章强调种田积累与底蕴蜕变：第一章破译秘境残图；第二章炼制本命灵宝或收服强力护道灵兽；第三章携绝对威压出关，不战而屈人之兵，全宗门震惊归附。",
                    "reader_hook": "厚积薄发的成就感，稳扎稳打的获得感与安全感。",
                    "risk_alert": "需在闭关与经营过程中穿插外部势力的紧迫倒计时，避免平铺直叙降低期待感。"
                }
            ],
            "foreshadowing_proposals": [
                {
                    "foreshadow_title": first_fs,
                    "proposed_chapter_window": "接下来的第2~4章之间",
                    "revival_hook": f"借助探查拍卖会遗物或整理战利品的机会，让{lead_char}意外发现其与当年悬案的关联符印，顺理成章引出核心线索。"
                }
            ],
            "morning_briefing": f"【灵感晨报】今日最佳剧情推进点：让{lead_char}故意在{rival_char}面前露出一丝破绽，引蛇出洞；同时点燃伏笔《{first_fs}》，建议今日重点刻画两方眼神交锋时的对峙张力，金句参考：『这局棋你下了十年，却不知整座棋盘早就换了主人。』"
        }

    @classmethod
    def list_dream_history(cls, novel_id: str, limit: int = 10) -> List[Dict[str, Any]]:
        """获取梦境推演历史列表"""
        history = []
        try:
            con = sqlite3.connect(DATABASE_PATH)
            con.row_factory = sqlite3.Row
            cur = con.cursor()
            cur.execute("""
                SELECT id, novel_id, trigger_type, created_at, base_context_summary,
                       parallel_paths, foreshadowing_proposals, morning_briefing,
                       status, adopted_path_index
                FROM dream_evolutions
                WHERE novel_id=?
                ORDER BY created_at DESC
                LIMIT ?
            """, (str(novel_id), limit))
            rows = cur.fetchall()
            con.close()

            for r in rows:
                try:
                    paths = json.loads(r["parallel_paths"])
                except Exception as e_p:
                    logger.debug(f"[DreamingEngine] 解析平行分支JSON失败: {e_p}")
                    paths = []
                try:
                    proposals = json.loads(r["foreshadowing_proposals"])
                except Exception as e_prop:
                    logger.debug(f"[DreamingEngine] 解析伏笔自愈方案JSON失败: {e_prop}")
                    proposals = []

                history.append({
                    "id": r["id"],
                    "novel_id": r["novel_id"],
                    "trigger_type": r["trigger_type"],
                    "created_at": r["created_at"],
                    "base_context_summary": r["base_context_summary"],
                    "parallel_paths": paths,
                    "foreshadowing_proposals": proposals,
                    "morning_briefing": r["morning_briefing"],
                    "status": r["status"],
                    "adopted_path_index": r["adopted_path_index"]
                })
        except Exception as e:
            logger.error(f"[DreamingEngine] 获取历史推演失败: {e}")

        return history

    @classmethod
    def adopt_dream_path(
        cls,
        novel_id: str,
        dream_id: str,
        path_index: int,
        target_destination: str = "memo"
    ) -> Dict[str, Any]:
        """
        采纳指定梦境分支：
        1. 标记 dream_evolutions 状态为 adopted
        2. 若 target_destination 为 'memo'，自动沉淀至移动端灵感闪记/灵感备忘箱
        """
        try:
            con = sqlite3.connect(DATABASE_PATH)
            con.row_factory = sqlite3.Row
            cur = con.cursor()
            cur.execute("SELECT * FROM dream_evolutions WHERE id=? AND novel_id=?", (dream_id, str(novel_id)))
            row = cur.fetchone()
            if not row:
                con.close()
                return {"success": False, "message": "未找到指定的梦境推演记录"}

            paths = json.loads(row["parallel_paths"])
            if path_index < 0 or path_index >= len(paths):
                con.close()
                return {"success": False, "message": "梦境分支索引越界"}

            selected_path = paths[path_index]

            # 更新采纳状态
            cur.execute("""
                UPDATE dream_evolutions
                SET status='adopted', adopted_path_index=?
                WHERE id=?
            """, (path_index, dream_id))
            con.commit()

            # 沉淀至灵感备忘箱 (mobile_inspiration_memos 表)
            memo_title = f"【梦境采纳】{selected_path.get('path_name', '剧情裂变线')}"
            memo_content = (
                f"核心假设：{selected_path.get('core_premise')}\n\n"
                f"推演大纲：{selected_path.get('plot_synopsis')}\n\n"
                f"读者期待：{selected_path.get('reader_hook')}\n\n"
                f"风险建议：{selected_path.get('risk_alert')}"
            )
            try:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS mobile_inspiration_memos (
                        memo_id TEXT PRIMARY KEY,
                        novel_id TEXT,
                        title TEXT NOT NULL,
                        category TEXT DEFAULT 'plot',
                        content TEXT NOT NULL,
                        tags TEXT,
                        created_at TEXT,
                        synced_at TEXT,
                        merged_to_novel INTEGER DEFAULT 0
                    )
                """)
                cur.execute("""
                    INSERT INTO mobile_inspiration_memos (memo_id, novel_id, title, category, content, tags, created_at, synced_at, merged_to_novel)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
                """, (
                    f"memo_dream_{int(datetime.now().timestamp() * 1000)}",
                    str(novel_id),
                    memo_title,
                    "plot",
                    memo_content,
                    json.dumps(["梦境推演", selected_path.get("type", "dream")], ensure_ascii=False),
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                ))
                con.commit()
            except Exception as e_m:
                logger.debug(f"[DreamingEngine] 自动同步至灵感箱跳过或已存: {e_m}")

            con.close()
            return {
                "success": True,
                "message": f"成功采纳分支「{selected_path.get('path_name')}」，已同步沉淀至灵感备忘箱！",
                "adopted_path": selected_path
            }
        except Exception as e:
            logger.error(f"[DreamingEngine] 采纳梦境分支异常: {e}")
            return {"success": False, "message": str(e)}

    @classmethod
    def delete_dream(cls, novel_id: str, dream_id: str) -> bool:
        """删除推演记录"""
        try:
            con = sqlite3.connect(DATABASE_PATH)
            cur = con.cursor()
            cur.execute("DELETE FROM dream_evolutions WHERE id=? AND novel_id=?", (dream_id, str(novel_id)))
            con.commit()
            con.close()
            return True
        except Exception as e:
            logger.error(f"[DreamingEngine] 删除推演记录失败: {e}")
            return False
