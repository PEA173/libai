# -*- coding: utf-8 -*-
"""
test_production_bible.py
针对【差距 4：全要素工业级故事圣经一体化编译打包 (Production Bible Bundler)】的全覆盖自动化单元测试
"""
import os
import sys
import asyncio
import sqlite3
import pytest

# 注入项目根目录
project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if project_root not in sys.path:
    sys.path.insert(0, project_root)

from app.core.paths import DATABASE_PATH
from app.services.production_bible_service import ProductionBibleService

async def main():
    test_novel_id = "test_bible_novel_777"

    print("=== 1. 初始化测试数据环境（灌入各闭环核心资产） ===")
    con = sqlite3.connect(DATABASE_PATH, timeout=30.0)
    cur = con.cursor()
    cur.execute("PRAGMA busy_timeout = 30000;")
    cur.execute("PRAGMA journal_mode = WAL;")
    # 确保表结构存在
    cur.execute("""
        CREATE TABLE IF NOT EXISTS novels (
            id TEXT PRIMARY KEY,
            title TEXT,
            genre TEXT,
            target_audience TEXT,
            description TEXT,
            created_at TEXT
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS characters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT,
            name TEXT,
            role TEXT,
            personality TEXT,
            background TEXT,
            current_realm TEXT,
            vulnerabilities_archive TEXT
        )
    """)
    cur.execute("PRAGMA table_info(characters)")
    existing_char_cols = {c[1] for c in cur.fetchall()}
    for col, col_type in [("current_realm", "TEXT DEFAULT ''"), ("vulnerabilities_archive", "TEXT DEFAULT ''")]:
        if col not in existing_char_cols:
            cur.execute(f"ALTER TABLE characters ADD COLUMN {col} {col_type}")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS foreshadowings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT,
            title TEXT,
            description TEXT,
            status TEXT,
            target_chapter INTEGER,
            priority TEXT DEFAULT 'normal',
            is_revealed INTEGER DEFAULT 0,
            plant_chapter INTEGER DEFAULT 1,
            deleted_at TEXT DEFAULT ''
        )
    """)
    cur.execute("PRAGMA table_info(foreshadowings)")
    existing_f_cols = {c[1] for c in cur.fetchall()}
    for col, ctype in [
        ("priority", "TEXT DEFAULT 'normal'"),
        ("is_revealed", "INTEGER DEFAULT 0"),
        ("plant_chapter", "INTEGER DEFAULT 1"),
        ("target_chapter", "INTEGER DEFAULT 10"),
        ("created_at", "TEXT DEFAULT ''"),
        ("updated_at", "TEXT DEFAULT ''"),
        ("deleted_at", "TEXT DEFAULT ''"),
    ]:
        if col not in existing_f_cols:
            try:
                cur.execute(f"ALTER TABLE foreshadowings ADD COLUMN {col} {ctype}")
            except Exception:
                pass
    con.commit()
    # 清理并写入基础小说信息
    cur.execute("DELETE FROM novels WHERE id=?", (test_novel_id,))
    cur.execute("""
        INSERT INTO novels (id, title, genre, target_audience, description, created_at)
        VALUES (?, ?, ?, ?, ?, datetime('now'))
    """, (test_novel_id, "剑破九天：全要素测试本", "玄幻修真/热血爽文", "喜爱打脸与伏笔反转的老书虫", "少年林云从杂役崛起，持天雷令解开天碑千古旧案。"))

    # 写入三层因果大纲
    cur.execute("""
        CREATE TABLE IF NOT EXISTS three_tier_outlines (
            outline_id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            chapter_number INTEGER NOT NULL,
            surface_events TEXT NOT NULL,
            inner_intents TEXT NOT NULL,
            core_causality TEXT NOT NULL,
            emotional_shift TEXT,
            plan_data TEXT DEFAULT '',
            created_at TEXT,
            updated_at TEXT
        )
    """)
    cur.execute("PRAGMA table_info(three_tier_outlines)")
    existing_t_cols = {c[1] for c in cur.fetchall()}
    for col, ctype in [
        ("plan_data", "TEXT DEFAULT ''"),
        ("created_at", "TEXT DEFAULT ''"),
        ("updated_at", "TEXT DEFAULT ''"),
        ("outline_id", "TEXT DEFAULT ''"),
        ("chapter_number", "INTEGER DEFAULT 0"),
        ("surface_events", "TEXT DEFAULT ''"),
        ("inner_intents", "TEXT DEFAULT ''"),
        ("core_causality", "TEXT DEFAULT ''"),
        ("emotional_shift", "TEXT DEFAULT ''"),
    ]:
        if col not in existing_t_cols:
            try:
                cur.execute(f"ALTER TABLE three_tier_outlines ADD COLUMN {col} {ctype}")
            except Exception:
                pass
    con.commit()
    cur.execute("DELETE FROM three_tier_outlines WHERE novel_id=?", (test_novel_id,))
    cur.execute("""
        INSERT INTO three_tier_outlines (outline_id, novel_id, chapter_number, surface_events, inner_intents, core_causality, emotional_shift, plan_data, created_at, updated_at)
        VALUES (?, ?, 1, '林云后山古洞认主星辰天碑', '获得护道古符立下道心', '因被同门欺凌，故涉险探幽，意外触发生死传承', '从绝望屈辱到豪情万丈', '{}', datetime('now'), datetime('now'))
    """, (f"out_{test_novel_id}_1", test_novel_id))

    # 写入角色与软肋档案
    cur.execute("DELETE FROM characters WHERE novel_id=?", (test_novel_id,))
    cur.execute("""
        INSERT INTO characters (id, novel_id, name, role, personality, background, current_realm, vulnerabilities_archive)
        VALUES (9901, ?, '林云', '男主角', '隐忍坚毅，谋定而后动', '青云宗末代杂役', '练气九层巅峰',
        '{"core_fear":"至亲因自己而陨落","secret_desire":"踏碎仙界执掌轮回","fatal_weakness":"护短极重","subconscious_monologue":"此生绝不再让他人踏足我的尊严！"}')
    """, (test_novel_id,))

    # 写入伏笔
    cur.execute("DELETE FROM foreshadowings WHERE novel_id=?", (test_novel_id,))
    cur.execute("""
        INSERT INTO foreshadowings (id, novel_id, title, description, status, target_chapter, created_at, updated_at)
        VALUES (991, ?, '染血青铜指环', '母亲离奇失踪时遗留之物，铭刻神秘宗族云纹', 'pending', 15, datetime('now'), datetime('now'))
    """, (test_novel_id,))

    con.commit()
    con.close()
    print("  [OK] 测试基线资产已全部落盘")

    print("=== 2. 测试编译全要素故事圣经数据包 (Compile Bible) ===")
    bible_data = ProductionBibleService.compile_bible(
        novel_id=test_novel_id,
        author_name="梨最好食测试团队"
    )
    assert bible_data["meta"]["novel_id"] == test_novel_id
    assert bible_data["meta"]["specification"] == "Industrial Production Bible Spec V3"

    # 验证 Overview
    overview = bible_data["overview"]
    assert overview["title"] == "剑破九天：全要素测试本"
    assert "玄幻修真" in overview["genre"]

    # 验证 Characters & 心理软肋
    chars = bible_data["characters"]
    assert len(chars) >= 1
    main_char = chars[0]
    assert main_char["name"] == "林云"
    assert main_char["vulnerabilities"]["core_fear"] == "至亲因自己而陨落"
    assert "踏碎仙界" in main_char["vulnerabilities"]["secret_desire"]
    print(f"  [OK] 角色心理软肋全息聚合验证通过: {main_char['name']} -> 核心恐惧={main_char['vulnerabilities']['core_fear']}")

    # 验证三层因果细纲
    outlines = bible_data["three_tier_outline"]
    assert len(outlines) >= 1
    assert outlines[0]["chapter_number"] == 1
    assert "星辰天碑" in outlines[0]["surface_events"]
    print(f"  [OK] 工业细纲三层因果聚合验证通过: 第{outlines[0]['chapter_number']}章 -> 因果={outlines[0]['core_causality']}")

    # 验证伏笔追踪
    fs = bible_data["foreshadowings"]
    assert len(fs) >= 1
    assert fs[0]["title"] == "染血青铜指环"
    print(f"  [OK] 伏笔生命周期底册聚合验证通过: {fs[0]['title']} (目标第{fs[0]['target_chapter']}章)")

    print("=== 3. 测试渲染工业级出版/交割级 Markdown 规范文档 ===")
    md_output = ProductionBibleService.render_markdown(bible_data)
    assert "# 《剑破九天：全要素测试本》全要素工业级故事圣经 (Production Bible)" in md_output
    assert "壹、作品企划与商业总纲" in md_output
    assert "贰、核心角色人物小传与心理软肋档案" in md_output
    assert "心理深层软肋档案 (Psychological Vulnerability Matrix)" in md_output
    assert "核心恐惧 (Core Fear)" in md_output
    assert "叁、细纲三层因果工业大纲链路" in md_output
    assert "肆、全书秘密底牌与角色知情差沙盘" in md_output
    assert "伍、跨章节物理状态演进底册" in md_output
    assert "陆、伏笔埋设与闭环回收追踪底册" in md_output
    assert "染血青铜指环" in md_output
    print("  [OK] 工业级出版故事圣经 Markdown 渲染验证完全合规！")

    print("=== 4. 测试模块定制化过滤编译 ===")
    filtered_data = ProductionBibleService.compile_bible(
        novel_id=test_novel_id,
        included_modules=["overview", "characters"]
    )
    assert len(filtered_data["characters"]) >= 1
    assert len(filtered_data["three_tier_outline"]) == 0, "未包含的模块必须排除"
    print("  [OK] 模块过滤定制编译功能验证通过")

    print("\n=== ALL PRODUCTION BIBLE BUNDLER TESTS PASSED! ===")

@pytest.mark.asyncio
async def test_production_bible_suite():
    await main()

if __name__ == "__main__":
    asyncio.run(main())
