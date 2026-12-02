# -*- coding: utf-8 -*-
"""
test_causality_healing.py
针对【差距 6：全书主线伏笔与因果暗线三维闭环自愈网络 (Causality Dark Line Self-Healing Network)】的全覆盖自动化单元测试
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
from app.services.causality_healing_service import CausalityHealingService

async def main():
    test_novel_id = "test_causal_novel_555"

    print("=== 1. 初始化测试数据库环境（灌入断头暗线与孤儿伏笔） ===")
    con = sqlite3.connect(DATABASE_PATH, timeout=30.0)
    cur = con.cursor()
    cur.execute("PRAGMA busy_timeout = 30000;")
    cur.execute("PRAGMA journal_mode = WAL;")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS foreshadowings (
            id TEXT PRIMARY KEY,
            novel_id TEXT,
            title TEXT,
            description TEXT,
            status TEXT,
            target_chapter INTEGER,
            created_chapter INTEGER DEFAULT 1,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS three_tier_outlines (
            outline_id TEXT,
            novel_id TEXT NOT NULL,
            chapter_number INTEGER DEFAULT 0,
            surface_events TEXT DEFAULT '',
            inner_intents TEXT DEFAULT '',
            core_causality TEXT DEFAULT '',
            emotional_shift TEXT DEFAULT '',
            plan_data TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS chapters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT,
            chapter_number INTEGER,
            title TEXT,
            content TEXT
        )
    """)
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

    # 动态补列防御
    cur.execute("PRAGMA table_info(foreshadowings)")
    f_cols = {r[1] for r in cur.fetchall()}
    for col, spec in [
        ("created_chapter", "INTEGER DEFAULT 1"),
        ("target_chapter", "INTEGER DEFAULT 10"),
        ("created_at", "TEXT DEFAULT ''"),
        ("updated_at", "TEXT DEFAULT ''"),
    ]:
        if col not in f_cols:
            try:
                cur.execute(f"ALTER TABLE foreshadowings ADD COLUMN {col} {spec}")
            except Exception:
                pass

    cur.execute("PRAGMA table_info(three_tier_outlines)")
    t_cols = {r[1] for r in cur.fetchall()}
    for col, spec in [
        ("plan_data", "TEXT DEFAULT ''"),
        ("outline_id", "TEXT DEFAULT ''"),
        ("chapter_number", "INTEGER DEFAULT 0"),
        ("surface_events", "TEXT DEFAULT ''"),
        ("inner_intents", "TEXT DEFAULT ''"),
        ("core_causality", "TEXT DEFAULT ''"),
        ("emotional_shift", "TEXT DEFAULT ''"),
        ("updated_at", "TEXT DEFAULT ''"),
        ("created_at", "TEXT DEFAULT ''"),
    ]:
        if col not in t_cols:
            try:
                cur.execute(f"ALTER TABLE three_tier_outlines ADD COLUMN {col} {spec}")
            except Exception:
                pass
    con.commit()

    cur.execute("DELETE FROM foreshadowings WHERE novel_id=?", (test_novel_id,))
    cur.execute("DELETE FROM three_tier_outlines WHERE novel_id=?", (test_novel_id,))
    cur.execute("DELETE FROM chapters WHERE novel_id=?", (test_novel_id,))
    cur.execute("DELETE FROM causality_healing_proposals WHERE novel_id=?", (test_novel_id,))

    # 灌入当前已写至第 15 章
    cur.execute("INSERT INTO chapters (novel_id, chapter_number, title, content) VALUES (?, 15, '第15章', '正文')", (test_novel_id,))

    # 伏笔 A: 在第 1 章埋下，休眠了 14 章未回收 -> 典型孤儿伏笔
    cur.execute("""
        INSERT INTO foreshadowings (id, novel_id, title, description, status, target_chapter, created_chapter, created_at, updated_at)
        VALUES (501, ?, '染血青铜古镜', '母亲在后山失踪时留下的神秘铜镜，布满封印', 'pending', 30, 1, datetime('now'), datetime('now'))
    """, (test_novel_id,))

    # 伏笔 B: 预定在第 5 章回收，但第 5 章根本没有规划对应的承接大纲 -> 典型断头暗线
    cur.execute("""
        INSERT INTO foreshadowings (id, novel_id, title, description, status, target_chapter, created_chapter, created_at, updated_at)
        VALUES (502, ?, '丹毒之誓', '与二长老立下的三月之约', 'pending', 5, 2, datetime('now'), datetime('now'))
    """, (test_novel_id,))

    # 写入第 1 章的细纲
    cur.execute("""
        INSERT INTO three_tier_outlines (outline_id, novel_id, chapter_number, surface_events, inner_intents, core_causality, emotional_shift, plan_data, created_at, updated_at)
        VALUES ('out_555_1', ?, 1, '杂役大比受辱', '立下道心誓言', '因被同门践踏，故涉险后山求取奇遇', '由屈辱到决绝', '{}', datetime('now'), datetime('now'))
    """, (test_novel_id,))

    con.commit()
    con.close()
    print("  [OK] 测试基线数据就绪")

    print("=== 2. 测试全书因果拓扑扫描与缺陷深度诊断 ===")
    net_data = CausalityHealingService.get_causality_network(test_novel_id)
    assert net_data["novel_id"] == test_novel_id
    assert net_data["total_nodes"] >= 3  # 1个大纲节点 + 2个伏笔节点

    # 验证孤儿伏笔检测
    orphans = net_data["orphan_foreshadowings"]
    assert len(orphans) >= 1
    assert orphans[0]["title"] == "染血青铜古镜"
    assert orphans[0]["dormant_span"] >= 10
    print(f"  [OK] 成功捕获孤儿伏笔: 《{orphans[0]['title']}》休眠跨度={orphans[0]['dormant_span']}章")

    # 验证断头暗线检测
    dead_ends = net_data["dead_end_lines"]
    assert len(dead_ends) >= 1
    assert any(d["title"] == "丹毒之誓" for d in dead_ends)
    print(f"  [OK] 成功捕获断头暗线: 《{dead_ends[0]['title']}》未在目标第{dead_ends[0]['target_chapter']}章规划因果")

    print("=== 3. 测试 AI 驱动的闭环自愈方案生成 (Generate Healing Proposals) ===")
    heal_res = await CausalityHealingService.generate_healing_proposals(
        novel_id=test_novel_id,
        target_node_id=orphans[0]["node_id"],
        target_title=orphans[0]["title"],
        issue_type="orphan"
    )
    assert heal_res["proposal_id"].startswith("heal_")
    strategies = heal_res["data"]["strategies"]
    assert len(strategies) == 3, "必须推演出 3 套不同维度的因果闭环自愈方案"

    print("  [OK] 针对《染血青铜古镜》推演的 3 套自愈续接方案:")
    for s in strategies:
        print(f"    - 方案{s['strategy_index'] + 1} [{s['strategy_name']}]: 目标第{s['target_chapter']}章 -> 因果句: {s['causal_statement'][:35]}...")

    print("=== 4. 测试一键采纳自愈方案并回写细纲与伏笔网络 ===")
    # 采纳第 0 套方案
    apply_res = CausalityHealingService.apply_healing_strategy(
        novel_id=test_novel_id,
        proposal_id=heal_res["proposal_id"],
        strategy_index=0
    )
    assert apply_res["success"] is True
    print(f"  [OK] 采纳自愈方案成功: {apply_res['message']}")

    # 验证细纲表是否已自动写入/更新了第 8 章的因果句
    con = sqlite3.connect(DATABASE_PATH)
    cur = con.cursor()
    cur.execute("SELECT chapter_number, core_causality FROM three_tier_outlines WHERE novel_id=? AND chapter_number=8", (test_novel_id,))
    out_row = cur.fetchone()
    assert out_row is not None
    assert "染血青铜古镜" in out_row[1]
    print(f"  [OK] 细纲因果句已成功自动挂接自愈节点: 第{out_row[0]}章因果 -> {out_row[1]}")

    # 验证伏笔的目标章节是否已更新
    cur.execute("SELECT target_chapter FROM foreshadowings WHERE id=501")
    fs_row = cur.fetchone()
    con.close()
    assert fs_row[0] == 8
    print(f"  [OK] 伏笔生命周期已更新对接至目标第 {fs_row[0]} 章完成闭环！")

    print("\n=== ALL CAUSALITY DARK LINE SELF-HEALING TESTS PASSED! ===")

@pytest.mark.asyncio
async def test_causality_healing_suite():
    await main()

if __name__ == "__main__":
    asyncio.run(main())
