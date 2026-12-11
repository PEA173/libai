# -*- coding: utf-8 -*-
"""外部平台（起点/晋江/七猫/飞卢）请求注入登录态回归。

边界：只有本机保存了该平台登录 Cookie 才附带；没有就不带，绝不伪造身份。
Cookie 只影响平台是否把已购章节下发给这个请求，是否已购买仍由平台判定。
"""

from __future__ import annotations

import pytest

from app.services import multi_platform_reader as mpr
from app.services import platform_auth as pa

_COOKIES = {
    "jjwxc": "token=abc; userid=42",
    "qidian": "ywguid=1; ywkey=2",
    "qimao": "token=qm; user_id=3",
    "faloo": "_user=u; userid=9",
}

_CASES = [
    ("qidian", mpr._fetch_qidian_catalog, ("100",)),
    ("qidian", mpr._fetch_qidian_chapter, ("100", {"item_id": "1"})),
    ("faloo", mpr._fetch_faloo_catalog, ("100",)),
    ("faloo", mpr._fetch_faloo_chapter, ("100", {"item_id": "1"})),
    ("jjwxc", mpr._fetch_jjwxc_catalog, ("100",)),
    ("jjwxc", mpr._fetch_jjwxc_chapter, ("100", {"item_id": "1"})),
    ("qimao", mpr._fetch_qimao_catalog, ("100",)),
    ("qimao", mpr._fetch_qimao_chapter, ("100", {"item_id": "1"})),
]


@pytest.fixture(autouse=True)
def _isolated_auth_file(monkeypatch, tmp_path):
    monkeypatch.setattr(pa, "_AUTH_FILE", tmp_path / "platform_auth.json")


class _FakeResponse:
    """只需让抓取函数在状态码处提前返回，headers 在构造客户端时已被捕获。"""

    status_code = 404
    text = ""
    encoding = "utf-8"

    def json(self):
        return {}


def _patch_client(monkeypatch):
    captured = []

    class _FakeClient:
        def __init__(self, **kwargs):
            captured.append(kwargs.get("headers") or {})

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url, **kwargs):
            return _FakeResponse()

    monkeypatch.setattr(mpr.httpx, "AsyncClient", _FakeClient)
    return captured


@pytest.mark.asyncio
@pytest.mark.parametrize("platform,fetcher,args", _CASES)
async def test_saved_cookie_is_injected_into_platform_requests(monkeypatch, platform, fetcher, args):
    captured = _patch_client(monkeypatch)
    cookie = _COOKIES[platform]
    await pa.save_cookie(platform, cookie)

    await fetcher(*args)

    assert captured, "应至少发起一次平台请求"
    assert captured[0].get("Cookie") == cookie


@pytest.mark.asyncio
@pytest.mark.parametrize("platform,fetcher,args", _CASES)
async def test_absent_cookie_is_not_invented(monkeypatch, platform, fetcher, args):
    captured = _patch_client(monkeypatch)

    await fetcher(*args)

    assert captured, "应至少发起一次平台请求"
    assert "Cookie" not in captured[0]


@pytest.mark.asyncio
async def test_vip_notice_separates_not_logged_in_and_not_purchased(monkeypatch):
    async def _catalog(book_id):
        return [{"id": "1", "title": "第一章", "item_id": "1", "is_vip": True}]

    async def _chapter(raw_id, ch_meta):
        return "", "vip_locked"

    monkeypatch.setattr(mpr, "get_platform_catalog", _catalog)
    monkeypatch.setattr(mpr, "_fetch_qidian_chapter", _chapter)

    anon = await mpr.get_platform_chapter_content("qidian_100", 1)
    assert "未连接该平台账号" in anon["content"]

    await pa.save_cookie("qidian", _COOKIES["qidian"])
    logged_in = await mpr.get_platform_chapter_content("qidian_100", 1)
    assert "未购买/未订阅" in logged_in["content"]
