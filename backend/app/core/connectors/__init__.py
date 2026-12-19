# -*- coding: utf-8 -*-
"""Aris P3/P4 · 通用连接器包。梨白记忆是真源，连接器是投影/知识源。"""
from .base import (
    BaseConnector, ConnectorPermissions, ConnectorStore, MemoryDocument,
    MemoryRecord,
)
from .obsidian import ObsidianConnector

# 已实现适配器注册表：只有本地 Markdown/Obsidian。
# Notion/飞书/语雀/Drive 等云连接器未接通（只有 BaseConnector 协议），
# 绑定云 connector_id 会明确报未知连接器，不假装接通；后续加适配器
# 不改记忆核心（云端默认只读、凭证走安全连接流程不落明文）。
CONNECTOR_TYPES = {
    "obsidian": ObsidianConnector,
    "local_markdown": ObsidianConnector,  # 本地 Markdown 复用 Obsidian 核心
}


def make_connector(binding: dict, *, db_path=None) -> BaseConnector:
    cls = CONNECTOR_TYPES.get(str(binding.get("connector_id") or "obsidian"))
    if cls is None:
        raise ValueError(f"未知连接器: {binding.get('connector_id')}")
    return cls(binding, db_path=db_path)


__all__ = [
    "BaseConnector", "ConnectorPermissions", "ConnectorStore",
    "MemoryDocument", "MemoryRecord", "ObsidianConnector",
    "CONNECTOR_TYPES", "make_connector",
]
