"""ADOPT-010/012 专项测试（一次性）"""
import pytest


def test_adopt010_list_only_ofl():
    from app.services.beauty_font_service import BEAUTY_FONTS, list_fonts
    assert len(BEAUTY_FONTS) == 3
    for f in BEAUTY_FONTS:
        assert f["license"].startswith("OFL")
        assert f["source"].startswith("https://github.com")
        assert "openwrite-fonts" not in f["url"]
    lst = list_fonts()
    assert len(lst) == 3
    assert all("installed" in x and "active" in x for x in lst)


@pytest.mark.asyncio
async def test_adopt010_apply_reset_roundtrip():
    from app.services.beauty_font_service import apply_font, get_active_font
    r = await apply_font(None)
    assert r["success"] is True
    assert await get_active_font() is None


@pytest.mark.asyncio
async def test_adopt010_unknown_rejected():
    from app.services.beauty_font_service import download_font, apply_font
    r = await download_font("nope")
    assert r["success"] is False
    r2 = await apply_font("nope")
    assert r2["success"] is False


@pytest.mark.asyncio
async def test_adopt012_empty_query_offline_ok():
    from app.services.external_discovery_service import external_discover
    r = await external_discover("", ["openlibrary"])
    assert r["offline_ok"] is True
    assert r["results"] == []


@pytest.mark.asyncio
async def test_adopt012_rejects_pirate_sources():
    from app.services.external_discovery_service import external_discover
    r = await external_discover("三体", ["zxtyz", "shukuge", "qidian"])
    assert r["results"] == []
    assert r["sources"] == []


@pytest.mark.asyncio
async def test_adopt012_api_shape():
    from app.api.discovery import external_discovery
    r = await external_discovery(q="", sources=None, count=5)
    assert r["code"] == 0
    assert r["data"]["offline_ok"] is True
