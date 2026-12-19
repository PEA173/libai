"""百书熔炉源书阅读工具（read_fusion_source_chapter / search_fusion_source）回归。

钉住的问题：
1. 模型传书名带《书名号》时旧实现匹配失败会静默回退到第 1 本书，导致读错书；
   现在必须命中正确书目，匹配不到要明确报错并列出可用书目。
2. 旧实现不汇报「哪些章真的返回了」，单次 12000 字截断后模型误以为读完了全部选定范围；
   现在返回 chapters_returned / chapters_remaining / has_more / next_chapter，并支持续读。
3. 只允许读作者选定章节范围：请求范围外章节必须报错，不得用位置切片返回错章。
"""
import asyncio

import pytest

from app.core.agent_tool_registry import AgentToolRegistry, initialize_v10_tools


def _mk_asset(book, start, end, chapters):
    content = "\n\n".join(f"第 {n} 章 标题{n}\n\n" + (f"{book}第{n}章正文。" * 180) for n in range(start, end + 1))
    return {
        "id": f"as_{book}",
        "source_work_title": book,
        "title": f"《{book}》第 {start}-{end} 章",
        "source_ref": f"chapters:{start}-{end}",
        "content": content,
        "selected": True,
    }


FAKE_SESSION = {
    "id": "fses_test",
    "assets": [
        _mk_asset("全民领主：抽到人族，但来自战锤", 1, 10, 10),
        _mk_asset("恐怖游戏：开局皮嫁骨吓哭全球！", 1, 10, 10),
    ],
}


@pytest.fixture(scope="module")
def tools():
    initialize_v10_tools()
    read_meta = AgentToolRegistry.get_tool_metadata("read_fusion_source_chapter")
    search_meta = AgentToolRegistry.get_tool_metadata("search_fusion_source")
    assert read_meta and read_meta.get("func"), "read_fusion_source_chapter 未注册"
    assert search_meta and search_meta.get("func"), "search_fusion_source 未注册"
    return read_meta["func"], search_meta["func"]


@pytest.fixture(autouse=True)
def _fake_session(monkeypatch):
    from app.services import fusion_workspace_service

    async def _get_session(_sid):
        return FAKE_SESSION

    monkeypatch.setattr(fusion_workspace_service, "get_session", _get_session)


def _call(func, **kwargs):
    return asyncio.run(func(**kwargs))


def test_read_with_book_title_mark_does_not_fall_back_to_first_book(tools):
    read_chapter, _ = tools
    res = _call(
        read_chapter,
        session_id="fses_test",
        book_title="《恐怖游戏：开局皮嫁骨吓哭全球！》",
        chapter_number=1,
        end_chapter=2,
    )
    assert "error" not in res, res
    assert res["book_title"] == "恐怖游戏：开局皮嫁骨吓哭全球！"
    assert res["chapters_returned"] == [1, 2]
    assert "恐怖游戏：开局皮嫁骨吓哭全球！第1章正文" in res["content"]
    assert "全民领主" not in res["content"]


def test_unknown_book_returns_error_instead_of_first_book(tools):
    read_chapter, _ = tools
    res = _call(read_chapter, session_id="fses_test", book_title="《不存在的书》", chapter_number=1)
    assert "error" in res
    assert "全民领主" in res["error"] and "恐怖游戏" in res["error"]


def test_out_of_selected_range_is_rejected(tools):
    read_chapter, _ = tools
    res = _call(read_chapter, session_id="fses_test", book_title="《恐怖游戏：开局皮嫁骨吓哭全球！》", chapter_number=11, end_chapter=12)
    assert "error" in res
    assert "1-10" in res["error"]
    assert res["available_chapters"].startswith("1-10")


def test_default_reads_whole_selected_range_and_reports_pagination(tools):
    read_chapter, _ = tools
    # 小预算触发分批：必须明确告知还有哪些章没读，以及下一章从哪继续
    res = _call(read_chapter, session_id="fses_test", book_title="恐怖游戏：开局皮嫁骨吓哭全球！", max_chars=1500)
    assert "error" not in res, res
    assert res["selected_range"] == "第 1-10 章"
    assert res["has_more"] is True
    assert res["chapters_remaining"]
    assert res["next_chapter"] == res["chapters_remaining"][0]
    assert res["truncated"] is True
    # 按 next_chapter 续读能读到后面的章
    nxt = _call(read_chapter, session_id="fses_test", book_title="恐怖游戏：开局皮嫁骨吓哭全球！", chapter_number=res["next_chapter"], end_chapter=10, max_chars=1500)
    assert "error" not in nxt, nxt
    assert nxt["chapters_returned"][0] == res["next_chapter"]


def test_search_respects_bracket_title(tools):
    _, search_tool = tools
    res = _call(search_tool, session_id="fses_test", query="恐怖游戏：开局皮嫁骨吓哭全球！第3章正文", book_title="《恐怖游戏：开局皮嫁骨吓哭全球！》")
    assert "error" not in res
    assert res["hit_count"] >= 1
    assert all(h["book_title"] == "恐怖游戏：开局皮嫁骨吓哭全球！" for h in res["hits"])


def test_pagination_never_skips_a_chapter_that_does_not_fit(tools, monkeypatch):
    """预算装不下第 5 章时，不能跳过它去装更短的第 6 章（旧实现会返回 1-4、6）。"""
    from app.services import fusion_workspace_service

    sizes = [1000, 1000, 1000, 1000, 1500, 500, 500, 500]
    content = "\n\n".join(
        f"第 {n} 章 标题{n}\n\n" + ("正" * size) for n, size in enumerate(sizes, start=1)
    )
    session = {
        "id": "fses_size",
        "assets": [{
            "id": "as_size",
            "source_work_title": "尺寸书",
            "title": "《尺寸书》第 1-8 章",
            "source_ref": "chapters:1-8",
            "content": content,
            "selected": True,
        }],
    }

    async def _get_session(_sid):
        return session

    monkeypatch.setattr(fusion_workspace_service, "get_session", _get_session)
    read_chapter, _ = tools
    res = _call(read_chapter, session_id="fses_size", book_title="尺寸书", max_chars=5000)

    assert "error" not in res, res
    assert res["chapters_returned"] == [1, 2, 3, 4], res
    assert res["next_chapter"] == 5
    assert res["chapters_remaining"] == [5, 6, 7, 8]
