"""
T-421 番茄全站搜索：单测（不打真网）。

锁的是三条铁律：
1. 关键词原样传（含 : , ？），只在不改字词的前提下做一次标点全半角等价重试；
2. 失败 ≠ 没搜到：站点静默拒绝（HTTP 200 + 0 字节）必须报 error，不能变成空结果；
3. 结果字段齐全（书名/作者/简介/封面/章节数/状态/分类）且书名优先用详情页明文。
"""
from __future__ import annotations

from urllib.parse import unquote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1 import ranking_fanqie_search as route_mod
from app.services import fanqie_site_search_service as svc


# ---------------- 关键词与 URL ----------------

def test_build_search_url_keeps_punctuation_verbatim():
    kw = "死亡游戏:开局欺诈师,假扮神明？"
    url = svc.build_search_url(kw)
    assert unquote(url).endswith(kw), "关键词必须原样进 URL，不得清洗标点"


def test_width_compat_keyword_maps_half_to_full():
    assert svc.width_compat_keyword("死亡游戏:开局,假扮？") == "死亡游戏：开局，假扮？"


def test_width_compat_keyword_none_when_nothing_to_map():
    assert svc.width_compat_keyword("死亡游戏") is None


# ---------------- 响应解析：失败 vs 空 ----------------

def test_parse_empty_body_is_failure_not_empty_result():
    payload, error = svc.parse_search_payload("")
    assert payload is None and error == svc.ERR_REJECTED


def test_parse_non_json_is_error():
    payload, error = svc.parse_search_payload("<html>502</html>")
    assert payload is None and error == svc.ERR_PARSE


def test_parse_error_code_is_rejected():
    payload, error = svc.parse_search_payload('{"code": 1, "message": "bad"}')
    assert payload is None and error == svc.ERR_REJECTED


def test_parse_genuine_empty_result_is_ok():
    payload, error = svc.parse_search_payload(
        '{"code": 0, "data": {"search_book_data_list": [], "total_count": 0}}'
    )
    assert error is None
    assert payload == {"search_book_data_list": [], "total_count": 0}


# ---------------- 分页 ----------------

def test_has_more_pages_uses_total():
    assert svc.has_more_pages(0, 10, 300, 10) is True
    assert svc.has_more_pages(29, 10, 300, 10) is False


def test_has_more_pages_falls_back_to_full_page():
    assert svc.has_more_pages(0, 10, None, 10) is True
    assert svc.has_more_pages(0, 10, None, 3) is False


# ---------------- 字段合并 ----------------

def test_status_text_mapping():
    assert svc.status_text(0) == "完本"
    assert svc.status_text(1) == "连载中"
    assert svc.status_text(None) == ""


def test_build_item_prefers_plain_title_and_keeps_all_fields():
    raw = {
        "book_name": "\ue4cb亡游戏：过局欺诈",
        "category": "悬疑脑洞,推理",
        "thumb_url": "http://img/x.jpg",
        "word_count": 5306680,
        "read_count": 471887,
        "creation_status": 1,
    }
    enriched = {
        "title": "死亡游戏：开局欺诈师，假扮神明",
        "author": "暴力紫皮人",
        "description": "【爽文+烧脑】",
        "cover": "https://cover/x.jpg",
        "chapter_total": "2139",
    }
    item = svc.build_item("7357975803398720537", enriched, raw)
    assert item.title == "死亡游戏：开局欺诈师，假扮神明"
    assert item.author == "暴力紫皮人"
    assert item.description == "【爽文+烧脑】"
    assert item.cover_url == "https://cover/x.jpg"
    assert item.chapter_count == 2139
    assert item.status == "连载中"
    assert item.category == "悬疑脑洞,推理"
    assert item.word_count == 5306680
    assert item.read_count == 471887
    assert item.source_url.endswith("/page/7357975803398720537")


def test_build_item_falls_back_to_api_title_when_detail_page_failed():
    raw = {"book_name": "某本书", "creation_status": 0}
    item = svc.build_item("1", None, raw)
    assert item.title == "某本书"
    assert item.author == ""
    assert item.chapter_count is None
    assert item.status == "完本"


# ---------------- 浏览器内核目录兜底 ----------------

def test_has_chromium_false_for_empty_dir(tmp_path):
    assert svc._has_chromium(str(tmp_path)) is False


def test_has_chromium_true_when_executable_present(tmp_path):
    kernel = tmp_path / "chromium_headless_shell-1223" / "chrome-headless-shell-win64"
    kernel.mkdir(parents=True)
    (kernel / "chrome-headless-shell.exe").write_bytes(b"")
    assert svc._has_chromium(str(tmp_path)) is True


# ---------------- 服务层：真故障不许变成"没搜到" ----------------

@pytest.fixture()
def fake_search(monkeypatch):
    """把浏览器那一层换掉：只测"怎么判定 ok / error / 空"的逻辑"""
    calls: list[tuple[str, int]] = []
    responses: dict[str, tuple[dict | None, str | None]] = {}

    def _fake_fetch(self, keyword, page_index, attempts=3):
        calls.append((keyword, page_index))
        return responses.get(keyword, (None, svc.ERR_TIMEOUT))

    def _fake_enrich(self, ids):
        return {bid: {"title": "明文书名", "author": "作者", "chapter_total": "12"} for bid in ids}

    monkeypatch.setattr(svc.FanqieSiteSearch, "_fetch_payload_sync", _fake_fetch)
    monkeypatch.setattr(svc.FanqieSiteSearch, "_enrich_sync", _fake_enrich)
    return calls, responses


async def test_search_failure_is_error_not_empty(fake_search):
    calls, responses = fake_search
    responses["死亡游戏"] = (None, svc.ERR_REJECTED)
    result = await svc.fanqie_site_search.search("死亡游戏")
    assert result.ok is False
    assert result.error == svc.ERR_REJECTED
    assert result.items == []
    assert result.message == svc.NEUTRAL_ERROR_MESSAGE


async def test_search_retries_with_fullwidth_punctuation(fake_search):
    calls, responses = fake_search
    half = "死亡游戏:开局欺诈师,假扮神明"
    full = "死亡游戏：开局欺诈师，假扮神明"
    responses[half] = ({"search_book_data_list": [], "total_count": 0}, None)
    responses[full] = (
        {"search_book_data_list": [{"book_id": "7357975803398720537", "creation_status": 1}], "total_count": 300},
        None,
    )
    result = await svc.fanqie_site_search.search(half)
    assert result.ok is True
    assert result.keyword == half, "报给用户的仍是他输入的那串"
    assert result.effective_keyword == full
    assert len(result.items) == 1
    assert result.items[0].chapter_count == 12
    assert result.has_more is True
    assert calls[0][0] == half and calls[1][0] == full


async def test_search_genuine_empty_after_retry(fake_search):
    calls, responses = fake_search
    half = "死亡游戏:开局"
    full = "死亡游戏：开局"
    responses[half] = ({"search_book_data_list": [], "total_count": 0}, None)
    responses[full] = ({"search_book_data_list": [], "total_count": 0}, None)
    result = await svc.fanqie_site_search.search(half)
    assert result.ok is True, "两轮都是真 0 条 → 这才算没搜到"
    assert result.items == []
    assert result.error is None


async def test_search_reports_failure_when_retry_also_fails(fake_search):
    calls, responses = fake_search
    responses["死亡游戏:开局"] = ({"search_book_data_list": [], "total_count": 0}, None)
    responses["死亡游戏：开局"] = (None, svc.ERR_TIMEOUT)
    result = await svc.fanqie_site_search.search("死亡游戏:开局")
    assert result.ok is False
    assert result.error == svc.ERR_TIMEOUT


# ---------------- 路由契约 ----------------

def _client(monkeypatch, result: svc.FanqieSearchResult) -> TestClient:
    async def _fake_search(keyword, page=0, page_size=10):
        return result

    monkeypatch.setattr(svc.fanqie_site_search, "search", _fake_search)
    app = FastAPI()
    app.include_router(route_mod.router, prefix="/api/v1")
    return TestClient(app)


def test_route_returns_items_with_all_fields(monkeypatch):
    item = svc.FanqieSearchItem(
        book_id="1", title="书名", author="作者", description="简介",
        cover_url="https://c/1.jpg", chapter_count=99, status="连载中", category="悬疑",
    )
    result = svc.FanqieSearchResult(ok=True, keyword="书名", page=0, page_size=10, items=[item], total=1)
    client = _client(monkeypatch, result)
    body = client.get("/api/v1/ranking/fanqie/search", params={"keyword": "书名"}).json()
    assert body["ok"] is True
    row = body["items"][0]
    for key in ("title", "author", "description", "cover_url", "chapter_count", "status", "category"):
        assert key in row
    assert row["chapter_count"] == 99


def test_route_failure_keeps_error_field(monkeypatch):
    result = svc.FanqieSearchResult(
        ok=False, keyword="死亡游戏", error=svc.ERR_REJECTED, message=svc.NEUTRAL_ERROR_MESSAGE
    )
    client = _client(monkeypatch, result)
    body = client.get("/api/v1/ranking/fanqie/search", params={"keyword": "死亡游戏"}).json()
    assert body["ok"] is False
    assert body["error"] == svc.ERR_REJECTED
    assert body["message"] == svc.NEUTRAL_ERROR_MESSAGE


def test_route_blank_keyword_is_not_search(monkeypatch):
    result = svc.FanqieSearchResult(ok=True, keyword="")
    client = _client(monkeypatch, result)
    body = client.get("/api/v1/ranking/fanqie/search", params={"keyword": "   "}).json()
    assert body["ok"] is True
    assert body["items"] == []
