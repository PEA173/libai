# -*- coding: utf-8 -*-
"""
test_hook_tension.py
针对【差距 5：网文黄金三章节奏张力心电图与钩子留存诊断仪 (Hook Tension EKG)】的全覆盖自动化单元测试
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
from app.services.hook_tension_service import HookTensionService

async def main():
    test_novel_id = "test_hook_novel_666"

    print("=== 1. 初始化测试数据库环境 ===")
    con = sqlite3.connect(DATABASE_PATH, timeout=30.0)
    cur = con.cursor()
    cur.execute("PRAGMA busy_timeout = 30000;")
    cur.execute("PRAGMA journal_mode = WAL;")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS hook_tension_reports (
            id TEXT PRIMARY KEY,
            novel_id TEXT NOT NULL,
            chapter_no INTEGER NOT NULL,
            word_count INTEGER DEFAULT 0,
            hook_score INTEGER DEFAULT 0,
            ekg_points TEXT NOT NULL,
            metrics TEXT NOT NULL,
            retention_risks TEXT,
            revision_advice TEXT,
            created_at TEXT NOT NULL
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
    cur.execute("DELETE FROM hook_tension_reports WHERE novel_id=?", (test_novel_id,))
    cur.execute("DELETE FROM chapters WHERE novel_id=?", (test_novel_id,))
    con.commit()
    con.close()
    print("  [OK] 数据表与测试环境初始化就绪")

    print("=== 2. 测试设定堆砌毒点检测与平淡章尾诊断 (Exposition Dump & Weak Hook) ===")
    bad_opening = (
        "在这个世界上，修炼等级分为练气、筑基、金丹、元婴四大境界。\n"
        "众所周知，自古以来青云大陆的修炼者都需要吸纳天地灵气。\n"
        "关于这个世界的历史，相传在数万年前发生过一场神魔大战，大陆由此分为九州四海。\n"
        "林云坐在院子里喝茶，心情十分平静，安稳地度过了一天。"
        "他把茶杯放回石桌上，看着院墙外的云慢慢飘过去，又想起师父说过的话，"
        "觉得日子这样过下去也挺好，便起身回屋，把门轻轻带上，准备早点休息。"
        "窗外鸟叫了几声，他翻了个身，很快就睡着了，一夜无梦到天亮。"
    )
    bad_rep = HookTensionService.analyze_chapter_tension(
        novel_id=test_novel_id,
        chapter_content=bad_opening,
        chapter_no=1,
        chapter_title="第一章：平静的一天"
    )
    assert bad_rep["metrics"]["exposition_score"] > 20, "必须捕获大段设定说明书堆砌！"
    assert bad_rep["hook_score"] is not None and bad_rep["hook_score"] < 60, "平淡收尾章尾钩子得分必须偏低！"
    assert len(bad_rep["retention_risks"]) >= 2
    print(f"  [OK] 成功捕获开篇留存风险: 设定堆砌分={bad_rep['metrics']['exposition_score']}, 钩子分={bad_rep['hook_score']}")
    print(f"       风险告警: {[r['point'] for r in bad_rep['retention_risks']]}")

    print("=== 3. 测试优质高压迫高钩子网文开篇诊断 (High Stakes & Strong Hook) ===")
    good_opening = (
        "青云宗杂役峰上，狂风呼啸。\n"
        "赵执事居高临下，将一纸退婚契约摔在林云脸上，冷笑道：『区区废柴杂役，也配染指大师姐？死期到了！跪下！』\n"
        "林云吐出一口血沫，指节泛白，眼神冷冽如刀。\n"
        "深夜后山古洞，他掌心突然金光一闪，脑海中突然响起一声荒古龙吟：【至尊神体系统绑定中……】！\n"
        "然而就在此时，古洞外骤然响起一阵阴森的脚步声，一道沙哑的声音从背后传来：『小畜生，原来你躲在这……』"
        "林云攥紧那纸退婚契约，指节发白，掌心的金光还没散，洞口的影子已经压了过来！"
    )
    good_rep = HookTensionService.analyze_chapter_tension(
        novel_id=test_novel_id,
        chapter_content=good_opening,
        chapter_no=1,
        chapter_title="第一章：废柴退婚与神体初醒"
    )
    assert good_rep["metrics"]["cheat_detected"] is True, "必须精准检测到金手指觉醒！"
    assert good_rep["metrics"]["oppression_score"] > 20, "必须识别受压迫/危机对抗！"
    assert good_rep["hook_score"] >= 70, "章尾强悬念钩子得分必须优异！"
    assert len(good_rep["ekg_points"]) == 4

    print("  [OK] 优质开篇张力心电图点位分析:")
    for pt in good_rep["ekg_points"]:
        print(f"    - {pt['phase']}: 张力值={pt['tension']} ({pt['description'][:20]}...)")

    print("=== 4. 测试黄金前三章联动心电图与首日留存总览 (Opening Three Chapters Diagnostic) ===")
    # 写入前三章真实草稿
    con = sqlite3.connect(DATABASE_PATH, timeout=30.0)
    cur = con.cursor()
    cur.execute("PRAGMA busy_timeout = 30000;")
    cur.execute("PRAGMA journal_mode = WAL;")
    cur.execute("""
        INSERT INTO chapters (novel_id, chapter_number, title, content)
        VALUES (?, 1, '第一章：废柴觉醒', ?)
    """, (test_novel_id, good_opening))
    cur.execute("""
        INSERT INTO chapters (novel_id, chapter_number, title, content)
        VALUES (?, 2, '第二章：百倍暴击反杀', '黑衣杀手拔出淬毒短刃扑杀而至！林云脑海中金手指轰然运转，十倍速度爆发，反手一剑割喉！他喘着气退到墙边，袖口被毒刃划开一道口子，血顺着手腕往下滴。远处杂役房的灯一盏盏亮起来，有人喊着抓刺客，脚步声从四面围过来。然而杀手临死前捏碎了求救符，整座山头警钟大作，执法堂长老的声音从夜空压下来：『谁敢动我的人？！』')
    """, (test_novel_id,))
    cur.execute("""
        INSERT INTO chapters (novel_id, chapter_number, title, content)
        VALUES (?, 3, '第三章：演武大典惊四座', '演武大典擂台上，赵执事亲自下场生死战。林云长剑出鞘，剑芒贯穿长空！台下弟子屏住呼吸，杂役峰的人攥紧拳头，赵执事的冷笑僵在脸上，退婚契约的碎片被风卷上半空。他一步步走下擂台，掌心金光未散，然而就在此刻，天空中降下一道巨大血色雷云，锁定了整个宗门，门外传来宗主的声音：『林云，你到底是谁？！』')
    """, (test_novel_id,))
    con.commit()
    con.close()

    summary_diag = await HookTensionService.diagnose_opening_three_chapters(novel_id=test_novel_id)
    assert summary_diag["analyzed_chapters_count"] == 3
    assert len(summary_diag["overall_ekg_series"]) == 12  # 3章 * 4个关键点
    # 校准后不给 S/A 爆款等级，只说钩子信号强弱并明示非留存预测
    assert "钩子信号" in summary_diag["retention_tier"], summary_diag["retention_tier"]
    assert "爆款" not in summary_diag["retention_tier"]
    assert "非留存预测" in summary_diag["retention_tier"]
    assert summary_diag["average_hook_score"] >= 45
    assert len(summary_diag["golden_rules_summary"]) == 3

    print(f"  [OK] 黄金三章宏观留存评级: {summary_diag['retention_tier']}")
    print(f"  [OK] 平均章尾钩子得分: {summary_diag['average_hook_score']}")
    print(f"  [OK] 连续心电图系列数据点数: {len(summary_diag['overall_ekg_series'])}")

    print("=== 5. 测试因果链/伏笔联动具体断章钩子桥段建议 (Causality Hook Suggestions) ===")
    con = sqlite3.connect(DATABASE_PATH, timeout=30.0)
    cur = con.cursor()
    cur.execute("PRAGMA busy_timeout = 30000;")
    cur.execute("PRAGMA journal_mode = WAL;")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS foreshadowings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            novel_id TEXT,
            title TEXT,
            description TEXT,
            plant_chapter INTEGER,
            resolve_chapter INTEGER,
            status TEXT,
            priority TEXT,
            created_at TEXT,
            updated_at TEXT,
            category TEXT,
            recovery_level TEXT,
            is_truth_file INTEGER,
            importance TEXT,
            is_revealed INTEGER,
            reveal_chapter INTEGER,
            deleted_at TEXT
        )
    """)
    cur.execute("PRAGMA table_info(foreshadowings)")
    existing_f_cols = {c[1] for c in cur.fetchall()}
    for col, ctype in [
        ("priority", "TEXT DEFAULT 'normal'"),
        ("is_revealed", "INTEGER DEFAULT 0"),
        ("plant_chapter", "INTEGER DEFAULT 1"),
        ("deleted_at", "TEXT DEFAULT ''"),
    ]:
        if col not in existing_f_cols:
            try:
                cur.execute(f"ALTER TABLE foreshadowings ADD COLUMN {col} {ctype}")
            except Exception:
                pass
    cur.execute("DELETE FROM foreshadowings WHERE novel_id=?", (test_novel_id,))
    cur.execute("""
        INSERT INTO foreshadowings (novel_id, title, description, plant_chapter, status, priority, is_revealed, created_at, updated_at)
        VALUES (?, '林家密库龙纹玉佩', '母亲临终前留下的青色玉佩，暗藏身世之谜', 1, 'pending', 'high', 0, datetime('now'), datetime('now'))
    """, (test_novel_id,))
    cur.execute("""
        INSERT INTO foreshadowings (novel_id, title, description, plant_chapter, status, priority, is_revealed, created_at, updated_at)
        VALUES (?, '神秘黑衣刺客的暗金腰牌', '退婚当夜在墙角捡到的暗金腰牌，刻有幽冥殿标志', 1, 'pending', 'normal', 0, datetime('now'), datetime('now'))
    """, (test_novel_id,))
    con.commit()
    con.close()

    # 扫描分析包含平淡章尾的章节内容
    flat_ending_content = (
        "林云结束了一天的晨练，回到了杂役房洗漱干净。\n"
        "他坐在窗前静静地看着夕阳落下，心想明天应该去后山砍柴，便吹熄油灯睡下了。"
        "第二天他起床洗脸，吃了两个馒头，扛起斧头往后山走，路上和师兄打了个招呼，"
        "砍完柴回来天已经黑了，他把柴堆好，洗了把脸，吃完晚饭就回屋休息了。第三天他照常晨练砍柴，回来洗漱吃饭，坐在窗前看了一会儿夕阳，便吹熄油灯睡下了。"
        "第四天他起床洗脸吃早饭，去后山砍柴回来堆好柴火，洗漱吃饭看夕阳，吹熄油灯睡下了。"
    )
    hook_diag = HookTensionService.analyze_chapter_tension(
        novel_id=test_novel_id,
        chapter_content=flat_ending_content,
        chapter_no=2,
        chapter_title="第二章：平静夜晚"
    )

    assert "causality_hook_suggestions" in hook_diag, "必须包含 causality_hook_suggestions 字段！"
    suggestions = hook_diag["causality_hook_suggestions"]
    assert len(suggestions) >= 2, "必须生成至少2条具体钩子桥段建议！"
    
    # 验证是否成功与伏笔联动
    titles = [s["title"] for s in suggestions]
    print(f"  [OK] 成功结合伏笔生成具体断章剧情建议: {titles}")
    assert any("龙纹玉佩" in t for t in titles), "必须能针对未闭环伏笔「龙纹玉佩」生成异动钩子建议！"
    assert any("暗金腰牌" in t for t in titles or "黑衣" in t for t in titles), "必须能针对未闭环伏笔「暗金腰牌」生成幕后危机钩子建议！"
    for s in suggestions:
        assert "sample_text" in s and len(s["sample_text"]) > 10, "每条建议必须包含可直接参考的正文例句 sample_text！"

    print("\n=== ALL HOOK TENSION EKG & CAUSALITY HOOK TESTS PASSED! ===")

@pytest.mark.asyncio
async def test_hook_tension_suite():
    await main()

if __name__ == "__main__":
    asyncio.run(main())


def test_hook_unscored_without_evidence():
    """2026-12-20 P0：空章/过短未评分，平淡长章低分，强钩子明显更高，无演示章冒充。"""
    empty = HookTensionService.analyze_chapter_tension("no_such_novel_c", "", 1, "第一章")
    assert empty["hook_score"] is None
    assert empty["score_status"] == "insufficient_data"
    assert all(p["tension"] is None for p in empty["ekg_points"])
    assert "未评分" in empty["retention_risks"][0]["point"]

    plain = HookTensionService.analyze_chapter_tension(
        "no_such_novel_c",
        "早上他起床洗脸刷牙，然后去厨房吃早饭。吃完早饭他出门坐车去公司，到了公司开始上班。"
        "中午他和同事一起吃饭，下午继续工作开会写文件。下班以后他坐车回家，路上买了一些菜。"
        "回到家他做饭吃饭，吃完饭看了一会儿电视，然后洗澡睡觉。第二天他又起床洗脸刷牙，"
        "吃完早饭出门坐车去公司，中午和同事吃饭，下午工作开会，下班回家买菜做饭睡觉。"
        "第三天他照常起床洗脸刷牙吃早饭，坐车去公司上班，中午吃饭下午开会，晚上回家买菜做饭看电视洗澡休息。",
        1, "第一章",
    )
    assert plain["hook_score"] is not None and plain["hook_score"] < 20, plain
    # EKG 不再是 40/55/60/45 模板数
    assert [p["tension"] for p in plain["ekg_points"]] != [40, 55, 60, 45]


@pytest.mark.asyncio
async def test_diagnose_without_chapters_unscored():
    diag = await HookTensionService.diagnose_opening_three_chapters(
        novel_id="no_such_novel_c_20261220")
    assert diag["average_hook_score"] is None
    assert diag["analyzed_chapters_count"] == 0
    assert "未评分" in diag["retention_tier"]
    assert diag["chapter_reports"] == []
