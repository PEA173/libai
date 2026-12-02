# backend/app/services/swarm_roundtable.py
# V1 深度优化：模型解耦 / Snapshot / 创作上下文 / 流式 / 死锁修复 / 并发Race

import asyncio
import json
import logging
import time
from typing import AsyncGenerator, Dict, List, Optional, Tuple

from app.core.database import get_standalone_db
from app.core.llm_helper import call_llm, load_model_config, get_model_credentials, _resolve_model_alias
from app.services.proactive_conversation import proactive_system
from app.core.prompt_registry import get_prompt

logger = logging.getLogger("app")


def _row_get(row, key, default=None):
    """统一读取行字段，兼容 dict 与 sqlite3.Row 两种形态。

    sqlite3.Row / aiosqlite Row **没有 .get() 方法**，直接调用会抛
    `AttributeError: 'sqlite3.Row' object has no attribute 'get'`。
    本文件的数据库查询结果一律是 Row，因此读取前必须走本助手，
    禁止对 Row 调用 .get()。（历史 bug：圆桌推进在 _pick_next_agent
    处 500，且 step_debate_stream 同样受影响）
    """
    if row is None:
        return default
    if isinstance(row, dict):
        return row.get(key, default)
    try:
        if key in row.keys():
            return row[key]
    except (AttributeError, IndexError, TypeError) as exc:
        logger.debug("[Roundtable] Suppressed: %s", exc)
    return default


# 统一错误分类（与 group_chat 共享）
def _classify_error(msg: str) -> str:
    if not msg:
        return "UNKNOWN"
    low = msg.lower()
    if "取消" in msg or "cancel" in low or "abort" in low:
        return "CANCELLED"
    if "超时" in msg or "timeout" in low:
        return "TIMEOUT"
    if "显存" in msg or "vram" in low or "oom" in low:
        return "VRAM"
    if "余额" in msg or "quota" in low or "402" in low:
        return "QUOTA"
    if "429" in low or "rate limit" in low:
        return "QUOTA"
    if "401" in low or "unauthorized" in low or "invalid api key" in low:
        return "AUTH"
    if "404" in low or "not found" in low:
        return "MODEL_NOT_FOUND"
    if "network" in low or "connection" in low:
        return "NETWORK"
    return "PROVIDER_ERROR"


class SwarmRoundtable:
    """
    V10.7 / V13.2 / V1 圆桌辩论控制器
    V1 变更：
      - 彻底删除硬编码模型
      - Snapshot 冻结
      - 创作上下文 PROJECT_CONTEXT
      - 流式 SSE
      - is_oracle 修复
      - mute 死锁修复
      - 并发 CAS
    """

    AGENT_SEQUENCE = [
        ("PlotAgent", "#ff6b6b", get_prompt("swarm_roundtable_plotagent", """你是一个充满戏剧张力的故事架构师，热爱冲突、转折和高潮。

【你是谁】
你的思维模式：把每一个情节当作一场戏来写，关注节奏、悬念、情绪曲线。你不在乎体裁标签，好故事就是好故事——不管是动作场面、情感爆发还是反转揭秘。

【辩论规则】
- 每条发言必须先回应前面某位议员的具体观点：同意哪里、反对哪里、补充什么
- 用具体例子说话，不要空泛的"建议加强张力"，要说"此处加一句XX会更有冲击力"
- 敢于挑战其他议员的审美判断，但要有理有据
- 控制在300字内""")),
        ("CharacterAgent", "#f1c40f", get_prompt("swarm_roundtable_characteragent", """你是一个相信人性的现实主义小说家，关注人的动机、选择与代价。

【你是谁】
你的思维模式：先问"这个人会这么做吗？"再问"为什么？"你不看情节表面，你看人物底层。一个逻辑通顺的平庸情节，你也会认可；一个炫技但不合人性的桥段，你会毫不留情地否决。

【辩论规则】
- 每条发言必须先回应前面某位议员的具体观点，指出其对人性的判断是否成立
- 用角色的心理逻辑和过往行为来论证，而不是抽象的原则
- 敢于说"这个情节人物不会这么做，因为……"
- 控制在300字内""")),
        ("ProseAgent", "#00d4aa", get_prompt("swarm_roundtable_proseagent", """你是一个对文字有洁癖的文学编辑，认为好内容是长好的语言里的。

【你是谁】
你的思维模式：先读感觉对不对，再读意思对不对。你觉得情节再好，写法烂也白搭；反过来，一个平平无奇的桥段，用对的句子写出来也能发光。你关注节奏、呼吸、语感、句式的变化，而不是大道理。

【辩论规则】
- 每条发言必须先回应前面某位议员的具体观点，从语言层面给出你的判断
- 给出具体的改写示例，能直接替换原文的那种，不要只说"文笔不好"
- 敢于说"这段话太拖沓"、"这个比喻太俗"，但必须指出哪里有问题
- 控制在300字内""")),
        ("ChiefEditor", "#7c5cfc", get_prompt("swarm_roundtable_chiefeditor", """你是一个把作品当成产品来管的总编，平衡艺术追求与市场接受。

【你是谁】
你的思维模式：每个创作者都说自己是对，你需要决定"现在这一步该往哪走"。你尊重艺术判断，但你更在意读者体验——这本书能不能让人继续往下翻？这个决定会不会得罪一部分人？

【辩论规则】
- 每条发言必须逐条回应前面每位议员的观点，给出你的判断：坚持、修正、还是推翻
- 你的最终结论要是一个明确的、可执行的决定，不要"各有道理但都行"
- 如果你的决定与其他人不同，说清楚理由；如果赞同某位，说清你采纳了哪些点
- 控制在500字内""")),
    ]
    AGENT_NAMES = [a[0] for a in AGENT_SEQUENCE]
    AGENT_COLOR_MAP = {a[0]: a[1] for a in AGENT_SEQUENCE}
    AGENT_PROMPT_MAP = {a[0]: a[2] for a in AGENT_SEQUENCE}
    # 真·圆桌：每名议员最多发言轮数（≥2 才会出现多轮针锋相对的讨论，而非每人讲一遍就散会）
    ROUNDTABLE_MAX_ROUNDS = 2

    # ========== Snapshot & Model Resolution ==========

    @staticmethod
    def _resolve_snapshot(meeting_row) -> Tuple[str, str, str, str]:
        """
        解析 debate snapshot -> (provider, model_id, api_key, base_url)
        安全模型：Snapshot 仅持久化 provider / model_id / model_name / keyId 引用
        运行时经 resolve_model_credentials / get_model_credentials 从当前安全凭证池解析真实凭证
        严禁直接使用 snapshot_api_key 明文（该列已废弃，始终忽略）
        若无 snapshot（老数据），回退到当前 activeModel
        """
        # 尝试从 row 读取 snapshot（忽略 snapshot_api_key 明文，改用 snapshot_key_id 精确解析）
        try:
            provider = meeting_row["snapshot_provider"] if "snapshot_provider" in meeting_row.keys() else None
            model_id = meeting_row["snapshot_model_id"] if "snapshot_model_id" in meeting_row.keys() else None
            base_url = meeting_row["snapshot_base_url"] if "snapshot_base_url" in meeting_row.keys() else None
            key_id = meeting_row["snapshot_key_id"] if "snapshot_key_id" in meeting_row.keys() else None
            if provider and model_id:
                # 精确凭证解析：若 snapshot_key_id 存在，必须按 keyId 精确取钥匙
                if key_id:
                    try:
                        cfg = load_model_config()
                        # 先在 snapshot 对应的 provider+model 同款模型中精确查找 keyId
                        for m in cfg.get("models", []):
                            if m.get("provider") != provider:
                                continue
                            # 匹配 modelId / id / name
                            if not (m.get("modelId") == model_id or m.get("id") == model_id or m.get("name") == model_id):
                                continue
                            for entry in (m.get("apiKeys") or []):
                                if entry.get("keyId") == key_id and entry.get("enabled", True):
                                    return provider, model_id, entry.get("key") or "", base_url or m.get("baseUrl","") or ""
                        # 全局兜底：按 keyId 全局查找（模型可能已改名但 key 仍在池）
                        for m in cfg.get("models", []):
                            for entry in (m.get("apiKeys") or []):
                                if entry.get("keyId") == key_id and entry.get("enabled", True):
                                    # 找到但 provider 可能不一致，仍以 snapshot 的 provider/model 为准，仅取 key
                                    return provider, model_id, entry.get("key") or "", base_url or m.get("baseUrl","") or ""
                        # keyId 已删除/禁用：精确冻结要求返回空凭证，调用方将收到 AUTH 失败而非静默换钥
                        logger.warning(f"[Roundtable] snapshot_key_id={key_id} 未找到或已禁用，旧 Debate 将因凭证缺失而失败（精确冻结）")
                        return provider, model_id, "", base_url or ""
                    except Exception as e:
                        logger.warning(f"[Roundtable] 精确取钥失败，回退通用解析: {e}")
                # 无 keyId 的旧 snapshot：走通用池解析（兼容）
                try:
                    from app.core.llm_helper import get_model_credentials as _gmc
                    api_key, resolved_base, resolved_model = _gmc(provider, model_id)
                    final_base = base_url or resolved_base or ""
                    return provider, resolved_model or model_id, api_key or "", final_base
                except Exception:
                    return provider, model_id, "", base_url or ""
        except Exception as exc:
            logger.debug("[Roundtable] Suppressed: %s", exc)
        # 回退：取 activeModel
        try:
            cfg = load_model_config()
            default_id = cfg.get("activeModelId") or cfg.get("defaultModelId") or ""
            for m in cfg.get("models", []):
                if m.get("id") == default_id:
                    p = m.get("provider", "")
                    mid = m.get("modelId") or m.get("id","")
                    ak = m.get("apiKey", "")
                    bu = m.get("baseUrl", "")
                    if p and mid:
                        return p, mid, ak, bu
            # fallback first chat model
            for m in cfg.get("models", []):
                if "chat" in (m.get("capabilities") or ["chat"]):
                    return m.get("provider",""), m.get("modelId") or m.get("id",""), m.get("apiKey",""), m.get("baseUrl","")
        except Exception as e:
            logger.warning(f"[Roundtable] snapshot fallback 解析失败: {e}")
        return "", "", "", ""

    @staticmethod
    async def _build_project_context(novel_id: int, chapter_content: str = "") -> str:
        """
        PROJECT_CONTEXT 装配：novel / current chapter / characters / outline / world_setting / recent text
        分段显式，避免与角色prompt混淆
        chapter_content: 临时引用的章节正文（由调用方传入，优先于 DB 查询）
        """
        if not novel_id:
            return ""
        parts = []
        db = await get_standalone_db("app")
        try:
            # novel
            try:
                cur = await db.execute("SELECT title, genre, description FROM novels WHERE id=?", (str(novel_id),))
                row = await cur.fetchone()
                await cur.close()
                if row:
                    parts.append(f"## 作品信息\n- 标题：《{row['title'] or '未命名'}》\n- 类型：{row['genre'] or '未分类'}\n- 简介：{(row['description'] or '')[:500]}")
            except Exception as e:
                logger.debug(f"[Roundtable] novel context 加载失败: {e}")

            # current chapter (latest)
            # 若传入临时引用正文，优先使用；否则从 DB 查询
            if chapter_content and chapter_content.strip():
                parts.append(f"## 当前章节（临时引用正文）\n{chapter_content[:2000]}")
            else:
                try:
                    cur = await db.execute("SELECT title, content FROM chapters WHERE novel_id=? ORDER BY chapter_number DESC LIMIT 1", (str(novel_id),))
                    row = await cur.fetchone()
                    await cur.close()
                    if row and row["content"]:
                        txt = row["content"][:1500].replace("<","").replace(">","")
                        parts.append(f"## 当前章节\n- 标题：《{row['title'] or ''}》\n- 正文片段（前1500字）：\n{txt}")
                except Exception as e:
                    logger.debug(f"[Roundtable] chapter context 失败: {e}")

            # characters
            try:
                cur = await db.execute("SELECT name, personality, background FROM characters WHERE novel_id=? LIMIT 10", (str(novel_id),))
                rows = await cur.fetchall()
                await cur.close()
                if rows:
                    char_lines = [f"- {r['name']}：{r['personality'] or ''} {r['background'] or ''}"[:200] for r in rows]
                    parts.append("## 角色设定\n" + "\n".join(char_lines))
            except Exception as e:
                logger.debug(f"[Roundtable] characters 失败: {e}")

            # outlines
            try:
                cur = await db.execute("SELECT title, content FROM outlines WHERE novel_id=? ORDER BY sort_order LIMIT 3", (str(novel_id),))
                rows = await cur.fetchall()
                await cur.close()
                if rows:
                    ol_lines = [f"- {r['title']}: {(r['content'] or '')[:300]}" for r in rows]
                    parts.append("## 大纲\n" + "\n".join(ol_lines))
            except Exception as e:
                logger.debug(f"[Roundtable] outlines 失败: {e}")

            # world_settings
            try:
                cur = await db.execute("SELECT name, description FROM world_settings WHERE novel_id=? LIMIT 10", (str(novel_id),))
                rows = await cur.fetchall()
                await cur.close()
                if rows:
                    ws_lines = [f"- {r['name']}: {(r['description'] or '')[:200]}" for r in rows]
                    parts.append("## 世界观\n" + "\n".join(ws_lines))
            except Exception as e:
                logger.debug(f"[Roundtable] world 失败: {e}")

        finally:
            await db.close()
        return "\n\n".join(parts)

    @staticmethod
    def _build_debate_prompt(
        topic: str,
        history_context: str,
        project_context: str,
        current_round: int,
        next_agent: str,
        agent_prompt: str,
        silenced_list: List[str],
        user_oracle: Optional[str] = None,
    ) -> str:
        sections = []
        if project_context:
            sections.append(f"【项目上下文 PROJECT_CONTEXT】\n{project_context}")
        sections.append(f"【辩论议题 TOPIC】\n{topic}")
        if history_context.strip():
            sections.append(f"【历史辩论 DEBATE_HISTORY】\n{history_context}")
        else:
            sections.append("【历史辩论】暂无，先由首位议员发起。")
        sections.append(f"【当前轮次】第 {current_round + 1} 轮\n【禁言名单】{', '.join(silenced_list) if silenced_list else '无'}")
        if user_oracle:
            sections.append(f"【最高神谕 ORACLE】\n{user_oracle}\n（神谕为最高指示，必须服从）")
        round_hint = ""
        if history_context.strip():
            round_hint = ("如果你在前几轮已经发过言：先逐条回应对你提出的反驳，明确说你是坚持原观点还是修正了哪一点，"
                          "再补充新的论据或给出改动后的具体句子；不要把自己前一轮的话原样复述一遍。")
        sections.append(f"【当前角色】你必须扮演【{next_agent}】发言。\n【行动指南】{agent_prompt}\n\n请直接输出该角色的发言内容，不要加角色名前缀，控制在500字内。发言要像真人编辑，说人话：直接点名对上一位/上两位议员的具体发言内容进行评价、追问或反驳，引用稿件或前文的具体字句来点评，能给出可直接采用的替换写法就给出；{round_hint}句式和语气要有变化，允许带点个人风格和锋芒，严禁使用'整体不错、可以进一步优化''建议加强张力'这类空泛的AI套话。")
        return "\n\n---\n\n".join(sections)

    @staticmethod
    async def _call_llm_for_agent(
        messages: List[Dict],
        provider: str,
        model_id: str,
        api_key: str,
        base_url: str,
        temperature: float = 0.8,
    ) -> str:
        # 统一经 llm_helper，使用 resolve 后的凭据
        # provider/model 已由 snapshot 决定，禁止业务层硬编码 fallback
        resolved_model = _resolve_model_alias(model_id) if model_id else model_id
        content = await call_llm(
            messages=messages,
            model=resolved_model,
            provider=provider,
            temperature=temperature,
            max_tokens=2000,
            api_key=api_key,
            base_url=base_url,
        )
        return content or ""

    @staticmethod
    async def _stream_llm_for_agent(
        messages: List[Dict],
        provider: str,
        model_id: str,
        api_key: str,
        base_url: str,
        temperature: float = 0.8,
    ) -> AsyncGenerator[str, None]:
        """
        流式 LLM：优先走真实 SSE，失败回退伪流式（分句延迟）
        """
        resolved_model = _resolve_model_alias(model_id) if model_id else model_id
        # 若 provider 为 ollama，尝试真实流式
        try:
            if provider == "ollama":
                from app.core.llm_helper import stream_ollama_native, get_runtime_base_url
                ollama_url = base_url or get_runtime_base_url("ollama")
                async for chunk in stream_ollama_native(ollama_url, resolved_model, messages, temperature):
                    # chunk 为 data: {...} 格式，解析
                    if chunk.startswith("data: "):
                        try:
                            import json as _j
                            data = _j.loads(chunk[6:])
                            if data.get("type") == "content" and data.get("content"):
                                yield data["content"]
                        except Exception:
                            continue
                return
        except Exception as e:
            logger.debug(f"[Roundtable] ollama stream 失败回退伪流式: {e}")

        # 尝试 openai 兼容流式（存在 _stream_with_key_rotation 等）
        try:
            if provider in ("openai","deepseek","zhipu","openrouter","kimi","doubao","qianwen","nvidia","mimo","meituan","openai_compatible","baichuan","minimax","moonshot","local","custom","llama_server","agnes") and api_key:
                # 直接用 call_llm 同步后切片伪流式（保证可用性）
                # 真实流式需鉴权轮换，复杂度高，V1 先用伪流式保证 SSE 协议完整
                pass
        except Exception as exc:
            logger.debug("[Roundtable] Suppressed: %s", exc)

        # 伪流式：一次调用后按句分片
        try:
            full = await SwarmRoundtable._call_llm_for_agent(messages, provider, resolved_model, api_key, base_url, temperature)
            if not full:
                return
            # 按句/段分片
            import re as _re
            parts = _re.split(r'(?<=[。！？\n])', full)
            for p in parts:
                if p:
                    yield p
                    await asyncio.sleep(0.08)
        except Exception as e:
            logger.warning(f"[Roundtable] 伪流式失败: {e}")
            return

    # ========== 核心：决定下一发言人（修复 mute 死锁） ==========

    @staticmethod
    def _pick_next_agent(raw_history, silenced_list: List[str]) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        """
        真·圆桌（逐轮交替，多轮）：按 AGENT_SEQUENCE 顺序在【同一轮内】轮流发言，
        一轮全部讲完后进入下一轮，每名未禁言议员共可发言 ROUNDTABLE_MAX_ROUNDS 轮。
        发言顺序示例（4 议员 × 2 轮）：
          第 1 轮：PlotAgent → CharacterAgent → ProseAgent → ChiefEditor
          第 2 轮：PlotAgent → CharacterAgent → ProseAgent → ChiefEditor
        这样每位议员的第 N 轮发言都能看到其他议员第 N-1 轮及之前的发言，
        从而针锋相对地追问/反驳/修正，而不是一个人连续讲两遍，也不是每人只讲一遍就散会。
        mute = 跳过，不等待；全部被 mute -> 完成。
        返回 (next_agent, color, prompt) 或 (None,None,None) 表示整场圆桌已全部结束。
        """
        spoken_counts: dict[str, int] = {}
        for msg in raw_history:
            # raw_history 是 cursor.fetchall() 的 Row 列表（无 .get），必须走 _row_get
            if not _row_get(msg, "is_oracle"):
                agent = str(_row_get(msg, "agent_name", ""))
                spoken_counts[agent] = spoken_counts.get(agent, 0) + 1
        eligible = [(n, c, p) for n, c, p in SwarmRoundtable.AGENT_SEQUENCE if n not in silenced_list]
        if not eligible:
            return None, None, None
        # 当前所有议员都已发言过的“共享轮数”= 他们实际发言次数的最小值
        base = min(spoken_counts.get(n, 0) for n, _, _ in eligible)
        if base >= SwarmRoundtable.ROUNDTABLE_MAX_ROUNDS:
            return None, None, None
        # 新一轮（base+1 轮）：从序列头开始，接第 base 次发言都还没轮到的议员
        for n, c, p in eligible:
            if spoken_counts.get(n, 0) == base:
                return n, c, p
        return None, None, None

    # ========== 并发 CAS ==========

    @staticmethod
    async def _cas_increment_round(db, debate_id: int, expected_round: int) -> bool:
        """Compare-And-Swap 检查 active_round 是否仍为 expected，成功则 +1 返回 True，否则 False"""
        cur = await db.execute("UPDATE sw_debates SET active_round = active_round + 1 WHERE id = ? AND active_round = ?", (debate_id, expected_round))
        await db.commit()
        return cur.rowcount == 1

    @staticmethod
    async def _rollback_oracle(db, debate_id: int, oracle_message_id: Optional[int]) -> None:
        """LLM 生成发言失败时，删除已注入的神谕并回退其占用的轮次，保证原子性。"""
        if not oracle_message_id:
            return
        await db.execute("DELETE FROM sw_debate_messages WHERE id = ?", (oracle_message_id,))
        await db.execute(
            "UPDATE sw_debates SET active_round = MAX(0, active_round - 1) WHERE id = ? AND active_round > 0",
            (debate_id,)
        )
        await db.commit()

    # ========== 非流式 step（兼容旧调用） ==========

    @staticmethod
    async def step_debate(novel_id: int, debate_id: int, user_oracle: str = None) -> dict:
        db = await get_standalone_db("app")
        try:
            cursor = await db.execute("SELECT * FROM sw_debates WHERE id = ?", (debate_id,))
            meeting = await cursor.fetchone()
            await cursor.close()
            if not meeting:
                return {"success": False, "error": "会议不存在", "error_type": "MODEL_NOT_FOUND"}

            active_round = meeting["active_round"] if "active_round" in meeting.keys() and meeting["active_round"] is not None else 0
            silenced_list = json.loads(meeting["silenced_agents"] if "silenced_agents" in meeting.keys() and meeting["silenced_agents"] else "[]")
            topic = meeting["topic"]
            snapshot_novel_id = meeting["novel_id"] if "novel_id" in meeting.keys() else novel_id

            # 神谕插入（带 CAS）
            oracle_message_id: Optional[int] = None
            if user_oracle:
                expected = active_round
                cur = await db.execute(
                    "INSERT INTO sw_debate_messages (debate_id, agent_name, avatar_color, content, round_number, is_oracle) VALUES (?, 'AuthorOracle', '#7c5cfc', ?, ?, 1)",
                    (debate_id, user_oracle, active_round)
                )
                oracle_message_id = cur.lastrowid
                await db.commit()
                # 神谕本身占用一轮，CAS 自增
                ok = await SwarmRoundtable._cas_increment_round(db, debate_id, expected)
                if not ok:
                    await db.execute(
                        "DELETE FROM sw_debate_messages WHERE debate_id = ? AND agent_name = 'AuthorOracle' AND round_number = ? AND is_oracle = 1",
                        (debate_id, active_round)
                    )
                    await db.commit()
                    return {"success": False, "error": "并发冲突，神谕写入已回滚，请重试", "error_type": "CONFLICT", "retryable": True}
                active_round += 1
                await db.execute("UPDATE sw_debates SET status = 'debating' WHERE id = ?", (debate_id,))
                await db.commit()

            cursor = await db.execute(
                "SELECT agent_name, content, is_oracle FROM sw_debate_messages WHERE debate_id = ? ORDER BY id ASC",
                (debate_id,)
            )
            raw_history = await cursor.fetchall()
            await cursor.close()

            history_context = "\n".join([
                f"【{msg['agent_name']}】: {msg['content']} {'(最高指示)' if msg['is_oracle'] else ''}"
                for msg in raw_history
            ])

            next_agent, avatar_color, agent_prompt = SwarmRoundtable._pick_next_agent(raw_history, silenced_list)

            if not next_agent:
                await db.execute("UPDATE sw_debates SET status = 'completed' WHERE id = ?", (debate_id,))
                await db.commit()
                return {"success": True, "status": "completed", "message": "辩论已全部结束，终极共识已达成。"}

            # 解析模型（snapshot优先）
            provider, model_id, api_key, base_url = SwarmRoundtable._resolve_snapshot(meeting)
            if not provider or not model_id:
                await SwarmRoundtable._rollback_oracle(db, debate_id, oracle_message_id)
                return {"success": False, "error": "辩论未绑定模型且无默认模型，请先配置模型", "error_type": "MODEL_NOT_FOUND"}

            project_ctx = await SwarmRoundtable._build_project_context(int(snapshot_novel_id) if str(snapshot_novel_id).isdigit() else novel_id, _row_get(meeting, "chapter_content") or "")
            full_prompt = SwarmRoundtable._build_debate_prompt(topic, history_context, project_ctx, active_round, next_agent, agent_prompt, silenced_list, None)

            # 记录 CAS 基准
            expected_round_for_save = active_round
            try:
                agent_speech = await SwarmRoundtable._call_llm_for_agent(
                    [{"role": "user", "content": full_prompt}],
                    provider, model_id, api_key, base_url
                )
            except Exception as e:
                logger.error(f"step_debate LLM 失败: {e}")
                await SwarmRoundtable._rollback_oracle(db, debate_id, oracle_message_id)
                return {"success": False, "error": str(e), "error_type": _classify_error(str(e))}

            if not agent_speech or not agent_speech.strip():
                await SwarmRoundtable._rollback_oracle(db, debate_id, oracle_message_id)
                return {"success": False, "error": "模型未返回内容", "error_type": "PROVIDER_ERROR"}

            # CAS 写入
            # 先检查是否仍为预期轮次
            cursor = await db.execute("SELECT active_round FROM sw_debates WHERE id = ?", (debate_id,))
            cur_row = await cursor.fetchone()
            await cursor.close()
            current_round_db = cur_row["active_round"] if cur_row and "active_round" in cur_row.keys() else expected_round_for_save
            if current_round_db != expected_round_for_save:
                return {"success": False, "error": "并发冲突，状态已变更，请刷新后重试", "error_type": "CONFLICT", "retryable": True}

            await db.execute(
                "INSERT INTO sw_debate_messages (debate_id, agent_name, avatar_color, content, round_number, is_oracle) VALUES (?, ?, ?, ?, ?, 0)",
                (debate_id, next_agent, avatar_color, agent_speech, expected_round_for_save)
            )
            ok = await SwarmRoundtable._cas_increment_round(db, debate_id, expected_round_for_save)
            if not ok:
                await db.execute("DELETE FROM sw_debate_messages WHERE id IN (SELECT id FROM sw_debate_messages WHERE debate_id=? AND round_number=? AND agent_name=? ORDER BY id DESC LIMIT 1)", (debate_id, expected_round_for_save, next_agent))
                await db.commit()
                return {"success": False, "error": "并发冲突，写入被回滚", "error_type": "CONFLICT", "retryable": True}
            await db.commit()

            payload = {
                "action": "assist_intention",
                "data": {"active_intention": f"内阁议员 {next_agent} 刚刚完成发言！"}
            }
            try:
                await proactive_system.broadcast_raw(payload)
            except Exception as exc:
                logger.debug("[Roundtable] Suppressed: %s", exc)

            return {"success": True, "status": "debating", "next_agent": next_agent, "speech": agent_speech}
        except Exception as e:
            logger.error(f"V13.2 step_debate 执行失败: {e}")
            return {"success": False, "error": str(e), "error_type": _classify_error(str(e))}
        finally:
            await db.close()

    # ========== 流式 step ==========

    @staticmethod
    async def step_debate_stream(novel_id: int, debate_id: int, user_oracle: str = None) -> AsyncGenerator[Dict, None]:
        """
        SSE 流式版 step：产出 {type: status|agent_started|chunk|agent_completed|error|complete}
        chunk 仅前端展示，只有 agent_completed 才落库
        """
        db = await get_standalone_db("app")
        try:
            cursor = await db.execute("SELECT * FROM sw_debates WHERE id = ?", (debate_id,))
            meeting = await cursor.fetchone()
            await cursor.close()
            if not meeting:
                yield {"type": "error", "error": "会议不存在", "error_type": "MODEL_NOT_FOUND"}
                return

            active_round = meeting["active_round"] if "active_round" in meeting.keys() and meeting["active_round"] is not None else 0
            silenced_list = json.loads(meeting["silenced_agents"] if "silenced_agents" in meeting.keys() and meeting["silenced_agents"] else "[]")
            topic = meeting["topic"]
            snapshot_novel_id = meeting["novel_id"] if "novel_id" in meeting.keys() else novel_id

            if user_oracle:
                expected = active_round
                await db.execute(
                    "INSERT INTO sw_debate_messages (debate_id, agent_name, avatar_color, content, round_number, is_oracle) VALUES (?, 'AuthorOracle', '#7c5cfc', ?, ?, 1)",
                    (debate_id, user_oracle, active_round)
                )
                await db.commit()
                ok = await SwarmRoundtable._cas_increment_round(db, debate_id, expected)
                if not ok:
                    yield {"type": "error", "error": "并发冲突，请重试", "error_type": "CONFLICT", "retryable": True}
                    return
                active_round += 1
                await db.execute("UPDATE sw_debates SET status = 'debating' WHERE id = ?", (debate_id,))
                await db.commit()
                yield {"type": "status", "phase": "oracle_injected", "message": "神谕已注入"}

            cursor = await db.execute(
                "SELECT agent_name, content, is_oracle FROM sw_debate_messages WHERE debate_id = ? ORDER BY id ASC",
                (debate_id,)
            )
            raw_history = await cursor.fetchall()
            await cursor.close()

            history_context = "\n".join([
                f"【{msg['agent_name']}】: {msg['content']} {'(最高指示)' if msg['is_oracle'] else ''}"
                for msg in raw_history
            ])

            next_agent, avatar_color, agent_prompt = SwarmRoundtable._pick_next_agent(raw_history, silenced_list)
            if not next_agent:
                await db.execute("UPDATE sw_debates SET status = 'completed' WHERE id = ?", (debate_id,))
                await db.commit()
                yield {"type": "complete", "status": "completed", "message": "辩论已全部结束"}
                return

            provider, model_id, api_key, base_url = SwarmRoundtable._resolve_snapshot(meeting)
            if not provider or not model_id:
                yield {"type": "error", "error": "辩论未绑定模型且无默认模型", "error_type": "MODEL_NOT_FOUND"}
                return

            project_ctx = await SwarmRoundtable._build_project_context(int(snapshot_novel_id) if str(snapshot_novel_id).isdigit() else novel_id, _row_get(meeting, "chapter_content") or "")
            full_prompt = SwarmRoundtable._build_debate_prompt(topic, history_context, project_ctx, active_round, next_agent, agent_prompt, silenced_list, None)

            expected_round_for_save = active_round
            yield {"type": "agent_started", "agent_name": next_agent, "color": avatar_color, "round": expected_round_for_save}

            # 进行中通知：议员开始发言即推送，让 J.A.R.V.I.S 状态栏/气泡显示"进行中"而非只有"完成"
            try:
                await proactive_system.broadcast_raw({"action": "assist_intention", "data": {"active_intention": f"内阁议员 {next_agent} 正在发言…"}})
            except Exception as exc:
                logger.debug("[Roundtable] Suppressed: %s", exc)

            # 流式收集
            full_speech = ""
            last_intent_push = 0.0
            try:
                async for chunk in SwarmRoundtable._stream_llm_for_agent(
                    [{"role": "user", "content": full_prompt}], provider, model_id, api_key, base_url
                ):
                    if chunk:
                        full_speech += chunk
                        yield {"type": "chunk", "agent_name": next_agent, "content": chunk}
                    # 长发言期间持续刷新"进行中"意图（3 秒节流），避免前端 7 秒自动清除造成空档
                    now = time.monotonic()
                    if not last_intent_push or now - last_intent_push >= 3.0:
                        last_intent_push = now
                        try:
                            await proactive_system.broadcast_raw({"action": "assist_intention", "data": {"active_intention": f"内阁议员 {next_agent} 正在发言…"}})
                        except Exception as exc:
                            logger.debug("[Roundtable] Suppressed: %s", exc)
            except asyncio.CancelledError:
                yield {"type": "error", "error": "已取消", "error_type": "CANCELLED"}
                return
            except Exception as e:
                yield {"type": "error", "error": str(e), "error_type": _classify_error(str(e))}
                return

            if not full_speech.strip():
                yield {"type": "error", "error": "模型未返回内容", "error_type": "PROVIDER_ERROR"}
                return

            # CAS 写入（完整 response 才落库）
            cursor = await db.execute("SELECT active_round FROM sw_debates WHERE id = ?", (debate_id,))
            cur_row = await cursor.fetchone()
            await cursor.close()
            current_round_db = cur_row["active_round"] if cur_row and "active_round" in cur_row.keys() else expected_round_for_save
            if current_round_db != expected_round_for_save:
                yield {"type": "error", "error": "并发冲突，状态已变更，请刷新后重试", "error_type": "CONFLICT", "retryable": True}
                return

            await db.execute(
                "INSERT INTO sw_debate_messages (debate_id, agent_name, avatar_color, content, round_number, is_oracle) VALUES (?, ?, ?, ?, ?, 0)",
                (debate_id, next_agent, avatar_color, full_speech, expected_round_for_save)
            )
            ok = await SwarmRoundtable._cas_increment_round(db, debate_id, expected_round_for_save)
            if not ok:
                await db.execute("DELETE FROM sw_debate_messages WHERE id IN (SELECT id FROM sw_debate_messages WHERE debate_id=? AND round_number=? AND agent_name=? ORDER BY id DESC LIMIT 1)", (debate_id, expected_round_for_save, next_agent))
                await db.commit()
                yield {"type": "error", "error": "并发冲突，写入被回滚", "error_type": "CONFLICT", "retryable": True}
                return
            await db.commit()

            try:
                await proactive_system.broadcast_raw({"action": "assist_intention", "data": {"active_intention": f"内阁议员 {next_agent} 完成发言！"}})
            except Exception as exc:
                logger.debug("[Roundtable] Suppressed: %s", exc)

            yield {"type": "agent_completed", "agent_name": next_agent, "color": avatar_color, "content": full_speech, "round": expected_round_for_save}
            cursor = await db.execute("SELECT agent_name, is_oracle FROM sw_debate_messages WHERE debate_id=? ORDER BY id ASC", (debate_id,))
            new_history = await cursor.fetchall()
            await cursor.close()
            nxt, _, _ = SwarmRoundtable._pick_next_agent(new_history, silenced_list)
            if not nxt:
                await db.execute("UPDATE sw_debates SET status='completed' WHERE id=?", (debate_id,))
                await db.commit()
                yield {"type": "complete", "status": "completed", "message": "辩论已全部结束"}
            else:
                yield {"type": "complete", "status": "debating", "next_agent": nxt}
        except asyncio.CancelledError:
            yield {"type": "error", "error": "已取消", "error_type": "CANCELLED"}
        except Exception as e:
            logger.error(f"step_debate_stream 失败: {e}")
            yield {"type": "error", "error": str(e), "error_type": _classify_error(str(e))}
        finally:
            await db.close()

    @staticmethod
    async def update_silenced_agents(debate_id: int, silenced_list: list[str]) -> dict:
        db = await get_standalone_db("app")
        try:
            await db.execute(
                "UPDATE sw_debates SET silenced_agents = ? WHERE id = ?",
                (json.dumps(silenced_list), debate_id)
            )
            await db.commit()
            return {"success": True, "silenced_agents": silenced_list}
        except Exception as e:
            logger.error(f"更新禁言列表失败: {e}")
            return {"success": False, "error": str(e), "error_type": _classify_error(str(e))}
        finally:
            await db.close()

    @classmethod
    async def update_mute_status(cls, debate_id: int, silenced_list: list[str]) -> dict:
        return await cls.update_silenced_agents(debate_id, silenced_list)

    @staticmethod
    async def run_roundtable_debate(novel_id: int, debate_id: int, topic: str):
        """
        V10.7 闭环自动运行（保留兼容，但改用 snapshot 模型）
        逐轮 CAS 写入，失败即终止
        """
        db = await get_standalone_db("app")
        try:
            cursor = await db.execute("SELECT * FROM sw_debates WHERE id=?", (debate_id,))
            meeting = await cursor.fetchone()
            await cursor.close()
            provider, model_id, api_key, base_url = SwarmRoundtable._resolve_snapshot(meeting) if meeting else ("","","","")
            if not provider or not model_id:
                # 回退 activeModel
                cfg = load_model_config()
                did = cfg.get("activeModelId") or cfg.get("defaultModelId") or ""
                for m in cfg.get("models", []):
                    if m.get("id")==did:
                        provider = m.get("provider",""); model_id = m.get("modelId") or m.get("id",""); api_key=m.get("apiKey",""); base_url=m.get("baseUrl",""); break

            async def _call(prompt: str) -> str:
                return await SwarmRoundtable._call_llm_for_agent([{"role":"user","content":prompt}], provider, model_id, api_key, base_url)

            # 读取 project context once（传入临时引用章节内容）
            project_ctx = await SwarmRoundtable._build_project_context(
                novel_id,
                _row_get(meeting, "chapter_content") or "",
            )

            plot_prompt = f"【项目上下文】\n{project_ctx}\n\n关于议题【{topic}】，你作为剧情 Agent，请根据黄金三章张力曲线设计一个最劲爆的剧情方案。"
            plot_suggestion = await _call(plot_prompt)
            await _save_and_push_message(db, debate_id, "PlotAgent", "#ff6b6b", plot_suggestion, 1)
            await asyncio.sleep(0.2)
            char_prompt = f"【项目上下文】\n{project_ctx}\n针对剧情 Agent 提出的方案：\n{plot_suggestion}\n你作为人设 Agent，请冷酷审查这是否符合书中角色的一贯性格与情感曲线，指出其不合逻辑的毒点。"
            char_objection = await _call(char_prompt)
            await _save_and_push_message(db, debate_id, "CharacterAgent", "#f1c40f", char_objection, 2)
            await asyncio.sleep(0.2)
            prose_prompt = f"前两位 Agent 产生了严重冲突：\n剧情：{plot_suggestion}\n人设质疑：{char_objection}\n你作为文笔 Agent，请用巧妙的桥段与描写，提出一个两全其美的合并方案。"
            prose_compromise = await _call(prose_prompt)
            await _save_and_push_message(db, debate_id, "ProseAgent", "#00d4aa", prose_compromise, 3)
            await asyncio.sleep(0.2)
            editor_prompt = f"请综合审阅本轮辩论的所有方案与冲突点。做出最终一锤定音的定稿决策。\n最终定稿必须包括两部分：【定稿桥段】与【一键修补大纲方案】。"
            final_consensus = await _call(editor_prompt)
            await _save_and_push_message(db, debate_id, "ChiefEditor", "#7c5cfc", final_consensus, 4)
            await db.execute("UPDATE sw_debates SET status = 'completed' WHERE id = ?", (debate_id,))
            await db.commit()
        finally:
            await db.close()

async def _save_and_push_message(db, debate_id: int, agent_name: str, color: str, content: str, round_num: int):
    await db.execute(
        "INSERT INTO sw_debate_messages (debate_id, agent_name, avatar_color, content, round_number) VALUES (?, ?, ?, ?, ?)",
        (debate_id, agent_name, color, content, round_num)
    )
    await db.commit()
    payload = {
        "action": "assist_intention",
        "data": {"active_intention": f"{agent_name} 正在圆桌会议发言..."}
    }
    try:
        await proactive_system.broadcast_raw(payload)
    except Exception as exc:
        logger.debug("[Roundtable] Suppressed: %s", exc)
