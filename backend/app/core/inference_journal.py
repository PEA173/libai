# backend/app/core/inference_journal.py
"""
推理日志（append-only）—— 对齐 DeepSeek Harness 的 "Model-visible means logged"。

每次 LLM 调用落一条 JSONL，完整记录模型真正看到的输入与产出：
provider / model / feature_domain / 采样参数 / messages / response / usage / 耗时 / 状态。

为什么需要它：
    没有这份日志，"同一个模型为什么这次写得差"只能靠猜——采样参数、系统提示、
    历史裁剪、注入内容全都是瞬时态。落盘之后，任意一次产出都能回溯到当时的
    完整 payload，可回放、可对比、可审计。

设计约束：
    - 旁路异步写（to_thread），绝不阻塞推理主链路
    - 按天分文件，append-only，不重写历史
    - 单字段超限截断并标记，避免长上下文把慢盘拖垮
    - 保留天数可配（默认 7 天），惰性清理
    - 关闭开关：环境变量 INFERENCE_JOURNAL=0
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from app.core import paths
from app.core.paths import DATA_DIR
from app.core.session_journal import get_current_session, get_current_step, get_current_turn

logger = logging.getLogger(__name__)

# 默认兼容引用，调用点动态通过 get_journal_dir() 优先获取
JOURNAL_DIR = DATA_DIR / "inference_journal"
_ENABLED = os.getenv("INFERENCE_JOURNAL", "1") != "0"
_MAX_FIELD_CHARS = 60_000
_RETAIN_DAYS = int(os.getenv("INFERENCE_JOURNAL_RETAIN_DAYS", "7") or "7")
_last_cleanup_day = ""


def get_journal_dir() -> Path:
    """获取推理日志目录（动态从 paths.DATA_DIR 取，支持测试与临时目录改道）。"""
    if globals().get("JOURNAL_DIR") and JOURNAL_DIR != paths.DATA_DIR / "inference_journal":
        return JOURNAL_DIR
    return paths.DATA_DIR / "inference_journal"


def enabled() -> bool:
    """推理日志是否开启（INFERENCE_JOURNAL=0 可整体关闭）。"""
    return _ENABLED


def new_request_id() -> str:
    """生成一次调用的追踪 ID（无需持久化，仅用于串联日志与用户侧反馈）。"""
    return uuid.uuid4().hex[:16]


def _truncate(text: str) -> Tuple[str, bool]:
    if len(text) <= _MAX_FIELD_CHARS:
        return text, False
    dropped = len(text) - _MAX_FIELD_CHARS
    return f"{text[:_MAX_FIELD_CHARS]}\n...[truncated {dropped} chars]", True


def _serialize_messages(messages: List[dict]) -> Tuple[List[dict], bool]:
    """序列化消息列表；非字符串内容统一转 JSON，超限逐条截断。"""
    out: List[dict] = []
    truncated = False
    for m in messages or []:
        content = m.get("content", "")
        if not isinstance(content, str):
            try:
                content = json.dumps(content, ensure_ascii=False)
            except (TypeError, ValueError):
                content = str(content)
        content, cut = _truncate(content)
        truncated = truncated or cut
        item = {"role": m.get("role", ""), "content": content}
        if m.get("tool_call_id"):
            item["tool_call_id"] = str(m.get("tool_call_id"))[:200]
        if m.get("name"):
            item["name"] = str(m.get("name"))[:200]
        if m.get("tool_calls"):
            calls = []
            for c in m.get("tool_calls") or []:
                if not isinstance(c, dict):
                    continue
                fn = c.get("function") or {}
                args = fn.get("arguments", "")
                if not isinstance(args, str):
                    try:
                        args = json.dumps(args, ensure_ascii=False, default=str)
                    except (TypeError, ValueError):
                        args = str(args)
                args, cut_args = _truncate(args)
                truncated = truncated or cut_args
                call = {
                    "id": str(c.get("id") or "")[:200],
                    "type": c.get("type") or "function",
                    "function": {"name": str(fn.get("name") or "")[:200], "arguments": args},
                }
                if cut_args:
                    call["function"]["arguments_truncated"] = True
                calls.append(call)
            item["tool_calls"] = calls
        if cut:
            item["truncated"] = True
        out.append(item)
    return out, truncated


def _write_line(line: str) -> None:
    try:
        jdir = get_journal_dir()
        jdir.mkdir(parents=True, exist_ok=True)
        path = jdir / f"{datetime.now():%Y-%m-%d}.jsonl"
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception as e:
        logger.warning(f"[Journal] 写入失败: {e}")


def _cleanup_old() -> None:
    """每天首次写入时清理过期日志（惰性，避免启动扫描）。"""
    # S-16 铁律：测试环境下坚决禁止删除任何历史日志，防止跑单测时误伤真实用户数据
    if os.getenv("TESTING") == "1" or os.getenv("PYTEST_CURRENT_TEST"):
        return

    global _last_cleanup_day
    today = datetime.now().strftime("%Y-%m-%d")
    if _last_cleanup_day == today:
        return
    _last_cleanup_day = today
    cutoff = datetime.now() - timedelta(days=_RETAIN_DAYS)
    try:
        jdir = get_journal_dir()
        if not jdir.is_dir():
            return
        for p in jdir.glob("*.jsonl"):
            try:
                day = datetime.strptime(p.stem, "%Y-%m-%d")
            except ValueError:
                continue
            if day < cutoff:
                # 生产目录终极防误伤检查
                try:
                    resolved_p = p.resolve()
                    prod_data = (paths.ROOT_DIR / "data").resolve()
                    if prod_data in resolved_p.parents and (os.getenv("TESTING") == "1" or os.getenv("PYTEST_CURRENT_TEST")):
                        logger.warning(f"[Journal] 拦截针对生产日志的删除操作: {p}")
                        continue
                except Exception as ex:
                    logger.debug(f"[Journal] 校验生产路径失败: {ex}")
                p.unlink()
                logger.info(f"[Journal] 已清理过期日志: {p.name}")
    except Exception as e:
        logger.warning(f"[Journal] 清理旧日志失败: {e}")


async def log_inference(
    *,
    request_id: str,
    provider: str,
    model: str,
    messages: List[dict],
    response: str,
    temperature: Optional[float],
    top_p: Optional[float],
    max_tokens: int,
    feature_domain: str = "",
    session_type: str = "",
    novel_id: Any = "",
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    duration_ms: int = 0,
    status: str = "ok",
    error: str = "",
    tools: Optional[List[dict]] = None,
    tool_choice: Any = None,
    response_format: Any = None,
    turn_id: str = "",
    step_id: str = "",
) -> None:
    """异步落一条推理记录。任何异常都只告警，绝不影响业务调用。

    Model-visible means logged：**模型看得见的一切都要留痕**——除 messages 外，
    工具 schema（tools）、tool_choice、response_format 同样是输入的一部分；
    缺了它们，事后无法解释「模型为什么没调工具」。turn/step 用于和会话事件流对齐。
    """
    if not _ENABLED:
        return
    try:
        from app.core.workbench_contract import _redact_value
        msgs, msg_truncated = _serialize_messages(messages)
        msgs = _redact_value(msgs)
        resp, resp_truncated = _truncate(str(_redact_value(response or "")))
        error = str(_redact_value(error or ""))
        # 工具 schema 只记「名字 + 描述 + 参数名」，避免日志被超长 JSON Schema 灌爆
        tool_digest = []
        for tool in (tools or []):
            fn = (tool or {}).get("function") or {}
            if not fn and (tool or {}).get("name"):
                fn = tool  # Anthropic 形状：{name, description, input_schema}
            params = fn.get("parameters") or fn.get("input_schema") or {}
            tool_digest.append({
                "name": fn.get("name", ""),
                "description": (fn.get("description") or "")[:200],
                "params": sorted((params.get("properties") or {}).keys()),
                "required": list(params.get("required") or []),
            })
        record = {
            "ts": datetime.now().isoformat(timespec="milliseconds"),
            "request_id": request_id,
            "session_id": get_current_session(),
            "turn_id": turn_id or get_current_turn(),
            "step_id": step_id or get_current_step(),
            "provider": provider,
            "model": model,
            "feature_domain": feature_domain or "",
            "session_type": session_type or "",
            "novel_id": str(novel_id or ""),
            "sampling": {
                "temperature": temperature,
                "top_p": top_p,
                "max_tokens": max_tokens,
            },
            "messages": msgs,
            "message_count": len(msgs),
            "input_chars": sum(len(m["content"]) for m in msgs),
            "tools": tool_digest,
            "tool_count": len(tool_digest),
            "tool_choice": tool_choice if isinstance(tool_choice, (str, type(None))) else "object",
            "response_format": response_format if isinstance(response_format, (str, type(None))) else "object",
            "response": resp,
            "response_chars": len(response or ""),
            "truncated": msg_truncated or resp_truncated,
            "usage": {
                "prompt_tokens": int(prompt_tokens or 0),
                "completion_tokens": int(completion_tokens or 0),
            },
            "duration_ms": int(duration_ms or 0),
            "status": status,
            "error": (error or "")[:1000],
        }
        line = json.dumps(record, ensure_ascii=False)
        await asyncio.to_thread(_write_line, line)
        await asyncio.to_thread(_cleanup_old)
    except Exception as e:
        logger.warning(f"[Journal] 记录推理日志失败: {e}")


def query_recent(
    limit: int = 20,
    novel_id: Any = "",
    feature_domain: str = "",
) -> List[Dict[str, Any]]:
    """倒序读取最近 N 条推理记录，可按小说 / 功能域过滤（供诊断与回放使用）。"""
    jdir = get_journal_dir()
    if not jdir.is_dir():
        return []
    rows: List[Dict[str, Any]] = []
    for path in sorted(jdir.glob("*.jsonl"), reverse=True):
        try:
            with open(path, "r", encoding="utf-8") as f:
                lines = f.readlines()
        except Exception as e:
            logger.warning(f"[Journal] 读取 {path.name} 失败: {e}")
            continue
        for raw in reversed(lines):
            raw = raw.strip()
            if not raw:
                continue
            try:
                rec = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if novel_id and str(rec.get("novel_id", "")) != str(novel_id):
                continue
            if feature_domain and rec.get("feature_domain") != feature_domain:
                continue
            rows.append(rec)
            if len(rows) >= limit:
                return rows
    return rows
