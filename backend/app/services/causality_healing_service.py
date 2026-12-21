# -*- coding: utf-8 -*-
"""
causality_healing_service.py
解决差距 6：全书主线伏笔与因果暗线三维闭环自愈网络 (Causality Dark Line Self-Healing Network)
- 核心功能：
  1. 全书因果拓扑图谱扫描（聚合主线事件、暗线伏笔、章节因果句形成 DAG 有向无环图）；
  2. 孤儿伏笔 (Orphan Foreshadowing) 与断头暗线 (Dead-End Dark Line) 深度健康度体检；
  3. AI 驱动的闭环自愈方案生成器（为断头暗线自动推演 3 种连贯续接策略，杜绝烂尾与机械降神）；
  4. 一键采纳自愈方案，将续接因果句自动写回章节细纲与伏笔追踪表；
  5. SQLite 持久化支持。
"""

import os
import json
import sqlite3
import logging
import asyncio
from typing import List, Dict, Any, Optional
from datetime import datetime

from app.core.paths import DATABASE_PATH
from app.core.llm_helper import call_llm

logger = logging.getLogger(__name__)


def _get_db():
    """获取带超时与 WAL 模式的数据库连接"""
    con = sqlite3.connect(DATABASE_PATH, timeout=30.0)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout = 30000;")
    con.execute("PRAGMA journal_mode = WAL;")
    return con


def _init_db_tables():
    """初始化因果暗线自愈持久化数据表"""
    try:
        con = _get_db()
        cur = con.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS causality_healing_proposals (
                id TEXT PRIMARY KEY,
                novel_id TEXT NOT NULL,
                target_node_id TEXT NOT NULL,
                target_title TEXT NOT NULL,
                issue_type TEXT NOT NULL,
                proposed_strategies TEXT NOT NULL,
                adopted_strategy_index INTEGER DEFAULT -1,
                status TEXT DEFAULT 'pending',
                created_at TEXT NOT NULL
            )
        """)
        con.commit()
        con.close()
    except Exception as e:
        logger.error(f"[CausalityHealing] 初始化数据表失败: {e}")

_init_db_tables()


class CausalityHealingService:
    """全书主线伏笔与因果暗线闭环自愈服务"""

    @classmethod
    def get_causality_network(cls, novel_id: str) -> Dict[str, Any]:
        """
        获取全书因果拓扑网络与健康度诊断总览
        """
        nodes = []
        links = []
        orphan_foreshadowings = []
        dead_end_lines = []

        con = _get_db()
        cur = con.cursor()

        # 兼容整型/字符串 ID
        nid_candidates = [str(novel_id)]
        try:
            nid_candidates.append(int(novel_id))
        except (ValueError, TypeError) as e_id:
            logger.debug(f"[CausalityHealing] novel_id 无法转整型: {e_id}")

        # 1. 抓取伏笔列表
        raw_foreshadows = []
        try:
            for nid in nid_candidates:
                cur.execute("""
                    SELECT id, title, description, status, target_chapter, created_chapter
                    FROM foreshadowings
                    WHERE novel_id=?
                    ORDER BY id ASC
                """, (nid,))
                rows = cur.fetchall()
                if rows:
                    for r in rows:
                        keys = r.keys()
                        raw_foreshadows.append({
                            "id": f"fs_{r['id']}",
                            "raw_id": r["id"],
                            "title": r["title"],
                            "description": r["description"] or "",
                            "status": r["status"] if "status" in keys else "pending",
                            "target_chapter": r["target_chapter"] if "target_chapter" in keys else 10,
                            "created_chapter": r["created_chapter"] if "created_chapter" in keys else 1,
                        })
                    break
        except Exception as e_fs:
            logger.error(f"[CausalityHealing] 读取伏笔失败: {e_fs}")

        # 2. 抓取细纲章节因果句
        raw_outlines = []
        try:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS three_tier_outlines (
                    outline_id TEXT PRIMARY KEY,
                    novel_id TEXT NOT NULL,
                    chapter_number INTEGER NOT NULL,
                    surface_events TEXT NOT NULL,
                    inner_intents TEXT NOT NULL,
                    core_causality TEXT NOT NULL,
                    emotional_shift TEXT,
                    created_at TEXT
                )
            """)
            cur.execute("""
                SELECT outline_id, chapter_number, surface_events, inner_intents, core_causality
                FROM three_tier_outlines
                WHERE novel_id=?
                ORDER BY chapter_number ASC
            """, (str(novel_id),))
            orows = cur.fetchall()
            for r in orows:
                raw_outlines.append({
                    "id": f"out_{r['chapter_number']}",
                    "chapter_no": r["chapter_number"],
                    "title": f"第{r['chapter_number']}章因果",
                    "causality": r["core_causality"] or "",
                    "events": r["surface_events"] or "",
                })
        except Exception as e_out:
            logger.error(f"[CausalityHealing] 读取细纲失败: {e_out}")

        # 3. 统计当前最新已写章节数
        max_chapter = 1
        try:
            for nid in nid_candidates:
                cur.execute("SELECT MAX(chapter_number) as max_c FROM chapters WHERE novel_id=?", (nid,))
                row = cur.fetchone()
                if row and row["max_c"]:
                    max_chapter = max(max_chapter, int(row["max_c"]))
                    break
        except Exception as e_ch:
            logger.debug(f"[CausalityHealing] 读取章节最大序号失败: {e_ch}")

        try:
            if con:
                con.close()
        except Exception as e_close:
            logger.debug(f"[CausalityHealing] 关闭连接降级: {e_close}")

        # 4. 构建拓扑节点
        # 章节主线节点
        for o in raw_outlines:
            nodes.append({
                "id": o["id"],
                "name": o["title"],
                "type": "mainline",
                "chapter_no": o["chapter_no"],
                "detail": o["causality"],
                "status": "active"
            })

        # 如果主线节点有前后序，建立顺次连线
        for idx in range(len(raw_outlines) - 1):
            links.append({
                "source": raw_outlines[idx]["id"],
                "target": raw_outlines[idx + 1]["id"],
                "relationship": "推进到",
                "strength": "normal"
            })

        # 伏笔/暗线节点
        for fs in raw_foreshadows:
            nodes.append({
                "id": fs["id"],
                "name": f"伏笔: {fs['title']}",
                "type": "foreshadowing",
                "chapter_no": fs["created_chapter"],
                "target_chapter": fs["target_chapter"],
                "detail": fs["description"],
                "status": fs["status"]
            })

            # 诊断：孤儿伏笔（未回收且跨度过大未接入任何因果链）
            dormant_span = max_chapter - fs["created_chapter"]
            if fs["status"] != "resolved" and dormant_span >= 5:
                orphan_foreshadowings.append({
                    "node_id": fs["id"],
                    "title": fs["title"],
                    "created_chapter": fs["created_chapter"],
                    "dormant_span": dormant_span,
                    "reason": f"埋设已超过 {dormant_span} 章未得到推进或回收，形成坏死孤儿节点风险！"
                })

            # 如果预定章节有对应的细纲节点，建立弱连接
            target_out_id = f"out_{fs['target_chapter']}"
            if any(n["id"] == target_out_id for n in nodes):
                links.append({
                    "source": fs["id"],
                    "target": target_out_id,
                    "relationship": "预定回收",
                    "strength": "planned"
                })
            else:
                # 诊断：断头暗线（预定目标章节根本未规划对应的因果落地事件）
                if fs["status"] != "resolved":
                    dead_end_lines.append({
                        "node_id": fs["id"],
                        "title": fs["title"],
                        "target_chapter": fs["target_chapter"],
                        "reason": f"预定在第 {fs['target_chapter']} 章回收，但该章大纲中完全缺少承接该伏笔的因果链条，属于悬空断头暗线！"
                    })

        # 健康度评级
        total_issues = len(orphan_foreshadowings) + len(dead_end_lines)
        if not nodes:
            # 无细纲无伏笔 = 未评估，不许报 100「完美闭环」。
            health_score = 0
            health_tier = "暂无数据（无细纲/伏笔，未评估）"
        elif total_issues == 0:
            health_score = 100
            health_tier = "完美闭环（无断头暗线与孤儿伏笔）"
        elif total_issues <= 2:
            health_score = 80
            health_tier = "良好（存在少量需自愈续接节点）"
        elif total_issues <= 5:
            health_score = 60
            health_tier = "亚健康（暗线断层较多，需尽快补坑）"
        else:
            health_score = 40
            health_tier = "重度断层（存在大量坏死伏笔与烂尾风险）"

        return {
            "novel_id": str(novel_id),
            "health_score": health_score,
            "health_tier": health_tier,
            "total_nodes": len(nodes),
            "total_links": len(links),
            "orphan_foreshadowings": orphan_foreshadowings,
            "dead_end_lines": dead_end_lines,
            "graph": {
                "nodes": nodes,
                "links": links
            }
        }

    @classmethod
    async def generate_healing_proposals(
        cls,
        novel_id: str,
        target_node_id: str,
        target_title: str,
        issue_type: str = "orphan"
    ) -> Dict[str, Any]:
        """
        针对指定的孤儿伏笔或断头暗线，由 AI 推演 3 种闭环自愈方案
        """
        now = datetime.now()
        proposal_id = f"heal_{novel_id}_{int(now.timestamp() * 1000)}"

        prompt = f"""
你是由资深网文剧情架构师驱动的【因果暗线闭环自愈引擎】。
当前检测到作品 ID: {novel_id} 中存在一处剧情因果缺陷：
- 节点 ID: {target_node_id}
- 目标伏笔/暗线名称: 《{target_title}》
- 缺陷类型: {'长期休眠无进展的孤儿伏笔' if issue_type == 'orphan' else '目标章节无承接的断头暗线'}

请推演出 3 种不同的【因果闭环自愈续接方案】，让该伏笔自然、震撼地融入后续主线，杜绝烂尾和机械降神。
必须严格输出合法的 JSON 格式，结构如下：
{{
  "target_node_id": "{target_node_id}",
  "target_title": "{target_title}",
  "diagnosis_summary": "该暗线产生断层的主要原因分析（50字以内）",
  "strategies": [
    {{
      "strategy_index": 0,
      "strategy_name": "突发遭遇契机破局 (Accidental Reveal)",
      "target_chapter": 8,
      "healing_method": "通过一次偶然的探索/拍卖会/缴获战利品，意外揭开该伏笔的一角真相",
      "causal_statement": "因主角在战利品中认出当年的标记，故顺藤摸瓜锁定真凶，使旧案再次被搬上台面",
      "emotional_payoff": "恍然大悟的惊喜感与因果收拢的严密感"
    }},
    {{
      "strategy_index": 1,
      "strategy_name": "宿敌反水对质引爆 (Rival Betrayal)",
      "target_chapter": 10,
      "healing_method": "由对立角色在绝境博弈中作为筹码主动抛出，作为心理战武器动摇主角道心",
      "causal_statement": "因宿敌为了保命抛出当年秘密，故主角得知残酷真相，促使仇恨升级为全宗门决裂",
      "emotional_payoff": "戏剧冲突推至巅峰，心理震撼强烈"
    }},
    {{
      "strategy_index": 2,
      "strategy_name": "绝境保命底牌升华 (Secret Lifesaver)",
      "target_chapter": 12,
      "healing_method": "该伏笔信物在主角遭遇生死危机时产生护道共鸣，升华为主线核心神器/血脉印记",
      "causal_statement": "因主角身中必死奇毒，绝望中激发了伏笔信物的本源力量，故不仅自愈反而因祸得福完成涅槃",
      "emotional_payoff": "绝处逢生的巨大爽感，前期漫长铺垫终获极高回报"
    }}
  ]
}}
"""
        result_data = None
        try:
            ai_reply = await asyncio.wait_for(
                call_llm(
                    prompt=prompt,
                    system_prompt="你是一个擅长精巧布局与伏笔闭环的网络小说逻辑编剧专家，输出严谨JSON格式。",
                    temperature=0.7
                ),
                timeout=3.5
            )
            clean_reply = ai_reply.strip()
            if "```json" in clean_reply:
                clean_reply = clean_reply.split("```json")[1].split("```")[0].strip()
            elif "```" in clean_reply:
                clean_reply = clean_reply.split("```")[1].split("```")[0].strip()
            result_data = json.loads(clean_reply)
        except Exception as e:
            logger.info(f"[CausalityHealing] 大模型离线或响应超时，采用内置启发式自愈推演: {e}")
            result_data = cls._generate_heuristic_proposals(target_node_id, target_title, issue_type)

        # 持久化方案
        con = None
        try:
            con = _get_db()
            cur = con.cursor()
            cur.execute("""
                INSERT OR REPLACE INTO causality_healing_proposals (
                    id, novel_id, target_node_id, target_title, issue_type,
                    proposed_strategies, adopted_strategy_index, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, -1, 'pending', datetime('now'))
            """, (
                proposal_id,
                str(novel_id),
                target_node_id,
                target_title,
                issue_type,
                json.dumps(result_data.get("strategies", []), ensure_ascii=False)
            ))
            con.commit()
        except Exception as e_db:
            logger.error(f"[CausalityHealing] 保存自愈方案失败: {e_db}")
        finally:
            if con:
                try:
                    con.close()
                except Exception as e_close:
                    logger.debug(f"[CausalityHealing] 关闭连接降级: {e_close}")

        return {
            "proposal_id": proposal_id,
            "novel_id": str(novel_id),
            "data": result_data
        }

    @classmethod
    def _generate_heuristic_proposals(
        cls,
        target_node_id: str,
        target_title: str,
        issue_type: str
    ) -> Dict[str, Any]:
        """离线模式下的启发式自愈推演"""
        return {
            "target_node_id": target_node_id,
            "target_title": target_title,
            "diagnosis_summary": f"伏笔《{target_title}》长期缺乏外部事件催化，造成因果链路断层。",
            "strategies": [
                {
                    "strategy_index": 0,
                    "strategy_name": "偶遇战利品破译线 (Loot Decryption)",
                    "target_chapter": 8,
                    "healing_method": f"在后续击败黑衣死士后，从其随身密函中发现与《{target_title}》一模一样的特殊印记，引出幕后线索。",
                    "causal_statement": f"因在死士遗物中印证了《{target_title}》的来源，故主角顺藤摸瓜潜入密阁，使尘封线索重新激活。",
                    "emotional_payoff": "侦破真相的解谜成就感。"
                },
                {
                    "strategy_index": 1,
                    "strategy_name": "宿敌摊牌反噬线 (Rival Confrontation)",
                    "target_chapter": 10,
                    "healing_method": f"敌对势力长者在公开大典上指认《{target_title}》，试图以此罗织罪名将主角打入绝境。",
                    "causal_statement": f"因长者借《{target_title}》当众发难，故主角反手拿出护道铁证当场打脸，完成身份彻底反转。",
                    "emotional_payoff": "绝境反杀的巨大爽感。"
                },
                {
                    "strategy_index": 2,
                    "strategy_name": "绝境护道觉醒线 (Emergency Awakening)",
                    "target_chapter": 12,
                    "healing_method": f"主角遭遇生死伏击时，《{target_title}》爆发血脉共鸣，抵挡必死一击并引出隐世大能的隔空庇护。",
                    "causal_statement": f"因生死边缘激活了《{target_title}》的守护禁制，故主角强行斩杀大敌并解锁全新力量体系。",
                    "emotional_payoff": "厚积薄发的震撼感与安全感。"
                }
            ]
        }

    @classmethod
    def apply_healing_strategy(
        cls,
        novel_id: str,
        proposal_id: str,
        strategy_index: int
    ) -> Dict[str, Any]:
        """
        一键采纳自愈方案：将推演结果写入对应章节细纲与伏笔表
        """
        con = None
        try:
            con = _get_db()
            cur = con.cursor()
            cur.execute("SELECT * FROM causality_healing_proposals WHERE id=? AND novel_id=?", (proposal_id, str(novel_id)))
            p_row = cur.fetchone()
            if not p_row:
                return {"success": False, "message": "未找到指定的自愈推演记录"}

            strategies = json.loads(p_row["proposed_strategies"])
            if strategy_index < 0 or strategy_index >= len(strategies):
                return {"success": False, "message": "自愈方案索引越界"}

            selected = strategies[strategy_index]
            target_ch = selected.get("target_chapter", 1)
            causal_sentence = selected.get("causal_statement", "")
            method_desc = selected.get("healing_method", "")
            target_title = p_row["target_title"]

            # 1. 更新 proposal 采纳状态
            cur.execute("""
                UPDATE causality_healing_proposals
                SET status='adopted', adopted_strategy_index=?
                WHERE id=?
            """, (strategy_index, proposal_id))

            # 2. 回写至 three_tier_outlines（若该章节存在则追加因果，不存在则新建）
            cur.execute("SELECT outline_id, core_causality FROM three_tier_outlines WHERE novel_id=? AND chapter_number=?", (str(novel_id), target_ch))
            out_row = cur.fetchone()
            if out_row:
                new_causality = f"{out_row['core_causality']}；【自愈续接】{causal_sentence}"
                cur.execute("""
                    UPDATE three_tier_outlines
                    SET core_causality=?
                    WHERE outline_id=?
                """, (new_causality, out_row["outline_id"]))
            else:
                try:
                    cur.execute("""
                        INSERT INTO three_tier_outlines (outline_id, novel_id, chapter_number, surface_events, inner_intents, core_causality, emotional_shift, plan_data, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, '{}', datetime('now'), datetime('now'))
                    """, (
                        f"out_{novel_id}_ch{target_ch}_healed",
                        str(novel_id),
                        target_ch,
                        f"【自愈事件】围绕《{target_title}》的线索重现与爆发",
                        method_desc,
                        causal_sentence,
                        "由压抑悬疑到恍然顿悟"
                    ))
                except sqlite3.IntegrityError:
                    # 表主键为 novel_id 时的兼容回退：更新该小说的三层细纲
                    cur.execute("""
                        UPDATE three_tier_outlines
                        SET core_causality = core_causality || '；【自愈续接】' || ?,
                            updated_at = datetime('now')
                        WHERE novel_id = ?
                    """, (causal_sentence, str(novel_id)))

            # 3. 若节点属于伏笔，将其预定目标章节更新为 target_ch
            raw_node_id = p_row["target_node_id"]
            if raw_node_id.startswith("fs_"):
                try:
                    f_id = int(raw_node_id.replace("fs_", ""))
                    cur.execute("UPDATE foreshadowings SET target_chapter=? WHERE id=?", (target_ch, f_id))
                except (ValueError, TypeError) as e_fs:
                    logger.debug(f"[CausalityHealing] 更新伏笔 target_chapter 跳过: {e_fs}")

            con.commit()

            return {
                "success": True,
                "message": f"成功采纳方案「{selected.get('strategy_name')}」！已自动挂接至第 {target_ch} 章细纲因果句！",
                "applied_strategy": selected
            }
        except Exception as e:
            logger.error(f"[CausalityHealing] 采纳自愈策略失败: {e}")
            return {"success": False, "message": str(e)}
        finally:
            if con:
                try:
                    con.close()
                except Exception as e_close:
                    logger.debug(f"[CausalityHealing] 关闭连接降级: {e_close}")
