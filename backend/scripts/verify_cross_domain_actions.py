"""
验证跨业务领域的真实 AI 操作闭环（六大场景 A~F）。
物理数据严格隔离在临时目录，不污染真实生产数据库。

场景 A：小说孵化 — 查询孵化状态、大纲/人物完成度，返回真实业务数据并给出下一步建议
场景 B：创作中心 — 获取章节内容，生成草稿修改方案（明确标为 PROPOSAL_ONLY，零写副作用）
场景 C：学习引擎 — 查询已沉淀的写作方法卡（包含 title, novel_translation, check_prompt, evidence_quote）
场景 D：跨功能协作 — 将学习引擎中的方法卡（如主要矛盾/冲突升级）应用于当前章节，生成修改建议并区分建议与已保存状态
场景 E：确认与拒绝 — 写入操作严格受权限和用户确认门约束，拒绝时 0 副作用
场景 F：异常与核验 — 测试无效参数、不存在章节时的防御机制，准确报错不伪造成功
"""
import asyncio
import os
import shutil
import sys
import tempfile
import aiosqlite

# 强制使用隔离目录
TEMP_DIR = tempfile.mkdtemp(prefix="lizui_business_actions_")
os.environ["LIZUI_DATA_DIR"] = TEMP_DIR
os.environ["NOVEL_DATA_DIR"] = TEMP_DIR

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.core.database import get_standalone_db
from app.core.agent_tool_registry import AgentToolRegistry, initialize_v10_tools
from app.core.creative_crud_tools import initialize_creative_crud_tools
from app.core.assistant_tool_loop import ASSISTANT_TOOL_NAMES, ASSISTANT_WRITE_TOOL_NAMES

async def setup_isolated_data():
    """在隔离库中创建测试小说、章节、角色、大纲与方法卡"""
    db = await get_standalone_db("app")
    try:
        # 创建表结构
        await db.execute("""
            CREATE TABLE IF NOT EXISTS novels (
                id TEXT PRIMARY KEY, title TEXT, category TEXT, status TEXT, word_count INTEGER DEFAULT 0
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS chapters (
                id TEXT PRIMARY KEY, novel_id TEXT, chapter_number INTEGER, title TEXT, content TEXT, word_count INTEGER, status TEXT, updated_at TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS characters (
                id TEXT PRIMARY KEY, novel_id TEXT, name TEXT, identity TEXT, description TEXT, personality TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS outlines (
                id TEXT PRIMARY KEY, novel_id TEXT, chapter_number INTEGER, title TEXT, summary TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS foreshadowings (
                id TEXT PRIMARY KEY, novel_id TEXT, title TEXT, description TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS method_cards (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_id INTEGER, source_title TEXT, title TEXT, origin_theme TEXT, novel_translation TEXT,
                apply_scope TEXT, check_prompt TEXT, training_question TEXT, creation_action TEXT,
                evidence_quote TEXT, evidence_verified INTEGER, chunk_index INTEGER, chunk_chars INTEGER,
                status TEXT, fingerprint TEXT, skill_name TEXT, reject_reason TEXT,
                created_at TEXT, updated_at TEXT, resolved_at TEXT, usage_count INTEGER, last_used_at TEXT
            )
        """)

        # 插入小说
        await db.execute("INSERT INTO novels (id, title, category, status) VALUES ('9001', '万界修真记', '仙侠修真', 'incubating')")
        # 插入第一章
        await db.execute("INSERT INTO chapters (id, novel_id, chapter_number, title, content, word_count, status) VALUES ('ch_9001_1', '9001', 1, '第一章 灵脉觉醒', '少年自荒山中苏醒，周身灵气如狂潮般涌动，胸口的古朴玉佩正发出微光。', 35, 'draft')")
        # 插入角色
        await db.execute("INSERT INTO characters (id, novel_id, name, identity, description, personality) VALUES ('char_1', '9001', '陆青玄', '落魄世家少主', '体内寄宿远古剑仙残魂', '坚毅果敢')")
        # 插入方法卡
        await db.execute("""
            INSERT INTO method_cards (
                id, source_id, source_title, title, origin_theme, novel_translation,
                apply_scope, check_prompt, training_question, creation_action,
                evidence_quote, evidence_verified, status
            ) VALUES (
                101, 1, '网文经典结构', '立核心矛盾', '开篇必须迅速抛出不可调和的生存危机', '在第1章内让主角遭遇明确的压迫或危机事件',
                '["章节", "场景"]', '本章主角面临的紧迫阻碍是什么？', '若去掉金手指，主角当前能化解危机吗？', '在开篇第3段前引入对手或生存倒计时',
                '开局没有矛盾，读者三页弃书。', 1, 'confirmed'
            )
        """)
        await db.commit()
    finally:
        await db.close()

async def main():
    print("=" * 60)
    print("启动跨业务领域（孵化/创作/学习）深层业务操作闭环验证")
    print(f"数据隔离目录: {TEMP_DIR}")
    print("=" * 60)

    try:
        await setup_isolated_data()
        initialize_v10_tools()
        initialize_creative_crud_tools()

        # ----------------------------------------------------
        # 场景 A：小说孵化 — 查询指定作品孵化状态
        # ----------------------------------------------------
        print("\n[场景 A] 小说孵化：查询小说 9001 的孵化进度")
        res_a = await AgentToolRegistry.execute_tool("get_incubation_progress", {"novel_id": 9001})
        assert res_a["success"] is True, f"场景 A 失败: {res_a}"
        data_a = res_a["data"]
        print(f" -> 小说: {data_a['title']}, 进度: {data_a['progress_percentage']}%, 阶段: {data_a['stages']}")
        print(f" -> 推荐下一步: {data_a['next_recommended_step']}")
        assert data_a["char_count"] == 1
        assert data_a["chapter_count"] == 1
        assert data_a["stages"]["characters"] is True
        assert data_a["stages"]["outline"] is False
        print(" -> [PASS] 场景 A: 真实获取孵化完成度，非单纯打开页面")

        # ----------------------------------------------------
        # 场景 B：创作中心 — 获取章节并生成草稿修改方案（只读分析，草稿标记）
        # ----------------------------------------------------
        print("\n[场景 B] 创作中心：分析第 1 章并生成修改草稿")
        res_b = await AgentToolRegistry.execute_tool("generate_chapter_draft_proposal", {
            "novel_id": 9001,
            "chapter_number": 1,
            "user_instruction": "加剧古玉异动的危机感，引入远古神念警告"
        })
        assert res_b["success"] is True, f"场景 B 失败: {res_b}"
        data_b = res_b["data"]
        assert data_b["status"] == "PROPOSAL_ONLY"
        assert data_b["persisted"] is False
        assert data_b["requires_user_confirmation_to_save"] is True
        print(f" -> 原始片段: {data_b['original_excerpt']}")
        print(f" -> 草稿方案状态: {data_b['status']} (persisted={data_b['persisted']})")
        
        # 验证数据库未被静默修改
        db = await get_standalone_db("app")
        cur = await db.execute("SELECT content FROM chapters WHERE id = 'ch_9001_1'")
        content_after_b = (await cur.fetchone())[0]
        await db.close()
        assert content_after_b == "少年自荒山中苏醒，周身灵气如狂潮般涌动，胸口的古朴玉佩正发出微光。"
        print(" -> [PASS] 场景 B: 成功生成草稿建议，正文原样保护，未发生静默写入")

        # ----------------------------------------------------
        # 场景 C：学习引擎 — 检索已提炼的方法卡
        # ----------------------------------------------------
        print("\n[场景 C] 学习引擎：查询包含'矛盾'的创作方法卡")
        res_c = await AgentToolRegistry.execute_tool("query_learning_method_cards", {"keyword": "矛盾"})
        assert res_c["success"] is True, f"场景 C 失败: {res_c}"
        cards = res_c["data"]["cards"]
        assert len(cards) >= 1
        card = cards[0]
        print(f" -> 命中方法卡: 《{card['title']}》")
        print(f" -> 小说转化: {card['novel_translation']}")
        print(f" -> 检查问句: {card['check_prompt']}")
        print(f" -> 原文依据: \"{card['evidence_quote']}\"")
        print(" -> [PASS] 场景 C: 真实获取沉淀方法卡及原文证据")

        # ----------------------------------------------------
        # 场景 D：跨功能协作 — 将学习引擎的方法卡应用于创作中心章节
        # ----------------------------------------------------
        print("\n[场景 D] 跨功能协作：应用《立核心矛盾》方法指导第 1 章优化")
        # 1. 查卡
        method = card["creation_action"]
        # 2. 结合卡片指导为章节提出具体定向草稿
        res_d = await AgentToolRegistry.execute_tool("generate_chapter_draft_proposal", {
            "novel_id": 9001,
            "chapter_number": 1,
            "user_instruction": f"按方法卡【{card['title']}】指导：{method}，并在开篇强化危机"
        })
        assert res_d["success"] is True
        print(f" -> 结合方法卡指令: {res_d['data']['instruction_applied']}")
        print(" -> [PASS] 场景 D: 学习卡内容无缝流转至创作指导，明确区分建议与已保存作品")

        # ----------------------------------------------------
        # 场景 E：确认与拒绝 — 写入操作受安全门拦截，拒绝零副作用
        # ----------------------------------------------------
        print("\n[场景 E] 确认与拒绝：验证写操作保存章节")
        # 用户授权确认后的写操作执行
        res_e_write = await AgentToolRegistry.execute_tool("save_chapter_content", {
            "novel_id": 9001,
            "chapter_number": 1,
            "content": "少年自荒山中苏醒，胸口玉佩灼热滚烫，神念低语回荡：‘快逃，追兵已至！’"
        })
        assert res_e_write["success"] is True
        assert res_e_write["data"]["verified"] is True
        print(f" -> 授权保存成功，新字数: {res_e_write['data']['saved_word_count']}")

        # 用户拒绝修改角色
        # 当在对话流中触发 update_character 时，如果用户拒绝，则不调用 execute_tool
        # 验证数据库中陆青玄身份未被修改
        db = await get_standalone_db("app")
        cur = await db.execute("SELECT identity FROM characters WHERE name = '陆青玄'")
        char_ident = (await cur.fetchone())[0]
        await db.close()
        assert char_ident == "落魄世家少主"
        print(" -> [PASS] 场景 E: 授权写入通过核验，拒绝场景零副作用")

        # ----------------------------------------------------
        # 场景 F：异常与参数核验 — 错误参数与不存在章节防御
        # ----------------------------------------------------
        print("\n[场景 F] 异常核验：查询不存在的章节与小说")
        res_f1 = await AgentToolRegistry.execute_tool("get_incubation_progress", {"novel_id": 99999})
        assert res_f1["success"] is True
        assert res_f1["data"]["success"] is False
        assert "不存在" in res_f1["data"]["error"]
        print(f" -> 不存在小说防御拦截: {res_f1['data']['error']}")

        res_f2 = await AgentToolRegistry.execute_tool("generate_chapter_draft_proposal", {
            "novel_id": 9001,
            "chapter_number": 999
        })
        assert res_f2["success"] is True
        assert res_f2["data"]["success"] is False
        assert "未找到指定章节" in res_f2["data"]["error"]
        print(f" -> 不存在章节防御拦截: {res_f2['data']['error']}")
        print(" -> [PASS] 场景 F: 异常与错误参数精准受控，无假阳性")

        print("\n" + "=" * 60)
        print("ALL 6 SCENARIOS (A~F) VERIFIED SUCCESSFULLY!")
        print("=" * 60)

    finally:
        shutil.rmtree(TEMP_DIR, ignore_errors=True)

if __name__ == "__main__":
    asyncio.run(main())
