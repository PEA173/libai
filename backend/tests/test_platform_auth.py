# -*- coding: utf-8 -*-
"""多平台登录态 / 会员身份检测回归。

边界：登录成功只代表身份确认；会员/购买状态未知时必须如实标 None，
不能把“有 Cookie”说成“有会员”。
"""

from __future__ import annotations

import pytest

from app.services import platform_auth as pa


@pytest.fixture(autouse=True)
def _clean_store(monkeypatch, tmp_path):
    monkeypatch.setattr(pa, "_AUTH_FILE", tmp_path / "platform_auth.json")
    yield


def test_registry_covers_member_platforms():
    assert {"zhihu_yanyan", "jjwxc", "qidian", "qimao", "faloo", "fanqie"} <= set(pa.PLATFORM_AUTH_SPECS)
    specs = pa.list_specs()
    assert specs["zhihu_yanyan"]["login_url"].startswith("https://www.zhihu.com/")
    assert "jjwxc.net" in specs["jjwxc"]["cookie_domains"]


@pytest.mark.asyncio
async def test_empty_cookie_is_not_logged_in():
    identity = await pa.detect_identity("jjwxc")
    assert identity["loggedIn"] is False
    assert identity["vip"] is None
    assert "未连接" in identity["reason"]


@pytest.mark.asyncio
async def test_presence_platform_requires_auth_cookie():
    ok = await pa.detect_identity("jjwxc", "token=abc; userid=42; jjwxc=1")
    assert ok["loggedIn"] is True
    assert set(ok["matchedCookies"]) <= {"token", "userid", "jjwxc"}
    # 只有普通站点 Cookie、没有登录关键项 → 不算登录
    weak = await pa.detect_identity("qidian", "foo=1")
    assert weak["loggedIn"] is False


@pytest.mark.asyncio
async def test_vip_is_unknown_not_faked():
    identity = await pa.detect_identity("qidian", "ywguid=1; ywkey=2")
    assert identity["loggedIn"] is True
    assert identity["vip"] is None
    assert identity["vipKnown"] is False


@pytest.mark.asyncio
async def test_save_rejects_when_identity_not_confirmed(monkeypatch):
    async def _fake_detect(platform, cookie=None):
        return {"platform": platform, "loggedIn": False, "vip": None, "vipKnown": False, "reason": "登录态无效"}

    monkeypatch.setattr(pa, "detect_identity", _fake_detect)
    with pytest.raises(ValueError, match="登录态无效"):
        await pa.save_cookie("jjwxc", "token=x")


@pytest.mark.asyncio
async def test_save_then_clear(monkeypatch):
    async def _fake_detect(platform, cookie=None):
        return {
            "platform": platform,
            "loggedIn": True,
            "nickname": "测试读者",
            "vip": None,
            "vipKnown": False,
            "reason": "",
        }

    monkeypatch.setattr(pa, "detect_identity", _fake_detect)
    saved = await pa.save_cookie("zhihu_yanyan", "z_c0=token")
    assert saved["loggedIn"] is True
    assert pa.get_cookie("zhihu_yanyan") == "z_c0=token"
    assert pa.get_saved_identity("zhihu_yanyan")["nickname"] == "测试读者"

    assert pa.clear_cookie("zhihu_yanyan") is True
    assert pa.get_cookie("zhihu_yanyan") == ""
    assert pa.clear_cookie("zhihu_yanyan") is False


@pytest.mark.asyncio
async def test_unknown_platform_raises():
    with pytest.raises(ValueError):
        await pa.detect_identity("not-a-platform")
