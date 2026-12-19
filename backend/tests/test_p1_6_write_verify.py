"""P1-6 写验扩面：文件哈希检出、未映射明示未验证。"""
import asyncio

from app.core.agent_runtime import _verify_write_result


def test_file_hash_match_and_mismatch(tmp_path):
    target = tmp_path / "chapter.md"
    target.write_text("正文内容", encoding="utf-8")
    ok, err = asyncio.run(_verify_write_result(
        "file.write", {"path": str(target), "content": "正文内容"}, None))
    assert ok and err is None
    # 制造验证失败：落盘内容与预期不符
    ok, err = asyncio.run(_verify_write_result(
        "file.write", {"path": str(target), "content": "被改过的内容"}, None))
    assert not ok and "哈希不符" in err
    ok, err = asyncio.run(_verify_write_result(
        "file.write", {"path": str(tmp_path / "nope.md"), "content": "x"}, None))
    assert not ok and "未落盘" in err


def test_unmapped_tool_marked_unverified():
    ok, err = asyncio.run(_verify_write_result(
        "some.unmapped_write", {"foo": "bar"}, None))
    assert not ok
    assert err.startswith("verify_unmapped:")
    assert "未验证" in err
