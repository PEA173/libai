"""回归测试：动手执行指令零工具纠偏续轮 + 未验证落盘声明检测 + 非小说技术请求跳过文学守卫。"""

from __future__ import annotations

import pytest

from app.api import ai as ai_api
from app.core import dsh_bridge


class TestPureUserQueryAndExecutionIntent:
    def test_extract_pure_user_query_strips_workspace_context(self):
        wrapped = (
            "【工作区环境参考（供背景感知，若用户指令与此无关请直接回答用户需求）】"
            "用户当前处于「书架主页」界面。\n## 当前打开的小说上下文\n- 小说标题：《测试》\n\n"
            "【用户指令】\n写一个连接微信能读取指定群聊聊天记录的mcp，并连接这个mcp。"
        )
        assert (
            ai_api._extract_pure_user_query(wrapped)
            == "写一个连接微信能读取指定群聊聊天记录的mcp，并连接这个mcp。"
        )

    @pytest.mark.parametrize(
        "query",
        [
            "写一个连接微信能读取指定群聊聊天记录的mcp，并连接这个mcp。",
            "【工作区环境参考】书架主页\n\n【用户指令】\n写一个连接微信能读取指定群聊聊天记录的mcp，并连接这个mcp。",
            "帮我写个 Python 脚本保存到本地",
            "创建一个自动备份文件并运行脚本",
        ],
    )
    def test_requires_tool_execution_positive(self, query):
        assert ai_api._requires_tool_execution(query) is True

    @pytest.mark.parametrize(
        "query",
        [
            "怎么写一个微信 mcp？",
            "给我出个方案，先别动手",
            "微信 MCP 的原理是什么",
            "帮我续写第三章正文",
        ],
    )
    def test_requires_tool_execution_negative(self, query):
        assert ai_api._requires_tool_execution(query) is False


class TestUnverifiedClaimsAndProseGuardSkip:
    @pytest.mark.parametrize(
        "answer",
        [
            "工作区已存在 wechat_mcp_server.py，你可以直接配置。",
            "一、MCP 服务脚本（工作区已落盘）",
            "已连接这个 MCP 服务，现在可以使用了。",
            "已挂载并已接入外部服务。",
        ],
    )
    def test_detect_unverified_claims_catches_fake_drop(self, answer):
        assert dsh_bridge.detect_unverified_claims(answer, 0) is True
        assert dsh_bridge.detect_unverified_claims(answer, 1) is False

    @pytest.mark.asyncio
    async def test_proseforge_guard_skipped_for_mcp_code_request(self):
        wrapped = (
            "【工作区环境参考】小说标题：《测试》\n\n"
            "【用户指令】\n写一个连接微信能读取指定群聊聊天记录的mcp，并连接这个mcp。"
        )
        result = await ai_api._run_proseforge_guards(wrapped, "```python\nprint('hi')\n```" * 40)
        assert result["available"] is False
        assert result["mode"] == "skipped_non_prose"
