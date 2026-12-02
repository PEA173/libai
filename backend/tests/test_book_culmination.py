"""
test_book_culmination.py
闭环 11 自动化测试：全书终极高光收官与商业价值评估矩阵
"""

import pytest
import aiosqlite
from app.services.book_culmination_service import (
    BookCulminationService,
    init_culmination_tables,
    get_db,
)


@pytest.mark.asyncio
async def test_culmination_audit_and_commercial():
    await init_culmination_tables()

    novel_id = "test_culm_novel_001"

    # 准备测试数据：插 5 个章节，4 个伏笔（3个closed，1个active且超期）
    async with get_db() as db:
        await db.execute("DELETE FROM chapters WHERE novel_id = ?", (novel_id,))
        await db.execute("DELETE FROM foreshadowings WHERE novel_id = ?", (novel_id,))
        await db.execute("DELETE FROM book_culmination_audits WHERE novel_id = ?", (novel_id,))

        cursor = await db.execute("PRAGMA table_info(chapters)")
        ch_cols = {r[1] for r in await cursor.fetchall()}
        if "word_count" not in ch_cols:
            await db.execute("ALTER TABLE chapters ADD COLUMN word_count INTEGER DEFAULT 0")

        cursor_f = await db.execute("PRAGMA table_info(foreshadowings)")
        f_cols = {r[1] for r in await cursor_f.fetchall()}
        for col, spec in [
            ("created_chapter", "INTEGER DEFAULT 1"),
            ("target_chapter", "INTEGER DEFAULT 10"),
            ("created_at", "TEXT DEFAULT ''"),
            ("updated_at", "TEXT DEFAULT ''"),
        ]:
            if col not in f_cols:
                await db.execute(f"ALTER TABLE foreshadowings ADD COLUMN {col} {spec}")

        for i in range(1, 6):
            await db.execute("""
                INSERT INTO chapters (novel_id, chapter_number, title, word_count, content)
                VALUES (?, ?, ?, ?, ?)
            """, (novel_id, i, f"第{i}章 测试章节", 3000, f"这是第{i}章的精彩正文..."))

        # 3 个已闭合伏笔
        for i in range(1, 4):
            await db.execute("""
                INSERT INTO foreshadowings (id, novel_id, title, status, created_chapter, target_chapter, plant_chapter, resolve_chapter, created_at, updated_at)
                VALUES (?, ?, ?, 'resolved', ?, ?, ?, ?, datetime('now'), datetime('now'))
            """, (9100 + i, novel_id, f"已回收伏笔{i}", i, i + 1, str(i), str(i + 1)))

        # 1 个悬空超期伏笔 (第 1 章埋下，原定第 3 章回收，但当前已经第 5 章)
        await db.execute("""
            INSERT INTO foreshadowings (id, novel_id, title, status, created_chapter, target_chapter, plant_chapter, resolve_chapter, created_at, updated_at)
            VALUES (?, ?, ?, 'active', 1, 3, '1', '3', datetime('now'), datetime('now'))
        """, (9104, novel_id, "悬空未收暗线"))

        await db.commit()

    # 执行收官审计
    res = await BookCulminationService.audit_culmination(novel_id)
    assert res is not None
    assert "metrics" in res
    assert res["metrics"]["total_chapters"] == 5
    assert res["metrics"]["foreshadow_total"] == 4
    assert res["metrics"]["foreshadow_closed"] == 3
    assert res["metrics"]["foreshadow_closure_rate"] == 75.0
    assert res["metrics"]["overall_culmination_score"] > 0

    # 验证商业评估
    comm = res["commercial_assessment"]
    assert "grade" in comm
    assert comm["grade"] in ["S", "A", "B", "C"]
    assert comm["read_through_rate"] > 0
    assert "ip_derivatives" in comm
    assert "short_drama" in comm["ip_derivatives"]

    # 验证悬空预警 (9104 应该被检测到)
    alerts = res["cliffhanger_alerts"]
    assert len(alerts) >= 1
    assert any(str(a["id"]) == "9104" for a in alerts)

    # 验证获取最新记录
    latest = await BookCulminationService.get_latest_audit(novel_id)
    assert latest is not None
    assert latest["audit_id"] == res["audit_id"]
    assert latest["metrics"]["total_chapters"] == 5
