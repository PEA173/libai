"""
Test: Research Task Detector - coverage for S0/S1/S2/S3/S4 + NO_TOOL not killing
"""
import pytest
from app.services.research.task_detector import detect_task
from app.services.research.models import TaskType

def test_s0_simple_fact():
    task = detect_task("起点中文网的网址是什么？")
    assert task.task_type == TaskType.S0_SIMPLE_FACT
    assert task.research_required is False
    assert task.complexity_score <= 1

def test_s1_simple_web():
    task = detect_task("帮我搜索一下最近关于 AI Agent 的重要新闻。")
    assert task.task_type == TaskType.S1_SIMPLE_WEB
    assert task.research_required is False

def test_s2_filtered_retrieval_5books():
    task = detect_task("帮我找 5 本真正的都市高武小说，不要纯玄幻，也不要异世界高武。")
    assert task.task_type == TaskType.S2_FILTERED_RETRIEVAL
    assert task.research_required is True
    assert task.max_queries == 3

def test_s2_with_constraints():
    task = detect_task("找 5 本目前还在连载、都市背景、高武题材、字数超过 100 万字的网文。")
    assert task.task_type in (TaskType.S2_FILTERED_RETRIEVAL, TaskType.S3_VERIFIED_RESEARCH)
    assert task.research_required is True
    assert "连载" in task.constraints or "字数>100万" in task.constraints

def test_s3_rank():
    task = detect_task("给我找一下起点的男频都市高武榜单。")
    assert task.task_type == TaskType.S3_VERIFIED_RESEARCH
    assert task.research_required is True
    assert task.max_queries == 4

def test_s3_verify_3sources():
    task = detect_task("帮我确认AI Agent 正在成为 2026 年开发者最重要的工作方式这个说法有没有依据。至少找 3 个来源验证。")
    assert task.task_type == TaskType.S3_VERIFIED_RESEARCH
    assert task.sources_required >= 3

def test_s3_compare():
    task = detect_task("帮我比较目前主流 GPT、Claude、Gemini 模型在长上下文、代码、联网研究三个方向的能力。")
    assert task.task_type == TaskType.S3_VERIFIED_RESEARCH
    assert task.research_required is True

def test_s4_deep_research():
    task = detect_task("帮我研究都市高武这个题材为什么容易吸引读者。要求：1. 找近期热门作品 2. 分析共同设定 3. 分析升级体系 4. 分析爽点 5. 分析读者需求 6. 最后给我一份写作建议")
    assert task.task_type == TaskType.S4_DEEP_RESEARCH
    assert task.max_queries == 6

def test_s4_industry():
    task = detect_task("我想判断都市高武是不是现在网文值得写的方向。你自己决定需要查什么，最后给我一个明确结论。")
    assert task.task_type == TaskType.S4_DEEP_RESEARCH
    assert task.research_required is True

def test_no_tool_not_killed_polish():
    task = detect_task("帮我润色这一段文字，让它更流畅")
    assert task.task_type == TaskType.S0_SIMPLE_FACT
    assert task.research_required is False

def test_no_tool_not_killed_chat():
    task = detect_task("你好，今天怎么样？")
    assert task.task_type == TaskType.S0_SIMPLE_FACT
    assert task.research_required is False

def test_simple_fact_not_s3():
    task = detect_task("最近天气怎么样")
    # 只是“最近”但无研究语义，应为 S1 而非 S4
    assert task.task_type in (TaskType.S0_SIMPLE_FACT, TaskType.S1_SIMPLE_WEB)
    assert task.task_type != TaskType.S4_DEEP_RESEARCH

def test_threshold_interpretability():
    # 验证复杂度分数可解释
    t1 = detect_task("起点网址")
    t2 = detect_task("帮我找5本都市高武")
    t3 = detect_task("给我找起点榜单 Top 10 比较验证")
    assert t1.complexity_score < t2.complexity_score < t3.complexity_score
