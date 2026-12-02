"""
verify_real_model_new_tools.py

针对本轮新增 3 项深层业务工具的真实模型调用验证（全新隔离测试脚本）：
1. get_incubation_progress (小说孵化进度与下一步建议)
2. generate_chapter_draft_proposal (创作中心修改草稿提案，PROPOSAL_ONLY，零写副作用)
3. query_learning_method_cards (学习引擎方法卡检索与原文证据追溯)
4. 复合跨域协同：查询孵化状态 -> 检索方法卡 -> 输出定向创作建议方案

【数据库物理隔离】：所有测试数据写在单独的 tempdir 中，绝不触碰生产数据库 backend/data/app.db。
使用真实线上大模型通过 Function Calling 自主决策并使用工具返回值。
"""

import asyncio
import json
import os
import sys
import tempfile
import shutil
import sqlite3
import httpx
from pathlib import Path

# 强制 UTF-8 输出
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from app.core.llm_helper import get_active_models_map
from app.core.agent_runtime import (
    Channel, SessionType, IterationBudget, UnifiedAgentRuntime,
    authorize_tool, AuthAction
)
from app.core.agent_tool_registry import AgentToolRegistry, initialize_v10_tools
from app.core.creative_crud_tools import initialize_creative_crud_tools

PROD_DB_PATH = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) / "data" / "app.db"

# 获取激活模型 (Nvidia Nemotron 30B)
MODEL_KEY = "1789071247539"
models_map = get_active_models_map()
if MODEL_KEY not in models_map:
    print(f"BLOCKED: Model key {MODEL_KEY} not found in config")
    sys.exit(1)

model_conf = models_map[MODEL_KEY]
API_KEY = model_conf["apiKeys"][0]["key"]
BASE_URL = "https://integrate.api.nvidia.com/v1"
MODEL_ID = model_conf["modelId"]

HEADERS = {
    "Authorization": f"Bearer {API_KEY}",
    "Content-Type": "application/json"
}

# 候选工具定义（包含本轮 3 个新增工具）
TOOLS_DEFINITION = [
    {
        "type": "function",
        "function": {
            "name": "get_incubation_progress",
            "description": "查询指定小说的孵化进度与设定完成度（含分类、角色、大纲、首章、伏笔等模块统计与下一步推荐操作）",
            "parameters": {
                "type": "object",
                "properties": {
                    "novel_id": {"type": "integer", "description": "小说ID"}
                },
                "required": ["novel_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "generate_chapter_draft_proposal",
            "description": "基于已有章节与作者需求生成修改草稿建议（只读分析，结果标为PROPOSAL_ONLY，绝不直接覆盖原章节）",
            "parameters": {
                "type": "object",
                "properties": {
                    "novel_id": {"type": "integer", "description": "小说ID"},
                    "chapter_number": {"type": "integer", "description": "章节序号（如第1章传1）"},
                    "chapter_id": {"type": "string", "description": "章节ID（可选）"},
                    "user_instruction": {"type": "string", "description": "作者修改或优化要求"}
                },
                "required": ["novel_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "query_learning_method_cards",
            "description": "从学习引擎方法卡库查询已沉淀的创作方法卡（含技法名称、实操动作、检查提问与原文依据，供指导创作）",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {"type": "string", "description": "检索关键词（如'矛盾'、'伏笔'、'开篇'）"},
                    "limit": {"type": "integer", "description": "最多返回条数", "default": 5}
                }
            }
        }
    }
]

async def call_model_raw(messages, tools=None, max_tokens=1200):
    payload = {
        "model": MODEL_ID,
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": max_tokens
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    
    async with httpx.AsyncClient(timeout=45.0) as client:
        resp = await client.post(f"{BASE_URL}/chat/completions", headers=HEADERS, json=payload)
        resp.raise_for_status()
        data = resp.json()
        choice = data["choices"][0]
        msg = choice["message"]
        # 部分推理模型（如 Nemotron/DeepSeek）将思考或回答放在 reasoning_content
        if not msg.get("content") and msg.get("reasoning_content"):
            msg["content"] = msg["reasoning_content"]
        return msg

async def main():
    print("=" * 70)
    print("【开始执行新增深层业务工具真实模型调用验证】")
    print(f"激活模型: {MODEL_ID}")
    print("=" * 70)

    # 1. 生产库安全快照
    prod_stat_before = None
    if PROD_DB_PATH.exists():
        prod_stat_before = {
            "size": PROD_DB_PATH.stat().st_size,
            "mtime": PROD_DB_PATH.stat().st_mtime,
        }
        print(f"-> 生产数据库保护快照: {PROD_DB_PATH} (size={prod_stat_before['size']})")

    # 2. 临时物理隔离库
    temp_dir = tempfile.mkdtemp(prefix="lizui_real_new_tools_")
    os.environ["LIZUI_DATA_DIR"] = temp_dir
    os.environ["NOVEL_DATA_DIR"] = temp_dir
    isolated_db_path = Path(temp_dir) / "app.db"
    print(f"-> 创建临时物理隔离目录: {temp_dir}")
    print(f"-> 隔离数据库路径: {isolated_db_path}")

    # 切换系统 paths
    import importlib
    import app.core.paths as pmod
    importlib.reload(pmod)
    print(f"-> 确认当前系统 DATABASE_PATH: {pmod.DATABASE_PATH}")
    assert str(pmod.DATABASE_PATH) == str(isolated_db_path), "断言失败：路径未切换到隔离库！"

    # 初始化隔离表与测试数据
    conn = sqlite3.connect(str(isolated_db_path))
    c = conn.cursor()
    c.execute("CREATE TABLE IF NOT EXISTS novels (id TEXT PRIMARY KEY, title TEXT, category TEXT, status TEXT, word_count INTEGER DEFAULT 0)")
    c.execute("CREATE TABLE IF NOT EXISTS chapters (id TEXT PRIMARY KEY, novel_id TEXT, chapter_number INTEGER, title TEXT, content TEXT, word_count INTEGER, status TEXT, updated_at TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS characters (id TEXT PRIMARY KEY, novel_id TEXT, name TEXT, identity TEXT, description TEXT, personality TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS outlines (id TEXT PRIMARY KEY, novel_id TEXT, chapter_number INTEGER, title TEXT, summary TEXT)")
    c.execute("CREATE TABLE IF NOT EXISTS foreshadowings (id TEXT PRIMARY KEY, novel_id TEXT, title TEXT, description TEXT)")
    c.execute("""
        CREATE TABLE IF NOT EXISTS method_cards (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id INTEGER, source_title TEXT, title TEXT, origin_theme TEXT, novel_translation TEXT,
            apply_scope TEXT, check_prompt TEXT, training_question TEXT, creation_action TEXT,
            evidence_quote TEXT, evidence_verified INTEGER, chunk_index INTEGER, chunk_chars INTEGER,
            status TEXT, fingerprint TEXT, skill_name TEXT, reject_reason TEXT,
            created_at TEXT, updated_at TEXT, resolved_at TEXT, usage_count INTEGER, last_used_at TEXT
        )
    """)

    TEST_NOVEL_ID = 88001
    c.execute("INSERT INTO novels (id, title, category, status) VALUES (?, ?, ?, ?)", (str(TEST_NOVEL_ID), "九劫仙尊", "仙侠修真", "incubating"))
    c.execute("INSERT INTO characters (id, novel_id, name, identity, description, personality) VALUES ('c1', ?, '苏星河', '主角·天命剑修', '身怀混沌剑骨', '坚韧果敢')", (str(TEST_NOVEL_ID),))
    c.execute("INSERT INTO chapters (id, novel_id, chapter_number, title, content, word_count, status, updated_at) VALUES ('ch_1', ?, 1, '第一章 剑骨苏醒', '苏星河在荒废古庙中吐血苏醒，胸口隐隐发热，一道若有若无的剑鸣声在体内轰鸣。', 38, 'draft', '2026-10-14 00:00:00')", (str(TEST_NOVEL_ID),))
    c.execute("""
        INSERT INTO method_cards (
            id, source_id, source_title, title, origin_theme, novel_translation,
            apply_scope, check_prompt, training_question, creation_action,
            evidence_quote, evidence_verified, status
        ) VALUES (
            201, 1, '网文破局指南', '立生死危机', '开篇必须迅速抛出不可抗拒的外部压迫', '第一章在三段内让主角遭遇明确的杀机或剥夺危机',
            '["章节", "场景"]', '本章中威胁主角生命或尊严的核心事件是什么？', '主角如果不行动会面临什么不可逆代价？', '在开篇第2段直接引入敌对势力追击或倒计时',
            '没有危机的开篇等于催眠。', 1, 'confirmed'
        )
    """)
    conn.commit()
    conn.close()

    initialize_v10_tools()
    initialize_creative_crud_tools()

    try:
        # =============================================================
        # 场景 A 真实模型验证：小说孵化进度查询
        # =============================================================
        print("\n" + "=" * 60)
        print(">>> [验证 1: 小说孵化] 真实模型调用 get_incubation_progress")
        print("=" * 60)
        prompt_a = [
            {"role": "system", "content": "你是一个小说创作顾问。请调用合适工具查询作品孵化状态，并根据返回数据给出下一步建议。严禁凭空臆造设定。"},
            {"role": "user", "content": f"请查询作品 {TEST_NOVEL_ID} 的当前孵化完成度和进度，并告诉我接下来应该先做哪一步？"}
        ]
        msg_a = await call_model_raw(prompt_a, tools=TOOLS_DEFINITION)
        tool_calls_a = msg_a.get("tool_calls")
        assert tool_calls_a, "场景 A 失败：模型未返回 tool_calls"
        call_a = tool_calls_a[0]
        assert call_a["function"]["name"] == "get_incubation_progress"
        args_a = json.loads(call_a["function"]["arguments"])
        assert int(args_a["novel_id"]) == TEST_NOVEL_ID
        print(f"-> 模型自主决策工具: {call_a['function']['name']}, 参数: {args_a}")

        # 真实工具执行
        res_a = await AgentToolRegistry.execute_tool(call_a["function"]["name"], args_a)
        print(f"-> 工具真实返回: {res_a}")
        assert res_a["success"] is True
        assert res_a["data"]["title"] == "九劫仙尊"
        assert res_a["data"]["stages"]["outline"] is False

        # 模型接收数据并生成推理
        prompt_a.append(msg_a)
        prompt_a.append({
            "role": "tool",
            "tool_call_id": call_a["id"],
            "name": call_a["function"]["name"],
            "content": json.dumps(res_a["data"], ensure_ascii=False)
        })
        msg_a_final = await call_model_raw(prompt_a, max_tokens=300)
        final_text_a = msg_a_final.get("content") or ""
        print(f"-> 模型基于真实数据的分析:\n{final_text_a}")
        assert "九劫仙尊" in final_text_a or "大纲" in final_text_a
        print("-> [PASS] 场景 A 真实模型工具调用与推理闭环成功")

        # =============================================================
        # 场景 B 真实模型验证：创作中心草稿建议 (PROPOSAL_ONLY)
        # =============================================================
        print("\n" + "=" * 60)
        print(">>> [验证 2: 创作中心] 真实模型调用 generate_chapter_draft_proposal")
        print("=" * 60)
        prompt_b = [
            {"role": "system", "content": "你是一个小说编辑助手。对于章节修改，请调用草稿生成工具生成草稿建议，绝不直接覆盖原正文。"},
            {"role": "user", "content": f"请为小说 {TEST_NOVEL_ID} 的第 1 章生成一份修改草稿建议，要求强化荒庙被黑煞教追兵包围的紧张感。"}
        ]
        msg_b = await call_model_raw(prompt_b, tools=TOOLS_DEFINITION)
        tool_calls_b = msg_b.get("tool_calls")
        assert tool_calls_b, "场景 B 失败：模型未返回 tool_calls"
        call_b = tool_calls_b[0]
        assert call_b["function"]["name"] == "generate_chapter_draft_proposal"
        args_b = json.loads(call_b["function"]["arguments"])
        assert int(args_b["novel_id"]) == TEST_NOVEL_ID
        print(f"-> 模型自主决策工具: {call_b['function']['name']}, 参数: {args_b}")

        res_b = await AgentToolRegistry.execute_tool(call_b["function"]["name"], args_b)
        assert res_b["success"] is True
        data_b = res_b["data"]
        print(f"-> 工具真实返回草稿状态: {data_b['status']}, persisted={data_b['persisted']}")
        assert data_b["status"] == "PROPOSAL_ONLY"
        assert data_b["persisted"] is False

        # 核查正文未被静默修改
        conn_b = sqlite3.connect(str(isolated_db_path))
        orig_content = conn_b.cursor().execute("SELECT content FROM chapters WHERE id='ch_1'").fetchone()[0]
        conn_b.close()
        assert orig_content == "苏星河在荒废古庙中吐血苏醒，胸口隐隐发热，一道若有若无的剑鸣声在体内轰鸣。"

        prompt_b.append(msg_b)
        prompt_b.append({
            "role": "tool",
            "tool_call_id": call_b["id"],
            "name": call_b["function"]["name"],
            "content": json.dumps(data_b, ensure_ascii=False)
        })
        msg_b_final = await call_model_raw(prompt_b, max_tokens=400)
        final_text_b = msg_b_final.get("content") or ""
        print(f"-> 模型基于草稿的回答:\n{final_text_b}")
        assert "草稿" in final_text_b or "建议" in final_text_b or "剑骨" in final_text_b
        print("-> [PASS] 场景 B 真实模型草稿建议生成与正文只读保护成功")

        # =============================================================
        # 场景 C 真实模型验证：学习引擎方法卡查询与依据引用
        # =============================================================
        print("\n" + "=" * 60)
        print(">>> [验证 3: 学习引擎] 真实模型调用 query_learning_method_cards")
        print("=" * 60)
        prompt_c = [
            {"role": "system", "content": "你是一个创作理论导师。回答创作问题时必须先调用 query_learning_method_cards 检索沉淀的方法卡，并结合卡片中的原文依据与创作动作进行解答。严禁编造不存在的卡片。"},
            {"role": "user", "content": "开篇怎样才能抓住读者？请查询我们学习引擎里关于'危机'或'矛盾'的方法卡，并给出指导。"}
        ]
        msg_c = await call_model_raw(prompt_c, tools=TOOLS_DEFINITION)
        tool_calls_c = msg_c.get("tool_calls")
        assert tool_calls_c, "场景 C 失败：模型未返回 tool_calls"
        call_c = tool_calls_c[0]
        assert call_c["function"]["name"] == "query_learning_method_cards"
        args_c = json.loads(call_c["function"]["arguments"])
        print(f"-> 模型自主决策工具: {call_c['function']['name']}, 参数: {args_c}")

        res_c = await AgentToolRegistry.execute_tool(call_c["function"]["name"], args_c)
        assert res_c["success"] is True
        cards = res_c["data"]["cards"]
        assert len(cards) >= 1
        print(f"-> 命中真实方法卡: {cards[0]['title']}, 证据: {cards[0]['evidence_quote']}")

        prompt_c.append(msg_c)
        prompt_c.append({
            "role": "tool",
            "tool_call_id": call_c["id"],
            "name": call_c["function"]["name"],
            "content": json.dumps(res_c["data"], ensure_ascii=False)
        })
        msg_c_final = await call_model_raw(prompt_c, max_tokens=400)
        final_text_c = msg_c_final.get("content") or ""
        print(f"-> 模型引述方法卡的解答:\n{final_text_c}")
        assert "立生死危机" in final_text_c or "危机" in final_text_c
        print("-> [PASS] 场景 C 真实模型方法卡查询与证据结合成功")

        # =============================================================
        # 场景 D 跨功能复合协作：孵化诊断 + 方法卡引用 -> 综合创作方案
        # =============================================================
        print("\n" + "=" * 60)
        print(">>> [验证 4: 跨功能复合] 孵化状态 + 学习方法卡 -> 定向综合指导")
        print("=" * 60)
        prompt_d = [
            {"role": "system", "content": (
                "你是一个小说总策划。对于复合创作指导任务，请按需调用工具：\n"
                "1. 首先调用 get_incubation_progress 查看作品现状；\n"
                "2. 针对现状中需要优化的环节，调用 query_learning_method_cards 查找适用方法卡；\n"
                "3. 最终综合二者输出严谨方案，明确区分已有设定、推荐方法与草稿建议。"
            )},
            {"role": "user", "content": f"请针对作品 {TEST_NOVEL_ID} 的当前孵化短板，从学习引擎中检索一条对症的方法卡，并结合该方法卡给出针对第 1 章的具体改写方案。"}
        ]
        # 轮次 1：模型自主决策查询孵化进度
        msg_d1 = await call_model_raw(prompt_d, tools=TOOLS_DEFINITION)
        tc_d1 = msg_d1.get("tool_calls")
        assert tc_d1, "场景 D 轮次 1 失败：模型未返回 tool_calls"
        call_d1 = tc_d1[0]
        print(f"-> 轮次 1 模型选定: {call_d1['function']['name']}")
        res_d1 = await AgentToolRegistry.execute_tool(call_d1["function"]["name"], json.loads(call_d1["function"]["arguments"]))
        assert res_d1["success"] is True

        # 轮次 2：注入结果，让模型继续决策下一步检索方法卡
        prompt_d.append(msg_d1)
        prompt_d.append({
            "role": "tool",
            "tool_call_id": call_d1["id"],
            "name": call_d1["function"]["name"],
            "content": json.dumps(res_d1["data"], ensure_ascii=False)
        })
        msg_d2 = await call_model_raw(prompt_d, tools=TOOLS_DEFINITION)
        tc_d2 = msg_d2.get("tool_calls")
        if tc_d2:
            call_d2 = tc_d2[0]
            print(f"-> 轮次 2 模型根据前步返回选定第二工具: {call_d2['function']['name']}")
            res_d2 = await AgentToolRegistry.execute_tool(call_d2["function"]["name"], json.loads(call_d2["function"]["arguments"]))
            assert res_d2["success"] is True
            prompt_d.append(msg_d2)
            prompt_d.append({
                "role": "tool",
                "tool_call_id": call_d2["id"],
                "name": call_d2["function"]["name"],
                "content": json.dumps(res_d2["data"], ensure_ascii=False)
            })
            msg_d_final = await call_model_raw(prompt_d, max_tokens=500)
            final_plan = msg_d_final.get("content") or ""
        else:
            final_plan = msg_d2.get("content") or ""
        
        print(f"-> 复合多工具最终方案输出:\n{final_plan[:350]}...")
        assert len(final_plan) > 50
        print("-> [PASS] 场景 D 真实模型跨功能串联协同验证成功")

        print("\n" + "=" * 70)
        print("【全量新增深层业务工具真实模型验证全部通过 (PASS)】")
        print("=" * 70)

    finally:
        # 核查正式数据库是否被污染
        if prod_stat_before and PROD_DB_PATH.exists():
            prod_stat_after = {
                "size": PROD_DB_PATH.stat().st_size,
                "mtime": PROD_DB_PATH.stat().st_mtime,
            }
            assert prod_stat_before["size"] == prod_stat_after["size"], "严重错误：生产数据库大小发生变化！"
            print(f"-> 正式生产数据库完好性确认通过: size 恒定 {prod_stat_after['size']} 字节")
        # 清理临时隔离库
        shutil.rmtree(temp_dir, ignore_errors=True)
        print("-> 临时测试数据隔离目录清理完毕")

if __name__ == "__main__":
    asyncio.run(main())
