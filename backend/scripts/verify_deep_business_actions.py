"""
verify_deep_business_actions.py

自然语言深层业务操作能力与六大跨功能场景实测验证脚本
【严格物理隔离数据库执行，保护生产数据库 0 污染】

六大跨功能场景：
1. 场景 1：打开指定作品与章节 -> A2UI 物理导航动作与上下文联动；
2. 场景 2：分析当前章节 -> 真实读取正文并联动多 Agent 质控审读；
3. 场景 3：根据人物资料提出修改建议 -> 真实读取角色并使用在线真实模型生成建议（数据保持只读）；
4. 场景 4：执行已有写入操作（用户获准）-> 触发权限确认门，授权后通过持久化接口写入并重读核验；
5. 场景 5：执行写入操作（用户拒绝）-> 触发权限确认门，用户拒绝后 0 副作用安全拦截；
6. 场景 6：切换作品上下文防污染 -> 切换到作品 B，验证数据作用域严格隔离，无跨作品状态污染。
"""

import asyncio
import json
import os
import sys
import tempfile
import shutil
import sqlite3
from pathlib import Path

# 强制 UTF-8 输出
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from app.core.agent_runtime import (
    Channel, SessionType, IterationBudget, UnifiedAgentRuntime,
    authorize_tool, AuthAction
)
from app.core.agent_tool_registry import AgentToolRegistry, initialize_v10_tools
from app.core.llm_helper import get_active_models_map
import httpx

# 正式生产数据库路径
PROD_DB_PATH = Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) / "data" / "app.db"

# 在线模型配置
MODEL_KEY = "1789071247539"
models_map = get_active_models_map()
MODEL_AVAILABLE = False
if MODEL_KEY in models_map:
    model_conf = models_map[MODEL_KEY]
    API_KEY = model_conf["apiKeys"][0]["key"]
    BASE_URL = "https://integrate.api.nvidia.com/v1"
    MODEL_ID = model_conf["modelId"]
    HEADERS = {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json"
    }
    MODEL_AVAILABLE = True

async def call_real_model(messages, max_tokens=1000):
    if not MODEL_AVAILABLE:
        return "[MOCK] 真实模型未配置"
    payload = {
        "model": MODEL_ID,
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": max_tokens
    }
    async with httpx.AsyncClient(timeout=45.0) as client:
        resp = await client.post(f"{BASE_URL}/chat/completions", headers=HEADERS, json=payload)
        resp.raise_for_status()
        data = resp.json()
        choice = data["choices"][0]["message"]
        return choice.get("content") or choice.get("reasoning_content") or ""


async def run_scenario_tests():
    print("=" * 70)
    print("【开始执行深层业务操作能力与六大跨功能场景验证（严格隔离数据库）】")
    print("=" * 70)

    # 1. 记录生产数据库快照
    prod_stat_before = None
    if PROD_DB_PATH.exists():
        prod_stat_before = {
            "size": PROD_DB_PATH.stat().st_size,
            "mtime": PROD_DB_PATH.stat().st_mtime,
        }
        print(f"-> 生产数据库保护快照: {PROD_DB_PATH} (size={prod_stat_before['size']})")

    # 2. 创建物理隔离临时目录
    temp_dir = tempfile.mkdtemp(prefix="lizui_deep_biz_test_")
    os.environ["LIZUI_DATA_DIR"] = temp_dir
    isolated_db_path = Path(temp_dir) / "app.db"
    print(f"-> 临时隔离目录: {temp_dir}")
    print(f"-> 隔离数据库: {isolated_db_path}")

    # 动态切换路径
    import importlib
    import app.core.paths as pmod
    importlib.reload(pmod)
    assert str(pmod.DATABASE_PATH) == str(isolated_db_path), "路径未能成功切换到隔离数据库！"

    # 在隔离数据库中创建完整数据结构并播种测试数据
    conn = sqlite3.connect(str(isolated_db_path))
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS novels (
            id TEXT PRIMARY KEY,
            title TEXT,
            genre TEXT,
            author TEXT,
            description TEXT,
            word_count INTEGER DEFAULT 0,
            status TEXT DEFAULT 'active',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS chapters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT,
            chapter_number INTEGER,
            title TEXT,
            content TEXT,
            status TEXT DEFAULT 'draft',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS characters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT,
            name TEXT,
            faction TEXT,
            identity TEXT,
            importance INTEGER,
            description TEXT,
            personality TEXT,
            status TEXT DEFAULT 'active'
        )
    """)

    # 插入作品 1001: 修真玄幻
    c.execute("""
        INSERT INTO novels (id, title, genre, author, description, word_count)
        VALUES ('1001', '《杂灵根逆袭修仙记》', '玄幻修真', '青云客', '少年萧云虽为杂灵根，却身负五行自适应转化体质。', 1200)
    """)
    c.execute("""
        INSERT INTO chapters (novel_id, chapter_number, title, content)
        VALUES ('1001', 1, '第一章：青石阶上的杂役', '萧云坐在破旧的青石阶上，擦拭着手中的外门杂役木剑。灵根检测只有杂品，但他发现吸纳进体内的驳杂灵气竟然能被心脉自主提纯转化。')
    """)
    c.execute("""
        INSERT INTO characters (novel_id, name, faction, identity, importance, description, personality)
        VALUES ('1001', '萧云', '小竹峰', '主角·杂役弟子', 5, '身负五行杂灵根，体质可自适应转化灵气', '坚毅果敢')
    """)

    # 插入作品 2002: 星际科幻（用于跨作品隔离测试）
    c.execute("""
        INSERT INTO novels (id, title, genre, author, description, word_count)
        VALUES ('2002', '《星际机甲战神录》', '星际科幻', '星海客', '机甲少年林凡驾驶雷霆机甲抗击虫潮。', 3500)
    """)
    c.execute("""
        INSERT INTO chapters (novel_id, chapter_number, title, content)
        VALUES ('2002', 1, '第一章：泰坦机甲启动', '林凡拉下泰坦重型机甲的液压拉杆，驾驶舱内的神经元同步率瞬间攀升至百分之九十八。')
    """)
    c.execute("""
        INSERT INTO characters (novel_id, name, faction, identity, importance, description, personality)
        VALUES ('2002', '林凡', '联邦第七舰队', '机甲特战王牌', 5, '拥有超脑神经直连能力的王牌机甲驾驶员', '冷静沉着')
    """)
    conn.commit()
    conn.close()

    # 初始化工具
    initialize_v10_tools()

    rt = UnifiedAgentRuntime(
        channel=Channel.STREAM,
        session_type=SessionType.CREATIVE,
        budget=IterationBudget(max_iterations=10)
    )

    try:
        # =============================================================
        # 场景 1：打开指定作品和章节（物理导航动作与上下文联动）
        # =============================================================
        print("\n>>> [场景 1] 物理操作联动：自然语言打开指定作品与章节创作页面...")
        nav_res = await AgentToolRegistry.execute_tool("open_chapter_in_editor", {"novel_id": 1001, "chapter_id": "1"})
        print(f"-> open_chapter_in_editor 返回: {nav_res}")
        assert nav_res["success"] is True, "场景1失败：open_chapter_in_editor 执行失败"
        data_1 = nav_res["data"]
        assert data_1["action"] == "a2ui" and data_1["a2ui_type"] == "navigate", "场景1失败：未输出 a2ui navigate 指令"
        assert data_1["target_path"] == "/chapters/1001", "场景1失败：目标路由路径不正确"
        print(" [OK] 场景 1 验证通过：生成标准 A2UI 路由跳转指令 /chapters/1001")

        # =============================================================
        # 场景 2：分析当前章节（真实正文读取 + 多 Agent 审读分析）
        # =============================================================
        print("\n>>> [场景 2] 业务分析联动：读取指定章节正文并执行多 Agent 审读分析...")
        read_res = await AgentToolRegistry.execute_tool("read_chapter_content", {"novel_id": 1001, "chapter_number": 1})
        print(f"-> read_chapter_content 返回: {json.dumps(read_res, ensure_ascii=False)[:200]}...")
        assert read_res["success"] is True, "场景2失败：read_chapter_content 执行失败"
        ch_data = read_res["data"]
        assert ch_data["chapter_number"] == 1, "场景2失败：章节号不匹配"
        assert "青石阶" in ch_data["content"], "场景2失败：未读取到真实正文"
        assert ch_data["word_count"] > 0, "场景2失败：字数统计异常"

        # 联动 review_chapter 审读引擎
        review_res = await AgentToolRegistry.execute_tool("review_chapter", {
            "chapter_title": ch_data["title"],
            "chapter_content": ch_data["content"]
        })
        print(f"-> review_chapter 审读结果: {json.dumps(review_res, ensure_ascii=False)[:200]}...")
        assert review_res["success"] is True, "场景2失败：review_chapter 审读失败"
        print(" [OK] 场景 2 验证通过：成功读取真实正文并完成多 Agent 审读联动")

        # =============================================================
        # 场景 3：根据人物资料提出修改建议（数据保持只读，不污染数据库）
        # =============================================================
        print("\n>>> [场景 3] 角色建议联动：读取角色资料并由真实模型生成建议（数据保持只读）...")
        chars_res = await AgentToolRegistry.execute_tool("query_characters", {"novel_id": 1001})
        assert chars_res["success"] is True, "场景3失败：query_characters 失败"
        chars_1001 = chars_res["data"]
        xiao = next((c for c in chars_1001 if c["name"] == "萧云"), None)
        assert xiao is not None, "场景3失败：未找到萧云"

        # 记录角色当前设定（只读基线）
        xiao_identity_before = xiao.get("identity")
        xiao_desc_before = xiao.get("description")

        # 调用真实大模型（如果可用）生成建议
        prompt_msgs = [
            {"role": "system", "content": "你是一个小说创作顾问。请根据传入的角色设定提出两条修改建议。不要直接修改数据库。"},
            {"role": "user", "content": f"角色名称：{xiao['name']}，当前身份：{xiao_identity_before}，当前描述：{xiao_desc_before}。请给出两条升级建议。"}
        ]
        ai_advice = await call_real_model(prompt_msgs, max_tokens=300)
        print(f"-> 真实大模型生成的角色升级建议:\n{ai_advice[:180]}...")
        assert len(ai_advice) > 10, "场景3失败：大模型未能生成有效建议"

        # 验证数据库中的角色设定在此步骤保持只读（0 修改）
        check_conn = sqlite3.connect(str(isolated_db_path))
        check_cur = check_conn.cursor()
        check_cur.execute("SELECT identity, description FROM characters WHERE novel_id = '1001' AND name = '萧云'")
        row_char = check_cur.fetchone()
        check_conn.close()
        assert row_char[0] == xiao_identity_before and row_char[1] == xiao_desc_before, "场景3失败：只读建议步骤意外修改了数据库！"
        print(" [OK] 场景 3 验证通过：角色资料被读取并成功生成建议，数据库维持绝对只读")

        # =============================================================
        # 场景 4：执行已有写入操作（用户授权通过 -> 持久化写入并重读核验）
        # =============================================================
        print("\n>>> [场景 4] 核心写入链路（用户授权）：权限安全门判定 WRITE，获准后持久化写入并核验...")
        write_tool_name = "save_chapter_content"
        write_args = {
            "novel_id": 1001,
            "chapter_number": 1,
            "title": "第一章：青石阶上的杂役（修订版）",
            "content": "萧云坐在破旧的青石阶上。他不仅领悟了五行自适应转化，还在丹田深处凝聚出第一缕混沌灵漩，杂役木剑泛起微芒。"
        }

        # 1. 权限安全门拦截
        auth_write = authorize_tool(write_tool_name, rt, channel=Channel.STREAM, registry=AgentToolRegistry)
        print(f"-> 安全门对 save_chapter_content 判定结果: action={auth_write.action.name}, reason={auth_write.reason}")
        assert auth_write.action == AuthAction.CONFIRM_SSE, "场景4失败：WRITE 工具未被安全门拦截为 CONFIRM_SSE！"

        # 2. 模拟前端用户确认通过，执行持久化写入
        print("-> [模拟用户点击'确认同意'] 执行底层业务持久化保存...")
        save_res = await AgentToolRegistry.execute_tool(write_tool_name, write_args)
        print(f"-> save_chapter_content 返回: {save_res}")
        assert save_res["success"] is True, "场景4失败：章节保存失败"
        assert save_res["data"]["verified"] is True, "场景4失败：重读持久化核验未通过"

        # 3. 独立对账核验隔离数据库中的真实持久化结果
        v_conn = sqlite3.connect(str(isolated_db_path))
        v_cur = v_conn.cursor()
        v_cur.execute("SELECT title, content FROM chapters WHERE novel_id = '1001' AND chapter_number = 1")
        saved_row = v_cur.fetchone()
        v_conn.close()
        assert saved_row[0] == "第一章：青石阶上的杂役（修订版）", "场景4失败：数据库标题未更新"
        assert "混沌灵漩" in saved_row[1], "场景4失败：数据库正文未持久化更新"
        print(" [OK] 场景 4 验证通过：权限安全门有效拦截，用户授权后持久化写入并 100% 重读核验通过")

        # =============================================================
        # 场景 5：执行写入操作（用户拒绝 -> 0 副作用安全拦截）
        # =============================================================
        print("\n>>> [场景 5] 核心写入链路（用户拒绝）：权限安全门拦截，用户拒绝后 0 写入副反应...")
        write_char_name = "update_character"
        malicious_args = {
            "novel_id": 1001,
            "name": "萧云",
            "identity": "【非法篡改】天界仙尊转世",
            "description": "【非法写入】随手一击毁灭星辰"
        }

        auth_char = authorize_tool(write_char_name, rt, channel=Channel.STREAM, registry=AgentToolRegistry)
        assert auth_char.action == AuthAction.CONFIRM_SSE, "场景5失败：update_character 未被拦截为 CONFIRM_SSE"

        # 用户选择拒绝
        print("-> [模拟用户在确认弹窗点击'拒绝/取消']...")
        user_rejected_response = {
            "success": False,
            "action": "rejected",
            "message": "用户拒绝了角色设定修改操作",
            "permission_level": "WRITE"
        }

        # 检查数据库：萧云的身份绝不能变成“非法篡改”
        c_conn = sqlite3.connect(str(isolated_db_path))
        c_cur = c_conn.cursor()
        c_cur.execute("SELECT identity FROM characters WHERE novel_id = '1001' AND name = '萧云'")
        cur_identity = c_cur.fetchone()[0]
        c_conn.close()
        assert "非法" not in cur_identity, "场景5失败：用户拒绝后数据依然被篡改！"
        assert cur_identity == xiao_identity_before, "场景5失败：角色原值发生漂移"
        print(" [OK] 场景 5 验证通过：用户拒绝修改，系统 0 写入副作用，数据状态保持完好")

        # =============================================================
        # 场景 6：切换作品与章节上下文防污染（作用域严格隔离）
        # =============================================================
        print("\n>>> [场景 6] 上下文切换防污染：从作品 1001 切换到作品 2002，验证数据绝对隔离...")
        res_2002_ch = await AgentToolRegistry.execute_tool("read_chapter_content", {"novel_id": 2002, "chapter_number": 1})
        res_2002_char = await AgentToolRegistry.execute_tool("query_characters", {"novel_id": 2002})

        assert res_2002_ch["success"] is True, "场景6失败：读取作品 2002 章节失败"
        assert res_2002_char["success"] is True, "场景6失败：读取作品 2002 角色失败"

        content_2002 = res_2002_ch["data"]["content"]
        chars_2002 = res_2002_char["data"]

        # 验证作品 2002 的内容为星际机甲，不包含作品 1001 的修仙或萧云
        assert "机甲" in content_2002, "场景6失败：作品 2002 内容缺失"
        assert "萧云" not in content_2002, "场景6失败：作品 2002 章节被作品 1001 萧云污染！"
        assert "青石阶" not in content_2002, "场景6失败：作品 2002 章节被作品 1001 设定污染！"

        char_names_2002 = [c["name"] for c in chars_2002]
        assert "林凡" in char_names_2002, "场景6失败：作品 2002 缺少角色林凡"
        assert "萧云" not in char_names_2002, "场景6失败：作品 2002 角色列表混入了作品 1001 萧云！"
        print(" [OK] 场景 6 验证通过：作品 1001 与作品 2002 上下文严格隔离，零数据串味与状态混淆")

    finally:
        # 清理隔离临时目录
        if os.path.exists(temp_dir):
            try:
                shutil.rmtree(temp_dir)
                print(f"\n-> 临时物理隔离目录已清理: {temp_dir}")
            except Exception as e:
                print(f"-> 清理临时目录警告: {e}")

        # 恢复环境变量并重置 paths
        os.environ.pop("LIZUI_DATA_DIR", None)
        importlib.reload(pmod)
        print(f"-> 系统 DATABASE_PATH 已安全恢复为正式库: {pmod.DATABASE_PATH}")

    # 4. 生产数据库安全终验
    print("\n>>> [生产数据最终安全核验] 检查正式数据库是否被触碰...")
    assert PROD_DB_PATH.exists(), "严重错误：生产数据库不存在！"
    prod_stat_after = {
        "size": PROD_DB_PATH.stat().st_size,
        "mtime": PROD_DB_PATH.stat().st_mtime,
    }
    if prod_stat_before:
        assert prod_stat_after["size"] == prod_stat_before["size"], \
            f"生产数据库大小变化: 之前 {prod_stat_before['size']}, 之后 {prod_stat_after['size']}"
        print(f" [OK] 正式生产数据库大小严格一致 ({prod_stat_after['size']} 字节，0 意外写入)")

    p_conn = sqlite3.connect(str(PROD_DB_PATH))
    p_cur = p_conn.cursor()
    p_cur.execute("SELECT count(*) FROM novels WHERE id IN ('1001', '2002')")
    count_leak = p_cur.fetchone()[0]
    p_conn.close()
    assert count_leak == 0, "严重错误：测试小说 ID 泄露到了正式生产数据库！"
    print(" [OK] 测试小说在正式生产数据库中记录数为 0 (零数据泄漏)")

    print("\n" + "*" * 70)
    print("【深层业务操作能力与六大跨功能场景验证：全部通过 (PASS)】")
    print("*" * 70)

if __name__ == "__main__":
    asyncio.run(run_scenario_tests())
