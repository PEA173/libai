"""氛围背景图作品级存储：类型/魔数/损坏校验、落盘归一化、删除恢复、adopt 防 SSRF。"""
from io import BytesIO

import pytest
from fastapi import HTTPException
from PIL import Image


def _png_bytes(w=64, h=48):
    out = BytesIO()
    Image.new("RGB", (w, h), (90, 130, 190)).save(out, format="PNG")
    return out.getvalue()


class _Cursor:
    def __init__(self, row):
        self._row = row

    def __await__(self):
        async def _self():
            return self
        return _self().__await__()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def fetchone(self):
        return self._row

    async def fetchall(self):
        return [(0, "id"), (1, "cover_url"), (2, "atmosphere_image_url")]


class _FakeDB:
    def __init__(self):
        self.updates = []

    def execute(self, sql, params=()):
        if sql.startswith("SELECT id FROM novels"):
            return _Cursor(("novel-1",))
        if sql.startswith("SELECT atmosphere_image_url"):
            return _Cursor((self.updates[-1][0] if self.updates else "",))
        if sql.startswith("UPDATE novels SET atmosphere_image_url"):
            self.updates.append(params)
            return _Cursor(None)
        return _Cursor(None)

    async def commit(self):
        pass

    async def close(self):
        pass


@pytest.fixture()
def novel_api(tmp_path, monkeypatch):
    from app.api import novel as novel_api

    fake = _FakeDB()
    monkeypatch.setattr(novel_api, "UPLOAD_DIR", tmp_path)

    async def fake_get_db():
        return fake

    monkeypatch.setattr(novel_api, "get_db", fake_get_db)
    return novel_api, fake, tmp_path


def test_image_kind_magic():
    from app.api.novel import _atmosphere_image_kind

    assert _atmosphere_image_kind(_png_bytes()) == "png"
    assert _atmosphere_image_kind(b"\xff\xd8\xff\xe0rest") == "jpeg"
    assert _atmosphere_image_kind(b"RIFF\x00\x00\x00\x00WEBPxx") == "webp"
    assert _atmosphere_image_kind(b"RIFF\x00\x00\x00\x00WAVE") is None
    assert _atmosphere_image_kind(b"<html>not image</html>") is None


def test_process_rejects_corrupt():
    from app.api.novel import _process_atmosphere_image

    with pytest.raises(HTTPException) as ei:
        _process_atmosphere_image(b"\x89PNG\r\n\x1a\n" + b"garbage" * 100)
    assert ei.value.status_code == 400


@pytest.mark.asyncio
async def test_save_and_delete_roundtrip(novel_api):
    api, fake, tmp_path = novel_api
    url = await api._save_atmosphere_image("novel-1", _png_bytes(2000, 1000))
    assert url.startswith("/api/uploads/atmosphere_novel-1.jpg?v=")
    saved = tmp_path / "atmosphere_novel-1.jpg"
    assert saved.exists()
    with Image.open(saved) as img:  # 归一化：JPEG 且长边 ≤1920
        assert img.format == "JPEG"
        assert max(img.size) <= 1920
    assert fake.updates and fake.updates[-1][0] == url

    got = await api.get_novel_atmosphere("novel-1")
    assert got["data"]["imageUrl"] == url

    await api.delete_novel_atmosphere_image("novel-1")
    assert not saved.exists()
    # 删除走 SET atmosphere_image_url=''（params 只带 updated_at/id）


@pytest.mark.asyncio
async def test_save_rejects_bad_type_and_oversize(novel_api):
    api, _fake, _tmp = novel_api
    with pytest.raises(HTTPException) as ei:
        await api._save_atmosphere_image("novel-1", b"not an image at all")
    assert ei.value.status_code == 400
    with pytest.raises(HTTPException) as ei:
        await api._save_atmosphere_image("novel-1", b"\x89PNG\r\n\x1a\n" + b"\x00" * (8 * 1024 * 1024))
    assert ei.value.status_code == 400
    with pytest.raises(HTTPException):
        await api._save_atmosphere_image("../evil", _png_bytes())


@pytest.mark.asyncio
async def test_adopt_only_internal_uploads(novel_api):
    api, _fake, tmp_path = novel_api
    with pytest.raises(HTTPException) as ei:
        await api.adopt_novel_atmosphere_image(
            "novel-1", api.AtmosphereAdoptRequest(image_url="https://example.com/x.png"))
    assert ei.value.status_code == 400
    with pytest.raises(HTTPException):
        await api.adopt_novel_atmosphere_image(
            "novel-1", api.AtmosphereAdoptRequest(image_url="/api/uploads/../secret.png"))

    gen = tmp_path / "cover_generated"
    gen.mkdir()
    (gen / "ai.png").write_bytes(_png_bytes())
    r = await api.adopt_novel_atmosphere_image(
        "novel-1", api.AtmosphereAdoptRequest(image_url="/api/uploads/cover_generated/ai.png"))
    assert r["data"]["imageUrl"].startswith("/api/uploads/atmosphere_novel-1.jpg")
