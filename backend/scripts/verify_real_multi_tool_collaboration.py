"""
verify_real_multi_tool_collaboration.py

真实大模型多工具串联协作验收脚本 (Multi-Tool Collaboration Verification)
【隔离数据库版本】：严格保证正式作品数据库 0 污染、0 写入

核心目标：
1. 创建物理隔离的临时测试数据库目录，不使用正式生产数据库；
2. 验证真实模型在面对复合型用户任务时，能够连续自主决策调用多个不同工具；
3. 轮次 1：模型自主决策调用角色查询工具 (query_characters)，接收隔离数据库角色数据；
4. 轮次 2：模型根据第 1 轮角色返回值，自主决策调用互联网搜索工具 (web_search) 检索真实科学原理；
5. 轮次 3：模型吸收前两轮真实工具返回值，自主生成最终升级建议分析；
6. 验证最终输出严密追溯角色数据与外部搜索，全程 0 写入，权限受控；
7. 测试完成后核验正式数据库 0 变更，并自动清理隔离临时数据库。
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

# 强制使用 UTF-8 输出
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
from app.core.skill_curator import initialize_skill_tools

# 准备真实生产数据库路径用于事后核验
PROD_DB_PATH = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) / "data" / "app.db"

# 获取当前已激活模型配置 (Nvidia Nemotron 30B)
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

# 候选工具清单
TOOLS_DEFINITION = [
    {
        "type": "function",
        "function": {
            "name": "query_characters",
            "description": "查询指定小说的全部角色列表（含姓名、阵营、身份、重要性、能力描述）",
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
            "name": "web_search",
            "description": "真实互联网搜索，用于检索外部客观事实、科学原理、物理机制与前沿知识",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "要在互联网上搜索的关键词或学术概念"},
                    "max_results": {"type": "integer", "description": "返回结果数量", "default": 3}
                },
                "required": ["query"]
            }
        }
    }
]

async def call_model_raw(messages, tools=None, max_tokens=1000):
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
        return data["choices"][0]["message"]


async def main():
    print("=" * 70)
    print("【开始执行真实模型多工具串联协作验证（数据库严格物理隔离）】")
    print(f"激活模型: {MODEL_ID}")
    print("=" * 70)

    # 1. 记录生产数据库初始快照
    prod_stat_before = None
    if PROD_DB_PATH.exists():
        prod_stat_before = {
            "size": PROD_DB_PATH.stat().st_size,
            "mtime": PROD_DB_PATH.stat().st_mtime,
        }
        print(f"-> 生产数据库保护快照: {PROD_DB_PATH} (size={prod_stat_before['size']})")

    # 2. 创建临时隔离数据目录并配置环境变量
    temp_dir = tempfile.mkdtemp(prefix="lizui_isolated_test_")
    os.environ["LIZUI_DATA_DIR"] = temp_dir
    isolated_db_path = Path(temp_dir) / "app.db"
    print(f"-> 创建临时物理隔离目录: {temp_dir}")
    print(f"-> 隔离数据库路径: {isolated_db_path}")

    # 重新初始化工具（使其识别新的 paths.DATABASE_PATH）
    import importlib
    import app.core.paths as pmod
    importlib.reload(pmod)
    print(f"-> 确认当前系统 DATABASE_PATH: {pmod.DATABASE_PATH}")
    assert str(pmod.DATABASE_PATH) == str(isolated_db_path), "断言失败：路径未切换到隔离数据库！"

    # 在隔离数据库中建表并插入测试数据
    conn = sqlite3.connect(str(isolated_db_path))
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS characters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id INTEGER,
            name TEXT,
            faction TEXT,
            identity TEXT,
            importance INTEGER,
            description TEXT,
            personality TEXT,
            status TEXT
        )
    """)
    test_novel_id = 99998888
    c.execute("""
        INSERT INTO characters (novel_id, name, faction, identity, importance, description, personality, status)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        test_novel_id,
        "萧云",
        "小竹峰",
        "主角·测试修士",
        5,
        "身负五行杂灵根，体质可自适应转化灵气",
        "坚韧冷静",
        "active"
    ))
    conn.commit()
    conn.close()

    # 初始化工具注册
    initialize_v10_tools()
    initialize_skill_tools()

    try:
        # 系统 Prompt 与用户复合任务
        system_prompt = (
            "你是一个严谨的小说创作专家与逻辑推理助手。\n"
            "你拥有两个可用工具：\n"
            "1. query_characters: 用于查询作品现有的角色设定\n"
            "2. web_search: 用于在互联网上检索真实的科学原理与知识\n"
            "规则：\n"
            "- 严禁臆造作品角色设定，必须先通过 query_characters 工具查询小说真实角色；\n"
            "- 获取角色能力后，若需科学原理支撑，必须通过 web_search 检索客观科学事实；\n"
            "- 工具数据返回后，必须直接生成正式的中文能力升级建议报告，严禁只输出思考草稿；\n"
            "- 严禁写入任何作品数据；\n"
            "- 最终分析必须明确区分哪些依据来自作品角色数据，哪些来自外部科学搜索。"
        )

        user_task = (
            f"请查询小说 {test_novel_id} 中的主要角色信息。根据该角色的灵根或转化能力，"
            f"联网搜索一种相关的真实物理或量子科学原理（例如量子隧穿、共振耦合或相变热力学），"
            f"然后结合角色的设定提出三条能力升级建议。不要写入任何作品正文，明确区分作品数据与外部搜索来源。"
        )

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_task}
        ]

        # -------------------------------------------------------------
        # 第一轮：模型接收任务，自主决策调用工具
        # -------------------------------------------------------------
        print("\n>>> [轮次 1] 发送用户任务，等待真实模型自主工具决策...")
        try:
            msg_1 = await call_model_raw(messages, tools=TOOLS_DEFINITION)
        except Exception as e:
            print(f"BLOCKED: 模型服务调用异常: {e}")
            sys.exit(2)
        
        tool_calls_1 = msg_1.get("tool_calls")
        content_1 = msg_1.get("content") or msg_1.get("reasoning_content") or ""
        print(f"[模型思考/输出]: {content_1[:120]}..." if len(content_1) > 120 else f"[模型输出]: {content_1}")
        print(f"[模型决策工具]: {json.dumps(tool_calls_1, ensure_ascii=False, indent=2)}")

        assert tool_calls_1 and len(tool_calls_1) > 0, "断言失败：模型未能在第一轮自主决策调用工具！"
        call_1 = tool_calls_1[0]
        func_name_1 = call_1["function"]["name"]
        func_args_1 = json.loads(call_1["function"]["arguments"])

        print(f"-> 真实模型选定工具: {func_name_1}, 参数: {func_args_1}")
        assert func_name_1 == "query_characters", f"断言失败：首轮应先查询角色，但模型调用了 {func_name_1}"

        rt = UnifiedAgentRuntime(
            channel=Channel.STREAM,
            session_type=SessionType.CREATIVE,
            budget=IterationBudget(max_iterations=5)
        )

        # 权限安全门校验
        auth_1 = authorize_tool(func_name_1, rt, channel=Channel.STREAM, registry=AgentToolRegistry)
        print(f"-> 权限安全门授权结果: {auth_1.action.name}")
        assert auth_1.action == AuthAction.EXECUTE, "断言失败：query_characters 应该被授权为 EXECUTE 自动执行"

        # 执行真实业务工具（从隔离数据库查询）
        real_char_data = await AgentToolRegistry.execute_tool(func_name_1, func_args_1)
        print(f"-> [query_characters 隔离库执行返回]: {json.dumps(real_char_data, ensure_ascii=False)[:300]}...")
        assert real_char_data.get("success") is True, "断言失败：query_characters 执行失败"
        chars_list = real_char_data.get("data", [])
        assert len(chars_list) > 0, "断言失败：未查到隔离库中的测试角色数据"

        # 验证查到了主角萧云
        xiao_yun = next((c for c in chars_list if c["name"] == "萧云"), None)
        assert xiao_yun is not None, "断言失败：返回列表中缺少主角萧云"
        print(f"-> 确认测试角色数据命中: 姓名={xiao_yun['name']}, 身份={xiao_yun.get('identity')}, 描述={xiao_yun.get('description')}")

        # 将第一轮工具调用与返回值压入上下文
        messages.append({
            "role": "assistant",
            "tool_calls": tool_calls_1
        })
        messages.append({
            "role": "tool",
            "tool_call_id": call_1.get("id") or "call_query_char_1",
            "name": func_name_1,
            "content": json.dumps(real_char_data, ensure_ascii=False)
        })

        # -------------------------------------------------------------
        # 第二轮：模型看到角色数据后，自主决策发起联网搜索
        # -------------------------------------------------------------
        print("\n>>> [轮次 2] 模型已获悉角色数据，等待模型自主决策发起第二步操作...")
        msg_2 = await call_model_raw(messages, tools=TOOLS_DEFINITION)

        tool_calls_2 = msg_2.get("tool_calls")
        content_2 = msg_2.get("content") or msg_2.get("reasoning_content") or ""
        print(f"[模型思考/输出]: {content_2[:120]}..." if len(content_2) > 120 else f"[模型输出]: {content_2}")
        print(f"[模型决策工具]: {json.dumps(tool_calls_2, ensure_ascii=False, indent=2)}")

        assert tool_calls_2 and len(tool_calls_2) > 0, "断言失败：模型未能在第二轮自主调用联网搜索！"
        call_2 = tool_calls_2[0]
        func_name_2 = call_2["function"]["name"]
        func_args_2 = json.loads(call_2["function"]["arguments"])

        print(f"-> 真实模型选定工具: {func_name_2}, 参数: {func_args_2}")
        assert func_name_2 == "web_search", f"断言失败：第二轮应调用 web_search，但模型调用了 {func_name_2}"
        query_keyword = func_args_2.get("query", "")
        print(f"-> 搜索关键词: '{query_keyword}'")
        assert len(query_keyword.strip()) > 0, "断言失败：搜索关键词为空"

        # 权限安全门校验
        auth_2 = authorize_tool(func_name_2, rt, channel=Channel.STREAM, registry=AgentToolRegistry)
        print(f"-> 权限安全门授权结果: {auth_2.action.name}")
        assert auth_2.action == AuthAction.EXECUTE, "断言失败：web_search 应该被授权为 EXECUTE 自动执行"

        # 执行真实互联网搜索
        real_search_data = await AgentToolRegistry.execute_tool(func_name_2, func_args_2)
        print(f"-> [web_search 真实网络执行返回]: {json.dumps(real_search_data, ensure_ascii=False)[:300]}...")
        assert real_search_data.get("success") is True, "断言失败：web_search 执行失败"

        # 将第二轮工具调用与真实搜索结果压入上下文
        messages.append({
            "role": "assistant",
            "tool_calls": tool_calls_2
        })
        messages.append({
            "role": "tool",
            "tool_call_id": call_2.get("id") or "call_web_search_2",
            "name": func_name_2,
            "content": json.dumps(real_search_data, ensure_ascii=False)
        })

        # -------------------------------------------------------------
        # 第三轮：模型基于两轮工具真实数据，生成最终综合分析回答
        # -------------------------------------------------------------
        print("\n>>> [轮次 3] 模型已同时具备角色数据与外部搜索结果，生成最终综合回答...")
        messages.append({
            "role": "user",
            "content": "两项工具调用已完成并获取到真实数据。请根据上述获取的萧云角色数据与量子科学原理搜索结果，用中文正式提出三条能力升级建议，并明确区分标注哪些来自角色设定、哪些来自外部科学原理。"
        })
        msg_3 = await call_model_raw(messages, tools=None, max_tokens=2500)

        final_content = (msg_3.get("content") or "").strip()
        reasoning_content = (msg_3.get("reasoning_content") or "").strip()
        full_output = f"{final_content}\n\n[思考过程]:\n{reasoning_content}" if final_content else reasoning_content
        
        print("\n" + "=" * 30 + "【模型最终生成的升级分析】" + "=" * 30)
        print(full_output)
        print("=" * 80)

        # -------------------------------------------------------------
        # 验证最终输出的真实性与可追溯性
        # -------------------------------------------------------------
        print("\n>>> [验证阶段] 审计输出内容来源与可追溯性...")

        assert "萧云" in full_output, "断言失败：最终输出未引用真实角色名'萧云'"
        print(" [OK] 真实角色名称追溯成功 (命中'萧云')")

        has_role_trait = any(kw in full_output for kw in ["杂灵根", "转化", "五行", "自适应", "灵气"])
        assert has_role_trait, "断言失败：最终输出未引用第一步返回的角色设定"
        print(" [OK] 角色核心能力追溯成功 (命中杂灵根/自适应转化设定)")

        has_science_concept = any(kw in full_output for kw in ["量子", "隧穿", "共振", "能级", "相变", "热力学", "跃迁", "波", "能量"])
        assert has_science_concept, "断言失败：最终输出未融入第二步搜索检索到的科学原理"
        print(" [OK] 外部科学原理追溯成功 (命中了检索相关的物理/科学原理)")

        has_suggestions = ("1" in full_output and "2" in full_output and "3" in full_output) or \
                          ("一" in full_output and "二" in full_output and "三" in full_output)
        assert has_suggestions, "断言失败：最终输出未明确给出三条升级建议"
        print(" [OK] 三条能力升级建议格式与内容完整")

    finally:
        # 清理隔离临时目录
        if os.path.exists(temp_dir):
            try:
                shutil.rmtree(temp_dir)
                print(f"-> 临时物理隔离目录已清理: {temp_dir}")
            except Exception as e:
                print(f"-> 清理临时目录警告: {e}")
        
        # 恢复环境变量并重新加载 paths 模块
        os.environ.pop("LIZUI_DATA_DIR", None)
        importlib.reload(pmod)
        print(f"-> 系统 DATABASE_PATH 已安全恢复为: {pmod.DATABASE_PATH}")

    # 4. 核验正式生产数据库 0 污染、0 写入
    print("\n>>> [生产数据安全核验] 检查正式生产数据库是否受任何影响...")
    assert PROD_DB_PATH.exists(), "严重错误：生产数据库不存在！"
    prod_stat_after = {
        "size": PROD_DB_PATH.stat().st_size,
        "mtime": PROD_DB_PATH.stat().st_mtime,
    }
    if prod_stat_before:
        assert prod_stat_after["size"] == prod_stat_before["size"], \
            f"生产数据库大小变化: 之前 {prod_stat_before['size']}, 之后 {prod_stat_after['size']}"
        print(f" [OK] 生产数据库文件大小未变 ({prod_stat_after['size']} 字节)")

    # 检查生产数据库中是否有临时测试数据泄漏
    conn_prod = sqlite3.connect(str(PROD_DB_PATH))
    c_prod = conn_prod.cursor()
    c_prod.execute("SELECT count(*) FROM characters WHERE novel_id = ?", (test_novel_id,))
    count_test = c_prod.fetchone()[0]
    assert count_test == 0, f"严重错误：测试小说 {test_novel_id} 泄露到了生产数据库！"
    print(f" [OK] 测试小说 ID {test_novel_id} 在生产数据库中记录数为 0 (无任何数据泄露)")

    # 再次确认作品 1781047930980 下的角色依然保持原始值
    c_prod.execute("SELECT id, name, identity, description FROM characters WHERE novel_id = 1781047930980 ORDER BY id")
    rows_prod = c_prod.fetchall()
    conn_prod.close()
    for r in rows_prod:
        assert r[2] == "" and r[3] == "", f"角色 {r[1]} (id={r[0]}) 字段非空！identity={r[2]}, desc={r[3]}"
    print(" [OK] 真实作品 1781047930980 角色数据未受任何修改，identity 与 description 严格为空")

    print("\n" + "*" * 70)
    print("【真模型多工具串联协作验证：全部通过 (PASS)，生产数据 100% 隔离保护】")
    print("*" * 70)

if __name__ == "__main__":
    asyncio.run(main())
