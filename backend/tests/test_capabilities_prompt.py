"""T-012 <capabilities> 段：不说谎 / 体量有界 / 确定性 / 开关等价

钉六条：
1. 三档各一份都含 9 个暴露名（7 原语 + 2 元工具），tier 与 label 正确；
2. 不说谎棘轮：段里出现的每个 op 都过 is_key_allowed；且对每档，ceiling_for(tier) 内
   已映射工具的并集与段内「列出 + 计数」逐原语核对，漏一个即红；被禁名单里不许出现
   本档可用命令，被禁项的「列出 + 等 N 项」也必须等于其真实计数；
3. 体量：三档 len(section) <= max_chars（默认 4000），且压缩后计数仍真实；
4. 确定性：同输入两次调用逐位相同；
5. 开关：AGENT_CAPABILITIES_SECTION="0" 时 assistant_tool_loop 产出的 system prompt
   与「功能不存在」基线逐位相同；"1" 时追加在既有内容之后且既有文案一字不改；
6. denied_summary 归类：terminal / system_install → 仅全局，review_chapter（孵化档）
   → 更高档，file_write（孵化档）→ 需 domain_run。
"""
import json
import re

import pytest

from app.core import capabilities_prompt as cp
from app.core.agent_tier import AgentTier, TIER_LABELS, ceiling_for, is_key_allowed
from app.core.tool_primitives import (
    EXPOSED_TOOL_NAMES,
    PRIMITIVES,
    TOOL_TO_PRIMITIVE,
)

_OPS_LINE = re.compile(r"^- ([a-z_]+)（本档可用 (\d+) / 该原语共 (\d+)）：(.*)$")
_DENIED_LINE = re.compile(
    r"^- (更高档|危险仅全局|未映射需 domain_run)（(\d+) 项）：(.*)；原因：.*$"
)
_TIERS = list(AgentTier)


def _parse_primitive_rows(section: str) -> dict:
    """段里的每个原语行 → {avail, total, ops(列出的), more(另 N 个)}。"""
    rows = {}
    for line in section.splitlines():
        m = _OPS_LINE.match(line)
        if not m:
            continue
        name, avail, total, tail = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4)
        if tail.startswith("本档无可用 op"):
            rows[name] = {"avail": avail, "total": total, "ops": [], "more": 0}
            continue
        head, _, rest = tail.partition("；另 ")
        more = 0
        if rest:
            found = re.match(r"(\d+) 个用 domain_help", rest)
            assert found, "压缩尾巴格式变了，计数不可解析: %r" % rest
            more = int(found.group(1))
        rows[name] = {
            "avail": avail,
            "total": total,
            "ops": [op.strip() for op in head.split(",") if op.strip()],
            "more": more,
        }
    return rows


def _ceiling_mapped(tier) -> set:
    """该档 ceiling 内「映射成功」的工具集合（真源：ceiling_for + TOOL_TO_PRIMITIVE）。"""
    return {name for name in ceiling_for(tier).tools if name in TOOL_TO_PRIMITIVE}


def _assert_truthful(tier, section: str) -> None:
    """不说谎棘轮：宣称的每个 op 都确实可用；可用的每个映射工具都被覆盖。"""
    rows = _parse_primitive_rows(section)
    assert set(rows) == set(PRIMITIVES), "原语行缺失: %s" % (set(PRIMITIVES) - set(rows))
    ceiling_mapped = _ceiling_mapped(tier)
    covered = set()
    for name, row in rows.items():
        assert row["total"] == len(PRIMITIVES[name]["tools"]), "%s 声明总数不真实" % name
        assert row["avail"] == len(row["ops"]) + row["more"], (
            "%s 的「列出 + 另 N 个」不等于宣称可用数 %d" % (name, row["avail"])
        )
        for op in row["ops"]:
            assert TOOL_TO_PRIMITIVE.get(op) == name, "%s 不属于原语 %s" % (op, name)
            assert is_key_allowed(tier, op), "%s 宣称可用但本档无权" % op
        expected = {t for t in PRIMITIVES[name]["tools"] if t in ceiling_mapped}
        assert row["avail"] == len(expected), (
            "原语 %s 宣称可用 %d 个，真源是 %d 个（漏一个即红）"
            % (name, row["avail"], len(expected))
        )
        assert set(row["ops"]) <= expected, "%s 列了真源里没有的 op" % name
        covered |= expected
    assert covered == ceiling_mapped, (
        "ceiling 内已映射工具被漏掉: %s" % sorted(ceiling_mapped - covered)
    )
    assert "共 %d 个命令" % len(ceiling_mapped) in section, "段内总计数不真实"
    for line in section.splitlines():
        m = _DENIED_LINE.match(line)
        if not m:
            continue
        body = m.group(3)
        more = re.search(r" 等 (\d+) 项$", body)
        rest = int(more.group(1)) if more else 0
        names_part = body[: more.start()] if more else body
        if names_part.strip() == "（无）":
            continue
        names = [n.strip() for n in names_part.split(",") if n.strip()]
        assert len(names) + rest == int(m.group(2)), "被禁组计数不真实: %r" % body
        for name in names:
            assert not is_key_allowed(tier, name), "%s 被列为禁用但本档其实可用" % name


@pytest.mark.parametrize("tier", _TIERS)
def test_section_names_all_nine_exposed_tools_and_tier_attrs(tier):
    section = cp.build_capabilities_section(tier=tier)
    for name in EXPOSED_TOOL_NAMES:
        assert name in section, "缺暴露名 %s" % name
    assert len(EXPOSED_TOOL_NAMES) == 9
    assert 'tier="%s"' % tier.value in section
    assert 'label="%s"' % TIER_LABELS[tier] in section
    assert section.startswith("<capabilities ")
    assert section.endswith("</capabilities>")


@pytest.mark.parametrize("tier", _TIERS)
def test_no_lie_ratchet(tier):
    _assert_truthful(tier, cp.build_capabilities_section(tier=tier))


def test_section_within_char_budget():
    lengths = {}
    for tier in _TIERS:
        length = len(cp.build_capabilities_section(tier=tier))
        lengths[tier.value] = length
        assert length <= cp.DEFAULT_MAX_CHARS, "%s 段 %d 字符超限" % (tier.value, length)
    print("三档字符数:", json.dumps(lengths, ensure_ascii=False))


@pytest.mark.parametrize("tier", _TIERS)
def test_deterministic_same_input_same_string(tier):
    first = cp.build_capabilities_section(tier=tier)
    cp.denied_summary(tier)  # 中间穿插别的调用，不得影响结果
    second = cp.build_capabilities_section(tier=tier)
    third = cp.build_capabilities_section(tier=tier.value)
    assert first == second == third


@pytest.mark.parametrize("max_chars", [4000, 2500, 1500, 400])
def test_compression_bounded_and_still_truthful(max_chars):
    for tier in _TIERS:
        section = cp.build_capabilities_section(tier=tier, max_chars=max_chars)
        assert len(section) <= max_chars, "%s/%d 段超限 %d" % (tier.value, max_chars, len(section))
        assert 'tier="%s"' % tier.value in section
        if all(name in section for name in PRIMITIVES):
            _assert_truthful(tier, section)


def test_registry_index_narrows_claims_without_lying():
    index = {"query_novels": {}, "save_chapter_content": {}, "terminal": {}}
    section = cp.build_capabilities_section(tier=AgentTier.CREATIVE, registry_index=index)
    rows = _parse_primitive_rows(section)
    listed = [op for row in rows.values() for op in row["ops"]]
    assert listed, "收窄宣称面后仍应列出真实在册的命令"
    assert set(listed) <= set(index), "宣称了注册表索引里没有的命令: %s" % listed
    assert "query_novels" in listed
    for name in listed:
        assert is_key_allowed(AgentTier.CREATIVE, name)


def test_denied_summary_classification():
    inc = {g["reason"]: g for g in cp.denied_summary(AgentTier.INCUBATION, limit=0)}
    assert set(inc) == {cp.REASON_HIGHER_TIER, cp.REASON_GLOBAL_ONLY, cp.REASON_DOMAIN_RUN}
    assert "terminal" in inc[cp.REASON_GLOBAL_ONLY]["tools"]
    assert "system_install" in inc[cp.REASON_GLOBAL_ONLY]["tools"]
    assert "review_chapter" in inc[cp.REASON_HIGHER_TIER]["tools"]
    assert "file_write" in inc[cp.REASON_DOMAIN_RUN]["tools"]
    # 互斥：一条被禁命令只出现在一个桶里
    flat = [name for group in inc.values() for name in group["tools"]]
    assert len(flat) == len(set(flat))
    # 每条被禁命令确实不可用；每条可用命令都不在名单里
    for name in flat:
        assert not is_key_allowed(AgentTier.INCUBATION, name)
    # 固定顺序（确定性）+ limit 只截名字不改计数
    assert [g["reason"] for g in cp.denied_summary(AgentTier.INCUBATION)] == [
        cp.REASON_HIGHER_TIER,
        cp.REASON_GLOBAL_ONLY,
        cp.REASON_DOMAIN_RUN,
    ]
    limited = {g["reason"]: g for g in cp.denied_summary(AgentTier.INCUBATION, limit=3)}
    for reason, group in limited.items():
        assert group["count"] == inc[reason]["count"]
        assert len(group["tools"]) == min(3, inc[reason]["count"])
    # 全局档与注册表同宽 → 无被禁能力
    assert cp.denied_summary(AgentTier.GLOBAL) == [], "全局档不该有被禁项"
    # 创作档里的 file_write 是放行的（不作为被禁项出现）
    cre = {g["reason"]: g for g in cp.denied_summary(AgentTier.CREATIVE, limit=0)}
    assert "file_write" not in [n for g in cre.values() for n in g["tools"]]
    assert is_key_allowed(AgentTier.CREATIVE, "file_write")


# ============================================================
# 开关：assistant_tool_loop 组 system prompt 处的等价性
# ============================================================

def _make_emit(events):
    async def emit(event_type, data):
        events.append((event_type, data))
        yield "data: %s\n\n" % json.dumps({"type": event_type, **data}, ensure_ascii=False)

    return emit


def _patch_registry(monkeypatch):
    from app.core.agent_tool_registry import AgentToolRegistry

    meta = [
        {
            "name": "web_search",
            "description": "搜索互联网",
            "category": "search",
            "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
            "permission_level": "READ",
        },
        {
            "name": "query_characters",
            "description": "查询角色",
            "category": "narrative",
            "parameters": {"type": "object", "properties": {"novel_id": {"type": "string"}}, "required": ["novel_id"]},
            "permission_level": "READ",
        },
    ]
    registry = {
        "web_search": {"name": "web_search", "category": "search", "permission_level": "READ"},
        "query_characters": {"name": "query_characters", "category": "narrative", "permission_level": "READ"},
    }
    monkeypatch.setattr(AgentToolRegistry, "get_all_tools_metadata", classmethod(lambda cls: meta))
    monkeypatch.setattr(
        AgentToolRegistry, "get_read_only_tool_names", classmethod(lambda cls: {"web_search", "query_characters"})
    )
    monkeypatch.setattr(AgentToolRegistry, "_registry", registry)

    async def fake_execute(cls, name, args, preview_mode=False):
        return {"success": True, "data": {}}

    monkeypatch.setattr(AgentToolRegistry, "execute_tool", classmethod(fake_execute))


def _patch_llm(monkeypatch, calls):
    async def fake_llm(messages, **kwargs):
        calls.append([m.get("content", "") for m in messages])
        return {"content": "<DONE>", "tool_calls": [], "finish_reason": "stop"}

    monkeypatch.setattr("app.core.llm_helper.call_llm_structured", fake_llm)


async def _system_prompt(monkeypatch, flag: str, tier: str = "incubation") -> str:
    """跑一轮真实 tool loop，取模型实际收到的第一条 system 消息。"""
    from app.core.assistant_tool_loop import AssistantToolOutcome, run_assistant_tool_loop

    monkeypatch.setenv(cp.CAPABILITIES_ENV, flag)
    _patch_registry(monkeypatch)
    calls = []
    _patch_llm(monkeypatch, calls)
    events = []
    async for _ in run_assistant_tool_loop(
        user_message="你好",
        history_messages=[],
        novel_id=None,
        emit=_make_emit(events),
        outcome=AssistantToolOutcome(),
        provider="deepseek",
        api_key="k",
        base_url="https://api.test/v1",
        model="test-model",
        tier=tier,
    ):
        pass
    assert calls, "模型一轮输入都没收到，测试前提不成立"
    return calls[0][0]


@pytest.mark.asyncio
async def test_switch_off_keeps_system_prompt_bit_identical(monkeypatch):
    off = await _system_prompt(monkeypatch, "0")
    assert "<capabilities" not in off
    # 基线 = 功能不存在（把追加函数换成恒等函数）后同参数再跑一次
    monkeypatch.setattr(cp, "append_capabilities_section", lambda prompt, tier: prompt)
    baseline = await _system_prompt(monkeypatch, "0")
    assert off == baseline, "关掉开关后 system prompt 必须与不带该功能时完全一致"
    # 关闭时连段都不该算（否则说明「关闭」只是不拼进去）
    monkeypatch.setattr(
        cp, "build_capabilities_section", lambda **kwargs: pytest.fail("关闭时不许计算 capabilities 段")
    )
    monkeypatch.undo()
    assert await _system_prompt(monkeypatch, "0") == off


@pytest.mark.asyncio
async def test_switch_on_appends_after_existing_content(monkeypatch):
    off = await _system_prompt(monkeypatch, "0")
    on = await _system_prompt(monkeypatch, "1")
    section = cp.build_capabilities_section(tier="incubation")
    assert on == off + "\n\n" + section, "追加位置必须在既有内容之后且一字不改"
    assert '<capabilities tier="incubation" label="%s">' % TIER_LABELS[AgentTier.INCUBATION] in on


def test_append_helper_returns_same_object_when_disabled(monkeypatch):
    monkeypatch.setenv(cp.CAPABILITIES_ENV, "0")
    prompt = "既有 system prompt"
    assert cp.append_capabilities_section(prompt, "creative") is prompt
    monkeypatch.setenv(cp.CAPABILITIES_ENV, "1")
    appended = cp.append_capabilities_section(prompt, "creative")
    assert appended.startswith(prompt) and "<capabilities" in appended


def test_flag_default_is_off(monkeypatch):
    monkeypatch.delenv(cp.CAPABILITIES_ENV, raising=False)
    assert cp.capabilities_section_enabled() is False
    assert cp.capabilities_section_enabled({}) is False
    assert cp.capabilities_section_enabled({cp.CAPABILITIES_ENV: "1"}) is True
    assert cp.capabilities_section_enabled({cp.CAPABILITIES_ENV: "true"}) is False
