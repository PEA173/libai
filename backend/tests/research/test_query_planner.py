"""
Test: Query Planner - structure and max_queries
"""
import pytest
from app.services.research.task_detector import detect_task
from app.services.research.query_planner import build_plan
from app.services.research.models import TaskType

def test_s0_plan_single():
    task = detect_task("起点中文网的网址是什么？")
    plan = build_plan(task, "起点中文网的网址是什么？")
    assert len(plan.queries) == 1
    assert plan.max_queries == 1

def test_s1_plan_single():
    task = detect_task("帮我搜索一下最近关于 AI Agent 的重要新闻。")
    plan = build_plan(task, "帮我搜索一下最近关于 AI Agent 的重要新闻。")
    assert len(plan.queries) == 1
    assert plan.max_queries == 1

def test_s2_plan_max3():
    task = detect_task("帮我找 5 本真正的都市高武小说，不要纯玄幻，也不要异世界高武。")
    plan = build_plan(task, "帮我找 5 本真正的都市高武小说，不要纯玄幻，也不要异世界高武。")
    assert plan.task_type == TaskType.S2_FILTERED_RETRIEVAL
    assert len(plan.queries) <= 3
    assert len(plan.queries) >= 2
    assert any("都市高武" in q for q in plan.queries)

def test_s2_filtered_with_constraints():
    q = "找 5 本目前还在连载、都市背景、高武题材、字数超过 100 万字的网文。"
    task = detect_task(q)
    plan = build_plan(task, q)
    assert len(plan.queries) <= 3
    assert "连载" in str(plan.queries) or "100万" in str(plan.queries)

def test_s3_rank_plan_4():
    q = "给我找一下起点的男频都市高武榜单。"
    task = detect_task(q)
    plan = build_plan(task, q)
    assert plan.task_type == TaskType.S3_VERIFIED_RESEARCH
    assert len(plan.queries) <= 4
    assert any("起点" in qq for qq in plan.queries)

def test_s3_compare_plan():
    q = "帮我比较目前主流 GPT、Claude、Gemini 模型在长上下文、代码、联网研究三个方向的能力。"
    task = detect_task(q)
    plan = build_plan(task, q)
    assert len(plan.queries) == 4
    assert any("GPT" in qq or "Claude" in qq for qq in plan.queries)

def test_s4_deep_plan_6():
    q = "帮我研究都市高武这个题材为什么容易吸引读者。要求：1. 找近期热门作品 2. 分析共同设定 3. 分析升级体系 4. 分析爽点 5. 分析读者需求 6. 最后给我一份写作建议"
    task = detect_task(q)
    plan = build_plan(task, q)
    assert plan.task_type == TaskType.S4_DEEP_RESEARCH
    assert len(plan.queries) <= 6
    assert len(plan.queries) >= 3

def test_plan_dedup():
    task = detect_task("帮我找 5 本都市高武 非系统流 排除")
    plan = build_plan(task, "帮我找 5 本都市高武 非系统流")
    assert len(plan.queries) == len(set(plan.queries))

def test_plan_dynamic_not_hardcoded():
    # 不同输入产生不同 queries
    t1 = detect_task("找5本都市高武 连载 100万字")
    p1 = build_plan(t1, "找5本都市高武 连载 100万字")
    t2 = detect_task("帮我比较 GPT Claude")
    p2 = build_plan(t2, "帮我比较 GPT Claude")
    assert p1.queries != p2.queries

def test_constraints_extracted():
    q = "帮我找 10 本真正符合都市高武 + 现代中国背景 + 非系统流的小说。"
    task = detect_task(q)
    plan = build_plan(task, q)
    assert "非系统流" in plan.constraints or "都市" in plan.constraints
