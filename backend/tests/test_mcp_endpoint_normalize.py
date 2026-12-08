"""MCP 端点归一化回归：用户填完整端点时不得重复拼接路径。

2026-12-08 实测：填 http://127.0.0.1:8765/mcp 后客户端再拼 /mcp，
实际请求变成 /mcp/mcp → 404；SSE 同理 /sse/sse。
"""
from app.core.mcp_manager import normalize_mcp_endpoint


def test_streamable_http_full_endpoint_is_not_doubled():
    assert normalize_mcp_endpoint("http://127.0.0.1:8765/mcp", "/mcp") == "http://127.0.0.1:8765"
    assert normalize_mcp_endpoint("http://127.0.0.1:8765/mcp/", "/mcp") == "http://127.0.0.1:8765"
    # 大小写不敏感
    assert normalize_mcp_endpoint("http://127.0.0.1:8765/MCP", "/mcp") == "http://127.0.0.1:8765"


def test_sse_full_endpoint_is_not_doubled():
    assert normalize_mcp_endpoint("http://127.0.0.1:8765/sse", "/sse") == "http://127.0.0.1:8765"
    assert normalize_mcp_endpoint("http://127.0.0.1:8765/sse/", "/sse") == "http://127.0.0.1:8765"


def test_base_url_and_other_paths_are_preserved():
    assert normalize_mcp_endpoint("http://127.0.0.1:8765", "/mcp") == "http://127.0.0.1:8765"
    assert normalize_mcp_endpoint("http://127.0.0.1:8765/base", "/mcp") == "http://127.0.0.1:8765/base"
    assert normalize_mcp_endpoint("  http://127.0.0.1:8765/mcp  ", "/mcp") == "http://127.0.0.1:8765"
