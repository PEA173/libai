"""拆书详情导出落盘回归（POST /api/v1/inspiration/deconstruct/export）。

锁三件事：
1. 文件名净化：斜杠/点段不能带进文件名（路径穿越），扩展名按 format 补齐；
2. output_dir 为空时回落系统导出根目录下的「拆书详情/」，指定目录时原样使用；
3. 空内容 / 非法格式直接 400，不留半截文件。
"""

import asyncio

import pytest
from fastapi import HTTPException

from app.api.v1 import inspiration


def _export(payload: dict) -> dict:
    """调端点并解信封：拦截器/调用方拿到的都是 {code,message,data} 这一层。"""
    resp = asyncio.run(inspiration.deconstruct_export(payload))
    assert resp["code"] == 0
    return resp["data"]


def test_write_to_given_dir_and_append_extension(tmp_path):
    res = _export(
        {
            "filename": "《末世选择》拆书详情",
            "content": "# 拆书详情\n题材赛道：末世求生",
            "format": "md",
            "output_dir": str(tmp_path),
        }
    )
    assert res["filename"] == "《末世选择》拆书详情.md"
    path = tmp_path / res["filename"]
    assert res["filepath"] == str(path)
    assert path.read_text(encoding="utf-8").startswith("# 拆书详情")
    assert res["size_bytes"] == path.stat().st_size


def test_filename_traversal_is_sanitized(tmp_path):
    res = _export(
        {
            "filename": "../逃逸/../恶意名",
            "content": "正文",
            "format": "txt",
            "output_dir": str(tmp_path),
        }
    )
    # 分隔符被换成下划线、前导点段被剥掉 → 文件只能落在指定目录里
    assert "/" not in res["filename"] and "\\" not in res["filename"]
    assert not res["filename"].startswith(".")
    assert (tmp_path / res["filename"]).is_file()


def test_default_dir_falls_back_to_export_root(tmp_path, monkeypatch):
    async def fake_root():
        return tmp_path

    monkeypatch.setattr(
        "app.reader_v2.services.export_path_service.get_export_root_dir", fake_root
    )
    res = _export({"filename": "报告", "content": "内容", "format": "html"})
    assert res["filepath"].startswith(str(tmp_path / "拆书详情"))
    assert res["filename"] == "报告.html"


@pytest.mark.parametrize("bad", [{"content": "  ", "format": "md"}, {"content": "x", "format": "docx"}])
def test_rejects_empty_content_and_unknown_format(bad, tmp_path):
    payload = {"filename": "报告", "output_dir": str(tmp_path), **bad}
    with pytest.raises(HTTPException) as ei:
        _export(payload)
    assert ei.value.status_code == 400
    assert not list(tmp_path.glob("报告*"))  # 不留半截文件


def test_open_dir_rejects_missing_path():
    with pytest.raises(HTTPException) as ei:
        asyncio.run(
            inspiration.deconstruct_export_open_dir({"path": "Z:\\不存在的目录\\x"})
        )
    assert ei.value.status_code == 400
