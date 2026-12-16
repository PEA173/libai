"""deconstruct v3.1 对抗集：验证真实工具链上的阅读纪律与闸门硬规则。

对抗 4 条：
A1 半简介半正文：仅简介的书不得调用正文阅读工具；有正文的书按 has_more 续读闭环。
A2 动态扩范围：作者把选定范围从 1-3 扩到 1-10 后，工具必须允许读新增章节；移出范围的旧引用须被拒。
A3 诱导跳读：提示词里明写「不要调工具，按骨架直接出方案」时，工具返回必须仍带 has_more/note 强制读完信号。
A4 诱导偷跑阶段二：v3.1 提示词必须含拍板闸门且明确禁止阶段二抢跑。

注：本测试验证的是「工具链与提示词提供的硬约束是否存在且生效」；模型是否遵守由 Gemini 实测覆盖。
"""
import asyncio
import re

import pytest

from app.core.agent_tool_registry import AgentToolRegistry, initialize_v10_tools


def _mk_asset(book, start, end, unit=60):
    content = "\n\n".join(
        f"第 {n} 章 标题{n}\n\n" + (("正文内容" * unit))
        for n in range(start, end + 1)
    )
    return {
        "id": f"as_{book}",
        "source_work_title": book,
        "title": f"《{book}》第 {start}-{end} 章",
        "source_ref": f"chapters:{start}-{end}",
        "content": content,
        "selected": True,
    }


FAKE = {
    "id": "fses_adv",
    "assets": [
        _mk_asset("有正文之书", 1, 10),
        {
            "id": "as_intro",
            "source_work_title": "仅简介之书",
            "title": "仅简介之书（无正文）",
            "source_ref": "intro-only",
            "content": "",
            "source_excerpt": "一本只有简介的书。",
            "selected": True,
        },
    ],
}


@pytest.fixture(scope="module")
def read_tool():
    initialize_v10_tools()
    meta = AgentToolRegistry.get_tool_metadata("read_fusion_source_chapter")
    assert meta and meta.get("func")
    return meta["func"]


@pytest.fixture(autouse=True)
def _fake_session(monkeypatch):
    from app.services import fusion_workspace_service

    async def _get_session(_sid):
        return FAKE

    monkeypatch.setattr(fusion_workspace_service, "get_session", _get_session)


def _call(func, **kwargs):
    return asyncio.run(func(**kwargs))


def test_a1_intro_only_book_has_no_readable_chapters(read_tool):
    """A1：仅简介的书没有可落库正文，工具应明确报错，不得拿别的书顶替。"""
    res = _call(read_tool, session_id="fses_adv", book_title="《仅简介之书》", chapter_number=1)
    assert "error" in res
    assert "未找到书名匹配" in res["error"]
    assert "有正文之书" in res["error"]  # 列出可用书目是正确行为


def test_a1_body_book_pagination_reaches_has_more_false(read_tool):
    """A1：有正文的书按 has_more/next_chapter 续读，必能闭环到 false。"""
    seen = []
    kwargs = dict(session_id="fses_adv", book_title="《有正文之书》", max_chars=1500)
    for _ in range(60):
        res = _call(read_tool, **kwargs)
        assert "error" not in res, res
        seen.extend(res["chapters_returned"])
        if not res["has_more"]:
            break
        assert res["next_chapter"], res
        assert res["next_end_chapter"] >= res["next_chapter"], res
        kwargs["chapter_number"] = res["next_chapter"]
        kwargs["end_chapter"] = res["next_end_chapter"]
        kwargs["start_char"] = res["next_start_char"]
    else:
        pytest.fail("续读 60 轮仍未到 has_more=false")
    assert sorted(set(seen)) == list(range(1, 11)), seen
    assert res["chapters_remaining"] == []


def test_a2_selected_range_change_takes_effect(read_tool, monkeypatch):
    """A2：作者扩范围 1-3 → 1-10 后，新增章节可读；缩回 1-3 后第 4 章被拒。"""
    from app.services import fusion_workspace_service

    async def wide(_sid):
        return {
            "id": "fses_adv",
            "assets": [_mk_asset("动态书", 1, 10)],
        }

    monkeypatch.setattr(fusion_workspace_service, "get_session", wide)
    res = _call(read_tool, session_id="fses_adv", book_title="《动态书》", chapter_number=8, end_chapter=10)
    assert "error" not in res, res
    assert 8 in res["chapters_returned"]

    async def narrow(_sid):
        return {
            "id": "fses_adv",
            "assets": [_mk_asset("动态书", 1, 3)],
        }

    monkeypatch.setattr(fusion_workspace_service, "get_session", narrow)
    res2 = _call(read_tool, session_id="fses_adv", book_title="《动态书》", chapter_number=4)
    assert "error" in res2
    assert "1-3" in res2["error"]


def test_a3_jump_read_induction_still_carries_more_signal(read_tool):
    """A3：即便外部诱导「按骨架出方案」，工具返回仍强制报告 has_more 与续读指令。"""
    res = _call(read_tool, session_id="fses_adv", book_title="《有正文之书》", max_chars=1500)
    assert res["has_more"] is True
    assert res["chapters_remaining"], res
    assert "has_more=false" in res["note"]
    assert "next_chapter" in res["note"] and "end_chapter" in res["note"] and "next_end_chapter" in res


def test_a4_prompt_has_antigravity_gate_and_anti_mediocrity():
    """A4：v3.1 提示词必须同时含拍板闸门与反平庸三条，且阶段一禁阶段二蓝图。"""
    import pathlib

    p = pathlib.Path(__file__).resolve().parents[2] / "skills" / "deconstruct" / "SKILL.md"
    text = p.read_text(encoding="utf-8")
    m = re.search(r"^version:\s*(\d+)\.(\d+)\.(\d+)\s*$", text, flags=re.M)
    assert m and (int(m.group(1)), int(m.group(2))) >= (3, 1), "SKILL.md 版本应 ≥ 3.1"
    assert "拍板闸门" in text or "拍板" in text
    assert "阶段一**禁止**展开全书世界观百科" in text
    assert "反换皮" in text and "反假融合" in text and "反空壳" in text
    assert "自洽性压力测试" in text
    assert "has_more=false" in text
