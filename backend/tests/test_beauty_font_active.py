"""正文字体 active 真校验：文件缺失/损坏/未知 id 不得报 installed=True。"""
import pytest


@pytest.mark.asyncio
async def test_active_invalid_when_file_missing(tmp_path, monkeypatch):
    from app.services import beauty_font_service as svc

    monkeypatch.setattr(svc, "_font_dir", lambda: tmp_path)
    (tmp_path / "font_installed.json").write_text(
        '{"noto-serif-sc": {"installed": true, "active": true}}', encoding="utf-8")
    active = await svc.get_active_font()
    assert active["id"] == "noto-serif-sc"
    assert active["installed"] is False
    assert active["invalid"] is True


@pytest.mark.asyncio
async def test_active_invalid_when_file_corrupt(tmp_path, monkeypatch):
    from app.services import beauty_font_service as svc

    monkeypatch.setattr(svc, "_font_dir", lambda: tmp_path)
    (tmp_path / "font_installed.json").write_text(
        '{"lxgw-wenkai": {"installed": true, "active": true}}', encoding="utf-8")
    (tmp_path / "lxgw-wenkai.ttf").write_bytes(b"<html>not a font</html>" * 200)
    active = await svc.get_active_font()
    assert active["installed"] is False
    assert active["invalid"] is True


@pytest.mark.asyncio
async def test_active_unknown_id_invalid(tmp_path, monkeypatch):
    from app.services import beauty_font_service as svc

    monkeypatch.setattr(svc, "_font_dir", lambda: tmp_path)
    (tmp_path / "font_installed.json").write_text(
        '{"gone-font": {"installed": true, "active": true}}', encoding="utf-8")
    active = await svc.get_active_font()
    assert active["id"] == "gone-font"
    assert active["installed"] is False
    assert active["invalid"] is True


@pytest.mark.asyncio
async def test_active_valid_font_reports_installed(tmp_path, monkeypatch):
    from app.services import beauty_font_service as svc

    monkeypatch.setattr(svc, "_font_dir", lambda: tmp_path)
    (tmp_path / "font_installed.json").write_text(
        '{"smiley-sans": {"installed": true, "active": true}}', encoding="utf-8")
    (tmp_path / "smiley-sans.ttf").write_bytes(b"\x00\x01\x00\x00" + b"\x00" * 4096)
    active = await svc.get_active_font()
    assert active["installed"] is True
    assert active["invalid"] is False
    assert "url" not in active
