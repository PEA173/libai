# -*- coding: utf-8 -*-
"""盐言阅读入口、移动端真实目录与摘要透明化回归。"""

from __future__ import annotations

from typing import Any, Dict, List

import pytest

from app.services import multi_platform_reader as reader


COLUMN = "2111861378248189639"
SECTION = "2110431673162675652"
BOOK_ID = f"yanyan_{COLUMN}_{SECTION}"


def _section_row(section_id: str, title: str, abstract: str, *, owned: bool = False) -> Dict[str, Any]:
    return {
        "id": section_id,
        "title": title,
        "ownership_type": "pay",
        "is_locked": not owned,
        "right": {"ownership": owned, "purchased": owned},
        "chapter": {"id": f"chapter_{section_id}"},
        "resource": {
            "type": "article",
            "url": f"https://www.zhihu.com/market/paid_column/{COLUMN}/section/{section_id}?from=catalog",
            "data": {"content_abstract": abstract},
        },
    }


def test_yanyan_source_urls_match_col_section_and_manuscript(monkeypatch):
    monkeypatch.setattr(reader, "_lookup_ranking_book_meta", lambda _book_id: None)

    assert reader.get_platform_book_url(BOOK_ID) == (
        f"https://www.zhihu.com/market/paid_column/{COLUMN}/section/{SECTION}"
    )
    assert reader.get_platform_book_url(f"zhihu_yanyan_{COLUMN}_{SECTION}") == (
        f"https://www.zhihu.com/market/paid_column/{COLUMN}/section/{SECTION}"
    )
    assert reader.get_platform_book_url("yanyan_col_123") == (
        "https://www.zhihu.com/market/paid_column/123"
    )
    assert reader.get_platform_book_url("yanyan_ms_456") == (
        "https://www.zhihu.com/market/manuscript"
        "?business_id=456&is_mid_long=true&sku_type=paid_column"
    )


def test_parse_yanyan_catalog_keeps_abstract_and_permission_without_inventing_words():
    rows = [
        _section_row(SECTION, "第一节", "  官方<br/>摘要  ", owned=False),
        _section_row("222", "第二节", "已购摘要", owned=True),
    ]

    chapters = reader._parse_yanyan_catalog_items(BOOK_ID, COLUMN, rows)

    assert len(chapters) == 2
    assert chapters[0]["item_id"] == SECTION
    assert chapters[0]["chapter_id"] == f"chapter_{SECTION}"
    assert chapters[0]["abstract"] == "官方摘要"
    assert chapters[0]["is_locked"] is True
    assert chapters[0]["is_owned"] is False
    assert chapters[0]["word_count"] == 0
    assert chapters[0]["source_url"].endswith(f"/section/{SECTION}")
    assert "?" not in chapters[0]["source_url"]
    assert chapters[1]["is_locked"] is False
    assert chapters[1]["is_owned"] is True


async def test_yanyan_chapter_is_marked_as_abstract_not_full_content(monkeypatch):
    catalog = reader._parse_yanyan_catalog_items(
        BOOK_ID,
        COLUMN,
        [_section_row(SECTION, "我的极品空姐", "这是官方摘要，不是正文。")],
    )

    async def fake_catalog(_book_id: str, force_refresh: bool = False):
        return catalog

    monkeypatch.setattr(reader, "get_platform_catalog", fake_catalog)

    result = await reader.get_platform_chapter_content(BOOK_ID, 1)

    assert result is not None
    assert result["source"] == "yanyan_protected"
    assert result["preview_kind"] == "section_abstract"
    assert result["access_state"] == "locked"
    assert result["is_full_content"] is False
    assert result["is_truncated"] is True
    assert result["content"] == "这是官方摘要，不是正文。"
    assert "摘要不是正文" in result["integrity_notice"]
    assert result["source_url"].endswith(f"/section/{SECTION}")


async def test_yanyan_ranking_cache_fallback_is_explicit_intro(monkeypatch):
    reader._CATALOG_CACHE.clear()

    async def unavailable(_raw_id: str, _book_id: str):
        return None

    monkeypatch.setattr(reader, "_fetch_yanyan_catalog", unavailable)
    monkeypatch.setattr(reader, "_lookup_ranking_book_meta", lambda _book_id: {
        "name": "缓存书名",
        "description": "榜单简介只有这一段。",
    })

    catalog = await reader.get_platform_catalog(BOOK_ID, force_refresh=True)
    assert len(catalog) == 1
    assert catalog[0]["catalog_source"] == "ranking_cache"
    assert catalog[0]["title"].startswith("作品简介")

    result = await reader.get_platform_chapter_content(BOOK_ID, 1)
    assert result["preview_kind"] == "ranking_description"
    assert result["content"] == "榜单简介只有这一段。"
    assert "不是官方章节正文" in result["integrity_notice"]


class _FakeResponse:
    def __init__(self, payload: Dict[str, Any]):
        self.status_code = 200
        self._payload = payload

    def json(self) -> Dict[str, Any]:
        return self._payload


class _FakeYanyanClient:
    requests: List[Dict[str, Any]] = []

    def __init__(self, **_kwargs: Any):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args: Any):
        return False

    async def get(self, _url: str, params: Dict[str, Any]):
        type(self).requests.append(dict(params))
        offset = int(params["offset"])
        if offset == 0:
            return _FakeResponse({
                "data": [_section_row(SECTION, "第一节", "摘要一")],
                "paging": {"is_end": False, "totals": 2},
            })
        return _FakeResponse({
            "data": [_section_row("222", "第二节", "摘要二", owned=True)],
            "paging": {"is_end": True, "totals": 2},
        })


async def test_fetch_yanyan_catalog_follows_paging(monkeypatch):
    _FakeYanyanClient.requests = []
    monkeypatch.setattr(reader.httpx, "AsyncClient", _FakeYanyanClient)
    monkeypatch.setattr(reader, "_YANYAN_PAGE_SIZE", 1)

    catalog = await reader._fetch_yanyan_catalog(f"{COLUMN}_{SECTION}", BOOK_ID)

    assert catalog is not None
    assert [chapter["title"] for chapter in catalog] == ["第一节", "第二节"]
    assert [params["offset"] for params in _FakeYanyanClient.requests] == [0, 1]
