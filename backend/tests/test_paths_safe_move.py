import os
import pytest
from pathlib import Path
from unittest.mock import patch
from app.core.paths import safe_move_file, normalize_cross_platform_path


def test_normalize_cross_platform_path():
    """验证路径格式化去引号与规范化"""
    p1 = normalize_cross_platform_path('"E:/novels/book.txt"')
    assert p1 == Path("E:/novels/book.txt")

    p2 = normalize_cross_platform_path("'D:\\data\\chapter.md'")
    assert p2 == Path("D:\\data\\chapter.md")

    p3 = normalize_cross_platform_path(Path("backend/data"))
    assert p3 == Path("backend/data")


def test_safe_move_file_atomic(tmp_path):
    """验证同卷正常移动原子成功"""
    src = tmp_path / "source.txt"
    dst = tmp_path / "sub" / "dest.txt"
    src.write_text("hello world", encoding="utf-8")

    assert safe_move_file(src, dst) is True
    assert not src.exists()
    assert dst.exists()
    assert dst.read_text(encoding="utf-8") == "hello world"


def test_safe_move_file_cross_volume_winerror17(tmp_path):
    """验证跨卷遇到 WinError 17 时自动回退至复制与清理，绝不崩溃"""
    src = tmp_path / "cross_src.txt"
    dst = tmp_path / "cross_dst.txt"
    src.write_text("cross drive data", encoding="utf-8")

    # 模拟 os.replace 抛出 WinError 17
    mock_err = OSError("系统无法将文件移动到另一磁盘驱动器")
    mock_err.winerror = 17

    with patch("os.replace", side_effect=mock_err):
        assert safe_move_file(src, dst) is True
        assert not src.exists()
        assert dst.exists()
        assert dst.read_text(encoding="utf-8") == "cross drive data"
