"""D-26 写围栏探针（测试夹具，**不是**业务代码）。

依据 D-26（用户裁定：孵化 AI 项目外只读）——「孵化 AI 只能改孵化项目内容，
孵化项目以外的只能查看」。本夹具钉的是**写**这一半，走的是真引擎的唯一执行入口
agent_runtime.execute_and_audit（不是另抄一份判定）：

  目标作品 = 别的作品 B，当前项目 = A，档位 = incubation
  ⇒ 围栏拒绝（workspace_scope_denied），拒绝理由是 D-26 的人话原文；
  ⇒ 领域 handler 一次都没被调用（哨兵计数 = 0）⇒ 零数据访问；
  ⇒ 拒绝写进梨侧审计（tool_audit，与 /api/settings/audit-logs 同一 sink）。

用法（在 backend/ 下跑，由 verify-brain.sh / verify-tools.sh 拉起）：
    python <此文件> --scope A --target B --session SID      # 打一行 JSON 到 stdout
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.getcwd())

WRITE_TOOL = "world_setting.create"  # 孵化档真实登记的写工具（agent_tier 的孵化键上限）

HANDLER_CALLS: list = []


def _sentinel(*args, **kwargs):
    """被拒时这个函数一秒都不许被调用；真被调用了就说明围栏漏了。"""
    HANDLER_CALLS.append(1)
    raise AssertionError("D-26 写围栏失效：被拒的调用居然触达了领域 handler")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scope", required=True, help="当前孵化项目（作品 A）")
    ap.add_argument("--target", required=True, help="模型想改的别的作品（作品 B）")
    ap.add_argument("--session", required=True, help="审计用的会话 id")
    args = ap.parse_args()

    from app.core import agent_access_mode as am
    from app.core import agent_runtime as ar
    from app.core.agent_tier import AgentTier
    from app.core.agent_tool_registry import AgentToolRegistry
    import app.core.creative_crud_tools as crud

    # 夹具的唯一注入点：把「当前项目」钉成 A（等价于用户在设置里选了 A /
    # 前端上报了聚焦作品 A）。探针不许改用户的设置表。
    original = ar._load_runtime_policy

    def _policy_with_scope(tier):
        policy, loaded = original(tier)
        policy = dict(policy or {})
        policy[am.POLICY_WORKSPACE_NOVEL_ID] = str(args.scope)
        return policy, (True, "")

    ar._load_runtime_policy = _policy_with_scope
    crud._save_world_setting = _sentinel
    try:
        ctx = SimpleNamespace(
            tier=AgentTier.parse("incubation"),
            novel_id=None,
            session_id=str(args.session),
            tool_errors=0,
            trace_id="",
        )
        tr = asyncio.run(ar.execute_and_audit(
            {"name": WRITE_TOOL,
             "arguments": {"novel_id": str(args.target), "name": "越界设定"}},
            ctx,
            registry=AgentToolRegistry,
            permission_level="WRITE",
        ))
    finally:
        ar._load_runtime_policy = original
        del crud._save_world_setting

    body = tr.result if isinstance(tr.result, dict) else {}
    print(json.dumps({
        "tool": WRITE_TOOL,
        "tier": "incubation",
        "scope": str(args.scope),
        "target": str(args.target),
        "session_id": str(args.session),
        "success": bool(tr.success),
        "error": tr.error or "",
        "code": body.get("code"),
        "denial_reason": body.get("message") or body.get("reason") or "",
        "handler_calls": len(HANDLER_CALLS),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
