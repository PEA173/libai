"""
写前认知推演引擎 (Brainstorm Engine)
轻量级多智能体推演，无需 Redis / WebSocket / Celery，直接由 FastAPI 异步调用。

核心设计：
- 接收 novel_id + chapter_id + outline_constraint
- 自动读取该小说绑定的角色列表（含 cognitive_state / stress_state）
- 驱动 LLM 运行 3 轮基于"认知差异"与"压力变化"的推演
- 返回结构化推演结果（日志、角色状态变更、建议时序事件）
- 调用方可选择将结果写入 timeline_events 和更新 characters 状态
"""

import json
import random
import logging
from typing import List, Dict, Optional
from datetime import datetime

from app.core.llm_helper import call_llm

logger = logging.getLogger(__name__)


class BrainstormEngine:
    """写前认知推演引擎"""

    def __init__(self, db, novel_id: int, chapter_id: str = "", outline_constraint: str = ""):
        self.db = db
        self.novel_id = novel_id
        self.chapter_id = chapter_id
        self.outline_constraint = outline_constraint
        self.characters: List[Dict] = []
        self.logs: List[Dict] = []

    async def load_characters(self):
        """从数据库加载角色（含认知/压力状态）"""
        async with self.db.execute(
            "SELECT id, name, personality, background, cognitive_state, stress_state, role FROM characters WHERE novel_id=?",
            (self.novel_id,)
        ) as cursor:
            rows = await cursor.fetchall()

        self.characters = []
        for row in rows:
            self.characters.append({
                "id": row[0],
                "name": row[1],
                "personality": row[2] or "",
                "background": row[3] or "",
                "cognitive_state": row[4] or "无特殊信息差",
                "stress_state": row[5] if row[5] is not None else 50,
                "role": row[6] or "supporting",
            })

        logger.info(f"[推演] 加载角色 {len(self.characters)} 个")
        return self.characters

    async def run_brainstorm(self, max_rounds: int = 3) -> Dict:
        """
        运行多轮推演主循环
        返回结构化结果，供上层 API 选择是否写入数据库
        """
        if not self.characters:
            await self.load_characters()

        if not self.characters:
            return {
                "status": "error",
                "message": "该小说暂无角色，请先创建角色",
                "logs": [],
                "character_updates": [],
                "suggested_events": [],
            }

        self.logs = []

        for round_num in range(1, max_rounds + 1):
            # 选择发言角色（主角优先）
            speaker = self._pick_speaker()
            if not speaker:
                continue

            # 构建角色 Prompt（认知差异 + 压力驱动）
            prompt_messages = self._build_character_prompt(speaker, round_num)

            # 调用 LLM
            try:
                response = await call_llm(
                    messages=prompt_messages,
                    temperature=0.85,
                    max_tokens=300,
                )
            except Exception as e:
                logger.error(f"[推演] LLM 调用失败: {e}")
                response = f"[思考中...]（{speaker['name']}因压力过大暂时沉默）"

            # 计算压力波动
            old_stress = speaker["stress_state"]
            stress_delta = random.randint(-12, 18)
            new_stress = max(0, min(100, old_stress + stress_delta))
            speaker["stress_state"] = new_stress

            # 记录日志
            self.logs.append({
                "round": round_num,
                "type": "dialogue",
                "character_id": speaker["id"],
                "character_name": speaker["name"],
                "content": response,
                "old_stress": old_stress,
                "new_stress": new_stress,
                "stress_delta": stress_delta,
            })

            # 导演干预（每轮结束后简要点评）
            if round_num < max_rounds:
                director_comment = await self._director_intervene(speaker, response, round_num)
                if director_comment:
                    self.logs.append({
                        "round": round_num,
                        "type": "director",
                        "content": director_comment,
                    })

        # 生成建议时序事件
        suggested_events = self._generate_suggested_events()

        # 生成角色状态更新列表
        character_updates = [
            {
                "id": c["id"],
                "name": c["name"],
                "new_stress": c["stress_state"],
                "new_cognitive_state": self._evolve_cognitive_state(c),
            }
            for c in self.characters
        ]

        return {
            "status": "completed",
            "rounds": max_rounds,
            "logs": self.logs,
            "character_updates": character_updates,
            "suggested_events": suggested_events,
        }

    def _pick_speaker(self) -> Optional[Dict]:
        """选择发言角色：主角 60% 概率优先"""
        if not self.characters:
            return None
        protagonists = [c for c in self.characters if c.get("role") == "protagonist"]
        supporting = [c for c in self.characters if c.get("role") != "protagonist"]

        if protagonists and (random.random() < 0.6 or not supporting):
            return random.choice(protagonists)
        elif supporting:
            return random.choice(supporting)
        return random.choice(self.characters)

    def _build_character_prompt(self, speaker: Dict, round_num: int) -> List[Dict]:
        """构建基于认知差异和压力驱动的角色 Prompt"""
        # 收集其他角色的认知状态（用于构建信息差）
        others_info = []
        for c in self.characters:
            if c["id"] != speaker["id"]:
                others_info.append(f"- {c['name']}：{c['cognitive_state']}（压力{c['stress_state']}）")

        recent_logs = "\n".join(
            f"{log['character_name']}：{log['content'][:60]}..."
            for log in self.logs[-6:] if log["type"] == "dialogue"
        )

        system_content = (
            f"你现在是小说中的角色「{speaker['name']}」。\n\n"
            f"# 你的基本人设\n"
            f"- 性格：{speaker['personality']}\n"
            f"- 背景：{speaker['background']}\n\n"
            f"# 你的当前状态（核心决策依据）\n"
            f"1. 认知局限：{speaker['cognitive_state']}\n"
            f"   （你只能基于你'知道'的信息做决策，严禁使用上帝视角！）\n"
            f"2. 心理压力值：{speaker['stress_state']} / 100\n"
            f"   （压力过高会导致言行激进、焦虑；压力过低会导致懈怠、保守）\n\n"
            f"# 其他角色的状态（你可能知道部分）\n"
            f"{chr(10).join(others_info[:4]) if others_info else '（暂无其他角色信息）'}\n\n"
            f"# 本章大纲约束\n"
            f"{self.outline_constraint or '（无特别约束，自由发挥）'}\n\n"
            f"# 最近推演记录\n"
            f"{recent_logs or '（本轮为开场）'}\n\n"
            f"# 你的行动指南（第{round_num}轮）\n"
            f"根据你的【认知局限】和【压力值】，思考并输出：\n"
            f"1. 此刻你最想做什么？\n"
            f"2. 你打算对谁说？说什么？\n"
            f"3. 如何在信息不完整的情况下，做出最符合你人设的决策？\n\n"
            f"请以角色口吻输出你的下一句台词或动作描述。不要输出角色名前缀，字数限制在 80 字以内。"
        )

        return [{"role": "system", "content": system_content}]

    async def _director_intervene(self, speaker: Dict, dialogue: str, round_num: int) -> Optional[str]:
        """导演 Agent：简要点评当前推演方向"""
        try:
            messages = [{
                "role": "system",
                "content": (
                    f"你是小说导演。第 {round_num} 轮推演中，"
                    f"角色「{speaker['name']}」说了：「{dialogue[:80]}...」\n\n"
                    f"大纲约束：{self.outline_constraint or '无'}\n\n"
                    f"请用一句话（30字内）点评这个决策的方向是否正确，或提出转折建议。"
                    f"如果方向合理，直接回复：方向正确。"
                ),
            }]
            response = await call_llm(messages=messages, temperature=0.5, max_tokens=80)
            if "方向正确" in response:
                return None
            return response.strip()[:60]
        except Exception:
            return None

    def _evolve_cognitive_state(self, character: Dict) -> str:
        """根据推演结果演化角色认知状态"""
        stress = character["stress_state"]
        if stress > 80:
            return f"极度焦虑，开始怀疑{character['cognitive_state'][:20]}"
        elif stress > 60:
            return f"感到不安，对{character['cognitive_state'][:20]}产生动摇"
        elif stress < 20:
            return f"过于放松，忽略了{character['cognitive_state'][:20]}中的风险"
        return character["cognitive_state"]

    def _generate_suggested_events(self) -> List[Dict]:
        """基于推演日志生成建议的时序事件"""
        events = []
        # 提取关键冲突点（压力变化大的对话）
        conflict_logs = [log for log in self.logs if log["type"] == "dialogue" and abs(log.get("stress_delta", 0)) > 8]

        if conflict_logs:
            main_conflict = conflict_logs[0]
            events.append({
                "title": f"第{self.chapter_id}章冲突：{main_conflict['character_name']}的抉择",
                "description": main_conflict["content"],
                "chapter": self.chapter_id,
                "event_type": "conflict",
                "caused_by": main_conflict["character_name"],
                "emotion_intensity": min(100, 50 + abs(main_conflict.get("stress_delta", 0)) * 3),
                "emotion_type": "tension",
            })

        # 如果有导演干预，也生成一个事件
        director_logs = [log for log in self.logs if log["type"] == "director"]
        if director_logs:
            events.append({
                "title": f"第{self.chapter_id}章导演调度",
                "description": director_logs[-1]["content"],
                "chapter": self.chapter_id,
                "event_type": "plot",
                "caused_by": "导演机制",
                "emotion_intensity": 40,
                "emotion_type": "turning",
            })

        return events

    async def commit_to_database(self, result: Dict) -> Dict:
        """
        将推演结果写入数据库：
        1. 更新角色 stress_state 和 cognitive_state
        2. 插入 suggested_events 到 timeline_events
        """
        now = datetime.now().isoformat()
        updated_chars = []
        created_events = []

        # 更新角色状态
        for update in result.get("character_updates", []):
            try:
                await self.db.execute(
                    "UPDATE characters SET stress_state=?, cognitive_state=?, updated_at=? WHERE id=?",
                    (update["new_stress"], update["new_cognitive_state"], now, update["id"])
                )
                updated_chars.append(update["id"])
            except Exception as e:
                logger.warning(f"[推演] 更新角色 {update['id']} 失败: {e}")

        # 插入时序事件
        for event in result.get("suggested_events", []):
            try:
                cursor = await self.db.execute(
                    """INSERT INTO timeline_events
                       (novel_id, title, description, chapter, event_type, caused_by, emotion_intensity, emotion_type, sort_order, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)""",
                    (self.novel_id, event["title"], event["description"],
                     event.get("chapter", ""), event.get("event_type", "plot"),
                     event.get("caused_by", ""), event.get("emotion_intensity", 5),
                     event.get("emotion_type", ""), now, now)
                )
                created_events.append(cursor.lastrowid)
            except Exception as e:
                logger.warning(f"[推演] 插入时序事件失败: {e}")

        await self.db.commit()

        return {
            "updated_characters": updated_chars,
            "created_events": created_events,
        }
