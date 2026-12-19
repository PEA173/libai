"""T-394：内核 --json 增量投影（P-09）在梨侧桥上的消费契约。

钉住的命题（纯函数级，喂桩 NDJSON，不 spawn 内核）：
  a. 新内核的 text_delta / thinking_delta ⇒ 逐条转成既有的 content / thinking
     （前端 SSE 契约不变：还是 content，只是条数从 1 变成 N、时间递增）
  b. step 提交时的整段 text（streamed=true）不再重复下发 —— 否则用户看到两份正文
  c. 老内核（没有 text_delta、text 不带 streamed）⇒ 行为与 T-394 之前逐字节一致
     （换机器 / 补丁没 apply 时的兜底，这一条不能坏）
  d. 整段以累计为前缀（重试后被截短的形态）⇒ 只补尾巴，不重发整段
  e. 同步内重试的 text_retract ⇒ 清账，之后的分片重新开始，且不往 SSE 塞新事件类型
  f. thinking 的分片不能被 strip 掉空白（词间空格会丢）

反向验证：把 DshDeltaAssembler.settle 改成永远返回 clean（不做去重）⇒ b/d 必红；
把 parse_dsh_event 的 text_delta 分支删掉 ⇒ a 必红、c 仍绿（证明两条路径确实独立）。
"""
from __future__ import annotations

import json

from app.core import dsh_bridge as B


def _ndjson(*events: dict) -> str:
    return "\n".join(json.dumps(e, ensure_ascii=False) for e in events)


def _content_of(events: list[dict]) -> list[str]:
    return [str(e.get("content") or "") for e in events if e.get("type") == "content"]


# ---------------------------------------------------------------- a. 增量 -> 多条 content
def test_text_delta_becomes_multiple_content_events():
    text = _ndjson(
        {"type": "status", "phase": "step_start", "turn": 1, "step": 1},
        {"type": "text_delta", "text": "秋", "seq": 0, "turn": 1, "step": 1},
        {"type": "text_delta", "text": "天", "seq": 1, "turn": 1, "step": 1},
        {"type": "text_delta", "text": "很好", "seq": 2, "turn": 1, "step": 1},
        {"type": "text", "text": "秋天很好", "streamed": True},
        {"type": "final", "text": "秋天很好"},
    )
    events = B.map_dsh_ndjson(text)
    contents = _content_of(events)
    assert contents == ["秋", "天", "很好"], contents
    assert "".join(contents) == "秋天很好"
    # 没有把 streamed 之类的内核私有字段漏给前端
    assert all("streamed" not in e and "delta" not in e for e in events)
    assert events[-1]["type"] == "done"


def test_thinking_delta_keeps_whitespace():
    text = _ndjson(
        {"type": "thinking_delta", "text": "先想", "step": 1},
        {"type": "thinking_delta", "text": " ", "step": 1},
        {"type": "thinking_delta", "text": "再答", "step": 1},
        {"type": "thinking", "text": "先想 再答", "streamed": True},
    )
    events = B.map_dsh_ndjson(text)
    thinking = [e["content"] for e in events if e.get("type") == "thinking"]
    assert thinking == ["先想", " ", "再答"], thinking
    assert "".join(thinking) == "先想 再答"


def test_full_text_dropped_when_deltas_already_carried_it():
    text = _ndjson(
        {"type": "text_delta", "text": "完整一段", "step": 1},
        {"type": "text", "text": "完整一段", "streamed": True},
    )
    assert _content_of(B.map_dsh_ndjson(text)) == ["完整一段"]


# ---------------------------------------------------------------- b/c. 向后兼容
def test_legacy_whole_text_still_single_content():
    """老内核（没打 P-09）：一步一条 text，不带 streamed，必须原样透出。"""
    text = _ndjson(
        {"type": "thinking", "text": "想一下"},
        {"type": "text", "text": "整段答复"},
        {"type": "final", "text": "整段答复"},
    )
    events = B.map_dsh_ndjson(text)
    assert [e["type"] for e in events] == ["thinking", "content", "final", "done"], events
    assert _content_of(events) == ["整段答复"]


def test_legacy_multi_step_keeps_every_step():
    text = _ndjson(
        {"type": "text", "text": "第一步"},
        {"type": "text", "text": "第二步"},
        {"type": "final", "text": "第二步"},
    )
    assert _content_of(B.map_dsh_ndjson(text)) == ["第一步", "第二步"]


def test_unknown_streamed_false_is_not_deduped():
    """整段事件即使带 streamed=false，也要按老路发（不能当成已下发）。"""
    text = _ndjson(
        {"type": "text_delta", "text": "甲", "step": 1},
        {"type": "text", "text": "甲乙", "streamed": False},
    )
    assert _content_of(B.map_dsh_ndjson(text)) == ["甲", "乙"]


# ---------------------------------------------------------------- d. 前缀自愈
def test_prefix_self_heal_emits_only_tail():
    text = _ndjson(
        {"type": "text_delta", "text": "前半", "step": 3},
        {"type": "text", "text": "前半后半", "streamed": True},
    )
    assert _content_of(B.map_dsh_ndjson(text)) == ["前半", "后半"]


def test_mismatch_falls_back_to_full_event():
    """累计与整段对不上（多块 / 认不出的形态）：宁可多发一次整段，也不能丢内容。"""
    text = _ndjson(
        {"type": "text_delta", "text": "AAA", "step": 1},
        {"type": "text", "text": "BBB", "streamed": True},
    )
    assert _content_of(B.map_dsh_ndjson(text)) == ["AAA", "BBB"]


def test_short_streamed_snapshot_is_dropped():
    """2026-12-17 实测：步骤快照 3273 字 < 已发增量 11372 字，快照只是旧前缀。

    旧实现把短快照当新增量再发一次，前端出现整段重复；声明 streamed 的前缀快照必须吃掉。
    """
    text = _ndjson(
        {"type": "text_delta", "text": "前半", "step": 1},
        {"type": "text", "text": "前", "streamed": True},
    )
    assert _content_of(B.map_dsh_ndjson(text)) == ["前半"]


def test_short_unstreamed_snapshot_is_not_dropped():
    """没声明 streamed 的短整段仍按老路发，不能以「像前缀」为由吞掉正文。"""
    text = _ndjson(
        {"type": "text_delta", "text": "前半", "step": 1},
        {"type": "text", "text": "前", "streamed": False},
    )
    assert _content_of(B.map_dsh_ndjson(text)) == ["前半", "前"]


def test_final_delta_ignores_previous_step_narration():
    """多步轮次：final 只与最后一步正文比对，前面工具旁白不能让整篇重发。"""
    parts = ["已读完第一本，继续第二本。", "已读齐五本。", "### 一、拆解\n正文"]
    final_text = "### 一、拆解\n正文"
    assert B._final_delta_for_step(parts, 2, final_text, "正文") == ""
    # 旧行为用整轮拼接比对；再叠上内核的短快照（脚本末段）后前缀彻底对不上，整篇 final 重发
    legacy_parts = ["已读齐五本。", final_text, "### 一、拆解"]
    assert B._compute_final_delta("".join(legacy_parts), final_text, "") == final_text


def test_final_delta_appends_only_missing_tail_for_last_step():
    parts = ["旁白", "第一段。"]
    assert B._final_delta_for_step(parts, 1, "第一段。第二段。", "第一段。") == "第二段。"


# ---------------------------------------------------------------- e. 重试清账
def test_text_retract_resets_accounting_and_is_not_forwarded():
    text = _ndjson(
        {"type": "text_delta", "text": "试跑", "step": 1},
        {"type": "text_retract", "turn": 1, "step": 1, "chars": 2},
        {"type": "text_delta", "text": "重来", "step": 1},
        {"type": "text", "text": "重来", "streamed": True},
    )
    events = B.map_dsh_ndjson(text)
    # 判重不看撤回了多少：撤回到达后整段与新分片一致，整段照旧被吃掉
    assert _content_of(events) == ["试跑", "重来"]
    assert all(e.get("type") != "text_retract" for e in events)


def test_assembler_reset_clears_only_target_step():
    asm = B.DshDeltaAssembler()
    asm.note("text", 1, "一步")
    asm.note("text", 2, "二步")
    asm.reset("text", 1)
    assert asm.sent("text", 1) == ""
    assert asm.sent("text", 2) == "二步"


def test_assembler_note_without_step_uses_last_step():
    asm = B.DshDeltaAssembler()
    asm.note("text", 5, "a")
    asm.note("text", None, "b")
    assert asm.sent("text") == "ab"


# ---------------------------------------------------------------- 内核事件原样识别的边界
def test_parse_delta_preserves_empty_and_side_types():
    assert B.parse_dsh_event({"type": "text_delta", "text": ""}) == []
    assert B.parse_dsh_event({"type": "thinking_delta"}) == []
    retract = B.parse_dsh_event({"type": "text_retract", "step": 2})
    assert retract == [{"type": "text_retract", "step": 2}]
