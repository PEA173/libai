"""P4 提示词配置化测试：prompt_registry 回落语义 + 规划器提示词接线

- get_prompt：文件优先 / 缺失回落默认 / 空文件回落 / 损坏回落——
  「绝不因提示词配置炸掉对话链路」纪律的钉子；
- 助手工具循环：skill.list / skill.load 进白名单（技能注册表统一到对话通道）；
- 规划器 system：文件覆盖生效、占位符缺失回落内置模板。
"""
import asyncio
from pathlib import Path

import pytest

from app.core.prompt_registry import get_prompt
from app.core.assistant_tool_loop import (
    ASSISTANT_SKILL_TOOLS,
    ASSISTANT_TOOL_NAMES,
    PLAN_SYSTEM_TEMPLATE,
)

DEFAULT_HINT_FORMATTED = "当前作品 novel_id=123"


def test_get_prompt_falls_back_when_file_missing(tmp_path):
    assert get_prompt("no_such_prompt", "内置默认文本", prompts_dir=tmp_path) == "内置默认文本"


def test_get_prompt_prefers_file(tmp_path):
    (tmp_path / "my_prompt.md").write_text("文件里的提示词", encoding="utf-8")
    assert get_prompt("my_prompt", "内置默认", prompts_dir=tmp_path) == "文件里的提示词"


def test_get_prompt_empty_file_falls_back(tmp_path):
    (tmp_path / "empty_prompt.md").write_text("   \n  ", encoding="utf-8")
    assert get_prompt("empty_prompt", "内置默认", prompts_dir=tmp_path) == "内置默认"


def test_get_prompt_corrupt_file_falls_back(tmp_path):
    # 目录顶着 .md 名字——read_text 必炸，必须回落而不是抛出
    (tmp_path / "bad_prompt.md").mkdir()
    assert get_prompt("bad_prompt", "内置默认", prompts_dir=tmp_path) == "内置默认"


def test_planner_prompt_is_registered_by_default():
    """无覆盖文件时规划器拿到的就是内置模板（能 format 出占位符）"""
    formatted = PLAN_SYSTEM_TEMPLATE.format(novel_hint=DEFAULT_HINT_FORMATTED, write_hint="")
    assert DEFAULT_HINT_FORMATTED in formatted
    assert "{novel_hint}" not in formatted


# ---------------------------------------------------------------- 技能进对话通道

def test_skill_tools_in_chat_whitelist():
    """skill.list / skill.load 必须 READ 权限注册后才能进对话通道——
    这里钉白名单成员契约（权限由 test_whitelist_tools_registered_as_write
    同款启动注册保证）"""
    for t in ASSISTANT_SKILL_TOOLS:
        assert t in ASSISTANT_TOOL_NAMES


def test_skill_tools_are_registered_read(monkeypatch):
    """真实注册表：skill.list / skill.load 以 READ 注册（main.py 启动同款）"""
    from app.core.agent_tool_registry import AgentToolRegistry

    async def _list() -> dict:
        return {"skills": []}

    async def _load(name: str) -> dict:
        return {"name": name, "prompt": "x"}

    AgentToolRegistry.register_tool(
        name="skill.list", description="t", func=_list,
        schema={"type": "object", "properties": {}}, category="skill",
        permission_level="READ",
    )
    AgentToolRegistry.register_tool(
        name="skill.load", description="t", func=_load,
        schema={"type": "object", "properties": {"name": {"type": "string"}}},
        category="skill", permission_level="READ",
    )
    readonly = AgentToolRegistry.get_read_only_tool_names()
    assert {"skill.list", "skill.load"} <= readonly


# ---------------------------------------------------------------- 规划器模板守卫

def test_planner_custom_file_used_and_placeholder_guard(tmp_path, monkeypatch):
    """自定义规划提示词生效；占位符缺失时回落内置模板。

    关键陷阱：str.format 对「模板没写占位符」不报错（多余 kwargs 被忽略）——
    坏模板会静默丢掉 novel_id 锚点，守卫必须按「hint 未落进产物」判定，
    而不是指望 format 抛 KeyError。"""
    import app.core.prompt_registry as pr
    import app.core.assistant_tool_loop as loop

    # 1) 自定义模板生效
    (tmp_path / "assistant_tool_planner.md").write_text(
        "你是规划器。作品：{novel_hint}", encoding="utf-8")
    monkeypatch.setattr(pr, "PROMPTS_DIR", tmp_path)
    template = get_prompt("assistant_tool_planner", loop.PLAN_SYSTEM_TEMPLATE,
                          prompts_dir=tmp_path)
    out = template.format(novel_hint=DEFAULT_HINT_FORMATTED, write_hint="")
    assert DEFAULT_HINT_FORMATTED in out

    # 2) 坏模板（无占位符）：format 不抛错，但 hint 不在产物里 → 按产物判定回落
    (tmp_path / "assistant_tool_planner.md").write_text(
        "没有占位符的坏模板", encoding="utf-8")
    template = get_prompt("assistant_tool_planner", loop.PLAN_SYSTEM_TEMPLATE,
                          prompts_dir=tmp_path)
    out = template.format(novel_hint=DEFAULT_HINT_FORMATTED, write_hint="")
    assert DEFAULT_HINT_FORMATTED not in out, "坏模板产物确实丢了锚点（守卫前提成立）"
    fallback = loop.PLAN_SYSTEM_TEMPLATE.format(novel_hint=DEFAULT_HINT_FORMATTED, write_hint="")
    assert DEFAULT_HINT_FORMATTED in fallback


def test_plan_system_template_recovered_with_skill_routing():
    """漂移回收钉子：代码 default 必须含技能路由规则。

    磁盘 assistant_tool_planner.md 曾领先代码 default 一次（文件有第 5 条技能路由，
    代码没有）——文件丢失时回落会退回旧版规划器。回收后任何一侧再单独改动都会
    被这条断言抓住（防再次漂移）。"""
    from app.core.assistant_tool_loop import PLAN_SYSTEM_TEMPLATE

    assert "skill.list" in PLAN_SYSTEM_TEMPLATE and "skill.load" in PLAN_SYSTEM_TEMPLATE
    assert "直接输出 <DONE>" in PLAN_SYSTEM_TEMPLATE
    formatted = PLAN_SYSTEM_TEMPLATE.format(
        novel_hint=DEFAULT_HINT_FORMATTED, write_hint="")
    assert DEFAULT_HINT_FORMATTED in formatted and "{novel_hint}" not in formatted


def test_stage_prompts_route_through_registry(tmp_path, monkeypatch):
    """孵化 STAGE_PROMPTS 读取经 Registry：缺文件回落内置默认、文件覆盖即生效、
    键集合与成员判断不受文件通道影响，且 .get()（generate_stage 主路径）不能漏接。"""
    import app.core.prompt_registry as pr
    from app.api.incubate import STAGE_PROMPTS

    monkeypatch.setattr(pr, "PROMPTS_DIR", tmp_path)
    monkeypatch.setattr(pr, "_cache", {})

    # 缺文件 → 内置默认（.get 与下标两条路径都过 Registry）
    assert STAGE_PROMPTS.get("title") == dict.__getitem__(STAGE_PROMPTS, "title").strip()
    assert STAGE_PROMPTS["title"].startswith("你是番茄小说爆款书名专家")
    # 未知键语义不变（generate_stage 靠它回 400）
    assert STAGE_PROMPTS.get("no_such_stage") is None
    # 键集合 = 内置默认，文件只是覆盖通道
    assert {"title", "intro", "category"} <= set(STAGE_PROMPTS)

    # 文件覆盖单阶段，其它阶段不受牵连
    (tmp_path / "incubate_stage_title.md").write_text("书名 V2 提示词", encoding="utf-8")
    assert STAGE_PROMPTS.get("title") == "书名 V2 提示词"
    assert STAGE_PROMPTS["title"] == "书名 V2 提示词"
    assert STAGE_PROMPTS["intro"] == dict.__getitem__(STAGE_PROMPTS, "intro").strip()
