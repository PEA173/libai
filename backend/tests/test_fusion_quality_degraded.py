# -*- coding: utf-8 -*-
"""质检失败不提交 + 假通读明示回归（线A扩写55截断/简介样本假通读）。

钉住：
1. 截断扩写缺必填项 => 质检检出；补缺项续写合并后可过关；
   重试耗尽的降级明示写明未完成+补齐/强制推进两条路。
2. 无正文章节源书不记通读：覆盖账不计、旧假通读作废、读取工具
   返回降级样本、宣称已通读被质检拦、诚实说未通读不拦。
3. 质检阻断落库后阶段不推进（挑候选/进阶段二都被挡），
   作者明说强制推进才放行并清账。
"""
import asyncio
import json
import sqlite3

import pytest

from app.core import fusion_state
from app.core.fusion_quality import (
    build_fusion_degraded_notice,
    build_fusion_supplement_prompt,
    false_readthrough_issues,
    plan_fusion_stage1_retry,
    validate_fusion_stage1,
)

# 线A扩写形态：模块一至六写完，开篇设计处截断，缺书名/简介/微试演等
TRUNCATED_EXPANSION = """### 一、核心脑洞
治安员报警回执必兑现，高危名单代价。
### 二、五基因与源书交代
五本源书逐本交代基因与弃用理由，边界与代价、防滚雪球都写了。
### 六、开篇设计
第一章先立治安员日常，然后"""

SUPPLEMENT = """### 书名与简介
书名：《高武：报警回执必兑现》100 分表自评 84 分（钩子/品类/卖点逐项）。
简介：治安员主角靠回执翻身，当前矛盾是考核饭碗。
### 第 1 章微试演
前 300 字贴身危机，1000 字内爽点兑现，人物 3 个，悬念线只抛不解。
### 一卷循环表
大循环主题定价权，实力/地位/宝物三中循环，地图势力三层。
### 三轮升级预演
每轮回报变成下一轮压力。
交叉点 A：回执×名单。交叉点 B：报警×迪化。
漏洞 1：修复 A/B。漏洞 2：修复 A/B。漏洞 3：修复 A/B。
基因三列映射：源书机制[推断] | 抽象内核[推断] | 新映射。
语义自检：情绪 a/b 单主项；精准打脸证据句；计划—意外证据句；创新三问证据句。
脑洞核心元素拆解：回执。适配赛道：都市高武。世界背景设定：高武都市。
故事基础设定：回执必兑现带代价。主角完整设定：治安员。主角核心目标：保住饭碗。
开篇设计：报警危机，悬念线。故事整体发展方向：三轮升级。单元剧：一单回执。
差异化清单：机制/身份不同。风险与排雷：名单通胀。
"""


def test_truncated_expansion_detected_and_supplement_merges():
    issues = validate_fusion_stage1(TRUNCATED_EXPANSION, "expansion")
    joined = "\n".join(issues)
    assert "书名" in joined and "微试演" in joined and "循环表" in joined
    plan = plan_fusion_stage1_retry(
        TRUNCATED_EXPANSION, asked_user=True, expected_stage="expansion")
    assert plan["stage"] == "expansion_incomplete"
    # 只补缺项合并校验：已写部分保留 + 补件追加即可过关，不整篇重写
    merged = TRUNCATED_EXPANSION + "\n\n【质检补齐】\n\n" + SUPPLEMENT
    assert validate_fusion_stage1(merged, "expansion") == []


def test_supplement_prompt_and_degraded_notice_wording():
    prompt = build_fusion_supplement_prompt(["缺书名"], "expansion")
    assert "不要重写已写部分" in prompt
    assert "禁止宣称" in prompt and "ask_user_question" in prompt
    notice = build_fusion_degraded_notice(["单方案扩写缺交付项：书名"], "expansion")
    assert "未完成" in notice and "不算完成交付" in notice
    assert "补齐" in notice and "不管缺项，就这样继续" in notice
    assert "阶段不会自动推进" in notice


def test_false_readthrough_claim_blocked_honest_not():
    titles = ["高武：大小姐，您又报警了？"]
    assert false_readthrough_issues("已通读第1-1章，基因如下。", titles)
    assert false_readthrough_issues("五本源书已通读，开始方向判断。", titles)
    # 诚实明示未通读不拦
    assert false_readthrough_issues(
        "该书无正文，未通读，降级为样本级判断。", titles) == []
    assert false_readthrough_issues("已通读第1-10章。", []) == []
    # 补齐接缝后显式更正：合并文本整体诚实，不无限续轮
    assert false_readthrough_issues(
        "已通读第1-1章。\n\n【质检补齐】\n【更正】源书无正文章节、未通读，"
        "此前通读表述作废。", titles) == []
    # 清单齐全但假通读：plan 仍判 incomplete 只修正
    plan = plan_fusion_stage1_retry(
        "核心脑洞：x。", asked_user=False, expected_stage="expansion",
        extra_issues=false_readthrough_issues("已通读第1章。", titles))
    assert plan["issues"] and "假通读" in "\n".join(plan["issues"])


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "app.db"
    conn = sqlite3.connect(str(path))
    conn.execute(
        "CREATE TABLE fusion_assets (id TEXT, session_id TEXT,"
        " source_work_title TEXT, title TEXT, source_ref TEXT,"
        " content TEXT, modified_content TEXT, selected INTEGER)")
    # 甲书有真实正文；乙书只有简介样本（线A番茄无 cookie 形态）
    body = "\n\n".join(f"第 {n} 章 标题{n}\n正文{n}。" for n in range(1, 11))
    conn.execute("INSERT INTO fusion_assets VALUES (?,?,?,?,?,?,?,1)",
                 ("a0", "fs1", "甲书", "甲书", "chapters:1-10", body, ""))
    conn.execute("INSERT INTO fusion_assets VALUES (?,?,?,?,?,?,?,1)",
                 ("a1", "fs1", "乙书", "乙书", "", "简介：主角报警回执必兑现。", ""))
    conn.commit()
    conn.close()
    return str(path)


def test_no_body_book_not_counted_as_read(db):
    fusion_state.apply_user_turn("fs1", "开始百书熔炼", db)
    # 旧假通读账（片段1记 lo=hi=1）应被作废
    fusion_state.save_state(
        "fs1", read_coverage={"乙书": {"lo": 1, "hi": 1, "chapters": [1],
                                       "has_more": False}}, db_path=db)
    degraded = fusion_state.coverage_degraded("fs1", db)
    assert [d["title"] for d in degraded] == ["乙书"]
    assert degraded[0]["level"] == "sample"
    assert "未通读" in degraded[0]["note"]
    assert "乙书" not in (fusion_state.load_state("fs1", db)["read_coverage"] or {})
    # 通读门禁只逼有正文的甲书，不逼读不到原文的乙书空转
    missing = fusion_state.coverage_missing("fs1", db)
    assert len(missing) == 1 and "甲书" in missing[0]


def test_record_read_result_rejects_degraded_and_fragment(db):
    fusion_state.apply_user_turn("fs1", "开始百书熔炼", db)
    degraded = {"book_title": "乙书", "degraded": True, "read_level": "sample",
                "chapters_returned": [1], "has_more": False}
    assert fusion_state.record_read_result("fs1", degraded, db) is None
    fragment = {"book_title": "乙书", "chapters_returned": [1],
                "chapter_index": [{"chapter_number": 1, "title": "片段 1"}],
                "available_chapters": "1-1（共 1 章）", "has_more": False}
    assert fusion_state.record_read_result("fs1", fragment, db) is None
    assert fusion_state.coverage_degraded("fs1", db)[0]["title"] == "乙书"


def test_quality_block_stops_stage_advance_until_override(db):
    fusion_state.apply_user_turn("fs1", "开始百书熔炼", db)
    fusion_state.apply_user_turn("fs1", "方向选机制反杀", db)  # -> candidates
    fusion_state.save_state("fs1", quality_issues=["候选只有 3 个"], db_path=db)
    st = fusion_state.apply_user_turn("fs1", "我挑候选 2", db)
    assert st["stage"] == "candidates"  # 质检未过不推进
    st = fusion_state.apply_user_turn("fs1", "不管缺项，就这样继续，我挑候选 2", db)
    assert st["stage"] == "expansion" and st["picked_no"] == 2
    assert not st["quality_issues"]
    # 扩写降级后确认进阶段二被挡，强制推进放行
    fusion_state.save_state("fs1", quality_issues=["扩写缺书名"], db_path=db)
    assert fusion_state.apply_user_turn("fs1", "进入阶段二", db)["stage"] == "expansion"
    assert fusion_state.apply_user_turn(
        "fs1", "不管缺项，就这样继续", db)["stage"] == "blueprint"


def test_read_tool_intro_only_returns_degraded_sample(monkeypatch):
    from app.core.agent_tool_registry import AgentToolRegistry, initialize_v10_tools
    from app.services import fusion_workspace_service

    session = {"id": "fses_intro", "assets": [{
        "id": "as_intro", "source_work_title": "乙书", "title": "乙书",
        "source_ref": "", "content": "简介：报警回执必兑现，主角是治安员。",
        "selected": True,
    }]}

    async def _get_session(_sid):
        return session

    monkeypatch.setattr(fusion_workspace_service, "get_session", _get_session)
    initialize_v10_tools()
    read_fn = AgentToolRegistry.get_tool_metadata(
        "read_fusion_source_chapter")["func"]
    res = asyncio.run(read_fn(session_id="fses_intro", book_title="乙书"))
    assert res["degraded"] is True and res["read_level"] == "sample"
    assert res["chapters_returned"] == [] and res["has_more"] is False
    assert "未通读" in res["note"] and "简介" in res["content"]
    search_fn = AgentToolRegistry.get_tool_metadata("search_fusion_source")["func"]
    sres = asyncio.run(search_fn(
        session_id="fses_intro", query="报警回执", book_title="乙书"))
    assert sres["hit_count"] == 0
    assert sres["degraded_books"] == ["乙书"]


def test_supplement_seam_correction_and_no_masking():
    # 复测A：补件声明改定性后，基底/补件引用旧数值不再阻断；
    # 编号模块误抽候选块不掩盖扩写缺项
    from app.core.fusion_quality import validate_fusion_stage1
    body = ("核心脑洞：x。名单封顶 7 级。\n1. **模块一**\n2. **模块二**\n"
            "3. **模块三**\n4. **模块四**\n\n【质检补齐】\n"
            "【更正】「封顶 7 级」改定性，旧数值作废。")
    issues = validate_fusion_stage1(body, "expansion")
    assert not any("封顶" in i for i in issues), issues
    assert not any("重列了候选" in i for i in issues), issues
    assert any("缺交付项" in i or "九模块" in i for i in issues), issues
