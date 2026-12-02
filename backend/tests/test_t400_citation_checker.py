"""T-400（C-12）：回答里的引用逐条回查 —— 抽取 / 回查 / 预算 / done 事件契约。

真机背景（T-390 实测）：一次「检索 DeepSeek Harness 是什么」的回答给了 5 条来源路径，
4 条真、1 条假（backend\\ags\\agents.md 不存在）。unverified_claims 只查「本轮有没有
工具调用」，**有工具调用 ≠ 引用都对**。本文件钉住补上的那一层。

每一条都是真跑（tmp_path 里真建文件 + 真 os.path.exists；URL 用桩，不出网）。
"""

import asyncio
import json
import time
from pathlib import Path

import pytest

from app.api import ai as ai_api
from app.core import citation_checker as cc


# ------------------------------------------------------------------ a. 抽取

ANSWER_MIX = """检索结论如下。

1. 后端入口在 `backend/app/api/ai.py`。
2. 前端组件在 `ui-frontend/src/components/GlobalAIAssistant.tsx`。
3. 协议说明见 `backend/ags/agents.md`。

来源：`https://example.com/docs`
另一个参考：[旧文档](https://example.com/gone-404)
"""


def test_extract_takes_exactly_the_five_citations():
    """2 真路径 + 1 假路径 + 1 可达 URL + 1 个 404 URL ⇒ 抽取不多不少 5 条。"""
    items = cc.extract_citations(ANSWER_MIX)
    got = [(i["kind"], i["value"]) for i in items]
    assert got == [
        ("path", "backend/app/api/ai.py"),
        ("path", "ui-frontend/src/components/GlobalAIAssistant.tsx"),
        ("path", "backend/ags/agents.md"),
        ("url", "https://example.com/docs"),
        ("url", "https://example.com/gone-404"),
    ]


def test_extract_does_not_swallow_surrounding_text():
    """只抽引用本身：反引号外的正文、行号、标点都不进结果（也不回传正文）。"""
    items = cc.extract_citations(ANSWER_MIX)
    for item in items:
        assert "\n" not in item["value"]
        assert not item["value"].endswith(("。", "`", ")", "]", "，"))


def test_extract_dedupes_slash_and_backslash_spelling():
    """同一个文件的 / 与 \\\\ 两种写法只回查一次（否则会给用户数出两处）。"""
    answer = "见 `docs\\guide.md` 与 `docs/guide.md`"
    assert [i["value"] for i in cc.extract_citations(answer)] == ["docs\\guide.md"]


def test_extract_fenced_block_line_is_a_citation():
    """代码块里**整行**就是路径/URL 才算；夹在代码中间的 token 不算。"""
    answer = "\n".join(
        [
            "```text",
            "backend/app/core/dsh_bridge.py",
            "```",
            "```python",
            "open('backend/app/main.py')  # 这行是代码，不是引用",
            "```",
        ]
    )
    assert [i["value"] for i in cc.extract_citations(answer)] == [
        "backend/app/core/dsh_bridge.py"
    ]


# ------------------------------------------------------------------ b. 回查

def _make_repo(tmp_path: Path) -> Path:
    """真建两份文件（假路径 backend/ags/agents.md 故意不建）。"""
    for rel in (
        "backend/app/api/ai.py",
        "ui-frontend/src/components/GlobalAIAssistant.tsx",
    ):
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x", encoding="utf-8")
    return tmp_path


def test_check_classifies_missing_and_unreachable(tmp_path):
    """真路径 ⇒ verified；假路径 ⇒ missing；URL 桩 404 ⇒ unreachable。"""
    root = _make_repo(tmp_path)

    async def _probe(url: str, timeout_s: float):
        return None if url.endswith("/docs") else "http_404"

    report = asyncio.run(
        cc.check_citations(ANSWER_MIX, roots=[root], url_probe=_probe)
    )
    assert report["total"] == 5
    assert report["verified"] == 3
    assert report["missing"] == ["backend/ags/agents.md"]
    assert report["unreachable"] == ["https://example.com/gone-404"]


def test_check_path_resolution_tries_every_root(tmp_path):
    """相对路径按「仓库根 / 工作区根」逐个试：文件在第二个根下面也要算查到。"""
    other = tmp_path / "work"
    (other / "docs").mkdir(parents=True)
    (other / "docs" / "yyy.md").write_text("x", encoding="utf-8")
    empty_root = tmp_path / "empty"
    empty_root.mkdir()

    report = asyncio.run(
        cc.check_citations("见 `docs/yyy.md`", roots=[empty_root, other])
    )
    assert report == {"total": 1, "verified": 1, "missing": [], "unreachable": []}


def test_check_never_raises_on_probe_failure(tmp_path):
    """桩探活直接抛异常 / 返回原因串 ⇒ 归类成 unreachable，不往外抛。"""
    root = _make_repo(tmp_path)

    async def _boom(url: str, timeout_s: float):
        raise RuntimeError("boom")

    report = asyncio.run(
        cc.check_citations("来源：`https://example.com/a`", roots=[root], url_probe=_boom)
    )
    assert report == {
        "total": 1,
        "verified": 0,
        "missing": [],
        "unreachable": ["https://example.com/a"],
    }


def test_no_citations_yields_empty_contract():
    """没有引用 ⇒ 空结论（结构不变，前端不必判空）。"""
    assert asyncio.run(cc.check_citations("好的，我来梳理第三章的因果链。")) == {
        "total": 0,
        "verified": 0,
        "missing": [],
        "unreachable": [],
    }


# ------------------------------------------------------------------ c. 保守性

@pytest.mark.parametrize(
    "text",
    [
        "他/她说 he/she 都行。",
        "比例是 a/b。",
        "日期 2024/10/25 那天。",
        "and/or 都接受。",
        "目录 src/views 下面。",
        "HTTP 404/500 都算失败。",
        "版本 v1.2/3 的写法。",
        "比例 1/2 与 3/4。",
    ],
)
def test_plain_slash_is_never_a_path(text):
    """普通句子里的斜杠不是路径（参数化反例）：既不抽，也不判成路径。"""
    assert cc.extract_citations(text) == []
    for token in text.split():
        assert cc.looks_like_file_path(token) is False


def test_bare_path_in_prose_is_not_extracted():
    """正文里裸写、带白名单扩展名的路径**要抽**（T-462 修正 T-400 的这一行）。

    真机 done 帧证据：回答里两条路径一真一假，假的那条裸写在正文里 ⇒ 只抽到 1 条、
    missing=[] ⇒ 界面不出「引用没找到」= 校验等于没生效。所以这一行改成抽，
    保守性由「扩展名白名单」和 test_plain_slash_is_never_a_path 那组反例守住。
    """
    assert [i["value"] for i in cc.extract_citations("直接改 backend/app/api/ai.py 就行。")] == [
        "backend/app/api/ai.py"
    ]


def test_bare_path_unknown_extension_still_not_extracted():
    """没有白名单扩展名的正文 token 仍然一条都不抽（保守口径不松动）。"""
    for text in ("改一下 a/b.zzz 那种写法", "看 build/output 目录", "见 docs/说明 那一节"):
        assert cc.extract_citations(text) == [], text


def test_bare_path_with_chinese_text_around_it():
    """中文贴着路径（中间没有空格）也认得出来，且不带进汉字。"""
    items = cc.extract_citations("在backend/app/不存在的模块.ts里，第一部分完成了。")
    assert [i["value"] for i in items] == ["backend/app/不存在的模块.ts"]


def test_explicit_negative_examples():
    """路径判定的正反例（什么样算引用，一行一条）。"""
    assert cc.looks_like_file_path("backend/app/api/ai.py") is True
    assert cc.looks_like_file_path("docs\\yyy.md") is True
    assert cc.looks_like_file_path("C:/Users/me/notes.txt") is True
    assert cc.looks_like_file_path("he/she") is False
    assert cc.looks_like_file_path("a/b") is False
    assert cc.looks_like_file_path("https://example.com/a") is False
    assert cc.looks_like_file_path("src/views") is False


# ------------------------------------------------------------------ d. 预算与并发

def _twenty_urls() -> str:
    lines = ["结论如下："]
    for i in range(20):
        lines.append("来源：`https://example.com/p%d`" % i)
    return "\n".join(lines)


def test_budget_and_concurrency_cap():
    """20 条引用：并发不超过 5，总耗时不超过 8 秒预算。"""
    active = {"now": 0, "peak": 0}

    async def _slow(url: str, timeout_s: float):
        active["now"] += 1
        active["peak"] = max(active["peak"], active["now"])
        await asyncio.sleep(0.05)
        active["now"] -= 1
        return None

    started = time.monotonic()
    report = asyncio.run(cc.check_citations(_twenty_urls(), url_probe=_slow))
    elapsed = time.monotonic() - started

    assert report["total"] == 20 and report["verified"] == 20
    assert active["peak"] <= cc.CITATION_CONCURRENCY == 5
    assert elapsed <= cc.CITATION_BUDGET_S
    # 20 条 / 并发 5 = 4 批；慢探活 50ms ⇒ 至少 4 批（证明并发真的生效，不是串行）
    assert elapsed >= 0.2


def test_over_budget_items_are_classified_not_raised():
    """探活慢于预算 ⇒ 整体仍按时收尾，超预算的条目归 unreachable（不猜它真）。"""
    async def _hang(url: str, timeout_s: float):
        await asyncio.sleep(5.0)
        return None

    started = time.monotonic()
    report = asyncio.run(
        cc.check_citations(_twenty_urls(), url_probe=_hang, budget_s=0.4)
    )
    elapsed = time.monotonic() - started

    assert elapsed < 2.0, "预算没兜住：%.2fs" % elapsed
    assert report["total"] == 20
    assert report["verified"] == 0
    assert len(report["unreachable"]) == 20
    assert report["missing"] == []


def test_extraction_cap_keeps_payload_small():
    """一份回答最多回查 CITATION_MAX_ITEMS 条（不让 done 事件被撑爆）。"""
    answer = "\n".join("来源：`https://example.com/p%d`" % i for i in range(100))
    assert len(cc.extract_citations(answer)) == cc.CITATION_MAX_ITEMS


# ------------------------------------------------------------------ e. done 契约

def test_done_citation_fields_structure(monkeypatch):
    """done 事件里的 citations 结构就是这四把钥匙，且只给结论不回传正文。"""
    async def _fake(answer: str):
        return {"total": 5, "verified": 4, "missing": ["backend/ags/agents.md"], "unreachable": []}

    monkeypatch.setattr(cc, "check_citations", _fake)
    fields = asyncio.run(ai_api._done_citation_fields("任意正文"))
    assert set(fields) == {"total", "verified", "missing", "unreachable"}
    assert fields["missing"] == ["backend/ags/agents.md"]
    assert "任意正文" not in json.dumps(fields, ensure_ascii=False)


def test_done_citation_fields_swallows_errors(monkeypatch):
    """回查炸了也只落空结论：done 绝不能被旁路打断。"""
    async def _boom(answer: str):
        raise RuntimeError("checker down")

    monkeypatch.setattr(cc, "check_citations", _boom)
    fields = asyncio.run(ai_api._done_citation_fields("来源：`backend/x.py`"))
    assert fields == {"total": 0, "verified": 0, "missing": [], "unreachable": []}


def test_done_evidence_and_citations_are_two_dimensions():
    """两个维度并存：有工具调用（unverified_claims=False）也照样能查出假引用。"""
    answer = "来源：`backend/ags/agents.md`"
    assert ai_api._done_evidence_fields(answer, 3)["unverified_claims"] is False
    report = asyncio.run(cc.check_citations(answer, roots=[Path.cwd()]))
    assert report["missing"] == ["backend/ags/agents.md"]
