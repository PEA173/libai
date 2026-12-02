"""
Research Context Resolver — 双助手共享引擎的上下文隔离层（V3 §十）

                 Research Engine
                  /            \
                 /              \
        Global Context      Creative Context
              ↓                    ↓
          全局助手               创作助手

共享：搜索能力 / 阅读能力 / 证据体系 / 研究控制器
不共享：对话上下文 / 作品上下文 / 章节上下文 / 世界观上下文 / 用户创作状态

- 创作助手可读取【当前授权创作上下文】（调用方显式传入的只读快照）
- 研究结果只返回对应 AI 对话，绝不自动写入章节 / 角色 / 世界观 / 数据库
- 本模块为纯数据结构，不触碰任何 DB / 文件写入
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, Any, Optional


GLOBAL_ASSISTANT = "global"
CREATIVE_ASSISTANT = "creative"


@dataclass
class ResearchContext:
    """单次研究的上下文（纯数据，只读）"""
    assistant: str = GLOBAL_ASSISTANT  # global | creative
    query: str = ""
    novel_id: Optional[Any] = None
    chapter_id: Optional[Any] = None
    # 创作快照：调用方传入的只读副本（作品/章节/世界观摘要），引擎只读不写
    creative_snapshot: Dict[str, Any] = field(default_factory=dict)
    read_only: bool = True
    writes_allowed: bool = False
    isolation_token: str = ""

    def is_creative(self) -> bool:
        return self.assistant == CREATIVE_ASSISTANT

    def describe(self) -> str:
        if self.is_creative():
            return f"创作助手上下文（作品:{self.novel_id} 章节:{self.chapter_id}，只读）"
        return "全局助手上下文"


def resolve(
    query: str,
    novel_id: Optional[Any] = None,
    chapter_id: Optional[Any] = None,
    creative_snapshot: Optional[Dict[str, Any]] = None,
    assistant: Optional[str] = None,
) -> ResearchContext:
    """
    解析本次研究归属哪个助手。
    - 显式 assistant 参数优先；否则有 novel_id 即视为创作助手
    - creative_snapshot 仅接受调用方传入的 plain-data 副本，内部再做一次浅拷贝隔离
    """
    kind = assistant
    if kind not in (GLOBAL_ASSISTANT, CREATIVE_ASSISTANT):
        kind = CREATIVE_ASSISTANT if novel_id is not None else GLOBAL_ASSISTANT
    snap = dict(creative_snapshot or {})
    token = f"{kind}:{(novel_id if novel_id is not None else '-')}:{(chapter_id if chapter_id is not None else '-')}"
    return ResearchContext(
        assistant=kind,
        query=(query or "").strip(),
        novel_id=novel_id,
        chapter_id=chapter_id,
        creative_snapshot=snap,
        read_only=True,
        writes_allowed=False,
        isolation_token=token,
    )


def assert_no_writeback(context: ResearchContext) -> None:
    """写回禁令断言：研究上下文永远不可写（防御性，供调用链自检）"""
    assert context.read_only is True, "research context must be read-only"
    assert context.writes_allowed is False, "research must never write back"
