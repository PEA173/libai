# -*- coding: utf-8 -*-
"""P1-2：MCP 配置变更 → DSH 内核 profile 同步。

外部 MCP 服务器是由 DSH 原生 ``@deepseek-ai/dsh-mcp-client`` 按 profile 受管段
注入的。设置页保存/删除/重连 MCP 后，如果只改了 ``mcp_servers.json`` 而不重渲染
受管段，内核读到的是旧文件；常驻内核更不会被回收，于是「保存成功」和「模型真的
能用这些工具」之间会隔着一个冷启动甚至一次手动重启软件。

本模块把这两步收敛成一次原子动作：
  ① 对每一份「应当携带 MCP」的受管 profile 调 ``ensure_profile_routes`` 重渲染
     （MCP 段与模型路由段在同一段受管标记里，天然一致）；
  ② 只有字节真的变了才 ``bump_profile_generation`` —— 常驻内核在**下一轮开跑前**
     自我重建（不打断正在跑的那一轮），界面据此说「下一轮生效」。
"""

from __future__ import annotations

import logging
from typing import Any, Dict

logger = logging.getLogger(__name__)


def _mcp_profiles() -> list[str]:
    """需要携带 MCP 段的受管 profile（与 dsh_profile.ensure_profile_routes 同口径）。"""
    from app.core import dsh_profile

    wanted = [
        dsh_profile.TIER_PROFILES.get("workspace_write"),
        dsh_profile.TIER_PROFILES.get("full"),
    ]
    ordered: list[str] = []
    for name in wanted:
        if name and dsh_profile.is_managed_profile(name) and name not in ordered:
            ordered.append(name)
    return ordered


def sync_mcp_to_dsh() -> Dict[str, Any]:
    """把当前 MCP 配置重渲染进受管 profile，并让常驻内核在下一轮重建。

    返回结构供设置页与验收脚本直接展示（不抛异常：MCP 服务本身的成败不能被
    「内核 profile 暂时写不进去」连坐，例如模型配置缺失时该服务仍应可用）。
    """
    from app.core import dsh_profile, dsh_resident

    profiles: Dict[str, str] = {}
    changed_profiles: list[str] = []
    failed: list[str] = []

    for name in _mcp_profiles():
        patch = dsh_profile.profile_patch_path(name)
        if not patch.is_file():
            profiles[name] = "尚未落盘（首次使用该档时会按最新配置生成）"
            continue
        try:
            before = patch.read_bytes()
        except OSError as exc:
            profiles[name] = f"读取失败（{type(exc).__name__}），未改动"
            failed.append(name)
            continue
        ok, why = dsh_profile.ensure_profile_routes(name)
        try:
            after = patch.read_bytes()
        except OSError:
            after = b""
        if ok and after != before:
            changed_profiles.append(name)
            profiles[name] = "已更新 MCP 段"
        elif ok:
            profiles[name] = "已是最新（内容未变化）"
        else:
            failed.append(name)
            profiles[name] = f"未能同步：{why}"

    if changed_profiles:
        dsh_resident.bump_profile_generation()
        logger.info("[MCP→DSH] 已重渲染受管 profile 并标记常驻内核下一轮重建：%s", changed_profiles)

    if changed_profiles:
        message = "已同步到 AI 助手：下一轮对话开始时自动重建内核并使用最新 MCP 工具"
        reload_state = "next_turn"
    elif failed:
        message = "MCP 已保存，但内核 profile 暂未同步（模型配置或 profile 尚未就绪）"
        reload_state = "none"
    else:
        message = "MCP 配置与 AI 助手内核已一致，无需重建"
        reload_state = "none"

    return {
        "changed": bool(changed_profiles),
        "changed_profiles": changed_profiles,
        "failed_profiles": failed,
        "profiles": profiles,
        "reload": reload_state,
        "message": message,
    }
