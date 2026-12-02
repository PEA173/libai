# backend/app/services/roundtable_interceptor.py
"""
V13.2 Swarm 内阁辩论之"作者旁听与干预协议" (Roundtable Interceptor)

核心能力：
1. 作者以「最高主审」身份加入圆桌辩论大厅
2. 作者可对 Agent 发言进行裁决（采纳/驳回/修改）
3. 作者可禁言或驱逐某个 Agent 议员
4. 作者可注入临时指令，改变辩论方向
5. 实时 WebSocket 推送作者干预动作

数据库表：
- sw_debate_interventions: 作者干预记录
- sw_agent_status: Agent 议员状态（活跃/禁言/驱逐）
"""

import json
import logging
import time
from typing import Optional

from app.core.database import get_standalone_db
from app.services.proactive_conversation import proactive_system

logger = logging.getLogger("app")


class RoundtableInterceptor:
    """V13.2 作者干预协议控制器"""

    # Agent 议员定义
    AGENT_SEATS = {
        "PlotAgent": {"color": "#ff6b6b", "role": "剧情议员", "can_silence": True},
        "CharacterAgent": {"color": "#f1c40f", "role": "人设议员", "can_silence": True},
        "ProseAgent": {"color": "#00d4aa", "role": "文笔议员", "can_silence": True},
        "ChiefEditor": {"color": "#7c5cfc", "role": "总编辑", "can_silence": False},
    }

    # 干预动作类型
    INTERVENTION_TYPES = {
        "rule": "裁决 — 作者下达最终判决，覆盖 Agent 结论",
        "silence": "禁言 — 禁止指定 Agent 在本轮后续发言",
        "expel": "驱逐 — 将指定 Agent 驱逐出本次辩论",
        "inject": "注入 — 作者插入临时指令，改变辩论方向",
        "summon": "传唤 — 召唤指定 Agent 立即发言",
        "adjourn": "休庭 — 提前结束本轮辩论",
    }

    @staticmethod
    async def author_intervene(
        debate_id: int,
        intervention_type: str,
        target_agent: Optional[str] = None,
        content: str = "",
    ) -> dict:
        """
        V13.2 核心：作者作为最高主审执行干预动作。

        Args:
            debate_id: 辩论会议 ID
            intervention_type: 干预类型 (rule/silence/expel/inject/summon/adjourn)
            target_agent: 目标 Agent 名称（rule/inject 可为空）
            content: 干预内容（裁决理由、注入指令等）

        Returns:
            干预执行结果
        """
        if intervention_type not in RoundtableInterceptor.INTERVENTION_TYPES:
            return {
                "success": False,
                "error": f"未知的干预类型: {intervention_type}",
                "valid_types": list(RoundtableInterceptor.INTERVENTION_TYPES.keys()),
            }

        db = await get_standalone_db("app")
        try:
            # 1. 验证辩论存在且正在进行中
            cursor = await db.execute(
                "SELECT id, novel_id, topic, status FROM sw_debates WHERE id = ?",
                (debate_id,),
            )
            debate = await cursor.fetchone()
            if not debate:
                return {"success": False, "error": f"辩论会议 {debate_id} 不存在"}
            if debate[3] == "completed":
                return {"success": False, "error": "辩论已结束，无法干预"}

            novel_id = debate[1]
            topic = debate[2]

            # 2. 执行干预动作
            result = {"success": True, "intervention_type": intervention_type}

            if intervention_type == "silence":
                # 禁言：更新 Agent 状态为 silenced
                if not target_agent or target_agent not in RoundtableInterceptor.AGENT_SEATS:
                    return {"success": False, "error": f"无效的 Agent 名称: {target_agent}"}
                if not RoundtableInterceptor.AGENT_SEATS[target_agent]["can_silence"]:
                    return {
                        "success": False,
                        "error": f"{target_agent} 不可被禁言（总编辑享有豁免权）",
                    }
                await RoundtableInterceptor._update_agent_status(
                    db, debate_id, target_agent, "silenced"
                )
                result["message"] = f"已禁言 {target_agent}，本轮后续发言被阻断"

            elif intervention_type == "expel":
                # 驱逐：更新 Agent 状态为 expelled
                if not target_agent or target_agent not in RoundtableInterceptor.AGENT_SEATS:
                    return {"success": False, "error": f"无效的 Agent 名称: {target_agent}"}
                if not RoundtableInterceptor.AGENT_SEATS[target_agent]["can_silence"]:
                    return {
                        "success": False,
                        "error": f"{target_agent} 不可被驱逐（总编辑享有豁免权）",
                    }
                await RoundtableInterceptor._update_agent_status(
                    db, debate_id, target_agent, "expelled"
                )
                result["message"] = f"已将 {target_agent} 驱逐出本次辩论"

            elif intervention_type == "rule":
                # 裁决：作者的判决覆盖一切 Agent 结论
                result["message"] = f"最高主审已下达裁决: {content[:100]}"
                result["ruling"] = content

            elif intervention_type == "inject":
                # 注入：插入临时指令
                result["message"] = f"作者注入指令: {content[:100]}"
                result["directive"] = content

            elif intervention_type == "summon":
                # 传唤：召唤指定 Agent 立即发言
                if not target_agent or target_agent not in RoundtableInterceptor.AGENT_SEATS:
                    return {"success": False, "error": f"无效的 Agent 名称: {target_agent}"}
                # 检查是否被禁言或驱逐
                status = await RoundtableInterceptor._get_agent_status(db, debate_id, target_agent)
                if status in ("silenced", "expelled"):
                    return {
                        "success": False,
                        "error": f"{target_agent} 当前状态为 {status}，无法传唤",
                    }
                result["message"] = f"已传唤 {target_agent} 立即发言"

            elif intervention_type == "adjourn":
                # 休庭：提前结束辩论
                await db.execute(
                    "UPDATE sw_debates SET status = 'adjourned' WHERE id = ?",
                    (debate_id,),
                )
                await db.commit()
                result["message"] = "最高主审宣布休庭，本轮辩论提前结束"

            # 3. 保存干预记录
            cursor = await db.execute(
                """INSERT INTO sw_debate_interventions
                   (debate_id, novel_id, intervention_type, target_agent, content)
                   VALUES (?, ?, ?, ?, ?)""",
                (debate_id, novel_id, intervention_type, target_agent, content),
            )
            await db.commit()
            result["intervention_id"] = cursor.lastrowid

            # 4. 通过 WebSocket 实时推送干预动作到前端
            ws_payload = {
                "action": "assist_intention",
                "data": {
                    "active_intention": result["message"][:30],
                },
                "roundtable_event": {
                    "type": "author_intervention",
                    "intervention_type": intervention_type,
                    "target_agent": target_agent,
                    "content": content,
                    "debate_id": debate_id,
                    "timestamp": time.time(),
                },
            }
            await proactive_system.broadcast_raw(ws_payload)

            logger.info(
                f"[V13.2] 作者干预: debate={debate_id}, type={intervention_type}, "
                f"target={target_agent}, content={content[:50]}"
            )
            return result
        finally:
            await db.close()

    @staticmethod
    async def get_debate_status(debate_id: int) -> dict:
        """
        获取辩论的完整状态，包括各 Agent 的当前状态和所有干预记录。
        """
        db = await get_standalone_db("app")
        try:
            # 1. 辩论基本信息
            cursor = await db.execute(
                "SELECT id, novel_id, topic, status, created_at FROM sw_debates WHERE id = ?",
                (debate_id,),
            )
            debate = await cursor.fetchone()
            if not debate:
                return {"success": False, "error": f"辩论 {debate_id} 不存在"}

            # 2. 所有 Agent 议员状态
            cursor = await db.execute(
                """SELECT agent_name, status, silenced_until_round
                   FROM sw_agent_status WHERE debate_id = ?""",
                (debate_id,),
            )
            agent_status_rows = await cursor.fetchall()
            agent_statuses = {}
            for row in agent_status_rows:
                agent_statuses[row[0]] = {
                    "status": row[1],
                    "silenced_until_round": row[2],
                }

            # 补全未记录的 Agent（默认 active）
            all_agents = {}
            for agent_name, info in RoundtableInterceptor.AGENT_SEATS.items():
                all_agents[agent_name] = agent_statuses.get(
                    agent_name, {"status": "active", "silenced_until_round": None}
                )
                all_agents[agent_name]["role"] = info["role"]
                all_agents[agent_name]["color"] = info["color"]
                all_agents[agent_name]["can_silence"] = info["can_silence"]

            # 3. 干预历史
            cursor = await db.execute(
                """SELECT id, intervention_type, target_agent, content, created_at
                   FROM sw_debate_interventions WHERE debate_id = ?
                   ORDER BY id DESC""",
                (debate_id,),
            )
            intervention_rows = await cursor.fetchall()
            interventions = [
                {
                    "id": r[0],
                    "type": r[1],
                    "target_agent": r[2],
                    "content": r[3],
                    "created_at": r[4],
                }
                for r in intervention_rows
            ]

            # 4. 辩论消息（按轮次分组）
            cursor = await db.execute(
                """SELECT id, agent_name, avatar_color, content, round_number, created_at
                   FROM sw_debate_messages WHERE debate_id = ?
                   ORDER BY round_number, id""",
                (debate_id,),
            )
            msg_rows = await cursor.fetchall()
            messages = [
                {
                    "id": r[0],
                    "agent_name": r[1],
                    "avatar_color": r[2],
                    "content": r[3],
                    "round_number": r[4],
                    "created_at": r[5],
                    "agent_status": all_agents.get(r[1], {}).get("status", "active"),
                }
                for r in msg_rows
            ]

            return {
                "success": True,
                "debate": {
                    "id": debate[0],
                    "novel_id": debate[1],
                    "topic": debate[2],
                    "status": debate[3],
                    "created_at": debate[4],
                },
                "agents": all_agents,
                "interventions": interventions,
                "messages": messages,
            }
        finally:
            await db.close()

    @staticmethod
    async def _update_agent_status(
        db, debate_id: int, agent_name: str, status: str
    ):
        """更新 Agent 议员状态（幂等插入或更新）。"""
        # 先检查是否已有记录
        cursor = await db.execute(
            "SELECT id FROM sw_agent_status WHERE debate_id = ? AND agent_name = ?",
            (debate_id, agent_name),
        )
        existing = await cursor.fetchone()
        if existing:
            await db.execute(
                "UPDATE sw_agent_status SET status = ? WHERE id = ?",
                (status, existing[0]),
            )
        else:
            await db.execute(
                """INSERT INTO sw_agent_status (debate_id, agent_name, status)
                   VALUES (?, ?, ?)""",
                (debate_id, agent_name, status),
            )
        await db.commit()

    @staticmethod
    async def _get_agent_status(db, debate_id: int, agent_name: str) -> str:
        """获取 Agent 当前状态。"""
        cursor = await db.execute(
            "SELECT status FROM sw_agent_status WHERE debate_id = ? AND agent_name = ?",
            (debate_id, agent_name),
        )
        row = await cursor.fetchone()
        return row[0] if row else "active"
