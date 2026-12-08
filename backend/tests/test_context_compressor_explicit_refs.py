"""认知 P1-8：压缩器必须保留用户显式引用的消息。

显式引用（#锚点 / 选中片段 / 文本附件 / 引用回复）是用户主动提供的内容，
即使落在「最近 4 条」之外，也不能被摘要或删除。
"""
from app.core.context_compressor import FourLayerCompressor, _keep_with_explicit_refs


def _msg(role: str, content: str) -> dict:
    return {"role": role, "content": content}


def test_aggressive_compress_keeps_old_explicit_reference():
    compressor = FourLayerCompressor()
    messages = [
        _msg("system", "系统提示"),
        _msg("user", "【上下文引用 - 当前章节】\n旧正文片段"),
        _msg("assistant", "旧回答"),
        _msg("user", "普通旧消息1"),
        _msg("assistant", "普通旧回答1"),
        _msg("user", "普通旧消息2"),
        _msg("assistant", "普通旧回答2"),
        _msg("user", "最新消息"),
    ]

    out = compressor._aggressive_compress(messages)
    joined = "\n".join(str(m.get("content") or "") for m in out)

    assert "【上下文引用 - 当前章节】" in joined
    assert "普通旧消息1" not in joined


def test_keep_with_explicit_refs_covers_selection_and_attachment():
    messages = [
        _msg("system", "系统提示"),
        _msg("user", "【作者当前在编辑器选中的正文片段】\n选中文字"),
        _msg("assistant", "旧回答1"),
        _msg("user", "【文本附件 - a.txt (1KB)】\n附件正文"),
        _msg("assistant", "旧回答2"),
        _msg("user", "旧消息3"),
        _msg("assistant", "旧回答3"),
        _msg("user", "最新消息"),
    ]

    kept = _keep_with_explicit_refs(messages)
    joined = "\n".join(str(m.get("content") or "") for m in kept)

    assert "选中文字" in joined
    assert "附件正文" in joined
    # 最近 4 条照常保留
    assert "最新消息" in joined
