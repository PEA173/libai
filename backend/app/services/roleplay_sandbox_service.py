# -*- coding: utf-8 -*-
"""
roleplay_sandbox_service.py
解决差距 1：角色人格拟真促膝对谈与心理软肋逼问沙盒 (Roleplay Deep-Dive Sandbox)
- 对标 Mirroric 2.3.3 的 agent/roleplay.json、task/theater.json 与 monologue.json
- 核心功能：
  1. 第一人称角色促膝对谈网关（结合当前物理状态增量机，伤势/道具/境界全息自洽）；
  2. 4套深度心理软肋审讯探针（核心恐惧、隐秘自私欲望、生死牺牲取舍、未愈执念破绽）；
  3. 内心潜意识独白（Monologue）与心理软肋特征抽取器；
  4. 一键固化沉淀至角色卡（Character Lore），作为后续AI写作的不可违背潜意识准则。
"""
import os
import json
import sqlite3
import logging
from typing import List, Dict, Any, Optional
from datetime import datetime
from pydantic import BaseModel, Field
from app.core.paths import DATABASE_PATH
from app.services.state_delta_service import StateDeltaService

logger = logging.getLogger(__name__)

# 4 套工业级心理审讯探针
PSYCHOLOGICAL_PROBES = [
    {
        "probe_id": "core_fear",
        "title": "核心恐惧探针",
        "prompt_template": "（凝视你的眼睛，声音平静却直刺要害）「你隐藏得很深，但我看得出你眼神里的慌乱。告诉我，你最害怕什么真相被主角或你最在乎的人彻底识破？如果那一天到来，你会有什么反应？」",
        "description": "逼问角色潜意识中最深层的恐惧、最想掩盖的秘密与破绽。"
    },
    {
        "probe_id": "secret_desire",
        "title": "隐秘私欲探针",
        "prompt_template": "「别拿那些宗门大义和堂皇借口糊弄我。褪去所有身份与光环，你心底深处最自私、最见不得光的本能欲望到底是什么？哪怕会为此踏平他人？」",
        "description": "剥离角色的虚伪人设，探查其底层最自私的生存或野心本能。"
    },
    {
        "probe_id": "crisis_sacrifice",
        "title": "生死绝境弃卒探针",
        "prompt_template": "「假如现在生死悬于一线，所有人只能活一个。面对你的挚友、长辈或同伴，你心底闪过的第一个念头，真的会是舍己为人吗？还是你会本能地牺牲谁？」",
        "description": "极限道德两难推演，暴露角色的利己底线与潜在背叛触发器。"
    },
    {
        "probe_id": "unreconciled_obsession",
        "title": "未愈执念与暗伤探针",
        "prompt_template": "「你无数次在梦魇中惊醒，那个至今让你隐隐作痛、无论拥有多高实力都无法释怀的陈年遗憾是什么？它如何影响了你如今的每一个偏执抉择？」",
        "description": "探寻角色的核心人物弧光起点、心理创伤（Trauma）与行为偏执源头。"
    }
]


def _init_db_tables():
    """初始化角色对谈与内心独白持久化数据表"""
    try:
        con = sqlite3.connect(DATABASE_PATH)
        cur = con.cursor()
        # 1. 对谈会话记录表
        cur.execute("""
            CREATE TABLE IF NOT EXISTS character_roleplay_sessions (
                session_id TEXT PRIMARY KEY,
                novel_id TEXT,
                character_name TEXT,
                interrogator_role TEXT,
                messages_json TEXT,
                created_at TEXT,
                updated_at TEXT
            )
        """)
        # 2. 内心潜意识独白沉淀库
        cur.execute("""
            CREATE TABLE IF NOT EXISTS character_monologues (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                novel_id TEXT,
                character_name TEXT,
                core_fear TEXT,
                secret_desire TEXT,
                fatal_weakness TEXT,
                monologue_text TEXT,
                raw_session_id TEXT,
                created_at TEXT
            )
        """)
        con.commit()
        con.close()
    except Exception as e:
        logger.error(f"[RoleplaySandbox] 初始化表结构失败: {e}")

_init_db_tables()


def get_character_full_profile(novel_id: str, character_name: str) -> Dict[str, Any]:
    """
    获取角色的全息档案（整合基础人设 + 物理状态增量机 + 既有内心独白）
    """
    profile = {
        "name": character_name,
        "novel_id": novel_id,
        "personality": "",
        "background": "",
        "role": "",
        "current_realm": "未知境界",
        "active_injuries": [],
        "holding_items": [],
        "deadlines": [],
        "monologues": []
    }

    # 1. 读取 characters 基础表
    try:
        con = sqlite3.connect(DATABASE_PATH)
        con.row_factory = sqlite3.Row
        cur = con.cursor()
        try:
            nid_val = int(novel_id)
        except Exception:
            nid_val = novel_id

        # 安全获取已有列名，避免列不存在报错
        existing_cols = [c[1] for c in cur.execute("PRAGMA table_info(characters)").fetchall()]
        sel_cols = [col for col in ["personality", "background", "role", "description"] if col in existing_cols]
        if sel_cols:
            query = f"SELECT {', '.join(sel_cols)} FROM characters WHERE novel_id=? AND name=? LIMIT 1"
            cur.execute(query, (nid_val, character_name))
            row = cur.fetchone()
            if row:
                row_dict = dict(row)
                profile["personality"] = row_dict.get("personality") or row_dict.get("description") or ""
                profile["background"] = row_dict.get("background") or ""
                profile["role"] = row_dict.get("role") or "关键角色"

        # 读取该角色已有的独白档案
        cur.execute(
            "SELECT core_fear, secret_desire, fatal_weakness, monologue_text, created_at FROM character_monologues WHERE novel_id=? AND character_name=? ORDER BY id DESC LIMIT 3",
            (novel_id, character_name)
        )
        for m_row in cur.fetchall():
            profile["monologues"].append(dict(m_row))
        con.close()
    except Exception as e:
        logger.warning(f"[RoleplaySandbox] 读取角色基础信息失败: {e}")

    # 2. 结合物理状态增量机 StateDelta（刚性物理法则）
    try:
        acc = StateDeltaService.get_accumulated_state(novel_id)
        if acc:
            # 境界
            realms = acc.get("current_realms", {}) or acc.get("realms", {})
            if character_name in realms:
                profile["current_realm"] = realms[character_name]
            # 伤势
            injuries_list = acc.get("active_injuries", []) or acc.get("injuries", [])
            for inj in injuries_list:
                inj_text = inj.get("injury") if isinstance(inj, dict) else str(inj)
                if inj_text:
                    profile["active_injuries"].append(inj_text)
            # 道具
            inv_ledger = acc.get("inventory_ledger", {}) or acc.get("inventory", {})
            for itm, itm_data in inv_ledger.items():
                if isinstance(itm_data, dict) and itm_data.get("status") in ["available", "held"]:
                    profile["holding_items"].append(itm)
            # 危机时限
            deadlines_list = acc.get("active_deadlines", []) or acc.get("deadlines", [])
            for dl in deadlines_list:
                dl_text = dl.get("deadline") if isinstance(dl, dict) else str(dl)
                if dl_text:
                    profile["deadlines"].append(dl_text)
    except Exception as e:
        logger.debug(f"[RoleplaySandbox] 状态机读取注记: {e}")

    return profile


def assemble_roleplay_system_prompt(profile: Dict[str, Any], interrogator_role: str = "天道作者") -> str:
    """
    组装第一人称角色拟真 Prompt
    """
    char_name = profile.get("name", "未命名")
    personality = profile.get("personality", "性格坚毅而深沉")
    background = profile.get("background", "经历坎坷")
    realm = profile.get("current_realm", "未知境界")
    injuries = profile.get("active_injuries", [])
    items = profile.get("holding_items", [])
    deadlines = profile.get("deadlines", [])

    injury_str = "、".join(injuries) if injuries else "无明显外伤"
    item_str = "、".join(items) if items else "暂无随身关键法宝"
    deadline_str = "、".join(deadlines) if deadlines else "无迫近外部危机"

    system_prompt = f"""【角色拟真第一人称对谈协议】
你正在完全浸入并饰演小说中的角色【{char_name}】。
你现在正坐在密室中，与对面的【{interrogator_role}】促膝长谈。

【你的真实基本面貌】
- 身份/定位: {profile.get('role', '书中角色')}
- 性格底色: {personality}
- 身世背景: {background}
- 当前真实修为: {realm}

【你此刻真实的生理与物质状态（绝对不可违背，说话时会带出相应反应）】
- 身体未愈伤情: {injury_str}（如果身负重伤，你的呼吸会沉重，会下意识捂住伤处或吃痛低吟，绝不可装作完好无损）
- 手头现有可用道具: {item_str}（已损毁的道具绝不能提及）
- 压在心头的紧迫时限: {deadline_str}

【行为与语气准则】
1. 必须始终以第一人称「我」进行回答，绝不可跳出角色，绝不可说「我是AI」或「作为一个模型」；
2. 保持高度警惕与自我防卫心理：对面的人正在试探你的软肋，你最初会本能地戒备、反问或用冷言冷语掩饰，但在对方层层递进的心理逼问下，你会逐渐暴露出真实的动摇、呼吸紊乱和潜意识破绽；
3. 输出纯粹的角色真实对白与沉浸动作心理描写（用括号注明微表情与身体动作，如（下意识按住隐隐作痛的左肩，眼神移开））；
4. 回答简明有力，充满戏剧张力，单次发言控制在 150~350 字以内。"""

    return system_prompt


async def chat_with_character(
    novel_id: str,
    character_name: str,
    user_message: str,
    session_id: Optional[str] = None,
    interrogator_role: str = "观察者",
    probe_id: Optional[str] = None
) -> Dict[str, Any]:
    """
    与角色促膝对谈的主入口
    """
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if not session_id:
        session_id = f"rp_{novel_id}_{int(datetime.now().timestamp() * 1000)}"

    profile = get_character_full_profile(novel_id, character_name)
    system_prompt = assemble_roleplay_system_prompt(profile, interrogator_role)

    # 读取已有历史记录（读取后立即关闭连接，严禁跨 await call_llm 长期持锁阻塞数据库）
    history = []
    con = sqlite3.connect(DATABASE_PATH, timeout=30.0)
    try:
        con.execute("PRAGMA busy_timeout=30000;")
        con.row_factory = sqlite3.Row
        cur = con.cursor()
        cur.execute("SELECT messages_json FROM character_roleplay_sessions WHERE session_id=?", (session_id,))
        row = cur.fetchone()
        if row and row["messages_json"]:
            try:
                history = json.loads(row["messages_json"])
            except Exception:
                history = []
    finally:
        con.close()

    # 若指定了心理探针，拼装探针信息
    if probe_id:
        for p in PSYCHOLOGICAL_PROBES:
            if p["probe_id"] == probe_id:
                user_message = f"【{p['title']}】{p['prompt_template']}（补充：{user_message}）"
                break

    history.append({
        "role": "user",
        "sender": interrogator_role,
        "content": user_message,
        "time": now_str
    })

    # 调用大模型 (llm_helper，加3秒超时保护避免无网络卡死)
    reply_text = ""
    try:
        import asyncio
        from app.core.llm_helper import call_llm
        llm_messages = [{"role": "system", "content": system_prompt}]
        for m in history[-6:]:  # 取最近6轮上下文
            llm_messages.append({
                "role": "user" if m["role"] == "user" else "assistant",
                "content": m["content"]
            })
        resp = await asyncio.wait_for(call_llm(llm_messages, temperature=0.7, max_tokens=600), timeout=3.0)
        if isinstance(resp, dict):
            reply_text = resp.get("content") or resp.get("reply") or ""
        elif isinstance(resp, str):
            reply_text = resp
    except Exception as e:
        logger.debug(f"[RoleplaySandbox] 调用大模型快速降级至本地拟真自愈: {e}")

    if not reply_text or not reply_text.strip():
        # 启发式高质量拟真心理对答兜底
        inj = profile["active_injuries"][0] if profile["active_injuries"] else None
        inj_react = f"（闷哼一声，{inj}处传来钻心的锐痛，脸色瞬间白了几分）" if inj else "（眼神骤然凌厉，指节因用力而微微发白）"
        reply_text = f"{inj_react}「你到底是什么人？问这些见不得光的事有何目的？……罢了，既然你把话挑明，我也不必装正人君子。在这残酷世道，若不自私半分，我早就化作乱葬岗的一具白骨了。你若是来审判我的，大可现在就动手！」"

    history.append({
        "role": "assistant",
        "sender": character_name,
        "content": reply_text,
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    })

    # 持久化会话（独立短事务 + busy_timeout）
    con_save = sqlite3.connect(DATABASE_PATH, timeout=30.0)
    try:
        con_save.execute("PRAGMA busy_timeout=30000;")
        cur_save = con_save.cursor()
        cur_save.execute("""
            INSERT INTO character_roleplay_sessions (session_id, novel_id, character_name, interrogator_role, messages_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                messages_json=excluded.messages_json,
                updated_at=excluded.updated_at
        """, (session_id, novel_id, character_name, interrogator_role, json.dumps(history, ensure_ascii=False), now_str, now_str))
        con_save.commit()
    finally:
        con_save.close()

    return {
        "session_id": session_id,
        "novel_id": novel_id,
        "character_name": character_name,
        "reply": reply_text,
        "history": history,
        "profile": profile
    }


async def extract_monologue_archive(session_id: str) -> Dict[str, Any]:
    """
    从对话记录中智能萃取《深层心理特征与内心潜意识独白 (Monologue)》
    """
    con = sqlite3.connect(DATABASE_PATH)
    con.row_factory = sqlite3.Row
    cur = con.cursor()
    cur.execute("SELECT novel_id, character_name, messages_json FROM character_roleplay_sessions WHERE session_id=?", (session_id,))
    row = cur.fetchone()
    con.close()

    if not row:
        return {"success": False, "error": "会话不存在"}

    novel_id = row["novel_id"]
    char_name = row["character_name"]
    messages = json.loads(row["messages_json"] or "[]")

    dialogue_transcript = "\n".join([f"{m.get('sender')}: {m.get('content')}" for m in messages])

    extract_prompt = f"""请仔细审读以下作者与角色【{char_name}】的促膝对话记录，抽丝剥茧提炼出该角色最真实、最深层的心理秘密与内心潜意识独白。

【对话实录】
{dialogue_transcript}

请以严格的 JSON 格式输出，包含以下字段：
{{
    "core_fear": "该角色最恐惧之事或最脆弱的软肋（50字内）",
    "secret_desire": "深藏心底的最真实自私欲望（50字内）",
    "fatal_weakness": "性格或道德上的致命破绽/死穴（50字内）",
    "monologue_text": "以第一人称【我】书写一段 150~250 字的极具震撼力的午夜独白（剖白其挣扎、贪念与痛苦）"
}}"""

    archive = {
        "core_fear": f"害怕在宗门利益倾轧中沦为弃子，恐惧昔日信任崩塌。",
        "secret_desire": f"渴望踏碎一切规则，将昔日践踏自己尊严之人全部踩在脚下。",
        "fatal_weakness": f"疑心极重，哪怕面对真正善意也习惯性留三分防备后手。",
        "monologue_text": f"「他们都以为我求的是长生大道，可只有我自己知道，每一次闭上眼，我看到的都是断崖下血肉模糊的自己。我不在乎天下苍生如何，我只要活下去，哪怕手段卑劣，我也要爬上最高处，让所有人仰视我！」"
    }

    try:
        import asyncio
        from app.core.llm_helper import call_llm
        llm_res = await asyncio.wait_for(call_llm([{"role": "user", "content": extract_prompt}], temperature=0.3, max_tokens=600), timeout=3.0)
        res_str = llm_res.get("content") if isinstance(llm_res, dict) else str(llm_res)
        start_idx = res_str.find("{")
        end_idx = res_str.rfind("}")
        if start_idx != -1 and end_idx != -1:
            parsed = json.loads(res_str[start_idx:end_idx+1])
            for k in ["core_fear", "secret_desire", "fatal_weakness", "monologue_text"]:
                if k in parsed:
                    archive[k] = parsed[k]
    except Exception as e:
        logger.debug(f"[RoleplaySandbox] 智能抽取独白兜底: {e}")

    return {
        "success": True,
        "novel_id": novel_id,
        "character_name": char_name,
        "session_id": session_id,
        "archive": archive
    }


def save_monologue_to_character(novel_id: str, character_name: str, archive: Dict[str, Any], raw_session_id: str = "") -> bool:
    """
    将提炼出的深层心理档案与内心独白固化回落盘数据库
    """
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        con = sqlite3.connect(DATABASE_PATH)
        cur = con.cursor()
        cur.execute("""
            INSERT INTO character_monologues (novel_id, character_name, core_fear, secret_desire, fatal_weakness, monologue_text, raw_session_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            novel_id,
            character_name,
            archive.get("core_fear", ""),
            archive.get("secret_desire", ""),
            archive.get("fatal_weakness", ""),
            archive.get("monologue_text", ""),
            raw_session_id,
            now_str
        ))

        try:
            nid_val = int(novel_id)
        except Exception:
            nid_val = novel_id

        # 同时追加到 characters 表的 background 中作为长期潜意识沉淀（兼容 stress_state 动态字段）
        ch_cols = [c[1] for c in cur.execute("PRAGMA table_info(characters)").fetchall()]
        cur.execute("SELECT background FROM characters WHERE novel_id=? AND name=? LIMIT 1", (nid_val, character_name))
        row = cur.fetchone()
        if row:
            old_bg = row[0] or ""
            mono_snippet = f"\n\n【心理软肋与深层独白（促膝对谈沉淀）】\n- 核心软肋: {archive.get('core_fear')}\n- 隐秘欲望: {archive.get('secret_desire')}\n- 独白印记: {archive.get('monologue_text')}"
            new_bg = old_bg + mono_snippet
            if "stress_state" in ch_cols:
                cur.execute("UPDATE characters SET background=?, stress_state=? WHERE novel_id=? AND name=?", (new_bg, archive.get("fatal_weakness", ""), nid_val, character_name))
            else:
                cur.execute("UPDATE characters SET background=? WHERE novel_id=? AND name=?", (new_bg, nid_val, character_name))

        con.commit()
        con.close()
        return True
    except Exception as e:
        logger.error(f"[RoleplaySandbox] 保存独白至角色失败: {e}")
        return False
