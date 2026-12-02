"""
示例 out-of-tree 插件：会话摘要服务（session-digest）

这是「装新能力 = 放文件 + 写一行配置」的活样板：
1. 本文件放进 backend/plugins/ 即被装载器发现；
2. 在 harness.json 的 home patch 里写一行
   {"id": "session-digest", "plugin": "session-digest"}
   （或直接 POST /api/harness/patch），ctx 里就多出 `sessionDigest` 服务；
3. 禁用/删除该行即整体卸载，effect 自动 unwind，不留残余。

它复用既有能力（会话事件流 + 投影折叠）组装新服务，正是 Harness 说的
"you extend dsh by mounting a plugin beside the others"。
"""

from app.core.plugin_kernel import PluginDeclaration


def _build(ctx, config):
    from app.core.session_journal import read
    from app.core.session_projection import ProjectionRegistry, default_units

    class SessionDigestService:
        """把一条会话的事件流折叠成一行人类可读摘要。"""

        @staticmethod
        def digest(session_id: str) -> dict:
            events = read(session_id)
            registry = ProjectionRegistry()
            for unit in default_units():
                registry.register(unit)
            state = (registry.snapshot(session_id).get("state") or {})
            messages = state.get("messages") or []
            usage = state.get("usage") or {}
            tool_stats = state.get("toolStats") or {}
            turns = state.get("turnBoundary") or {}
            return {
                "session_id": session_id,
                "event_count": len(events),
                "message_count": len(messages),
                "last_role": (messages[-1] or {}).get("role", "") if messages else "",
                "turns": turns.get("count") if isinstance(turns, dict) else None,
                "tool_calls": tool_stats.get("total") if isinstance(tool_stats, dict) else None,
                "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
            }

    ctx.provide("sessionDigest", SessionDigestService)


PLUGIN = PluginDeclaration(
    name="session-digest",
    apply=_build,
    provides=("sessionDigest",),
    description="示例 out-of-tree 插件：从会话事件流折叠出一条摘要",
)
