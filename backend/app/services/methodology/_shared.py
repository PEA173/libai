"""创作方法论引擎 — 服务层共享辅助（LLM 输出解析 / JSON 字段安全读写 / GEPA 轨迹 / 指纹）"""

import functools
import hashlib
import json
import logging
import re
import time
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

# 单次分析喂给模型的内容上限（与孵化助手同级，防止超长文本失控）
ANALYZE_MAX_CONTENT = 60000
# 分析上下文下限：低于此长度的文本无法构成有效分析
ANALYZE_MIN_CONTENT = 50


def clip_text(text: str) -> str:
    """去首尾空白并按上限截断"""
    text = (text or "").strip()
    if len(text) > ANALYZE_MAX_CONTENT:
        logger.warning(f"[Methodology] 分析文本超长，截断至 {ANALYZE_MAX_CONTENT} 字符")
        text = text[:ANALYZE_MAX_CONTENT]
    return text


def sha16(text: str) -> str:
    """文本内容指纹前 16 位（内容寻址 revision：改一个字即变）"""
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:16]


def compute_analysis_fingerprint(
    methodology_type: str, scope: str, scope_ref: str, source_revision: str
) -> str:
    """
    成本幂等指纹（P6）：同一 创作内容版本 + 分析类型 + 粒度 只应消耗一次 LLM。

    与结果幂等（_persist 的 DELETE+INSERT）分离：
    - 结果幂等解决"重复落库堆积"
    - 成本幂等解决"重复调用 LLM 烧钱"——fingerprint 命中即在 call_llm 之前 SKIP
    """
    raw = f"{methodology_type}|{scope}|{scope_ref}|{source_revision}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


def _try_parse_json_object(text: str) -> Optional[Dict[str, Any]]:
    """尝试把文本解析为 JSON 对象；失败记 debug 日志返回 None。

    多策略解析中的策略内失败是预期控制流（先整段、再代码块、再首尾大括号），
    全部策略失败时由 _extract_json 统一抛错，不在本函数内吞错。
    """
    try:
        obj = json.loads(text)
    except ValueError:
        logger.debug("[Methodology] JSON 策略解析失败，尝试下一策略")
        return None
    return obj if isinstance(obj, dict) else None


def _strip_think_blocks(text: str) -> str:
    """剥离模型思考块（<think>...</think> 等），避免思考文本干扰 JSON 定位"""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()


def _iter_brace_positions(text: str) -> List[int]:
    """返回文本中所有 '{' 的位置（跳过字符串字面量内部的）"""
    positions: List[int] = []
    in_str = False
    esc = False
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            positions.append(i)
    return positions


def _repair_truncated_json(text: str) -> Optional[Dict[str, Any]]:
    """
    截断 JSON 尽力修复（P6 解析健壮性）：模型输出超 max_tokens 被拦腰截断时，
    保住已完成的部分并补齐闭合符再解析。

    状态机扫描括号/字符串栈，处理三类截断：
    - 残缺尾元素：裁到最后一个完整闭合边界，补齐闭合符
    - 截断在字符串中间：裁掉残缺字符串；悬空 "key": 补 null
    - 悬挂逗号：补闭合前去除

    修复产物可能缺尾部键（verdict/delta 等），由各 service 的 _normalize_analysis
    兜底（全部 .get 带默认值）。
    """
    start = text.find("{")
    if start == -1:
        return None
    stack: List[str] = []
    pending_value: List[bool] = []  # 每层是否有悬空 "key":（期待值）
    in_str = False
    esc = False
    last_str_start = -1
    events: List[Any] = []  # (pos, depth_after)
    pair = {"{": "}", "[": "]"}
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
                if stack:
                    pending_value[-1] = False  # 字符串(键或值)交付完成
            continue
        if ch == '"':
            in_str = True
            last_str_start = i
        elif ch in "{[":
            if stack:
                pending_value[-1] = False  # 值型子结构开始交付，外层不再悬空
            stack.append(ch)
            pending_value.append(False)
        elif ch in "}]":
            if not stack:
                return None
            stack.pop()
            pending_value.pop()
            events.append((i, len(stack)))
            if not stack:
                return None  # 顶层完整闭合，交给其他策略
        elif ch == ":":
            if stack and stack[-1] == "{":
                pending_value[-1] = True
        elif ch == ",":
            if stack:
                pending_value[-1] = False
    if not stack:
        return None

    # 候选修复点：全文（处理截断在字符串/值中间）+ 各事件边界（裁掉残缺尾元素）
    candidates: List[Any] = []
    if in_str and last_str_start > start:
        candidates.append((last_str_start - 1, stack[:], pending_value[:]))
    for pos, depth_after in sorted(events, key=lambda e: (-e[1], -e[0])):
        if depth_after < 1:
            continue
        candidates.append((pos, stack[:depth_after], [False] * depth_after))

    for cut_end, sub_stack, sub_pending in candidates:
        # 悬挂逗号：闭合前去掉
        segment = text[start : cut_end + 1].rstrip()
        while segment.endswith(","):
            segment = segment[:-1].rstrip()
        suffix: List[str] = []
        for opening, is_pending in reversed(list(zip(sub_stack, sub_pending))):
            if opening == "{" and is_pending:
                suffix.append("null")  # 悬空 "key": 补空值
            suffix.append(pair[opening])
        try:
            obj = json.loads(segment + "".join(suffix))
        except (ValueError, RecursionError):
            continue
        if isinstance(obj, dict) and obj:
            logger.info(f"[Methodology] 截断 JSON 修复成功（保留 {len(segment)} 字符）")
            return obj
    return None


def _extract_json(raw: str) -> Dict[str, Any]:
    """
    健壮解析模型输出中的 JSON 对象（容忍 ``` 包裹、思考前缀/后缀、max_tokens 截断）。

    策略链：整段 → 代码块 → 首尾大括号 → 逐 { raw_decode（前缀/杂文本容忍）→
    截断修复（输出被 max_tokens 拦腰截断时保住已完成的数组元素）。
    """
    text = _strip_think_blocks((raw or "").strip())
    obj = _try_parse_json_object(text)
    if obj is None:
        m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
        if m:
            obj = _try_parse_json_object(m.group(1))
    if obj is None:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            obj = _try_parse_json_object(text[start : end + 1])
    if obj is None:
        # 策略 4：max_tokens 截断修复——必须在逐 { raw_decode 之前：
        # 截断文本里内层完整对象会被 raw_decode 捞成片段（丢掉外层数组的其余元素）
        obj = _repair_truncated_json(text)
    if obj is None:
        # 策略 5：逐 '{' 尝试 raw_decode——容忍「思考文本里夹带伪大括号 + 正文完整 JSON」
        decoder = json.JSONDecoder()
        for idx in _iter_brace_positions(text):
            try:
                candidate, _end = decoder.raw_decode(text[idx:])
            except ValueError:
                continue
            if isinstance(candidate, dict) and candidate:
                obj = candidate
                break
    if obj is None:
        raise ValueError(f"模型输出不是合法 JSON：{text[:200]}")
    return obj


async def call_llm_extract_json(
    llm_fn: Callable,
    messages: List[Dict[str, str]],
    *,
    temperature: float = 0.3,
    max_tokens: int = 8000,
    retries: int = 1,
    feature: str = "",
) -> Dict[str, Any]:
    """
    call_llm + JSON 解析 + 解析失败静默重试（P6 解析健壮性）。

    供应商模型输出质量波动（思考前缀 / 截断 / 尾巴）导致的解析失败，
    重试 1 次可显著拉高自动路径成功率；llm_fn 由调用方传入（service 模块的
    call_llm 名字），保持既有 mock/打点契约不变。

    T4 供应商稳定性统计：feature 标注调用来源（矛盾/认知/立场/切片/候选），
    每次调用（含重试）打单行结构化 [Methodology][LLMStat] 日志，供
    grep 聚合各功能维度的解析失败率——只记日志，不改模型路由。
    """
    # 方法论各 service 调 call_llm 均不传 model → 实际模型恒为默认主力模型；
    # 动态读取避免硬编码，导入失败兜底空串（统计缺维度优先于统计缺失）
    try:
        from app.core.llm_helper import DEFAULT_MODEL as _default_model
    except Exception:
        _default_model = ""
    last_err: Optional[ValueError] = None
    ok = False
    attempt_total = 0
    t0 = time.time()
    for attempt in range(retries + 1):
        attempt_total = attempt + 1
        raw = await llm_fn(messages, temperature=temperature, max_tokens=max_tokens)
        try:
            obj = _extract_json(raw)
            ok = True
            return obj
        except ValueError as e:
            last_err = e
            logger.warning(
                f"[Methodology] LLM 输出解析失败（第 {attempt + 1} 次），静默重试: {str(e)[:120]}"
            )
        finally:
            logger.info(
                f"[Methodology][LLMStat] feature={feature or 'unknown'} "
                f"model={_default_model} attempt={attempt_total} raw_len={len(raw or '')} "
                f"duration_ms={int((time.time() - t0) * 1000)} ok={str(ok).lower()}"
                + ("" if ok else f" err={str(last_err)[:100]}")
            )
    raise last_err if last_err else ValueError("LLM 输出解析失败")


def _as_str_list(v: Any) -> List[str]:
    if isinstance(v, list):
        return [str(x) for x in v if str(x).strip()]
    if isinstance(v, str) and v.strip():
        return [v.strip()]
    return []


def _as_constraint_list(v: Any) -> List[Dict[str, str]]:
    """约束字段：[{cannot, reason}]，容忍字符串列表（视为无理由约束）"""
    out: List[Dict[str, str]] = []
    if isinstance(v, list):
        for item in v[:8]:
            if isinstance(item, dict):
                cannot = str(item.get("cannot") or "").strip()
                if cannot:
                    out.append({"cannot": cannot, "reason": str(item.get("reason") or "").strip()})
            elif str(item).strip():
                out.append({"cannot": str(item).strip(), "reason": ""})
    return out


def _safe_json_field(value: Any, default: Any) -> Any:
    """解析落库的 JSON 字段；损坏时记日志并回退默认值（不吞错，便于排查脏数据）"""
    try:
        return json.loads(value) if value else default
    except (ValueError, TypeError):
        logger.warning(f"[Methodology] 落库 JSON 字段损坏，回退默认值: {str(value)[:80]}")
        return default


# ---------- GEPA 反馈闭环（P3）----------

def _summarize_call_args(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """构造进轨迹的参数摘要：只留归档字段，context_text 只记长度（防 6 万字灌爆 traces.json）"""
    summary: Dict[str, Any] = {}
    for key in ("scope", "scope_ref", "novel_id", "project_id", "character_name",
                "org_name", "focus", "persist"):
        if kwargs.get(key) not in (None, ""):
            summary[key] = kwargs[key]
    text = kwargs.get("context_text") or ""
    summary["context_text_len"] = len(text)
    return summary


def methodology_trace(feature: str) -> Callable:
    """
    GEPA 轨迹装饰器：成功/失败都记录 ExecutionTrace（只落轨迹，不触发蒸馏，
    蒸馏由 GEPA 侧批量/回调消费，避免拖慢用户请求）。

    轨迹记录自身失败只 warning，绝不影响主流程。
    """

    def deco(fn: Callable) -> Callable:
        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            trace_id = None
            learner = None
            started = time.time()
            try:
                from app.core.gepa_learner import get_gepa_learner
                learner = get_gepa_learner()
                trace_id = learner.capture.start_trace(
                    f"方法论-{feature}", ["方法论", feature],
                )
            except Exception as e:
                logger.warning(f"[Methodology] GEPA 轨迹开启失败（不影响分析）: {e}")

            try:
                result = await fn(*args, **kwargs)
            except Exception as e:
                if learner and trace_id:
                    try:
                        learner.capture.record_tool_call(
                            trace_id, feature, _summarize_call_args(kwargs),
                            {"error": str(e)[:150]}, False, (time.time() - started) * 1000,
                        )
                        learner.capture.end_trace(trace_id, "failure")
                    except Exception as te:
                        logger.warning(f"[Methodology] GEPA 失败轨迹记录异常: {te}")
                raise
            if learner and trace_id:
                try:
                    learner.capture.record_tool_call(
                        trace_id, feature, _summarize_call_args(kwargs),
                        "ok", True, (time.time() - started) * 1000,
                    )
                    learner.capture.end_trace(trace_id, "success")
                except Exception as te:
                    logger.warning(f"[Methodology] GEPA 成功轨迹记录异常: {te}")
            return result

        return wrapper

    return deco
