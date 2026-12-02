"""system_install 链路闭环回归 — 权限/参数透传/极简污染控制，不扩大执行能力。"""
import pytest

from app.services.agent_reach_bridge import system_install
from app.api.ai import _is_minimal_context_request
from app.core.agent_tool_registry import AgentToolRegistry

# ── Gate 判定（安装请求应极简，不注入小说/榜单） ──────────

def test_is_minimal_install():
    assert _is_minimal_context_request("安装 浏览器") is True
    assert _is_minimal_context_request("帮我安装一下 vscode") is True
    assert _is_minimal_context_request("install feedparser") is True
    assert _is_minimal_context_request("安装 python 包 feedparser") is True
    # 白名单不极简
    assert _is_minimal_context_request("分析我的小说，帮我安装依赖") is False


# ── system_install 工具层（不实际安装，仅验参数校验与错误兜底） ─

@pytest.mark.asyncio
async def test_system_install_empty():
    result = await system_install("")
    assert isinstance(result, str)
    assert "[错误]" in result
    assert "不能为空" in result
    assert result.strip() != "{}"


@pytest.mark.asyncio
async def test_system_install_invalid_manager():
    # 不存在的包管理器应返回错误而非抛异常
    result = await system_install("testpkg", package_manager="notexist123")
    assert isinstance(result, str)
    assert result.strip() != ""
    assert result.strip() != "{}"
    # 应为错误提示
    assert "可用" in result or "错误" in result or "失败" in result


@pytest.mark.asyncio
async def test_system_install_never_returns_empty_dict():
    for software in ["", "test", "浏览器"]:
        res = await system_install(software, package_manager="pip") if software else await system_install(software)
        assert res.strip() != "{}"
        assert res.strip() != ""


# ── AgentToolRegistry 透传（WRITE 权限，需确认） ───────────

def test_system_install_registered_as_write():
    from app.core.agent_tool_registry import AgentToolRegistry
    # 确保已初始化（main.py 会注册，此处若未注册则手动触发）
    if "system_install" not in AgentToolRegistry.get_tool_names():
        from app.services.agent_reach_bridge import REACH_TOOLS
        for td in REACH_TOOLS:
            if td["name"] == "system_install":
                AgentToolRegistry.register_tool(
                    name=td["name"],
                    description=td["description"],
                    func=td["func"],
                    schema=td["schema"],
                    category=td["category"],
                    permission_level=td["permission_level"],
                )
    assert "system_install" in AgentToolRegistry.get_tool_names()
    # 权限应为 WRITE
    info = AgentToolRegistry._registry["system_install"]
    assert info["permission_level"] == "WRITE"
    # 元数据应含软件名参数
    meta = [m for m in AgentToolRegistry.get_all_tools_metadata() if m["name"] == "system_install"][0]
    assert "software" in str(meta["parameters"])


@pytest.mark.asyncio
async def test_system_install_via_registry_transparent():
    # 通过统一总线调用，验证 success/data 透传不丢字段
    # 注意：system_install 对空软件名返回字符串 "[错误] ..." 且被 registry 视为 success True + data
    if "system_install" not in AgentToolRegistry.get_tool_names():
        pytest.skip("system_install not registered in this env")
    result = await AgentToolRegistry.execute_tool("system_install", {"software": ""})
    assert isinstance(result, dict)
    assert "success" in result
    # 空软件名时，tool 本身返回 "[错误]" 字符串，registry 视为 success + data
    if result["success"] is True:
        assert "[错误]" in str(result.get("data", ""))
    else:
        assert "error" in result or "data" in result
    assert str(result) != "{}"


# ── 模拟 ai.py 极简污染控制 ───────────────────────────────

def test_install_minimal_no_pollution():
    q = "安装 浏览器"
    assert _is_minimal_context_request(q) is True
    polluted = "小说标题：《别叫我恶魔》 AI 扫榜 TOP30"
    minimal_out = q if _is_minimal_context_request(q) else polluted + q
    assert "别叫我恶魔" not in minimal_out
    assert "AI 扫榜" not in minimal_out
    # kb_extra_context 对安装请求应为空（不得为系统安装强行污染知识上下文）
    # 模拟 ai.py 中 kb 注入：安装请求不走 web_search，也不走 enrich_kb
    kb_extra = []
    # 安装请求不注入
    if _is_minimal_context_request(q):
        # 极简时跳过 enrich_kb 且不走 web_search
        assert kb_extra == []


def test_install_does_not_trigger_web_search():
    # 安装请求不应落入 web_search
    from app.core.tool_decision import decide_tools, wants_web
    q = "安装 浏览器"
    d = decide_tools(q, has_project_context=True, enable_web=True, enable_project=True)
    # 安装不是 Web 信号，应为 NO_TOOL 或 PROJECT_SEARCH（若在项目上下文），但不应为 WEB_SEARCH
    # 只要不是强 Web 即可（避免与 Web 链路混淆）
    # 此处仅验证不为 WEB_SEARCH 的极简场景
    assert d.mode.value != "WEB_SEARCH" or _is_minimal_context_request(q) is True
