"""reader_v2 备份导出：失败必须留痕，不许静默少给书。

原先 `export_all()` 里是 `except Exception: pass`——某本书导出炸了就不在包里，
manifest 只记成功的，用户以为备了 21 本其实 18 本，而且没有任何地方能看出来。
"""
import io
import json
import zipfile

import pytest

from app.reader_v2.services import backup_service as bs


class _FakeCursor:
    def __init__(self, rows):
        self._rows = rows

    async def fetchall(self):
        return self._rows

    async def fetchone(self):
        return self._rows[0] if self._rows else None


class _FakeConn:
    def __init__(self, rows, *, count_rows=None):
        self._rows = rows
        self._count_rows = count_rows or [{"n": 0}]

    async def execute(self, sql, *_a):
        # export_all 现在还会查一次"被有意过滤掉的词典行数"，按 SQL 分流回答
        return _FakeCursor(self._count_rows if "COUNT(" in sql else self._rows)

    async def close(self):
        pass


@pytest.fixture()
def three_novels(monkeypatch):
    rows = [{"id": "a", "title": "甲"}, {"id": "b", "title": "乙"}, {"id": "c", "title": "丙"}]

    async def fake_get_connection():
        return _FakeConn(rows, count_rows=[{"n": 498}])

    monkeypatch.setattr(bs, "get_connection", fake_get_connection)
    return rows


def _manifest(buf: io.BytesIO) -> dict:
    buf.seek(0)
    with zipfile.ZipFile(buf, "r") as zf:
        return json.loads(zf.read("manifest.json"))


def _novel_files(buf: io.BytesIO) -> list[str]:
    buf.seek(0)
    with zipfile.ZipFile(buf, "r") as zf:
        return sorted(n for n in zf.namelist() if n.startswith("novels/"))


async def test_failed_novel_is_recorded_not_silently_dropped(three_novels, monkeypatch):
    async def flaky_export(novel_id):
        if novel_id == "b":
            raise RuntimeError("章节数据损坏")
        return {"novel": {"id": novel_id, "title": novel_id, "total_chapters": 3}}

    monkeypatch.setattr(bs, "export_novel", flaky_export)
    buf = await bs.export_all()

    m = _manifest(buf)
    assert m["source_novel_count"] == 3, "没记录读库时的总书数，事后无法判断包缺了几本"
    assert m["novel_count"] == 2
    assert [f["id"] for f in m["failed"]] == ["b"]
    assert m["failed"][0]["title"] == "乙"
    assert "章节数据损坏" in m["failed"][0]["error"]
    assert _novel_files(buf) == ["novels/a.json", "novels/c.json"]


async def test_clean_backup_has_empty_failed_list(three_novels, monkeypatch):
    async def ok_export(novel_id):
        return {"novel": {"id": novel_id, "title": novel_id, "total_chapters": 1}}

    monkeypatch.setattr(bs, "export_novel", ok_export)
    buf = await bs.export_all()

    m = _manifest(buf)
    assert m["failed"] == []
    assert m["source_novel_count"] == m["novel_count"] == 3


async def test_route_helper_reads_failures_back_from_the_zip(three_novels, monkeypatch):
    async def flaky_export(novel_id):
        raise RuntimeError("全部失败")

    monkeypatch.setattr(bs, "export_novel", flaky_export)
    buf = await bs.export_all()

    failed = bs.read_backup_failures(buf)
    assert len(failed) == 3
    # 读失败清单不能把游标位置弄乱，否则 StreamingResponse 会从半截开始发
    buf.seek(0)
    assert zipfile.ZipFile(buf).read("manifest.json").startswith(b"{")


async def test_preview_surfaces_incomplete_backup(three_novels, monkeypatch):
    async def flaky_export(novel_id):
        if novel_id != "a":
            raise RuntimeError("炸了")
        return {"novel": {"id": "a", "title": "甲", "total_chapters": 1}}

    monkeypatch.setattr(bs, "export_novel", flaky_export)
    buf = await bs.export_all()
    buf.seek(0)
    blob = buf.read()

    async def fake_get_connection():
        return _FakeConn([])  # 目标库里一本书都没有 → 无冲突

    monkeypatch.setattr(bs, "get_connection", fake_get_connection)
    preview = await bs.preview_backup_import(blob)

    assert len(preview["failed"]) == 2, "恢复一个不完整备份时看不见它缺了什么"
    assert preview["source_novel_count"] == 3
    assert preview["novel_count"] == 1


async def test_manifest_discloses_intentionally_excluded_rows(three_novels, monkeypatch):
    """export_novel 会过滤掉 entity_type='unknown' 的词典噪声。过滤是对的，
    但"包里比库里少几百行"必须在 manifest 里能解释——否则恢复后看到
    entity_dictionary 510→12，没人分得清这是设计还是包坏了。
    """
    async def ok_export(novel_id):
        return {"novel": {"id": novel_id, "title": novel_id, "total_chapters": 1}}

    monkeypatch.setattr(bs, "export_novel", ok_export)
    buf = await bs.export_all()

    m = _manifest(buf)
    assert m["excluded"]["entity_dictionary_unknown_rows"] == 498, m.get("excluded")

    # 恢复前就该看到，而不是恢复完才发现少了一批行
    async def fake_conn():
        return _FakeConn([])

    monkeypatch.setattr(bs, "get_connection", fake_conn)
    buf.seek(0)
    preview = await bs.preview_backup_import(buf.read())
    assert preview["excluded"]["entity_dictionary_unknown_rows"] == 498
