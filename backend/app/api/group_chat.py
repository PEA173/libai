"""
梨最好食小说创作软件 - 多模型群聊 API 路由
V1 深度优化：核心执行器统一 / 角色轮转修复 / 上下文预算 / 重复检测分级 / Usage / 取消

核心设计（V1）：
  - 唯一核心执行器 _run_group_chat_core 产出统一内部事件
  - SSE Adapter 与 JSON Adapter 共享核心，保持语义一致
  - 角色按 turn_index 轮转，兼容任意模型数
  - 上下文：高质量摘要(带fallback) + 预算估计 + 确定性截断
  - 重复检测分级 EXACT/HIGH/SHORT/VALID
  - 显存/余额预检 + 统一错误协议 + Usage Capture + Abort
"""

import asyncio
import time
import re
import logging
import json
import hashlib
from typing import List, Dict, Optional, Tuple, AsyncGenerator
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
import httpx

from app.core.llm_helper import call_llm, load_model_config, get_model_credentials, begin_usage_capture

from app.services.topic_initiator import TopicInitiator
from app.services.cross_session_memory import (
    extract_session_memory, save_memory, load_memory, build_memory_prompt, list_all_memories
)
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ai/group", tags=["group_chat"])

# ========== 常量 ==========
SINGLE_CALL_TIMEOUT = 180
OVERALL_TIMEOUT = 300
MAX_ROUNDS_TO_KEEP = 2
MAX_RETRIES = 1
MAX_RESPONSE_CHARS = 1200
MAX_CONTEXT_CHARS = 6000
FRAGMENT_MAX_LEN = 200
SIMILARITY_THRESHOLD = 0.7
SIMILARITY_HIGH = 0.85
SIMILARITY_EXACT = 0.96

# ========== 角色定义 ==========
ROLES = [
    {"name": "发起者", "color": "blue",   "instruction": "提出一个原创性的核心观点，不要受他人影响。", "dependency": "independent"},
    {"name": "挑战者", "color": "red",    "instruction": "对前面的观点提出质疑或反例，挑战其合理性。", "dependency": "dependent_on_previous"},
    {"name": "整合者", "color": "green",  "instruction": "综合前面各方的观点，提出一个更高层次的整合框架。", "dependency": "aggregator"},
    {"name": "补充者", "color": "orange", "instruction": "补充前面讨论中遗漏的一个关键角度或细节。", "dependency": "dependent_on_previous"},
]
ROLE_SEQUENCE = ROLES  # alias for spec

# 角色依赖标记（用于并行化分析）
ROLE_DEPENDENCY = {r["name"]: r.get("dependency", "dependent_on_previous") for r in ROLES}


def get_role_by_turn(turn_index: int) -> dict:
    """V1修复：按全局 turn 序号轮转，保证任意模型数不丢失角色"""
    return ROLE_SEQUENCE[turn_index % len(ROLE_SEQUENCE)]


def get_role(model_idx: int, round_idx: int, total_models: int) -> dict:
    """兼容旧签名，内部转发至 turn 语义；保留 total_models 参数以兼容旧调用"""
    # 旧算法 (model_idx+round_idx)%4 已废弃，改为 turn_index
    # turn_index = round_idx * total_models + model_idx
    turn_index = round_idx * total_models + model_idx
    return get_role_by_turn(turn_index)


def build_system_prompt(
    model_name: str,
    role: dict,
    round_idx: int,
    total_rounds: int,
    summary: str = "",
) -> str:
    prompt = (
        f"你正在参加一场创作问题的圆桌讨论。你是 {model_name}，"
        f"你的角色是「{role['name']}」。\n\n"
        f"{role['instruction']}\n\n"
    )
    if round_idx == 0:
        prompt += "这是第一轮讨论，请提出你的核心见解。\n"
    else:
        prompt += (
            f"这是第 {round_idx + 1} 轮讨论，请基于前面所有人的发言发表观点。"
            f"你可以引用、赞同或质疑之前的发言。\n"
        )
    if summary:
        prompt += f"\n之前讨论的摘要：{summary}\n"
    prompt += f"\n注意：发言控制在 {MAX_RESPONSE_CHARS} 字以内，精炼表达，不要简单重复或附和之前的发言。"
    return prompt


# ========== Context Budget ==========
def _estimate_chars(messages: List[Dict]) -> int:
    return sum(len(m.get("content", "")) for m in messages)


def estimate_input_budget(messages: List[Dict]) -> int:
    """粗略 token 估计：中文 1.5字/token 英文 4字/token，平均 2.5"""
    chars = _estimate_chars(messages)
    return max(1, int(chars / 2.5))


def estimate_output_budget(max_tokens: int) -> int:
    return max_tokens


def truncate_context(messages: List[Dict], max_chars: int = MAX_CONTEXT_CHARS) -> List[Dict]:
    """
    确定性截断：保留 system(0) + user(1) + 最后一条，其余从头部中间删除
    保证系统提示角色规则与当前问题不丢失
    """
    if _estimate_chars(messages) <= max_chars:
        return messages
    # 保留前2和最后1，其余按序删除
    while _estimate_chars(messages) > max_chars and len(messages) > 3:
        # 删除第2索引之后的第一条可删消息（保留首2和尾1）
        # 优先删除中间的摘要或旧发言
        messages.pop(2)
    return messages


def _generate_simple_summary(history: List[Dict]) -> str:
    """Deterministic fallback摘要：取每条第一句"""
    summaries = []
    for entry in history[1:]:
        if entry.get("status") == "error" or entry.get("role") != "assistant":
            continue
        speaker = entry.get("model_name") or entry.get("model_id") or "未知"
        content = entry.get("content", "")
        if not content:
            continue
        first_sentence = re.split(r'[。！？\n]', content, 1)[0].strip()
        if len(first_sentence) > 60:
            first_sentence = first_sentence[:60] + "..."
        summaries.append(f"{speaker}: {first_sentence}")
    return " | ".join(summaries)


async def _generate_high_quality_summary(history: List[Dict]) -> Optional[str]:
    """
    高质量摘要：尝试用 LLM 对旧发言做压缩，失败回退
    为避免额外成本与延迟，仅在旧发言较多时尝试一次，且超时 15s
    """
    if len(history) <= 4:
        return None
    # 拼接旧发言
    old_text = "\n".join([
        f"{e.get('model_name','')}: {e.get('content','')[:200]}"
        for e in history[1:] if e.get("status") != "error" and e.get("content")
    ])
    if len(old_text) < 300:
        return None
    try:
        summary = await asyncio.wait_for(
            call_llm(
                messages=[
                    {"role": "system", "content": get_prompt("group_chat_summary", "你是讨论摘要助手，请将以下多轮讨论压缩为2-3句中文摘要，保留核心观点与分歧，不超过150字。")},
                    {"role": "user", "content": old_text[:3000]},
                ],
                temperature=0.3,
                max_tokens=300,
            ),
            timeout=12.0
        )
        summary = (summary or "").strip()
        if summary and len(summary) > 10:
            return summary
    except Exception as e:
        logger.debug(f"[群聊摘要] 高质量摘要失败回退: {e}")
    return None


def build_context(
    history: List[Dict],
    system_prompt: str,
    user_question: str,
    max_rounds_to_keep: int = MAX_ROUNDS_TO_KEEP,
) -> List[Dict]:
    messages: List[Dict] = [{"role": "system", "content": system_prompt}]
    messages.append({"role": "user", "content": user_question})

    prior_responses = [e for e in history[1:] if e.get("status") != "error" and e.get("role") == "assistant"]

    window = max_rounds_to_keep * 10
    if len(prior_responses) > window:
        old_responses = prior_responses[:-window]
        recent_responses = prior_responses[-window:]
        # 尝试高质量摘要（同步调用改为不阻塞：这里用fallback，异步版本在core中另行注入）
        summary = _generate_simple_summary(old_responses)
        if summary:
            messages.append({
                "role": "system",
                "content": f"【之前讨论的摘要（已压缩）】：{summary}",
            })
    else:
        recent_responses = prior_responses

    for entry in recent_responses:
        speaker = entry.get("model_name") or entry.get("model_id") or "未知模型"
        role_label = entry.get("role_label", "")
        content = entry.get("content", "")
        if not content:
            continue
        if len(content) > MAX_RESPONSE_CHARS * 2:
            content = content[:MAX_RESPONSE_CHARS * 2] + "..."
        messages.append({
            "role": "assistant",
            "content": f"【{speaker}（{role_label}）说】：{content}",
        })

    messages = truncate_context(messages, MAX_CONTEXT_CHARS)
    return messages


async def build_context_with_summary(
    history: List[Dict],
    system_prompt: str,
    user_question: str,
    max_rounds_to_keep: int = MAX_ROUNDS_TO_KEEP,
) -> List[Dict]:
    """带异步高质量摘要的上下文构建，用于核心执行器内"""
    messages: List[Dict] = [{"role": "system", "content": system_prompt}]
    messages.append({"role": "user", "content": user_question})

    prior_responses = [e for e in history[1:] if e.get("status") != "error" and e.get("role") == "assistant"]
    window = max_rounds_to_keep * 10
    if len(prior_responses) > window:
        old_responses = prior_responses[:-window]
        recent_responses = prior_responses[-window:]
        # 优先高质量摘要
        hq = await _generate_high_quality_summary(old_responses)
        summary = hq if hq else _generate_simple_summary(old_responses)
        if summary:
            messages.append({
                "role": "system",
                "content": f"【之前讨论的摘要（已压缩）】：{summary}",
            })
    else:
        recent_responses = prior_responses

    for entry in recent_responses:
        speaker = entry.get("model_name") or entry.get("model_id") or "未知模型"
        role_label = entry.get("role_label", "")
        content = entry.get("content", "")
        if not content:
            continue
        if len(content) > MAX_RESPONSE_CHARS * 2:
            content = content[:MAX_RESPONSE_CHARS * 2] + "..."
        messages.append({
            "role": "assistant",
            "content": f"【{speaker}（{role_label}）说】：{content}",
        })

    messages = truncate_context(messages, MAX_CONTEXT_CHARS)
    return messages


def resolve_model_credentials(
    model_conf: Dict,
    config: Optional[Dict] = None,
) -> Tuple[str, str, str, str]:
    if config is None:
        config = load_model_config()

    provider = model_conf.get("provider", "")

    api_key = model_conf.get("apiKey", "") or model_conf.get("api_key", "")
    base_url = model_conf.get("baseUrl", "") or model_conf.get("base_url", "")
    model_id = model_conf.get("modelId", "") or model_conf.get("id", "")

    for m in config.get("models", []):
        if m.get("id") == model_conf.get("id"):
            if not api_key:
                api_key = m.get("apiKey", "")
                if not api_key and isinstance(m.get("apiKeys"), list):
                    for entry in m["apiKeys"]:
                        if isinstance(entry, dict) and entry.get("key") and entry.get("enabled", True):
                            api_key = entry["key"]
                            break
            if not base_url:
                base_url = m.get("baseUrl", "")
            cfg_model = m.get("modelId", "") or m.get("model", "") or m.get("id", "")
            if cfg_model:
                model_id = cfg_model
            if not provider:
                provider = m.get("provider", "")
            break

    if not api_key or not base_url:
        env_api_key, env_base_url, env_model = get_model_credentials(provider, model_id)
        if not api_key:
            api_key = env_api_key
        if not base_url:
            base_url = env_base_url
        if not model_id:
            model_id = env_model

    return api_key, base_url, model_id, provider


# ========== 本地模型显存管理 ==========

async def unload_ollama_model(model_name: str, base_url: str = ""):
    try:
        if not base_url:
            from app.core.llm_helper import get_runtime_base_url
            base_url = get_runtime_base_url("ollama")
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{base_url.rstrip('/')}/api/generate",
                json={"model": model_name, "prompt": "", "stream": False, "keep_alive": 0},
            )
            logger.info(f"[群聊] 卸载模型 {model_name}: HTTP {resp.status_code}")
    except Exception as e:
        logger.warning(f"[群聊] 卸载模型 {model_name} 时出错（可忽略）: {e}")


async def is_ollama_model_loaded(model_name: str, base_url: str = "") -> bool:
    try:
        if not base_url:
            from app.core.llm_helper import get_runtime_base_url
            base_url = get_runtime_base_url("ollama")
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{base_url.rstrip('/')}/api/ps")
            data = resp.json()
            loaded = [m.get("name", "").split(":")[0] for m in data.get("models", [])]
            return model_name.split(":")[0] in loaded
    except Exception:
        return False


# ========== 观点重复检测 V1 分级 ==========

def _tokenize(text: str) -> set:
    """中文感知分词：2-gram for 中文 + 英文词"""
    if not text:
        return set()
    text = text.lower()
    tokens = set()
    # 英文/数字词
    for w in re.findall(r'[a-zA-Z]+', text):
        if len(w) >= 2:
            tokens.add(w)
    # 中文按 2-gram
    cn_chars = re.findall(r'[\u4e00-\u9fff]', text)
    for i in range(len(cn_chars) - 1):
        tokens.add(cn_chars[i] + cn_chars[i+1])
    # 兜底：中文单字若很少也加入
    if len(cn_chars) <= 10:
        tokens.update(cn_chars)
    # 日文/韩文等也按字符加入
    return tokens


def _normalize_for_dup(text: str) -> str:
    return re.sub(r'\s+', '', text.strip().lower())


def check_duplicate_level(new_content: str, history: List[Dict]) -> Dict:
    """
    V1分级重复检测
    返回 {"level": "EXACT_DUPLICATE|HIGH_OVERLAP|SHORT_DUPLICATE|VALID_DIFFERENT", "duplicate_of": str|None, "similarity": float}
    """
    if not new_content or len(new_content.strip()) < 5:
        return {"level": "VALID_DIFFERENT", "duplicate_of": None, "similarity": 0.0}
    norm_new = _normalize_for_dup(new_content)
    new_tokens = _tokenize(new_content)
    # 短文本单独处理
    if len(norm_new) < 20:
        for entry in reversed(history[1:]):
            if entry.get("status") == "error" or entry.get("role") != "assistant":
                continue
            old = _normalize_for_dup(entry.get("content",""))
            if not old:
                continue
            if norm_new == old:
                return {"level": "EXACT_DUPLICATE", "duplicate_of": entry.get("model_name") or entry.get("model_id"), "similarity": 1.0}
            # 短文本高重叠
            if len(old) < 30 and norm_new in old or old in norm_new:
                if len(set(norm_new) & set(old)) / max(len(set(norm_new)|set(old)),1) > 0.8:
                    return {"level": "SHORT_DUPLICATE", "duplicate_of": entry.get("model_name") or entry.get("model_id"), "similarity": 0.85}
        return {"level": "VALID_DIFFERENT", "duplicate_of": None, "similarity": 0.0}

    if len(new_tokens) < 5:
        return {"level": "VALID_DIFFERENT", "duplicate_of": None, "similarity": 0.0}

    best_match = None
    best_sim = 0.0
    best_name = None
    for entry in reversed(history[1:]):
        if entry.get("status") == "error" or entry.get("role") != "assistant":
            continue
        old_content = entry.get("content", "")
        if not old_content:
            continue
        # 精确匹配
        if _normalize_for_dup(old_content) == norm_new:
            return {"level": "EXACT_DUPLICATE", "duplicate_of": entry.get("model_name") or entry.get("model_id") or "未知模型", "similarity": 1.0}
        old_tokens = _tokenize(old_content)
        if len(old_tokens) < 5:
            continue
        intersection = new_tokens & old_tokens
        union = new_tokens | old_tokens
        similarity = len(intersection) / len(union) if union else 0
        if similarity > best_sim:
            best_sim = similarity
            best_name = entry.get("model_name") or entry.get("model_id") or "未知模型"
            best_match = entry

    if best_sim >= SIMILARITY_EXACT:
        return {"level": "EXACT_DUPLICATE", "duplicate_of": best_name, "similarity": best_sim}
    if best_sim >= SIMILARITY_HIGH:
        return {"level": "HIGH_OVERLAP", "duplicate_of": best_name, "similarity": best_sim}
    if best_sim >= SIMILARITY_THRESHOLD:
        return {"level": "HIGH_OVERLAP", "duplicate_of": best_name, "similarity": best_sim}
    return {"level": "VALID_DIFFERENT", "duplicate_of": None, "similarity": best_sim}


def check_similarity(new_content: str, history: List[Dict]) -> Optional[str]:
    """兼容旧接口：仅对 HIGH/EXACT 返回警告，其余返回 None"""
    res = check_duplicate_level(new_content, history)
    if res["level"] in ("EXACT_DUPLICATE", "HIGH_OVERLAP"):
        return res["duplicate_of"]
    return None


# ========== 碎片化消息 ==========

def split_into_fragments(content: str, max_len: int = FRAGMENT_MAX_LEN) -> List[str]:
    if not content or len(content) <= max_len:
        return [content] if content else []
    fragments = []
    paragraphs = re.split(r'\n\s*\n', content)
    for para in paragraphs:
        para = para.strip()
        if not para:
            continue
        if len(para) <= max_len:
            fragments.append(para)
        else:
            sentences = re.split(r'(?<=[。！？\n])', para)
            current = ""
            for sent in sentences:
                sent = sent.strip()
                if not sent:
                    continue
                if len(current) + len(sent) <= max_len:
                    current += sent
                else:
                    if current:
                        fragments.append(current)
                    if len(sent) > max_len:
                        for i in range(0, len(sent), max_len):
                            fragments.append(sent[i:i + max_len])
                        current = ""
                    else:
                        current = sent
            if current:
                fragments.append(current)
    return fragments


# ========== 错误分类 ==========

def classify_error(msg: str) -> str:
    """统一错误分类：NETWORK/AUTH/MODEL_NOT_FOUND/PROVIDER_ERROR/QUOTA/VRAM/TIMEOUT/CANCELLED/UNKNOWN"""
    if not msg:
        return "UNKNOWN"
    low = msg.lower()
    if "取消" in msg or "cancel" in low or "abort" in low:
        return "CANCELLED"
    if "超时" in msg or "timeout" in low or "timed out" in low:
        return "TIMEOUT"
    if "显存" in msg or "vram" in low or "oom" in low or "memory" in low:
        return "VRAM"
    if "余额" in msg or "quota" in low or "欠费" in msg or "insufficient" in low or "402" in low:
        return "QUOTA"
    if "429" in low or "rate limit" in low or "频繁" in msg:
        return "QUOTA"
    if "401" in low or "unauthorized" in low or "invalid api key" in low or "密钥无效" in msg:
        return "AUTH"
    if "404" in low or "not found" in low or "未找到" in msg:
        return "MODEL_NOT_FOUND"
    if "network" in low or "connection" in low or "domain" in low or "dns" in low:
        return "NETWORK"
    if "500" in low or "provider" in low:
        return "PROVIDER_ERROR"
    return "UNKNOWN"


# ========== 带重试的 LLM 调用 ==========

async def call_llm_with_retry(
    context_messages: List[Dict],
    model_id: str,
    provider: str,
    temperature: float,
    max_tokens: int,
    api_key: str,
    base_url: str,
    timeout: int = SINGLE_CALL_TIMEOUT,
    max_retries: int = MAX_RETRIES,
) -> Tuple[str, int, Optional[str], Optional[str]]:
    """
    返回: (content, latency_ms, error_msg, error_type)
    """
    call_start = time.perf_counter()
    last_error = ""
    last_type = "UNKNOWN"

    for attempt in range(max_retries + 1):
        try:
            content = await asyncio.wait_for(
                call_llm(
                    messages=context_messages,
                    model=model_id,
                    provider=provider,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    api_key=api_key,
                    base_url=base_url,
                    skip_auto_injection=True,
                ),
                timeout=timeout,
            )
            # 剥离推理模型的 <think>...</think> 思考过程，防止群聊正文被思考草稿占满或截断
            if content:
                stripped = re.sub(r"<think>[\s\S]*?</think>", "", content, flags=re.IGNORECASE).strip()
                if stripped:
                    content = stripped
            latency_ms = int((time.perf_counter() - call_start) * 1000)
            return content, latency_ms, None, None
        except asyncio.TimeoutError:
            last_error = f"模型调用超时（{timeout}s）"
            last_type = "TIMEOUT"
            logger.warning(f"[群聊] 超时 (尝试 {attempt + 1}/{max_retries + 1}): {model_id}")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            last_error = str(e)
            last_type = classify_error(last_error)
            logger.warning(f"[群聊] 异常 (尝试 {attempt + 1}/{max_retries + 1}): {model_id}: {type(e).__name__}: {e}")

        if attempt < max_retries:
            wait_time = 2 ** attempt
            logger.info(f"[群聊] 等待 {wait_time}s 后重试 {model_id}")
            await asyncio.sleep(wait_time)

    latency_ms = int((time.perf_counter() - call_start) * 1000)
    return "", latency_ms, last_error, last_type


# ========== 云端 API 余额预检 ==========

_quota_cache: Dict[str, Tuple[float, float]] = {}
_QUOTA_CACHE_TTL = 300


async def check_api_quota(provider: str, api_key: str) -> Dict:
    if not api_key or provider == "ollama":
        return {"has_quota": True, "balance": -1, "msg": ""}
    cache_key = f"{provider}:{api_key[:8]}"
    cached = _quota_cache.get(cache_key)
    if cached:
        balance, ts = cached
        if time.time() - ts < _QUOTA_CACHE_TTL:
            return {"has_quota": balance > 0, "balance": balance, "msg": ""}
    if provider == "deepseek":
        try:
            async with httpx.AsyncClient(timeout=10.0, trust_env=True) as client:
                resp = await client.get(
                    "https://api.deepseek.com/user/balance",
                    headers={"Authorization": f"Bearer {api_key}"},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    balance = float(data.get("is_available", {}).get("balance", 0))
                    _quota_cache[cache_key] = (balance, time.time())
                    if balance < 0.5:
                        return {"has_quota": False, "balance": balance, "msg": f"DeepSeek 账户余额不足（¥{balance:.2f}）"}
                    return {"has_quota": True, "balance": balance, "msg": ""}
        except Exception as e:
            logger.warning(f"[群聊] 余额查询失败 ({provider}): {e}")
            return {"has_quota": True, "balance": -1, "msg": ""}
    return {"has_quota": True, "balance": -1, "msg": ""}


# ========== 显存预检 ==========

async def get_free_vram_gb() -> float:
    try:
        from app.api.health import get_vram_status
        result = await get_vram_status()
        data = result.get("data", {})
        total = data.get("total_vram_gb", 0)
        if not total:
            return -1  # 无 GPU/探测不到：不拦截（与旧口径一致）
        # 真源口径：优先 effective_free（已扣统一 OS 预留），与 fits 判定一致
        free = data.get("effective_free_vram_gb")
        if free is None:
            free = data.get("available_vram_gb") or data.get("free_gb")
        if free is not None:
            return float(free)
        from app.services import vram_estimate as _vram

        used = data.get("used_vram_gb", 0)
        return max(0.0, total - used - _vram.OS_RESERVE_GB)
    except Exception:
        return -1


def estimate_model_vram_gb(model_id: str) -> float:
    """显存需求走 vram_estimate 真源：从名字解析总参数量（MoE 取总量、
    Scout 按 109B）+ 量化档，需求 = 权重 + KV(4K) + 固定开销。
    不再名字子串分桶（旧分桶有误判面，如名字含 1b 先命中小桶）。"""
    from app.services import vram_estimate as _vram

    return _vram.estimate_from_name(model_id)


async def check_vram_available(model_id: str) -> Tuple[bool, str]:
    free_vram = await get_free_vram_gb()
    if free_vram < 0:
        return True, ""
    from app.services import vram_estimate as _vram

    required = estimate_model_vram_gb(model_id)
    if not _vram.fits_free(required, free_vram):
        return False, f"显存不足（需要约 {required:.1f}GB，剩余 {free_vram:.1f}GB）"
    return True, ""


# ========== 核心执行器 V1 ==========

def _all_remote_models(models: List[Dict], config: Dict) -> bool:
    """并行只支持云端模型：本地 ollama 单卡无法并发装多模型。"""
    try:
        for model_conf in models:
            _, _, _, provider = resolve_model_credentials(model_conf, config)
            if provider == "ollama":
                return False
        return True
    except Exception:
        return False


# ---- 批次 F：协作模式（serial / parallel / hybrid / auto）----
_MODE_CHOICES = ("serial", "parallel", "hybrid", "auto")

_PIPELINE_PATTERNS = (
    r"先.{0,12}(再|然后|接着)",
    r"基于(上述|以上|前面|上一步)",
    r"(根据|按照)(上述|以上|前面)",
    r"在.{0,10}基础上",
    r"(续写|接着写|润色|改写|扩写|缩写|精简|定稿)",
    r"(总结|归纳|提炼)(上述|以上|前面)",
)
_CONVERGE_PATTERNS = (
    r"(给出|得出|形成|输出).{0,6}(结论|判断|建议)",
    r"(结论|裁决|定稿|最终方案)",
    r"(综合|汇总|评审).{0,6}(各|所有|以上|上面|回答)",
    r"(投票|共识|拍板)",
)
_MULTI_VIEW_PATTERNS = (
    r"(多角度|多个角度|不同视角|多视角)",
    r"(分别|各自).{0,10}(分析|回答|评估|方案)",
    r"(对比|比较|权衡).{0,10}(利弊|优缺点|方案)",
    r"(头脑风暴|灵感|备选方案|多项方案)",
    r"(评估|审核).{0,10}(风险|可行性)",
)


def _matches(patterns, text: str) -> bool:
    return any(re.search(p, text or "") for p in patterns)


def resolve_collaboration_mode(
    requested: str,
    user_question: str,
    models: List[Dict],
    config: Dict,
) -> Tuple[str, str]:
    """按任务结构解析协作模式（动态策略），返回 (effective_mode, reason)。

    优先级：
    1. 少于 2 个模型 / 含本地模型 ⇒ 串行（物理约束，不允许并发）；
    2. 显式选择（serial / parallel / hybrid）直接生效；
    3. auto：需要结论/评审 ⇒ hybrid；有前后依赖 ⇒ serial；
       可独立多视角 ⇒ parallel；其余默认 parallel（群聊的价值是广度）。
    """
    requested = str(requested or "").strip().lower()
    if requested not in _MODE_CHOICES:
        requested = "serial"
    if len(models) < 2:
        return "serial", "只有 1 个模型，无需协作"
    if not _all_remote_models(models, config):
        return "serial", "含本地模型，按顺序执行（单卡显存无法并发）"

    labels = {
        "serial": "手动选择串行接力",
        "parallel": "手动选择并行（同轮同时作答）",
        "hybrid": "手动选择混合（并行征询→评审聚合）",
    }
    if requested in labels:
        return requested, labels[requested]

    question = str(user_question or "")
    if _matches(_CONVERGE_PATTERNS, question):
        return "hybrid", "任务需要结论/评审 → 混合：先并行征询，再聚合评审"
    if _matches(_PIPELINE_PATTERNS, question) and not _matches(_MULTI_VIEW_PATTERNS, question):
        return "serial", "任务有前后依赖 → 串行接力（后一个基于前一个的结果）"
    if _matches(_MULTI_VIEW_PATTERNS, question):
        return "parallel", "任务可独立多视角处理 → 并行（延迟取最慢一路）"
    return "parallel", "未发现强依赖 → 默认并行（可在群聊设置里切换）"


_AGGREGATOR_SYSTEM_PROMPT = (
    "你是多模型讨论的评审与聚合者。下面是同一轮中多个模型的独立回答。"
    "请：1) 提炼共识；2) 标出分歧及各自理由；3) 给出一个明确结论或下一步建议。"
    "不要复述全文，不要编造未出现的信息；有冲突时说明你采纳哪一方及原因。"
)


async def _aggregate_round_turns(
    *,
    models: List[Dict],
    round_idx: int,
    user_question: str,
    temperature: float,
    max_tokens: int,
    config: Dict,
    total_calls: int,
    stats: Dict,
    reviewer_model_id: str = "",
) -> AsyncGenerator[Dict, None]:
    """混合模式的收敛步：把本轮并行回答交给评审模型聚合为结论。

    评审模型由 `reviewer_model_id` 指定（必须是群聊已选模型）；
    未指定或指定值不可用时回退到群聊第一个模型，并如实提示。
    """
    answers = [e for e in stats["entries"] if e and e.get("status") == "success"]
    if not answers:
        yield {"type": "status", "phase": "aggregator_skipped", "message": "本轮没有成功回答，跳过聚合"}
        return

    requested_reviewer = str(reviewer_model_id or "").strip()
    reviewer_conf = None
    if requested_reviewer:
        reviewer_conf = next(
            (m for m in models if str(m.get("id") or "") == requested_reviewer), None
        )
        if reviewer_conf is None:
            fallback_name = models[0].get("name") or models[0].get("id") or "模型"
            yield {
                "type": "status", "phase": "reviewer_fallback",
                "message": f"指定的评审模型不在本轮群聊中，改用 {fallback_name} 评审",
            }
    model_conf = reviewer_conf or models[0]
    model_display_name = model_conf.get("name") or model_conf.get("id") or "模型"
    api_key, base_url, model_id, provider = resolve_model_credentials(model_conf, config)
    transcript = "\n\n".join(
        f"【{e.get('model_name') or '模型'}（{e.get('role_label') or ''}）】\n{e.get('content') or ''}"
        for e in answers
    )
    context_messages = [
        {"role": "system", "content": _AGGREGATOR_SYSTEM_PROMPT},
        {"role": "user", "content": user_question},
        {"role": "user", "content": f"以下是本轮各模型的独立回答，请汇总评审：\n\n{transcript}"},
    ]
    done_before = len([e for e in stats["entries"] if e])
    yield {
        "type": "status", "phase": "aggregator", "model_name": model_display_name,
        "round": round_idx + 1, "completed": done_before, "total_calls": total_calls,
        "message": f"🧩 {model_display_name} 正在汇总本轮回答（评审聚合）...",
    }
    yield {
        "type": "model_started", "model_id": model_conf.get("id", ""),
        "model_name": model_display_name, "provider": provider,
        "round": round_idx + 1, "role_label": "评审", "role_color": "purple",
    }

    content, latency_ms, error_msg, _error_type = await call_llm_with_retry(
        context_messages=context_messages, model_id=model_id, provider=provider,
        temperature=temperature, max_tokens=max_tokens, api_key=api_key, base_url=base_url,
    )
    if error_msg:
        stats["error_count"] += 1
        yield {
            "type": "status", "phase": "aggregator_error",
            "model_name": model_display_name,
            "message": f"❌ 评审聚合失败：{error_msg}（保留各模型独立回答）",
        }
        return

    truncated_content = False
    if len(content) > MAX_RESPONSE_CHARS:
        content = content[:MAX_RESPONSE_CHARS] + "..."
        truncated_content = True
    entry = {
        "role": "assistant", "model_id": model_conf.get("id", ""),
        "model_name": model_display_name, "provider": provider,
        "role_label": "评审", "role_color": "purple",
        "round": round_idx + 1, "content": content, "status": "success",
        "latency_ms": latency_ms,
        "fragments": None,
        "truncated": truncated_content,
        "duplicate_warning": None,
        "duplicate_level": "VALID_DIFFERENT",
        "duplicate_similarity": 0.0,
        "is_agent_initiated": False,
        "is_aggregator": True,
        "error_type": None,
        "input_tokens": estimate_input_budget(context_messages),
        "output_tokens": len(content),
    }
    stats["entries"].append(entry)  # 评审条目排在模型条目之后，随轮末一起入史
    yield {
        "type": "model_completed", "entry": entry, "phase": "completed",
        "model_name": model_display_name,
        "message": f"🧩 {model_display_name} 评审完成（{latency_ms}ms）",
        "completed": len([e for e in stats["entries"] if e]),
    }


async def _parallel_round_turns(
    *,
    models: List[Dict],
    round_idx: int,
    rounds: int,
    history_snapshot: List[Dict],
    user_question: str,
    temperature: float,
    max_tokens: int,
    config: Dict,
    inherited_memory,
    total_calls: int,
    stats: Dict,
) -> AsyncGenerator[Dict, None]:
    """并行回合：本轮所有云端模型共享「轮首上下文」同时作答。

    与串行接力（后一个能看到前一个）的语义差异：同一轮内互不可见，
    轮末按模型顺序写入 history，下一轮才互相可见 —— 界面文案必须写清楚。
    """
    total_models = len(models)
    prepared: List[Dict] = []
    done_count = 0

    for model_idx, model_conf in enumerate(models):
        turn_index = round_idx * total_models + model_idx
        role = get_role_by_turn(turn_index)
        model_display_name = model_conf.get("name") or model_conf.get("id") or "模型"
        memory_prompt = (
            build_memory_prompt(inherited_memory)
            if (inherited_memory and round_idx == 0) else ""
        )
        system_prompt = build_system_prompt(model_display_name, role, round_idx, rounds)
        if memory_prompt:
            system_prompt = memory_prompt + "\n\n" + system_prompt
        context_messages = await build_context_with_summary(
            history_snapshot, system_prompt, user_question
        )
        api_key, base_url, model_id, provider = resolve_model_credentials(model_conf, config)

        yield {
            "type": "status", "phase": "loading",
            "model_id": model_conf.get("id", ""), "model_name": model_display_name,
            "provider": provider, "round": round_idx + 1,
            "role_label": role["name"], "role_color": role["color"],
            "completed": done_count, "total_calls": total_calls,
            "message": f"🔄 {model_display_name} 准备中...",
        }
        yield {
            "type": "model_started", "model_id": model_conf.get("id", ""),
            "model_name": model_display_name, "provider": provider,
            "round": round_idx + 1, "role_label": role["name"], "role_color": role["color"],
        }

        if provider != "ollama":
            quota = await check_api_quota(provider, api_key)
            if not quota["has_quota"]:
                stats["error_count"] += 1
                entry = {
                    "role": "assistant", "model_id": model_conf.get("id", ""),
                    "model_name": model_display_name, "provider": provider,
                    "role_label": role["name"], "role_color": role["color"],
                    "round": round_idx + 1, "content": "", "status": "error",
                    "error_msg": quota["msg"], "latency_ms": 0, "error_type": "QUOTA",
                }
                stats["entries"][model_idx] = entry
                done_count += 1
                yield {
                    "type": "model_error", "entry": entry, "phase": "quota_insufficient",
                    "model_name": model_display_name,
                    "message": f"💰 {model_display_name} {quota['msg']}，已跳过",
                    "completed": done_count,
                }
                continue

        prepared.append({
            "model_idx": model_idx, "model_conf": model_conf, "role": role,
            "model_name": model_display_name, "provider": provider,
            "api_key": api_key, "base_url": base_url, "model_id": model_id,
            "context_messages": context_messages,
        })

    async def _one(p: Dict):
        try:
            content, latency_ms, error_msg, error_type = await call_llm_with_retry(
                context_messages=p["context_messages"], model_id=p["model_id"],
                provider=p["provider"], temperature=temperature,
                max_tokens=max_tokens, api_key=p["api_key"], base_url=p["base_url"],
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # 单模型异常不得拖垮整轮
            return p, "", 0, str(exc), "EXCEPTION"
        return p, content, latency_ms, error_msg, error_type

    tasks = [asyncio.create_task(_one(p)) for p in prepared]
    try:
        for fut in asyncio.as_completed(tasks):
            p, content, latency_ms, error_msg, error_type = await fut
            model_idx = p["model_idx"]
            role = p["role"]
            model_display_name = p["model_name"]
            provider = p["provider"]
            if error_msg:
                stats["error_count"] += 1
                entry = {
                    "role": "assistant", "model_id": p["model_conf"].get("id", ""),
                    "model_name": model_display_name, "provider": provider,
                    "role_label": role["name"], "role_color": role["color"],
                    "round": round_idx + 1, "content": "", "status": "error",
                    "error_msg": error_msg, "latency_ms": latency_ms,
                    "error_type": error_type or classify_error(error_msg),
                }
                stats["entries"][model_idx] = entry
                done_count += 1
                yield {
                    "type": "model_error", "entry": entry, "phase": "error",
                    "model_name": model_display_name,
                    "message": f"❌ {model_display_name} 失败：{error_msg}",
                    "completed": done_count,
                }
            else:
                stats["success_count"] += 1
                truncated_content = False
                if len(content) > MAX_RESPONSE_CHARS:
                    content = content[:MAX_RESPONSE_CHARS] + "..."
                    truncated_content = True
                dup_res = check_duplicate_level(content, history_snapshot)
                duplicate_warning = (
                    dup_res["duplicate_of"]
                    if dup_res["level"] in ("EXACT_DUPLICATE", "HIGH_OVERLAP") else None
                )
                fragments = split_into_fragments(content)
                entry = {
                    "role": "assistant", "model_id": p["model_conf"].get("id", ""),
                    "model_name": model_display_name, "provider": provider,
                    "role_label": role["name"], "role_color": role["color"],
                    "round": round_idx + 1, "content": content, "status": "success",
                    "latency_ms": latency_ms,
                    "fragments": fragments if len(fragments) > 1 else None,
                    "truncated": truncated_content,
                    "duplicate_warning": duplicate_warning,
                    "duplicate_level": dup_res["level"],
                    "duplicate_similarity": round(dup_res["similarity"], 3),
                    "is_agent_initiated": False,
                    "error_type": None,
                    "input_tokens": estimate_input_budget(p["context_messages"]),
                    "output_tokens": len(content),
                }
                stats["entries"][model_idx] = entry
                done_count += 1
                yield {
                    "type": "model_completed", "entry": entry, "phase": "completed",
                    "model_name": model_display_name,
                    "message": f"✅ {model_display_name} 完成（{latency_ms}ms）",
                    "completed": done_count,
                }
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


async def _run_group_chat_core(
    models: List[Dict],
    user_question: str,
    rounds: int,
    temperature: float,
    max_tokens: int,
    parallel: bool = False,
    collaboration_mode: str = "",
    reviewer_model_id: str = "",
) -> AsyncGenerator[Dict, None]:
    """
    唯一核心执行器：产出统一内部事件
    事件类型: status / round_started / model_started / model_completed / model_error / round_completed / complete / cancelled
    上层 SSE/JSON 适配器消费此生成器

    批次 F：协作模式 serial / parallel / hybrid / auto。
    `parallel` 为旧参数（True=parallel / False=serial），`collaboration_mode` 优先；
    两者都为空时保持旧行为（serial）。
    """
    config = load_model_config()
    total_models = len(models)
    _requested_mode = str(collaboration_mode or "").strip().lower()
    if not _requested_mode:
        _requested_mode = "parallel" if parallel else "serial"
    _effective_mode, _mode_reason = resolve_collaboration_mode(
        _requested_mode, user_question, models, config
    )
    _per_round_calls = total_models + (1 if _effective_mode == "hybrid" else 0)
    total_calls = rounds * _per_round_calls
    overall_start = time.perf_counter()
    rounds_completed = 0
    error_count = 0
    success_count = 0
    truncated = False
    cancelled = False
    previous_ollama_model: Optional[str] = None
    history: List[Dict] = [{"role": "user", "content": user_question}]

    topic_initiator = TopicInitiator(total_models)
    topic_group = user_question[:20].strip() or "默认话题"
    inherited_memory = None
    try:
        inherited_memory = await load_memory(topic_group)
        if inherited_memory:
            logger.info(f"[群聊] 加载跨会话记忆: topic={topic_group}")
    except Exception as e:
        logger.warning(f"[群聊] 加载跨会话记忆失败: {e}")

    # Usage capture
    usage_cap = None
    try:
        usage_cap = begin_usage_capture()
    except Exception as exc:
        logger.debug("[GroupChatAPI] Suppressed: %s", exc)

    # 初始状态
    yield {"type": "status", "phase": "start", "total_calls": total_calls, "completed": 0, "message": f"群聊开始：{total_models} 个模型，{rounds} 轮讨论"}

    # 批次 F：协作模式（动态策略）。物理约束 / 显式选择 / auto 依赖判断统一在这里落定。
    _mode_label = {"serial": "串行接力", "parallel": "并行作答", "hybrid": "混合（并行+评审）"}.get(
        _effective_mode, _effective_mode
    )
    yield {
        "type": "status", "phase": "collaboration_mode",
        "mode": _effective_mode, "requested_mode": _requested_mode,
        "message": f"协作模式：{_mode_label} · {_mode_reason}",
    }
    if _requested_mode in ("parallel", "hybrid", "auto") and _effective_mode == "serial":
        yield {"type": "status", "phase": "parallel_fallback", "message": _mode_reason}

    try:
        for round_idx in range(rounds):
            # 整体超时
            if time.perf_counter() - overall_start > OVERALL_TIMEOUT:
                truncated = True
                yield {"type": "status", "phase": "timeout", "message": f"整体超时（{OVERALL_TIMEOUT}s）"}
                break

            yield {"type": "round_started", "round": round_idx + 1}

            if _effective_mode in ("parallel", "hybrid"):
                stats = {
                    "entries": [None] * total_models,
                    "error_count": 0,
                    "success_count": 0,
                }
                async for _ev in _parallel_round_turns(
                    models=models,
                    round_idx=round_idx,
                    rounds=rounds,
                    history_snapshot=list(history),
                    user_question=user_question,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    config=config,
                    inherited_memory=inherited_memory,
                    total_calls=total_calls,
                    stats=stats,
                ):
                    yield _ev
                # 轮末按模型顺序入史：下一轮所有模型才看得到本轮其他人的发言
                for _entry in stats["entries"]:
                    if _entry is not None:
                        history.append(_entry)
                error_count += stats["error_count"]
                success_count += stats["success_count"]
                topic_initiator.update_history(history)

                # 混合模式收敛步：并行征询 → 评审聚合（结论随本轮一起入史）
                if _effective_mode == "hybrid" and not truncated and not cancelled:
                    async for _ev in _aggregate_round_turns(
                        models=models,
                        round_idx=round_idx,
                        user_question=user_question,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        config=config,
                        total_calls=total_calls,
                        stats=stats,
                        reviewer_model_id=reviewer_model_id,
                    ):
                        yield _ev
                    for _extra in stats["entries"][total_models:]:
                        if _extra is not None:
                            history.append(_extra)

                if truncated or cancelled:
                    break
                if error_count / max(1, (round_idx + 1) * _per_round_calls) > 0.5:
                    truncated = True
                    yield {"type": "status", "phase": "abort", "message": f"失败率超过 50%（{error_count} 次），终止讨论"}
                    break
                yield {"type": "round_completed", "round": round_idx + 1}
                rounds_completed = round_idx + 1
                continue

            for model_idx, model_conf in enumerate(models):
                turn_index = round_idx * total_models + model_idx
                call_num = turn_index + 1

                if time.perf_counter() - overall_start > OVERALL_TIMEOUT:
                    truncated = True
                    break
                if call_num > 1 and error_count / (call_num - 1) > 0.5:
                    truncated = True
                    yield {"type": "status", "phase": "abort", "message": f"失败率超过 50%（{error_count}/{call_num - 1}），终止讨论"}
                    break

                role = get_role_by_turn(turn_index)
                model_display_name = model_conf.get("name") or model_conf.get("id") or "模型"

                # 并行化分析：当前角色依赖（仅为状态展示，不实际并行，以保语义）
                dep = ROLE_DEPENDENCY.get(role["name"], "dependent_on_previous")
                # 若未来启用安全并行，此处可收集 independent 批次进行 gather；当前保持串行并标记
                if dep == "independent" and round_idx == 0 and model_idx == 0:
                    # 首个独立角色，理论可并行，但无前序，仍串行
                    pass

                topic_initiator.update_history(history)
                initiation_prompt = ""
                is_agent_initiated = False
                if topic_initiator.should_initiate():
                    initiation_prompt = topic_initiator.get_initiation_prompt()
                    is_agent_initiated = True
                    logger.info(f"[群聊] 主动性引擎触发: {model_display_name} 将发起新话题")
                    yield {"type": "status", "phase": "topic_initiation", "model_name": model_display_name, "message": f"💡 {model_display_name} 将发起新话题"}

                memory_prompt = ""
                if inherited_memory and round_idx == 0:
                    memory_prompt = build_memory_prompt(inherited_memory)

                system_prompt = build_system_prompt(model_display_name, role, round_idx, rounds)
                if memory_prompt:
                    system_prompt = memory_prompt + "\n\n" + system_prompt
                if initiation_prompt:
                    system_prompt = system_prompt + "\n\n" + initiation_prompt

                context_messages = await build_context_with_summary(history, system_prompt, user_question)
                api_key, base_url, model_id, provider = resolve_model_credentials(model_conf, config)

                # 状态：loading
                yield {
                    "type": "status", "phase": "loading",
                    "model_id": model_conf.get("id", ""), "model_name": model_display_name,
                    "provider": provider, "round": round_idx + 1,
                    "role_label": role["name"], "role_color": role["color"],
                    "completed": call_num - 1, "total_calls": total_calls,
                    "message": f"🔄 {model_display_name} 准备中...",
                }
                yield {"type": "model_started", "model_id": model_conf.get("id",""), "model_name": model_display_name, "provider": provider, "round": round_idx+1, "role_label": role["name"], "role_color": role["color"]}

                # 本地模型显存管理
                current_ollama_model = model_id if provider == "ollama" else None
                if previous_ollama_model and previous_ollama_model != current_ollama_model:
                    yield {"type": "status", "phase": "unloading", "model_name": previous_ollama_model, "message": f"⏳ 卸载 {previous_ollama_model}，释放显存..."}
                    await unload_ollama_model(previous_ollama_model, base_url or "")
                    await asyncio.sleep(0.5)

                # 显存预检
                if provider == "ollama":
                    can_fit, vram_err = await check_vram_available(model_id)
                    if not can_fit:
                        error_count += 1
                        entry = {
                            "role": "assistant", "model_id": model_conf.get("id", ""),
                            "model_name": model_display_name, "provider": provider,
                            "role_label": role["name"], "role_color": role["color"],
                            "round": round_idx + 1, "content": "", "status": "error",
                            "error_msg": f"显存不足，已跳过：{vram_err}", "latency_ms": 0, "error_type": "VRAM",
                        }
                        history.append(entry)
                        yield {"type": "model_error", "entry": entry, "phase": "vram_insufficient", "model_name": model_display_name, "message": f"💾 {model_display_name} {vram_err}，已跳过", "completed": call_num}
                        continue

                # 余额预检
                if provider != "ollama":
                    quota = await check_api_quota(provider, api_key)
                    if not quota["has_quota"]:
                        error_count += 1
                        entry = {
                            "role": "assistant", "model_id": model_conf.get("id", ""),
                            "model_name": model_display_name, "provider": provider,
                            "role_label": role["name"], "role_color": role["color"],
                            "round": round_idx + 1, "content": "", "status": "error",
                            "error_msg": quota["msg"], "latency_ms": 0, "error_type": "QUOTA",
                        }
                        history.append(entry)
                        yield {"type": "model_error", "entry": entry, "phase": "quota_insufficient", "model_name": model_display_name, "message": f"💰 {model_display_name} {quota['msg']}，已跳过", "completed": call_num}
                        continue

                yield {
                    "type": "status", "phase": "thinking",
                    "model_name": model_display_name, "role_label": role["name"],
                    "completed": call_num - 1, "message": f"💭 {model_display_name}（{role['name']}）正在思考...",
                }

                # 调用 LLM
                try:
                    content, latency_ms, error_msg, error_type = await call_llm_with_retry(
                        context_messages=context_messages, model_id=model_id, provider=provider,
                        temperature=temperature, max_tokens=max_tokens, api_key=api_key, base_url=base_url,
                    )
                except asyncio.CancelledError:
                    cancelled = True
                    yield {"type": "status", "phase": "cancelled", "message": "群聊已取消"}
                    raise

                if error_msg:
                    error_count += 1
                    entry = {
                        "role": "assistant", "model_id": model_conf.get("id", ""),
                        "model_name": model_display_name, "provider": provider,
                        "role_label": role["name"], "role_color": role["color"],
                        "round": round_idx + 1, "content": "", "status": "error",
                        "error_msg": error_msg, "latency_ms": latency_ms, "error_type": error_type or classify_error(error_msg),
                    }
                    history.append(entry)
                    yield {"type": "model_error", "entry": entry, "phase": "error", "model_name": model_display_name, "message": f"❌ {model_display_name} 失败：{error_msg}", "completed": call_num}
                else:
                    success_count += 1
                    truncated_content = False
                    if len(content) > MAX_RESPONSE_CHARS:
                        content = content[:MAX_RESPONSE_CHARS] + "..."
                        truncated_content = True
                    dup_res = check_duplicate_level(content, history)
                    # 仅 HIGH/EXACT 才记为 warning；VALID_DIFFERENT 无警告
                    duplicate_warning = dup_res["duplicate_of"] if dup_res["level"] in ("EXACT_DUPLICATE", "HIGH_OVERLAP") else None
                    # 若为精确重复，可选择阻止（当前仅警告，不吞消息，符合“不误吞”要求）
                    fragments = split_into_fragments(content)
                    entry = {
                        "role": "assistant", "model_id": model_conf.get("id", ""),
                        "model_name": model_display_name, "provider": provider,
                        "role_label": role["name"], "role_color": role["color"],
                        "round": round_idx + 1, "content": content, "status": "success",
                        "latency_ms": latency_ms,
                        "fragments": fragments if len(fragments) > 1 else None,
                        "truncated": truncated_content,
                        "duplicate_warning": duplicate_warning,
                        "duplicate_level": dup_res["level"],
                        "duplicate_similarity": round(dup_res["similarity"], 3),
                        "is_agent_initiated": is_agent_initiated,
                        "error_type": None,
                        "input_tokens": estimate_input_budget(context_messages),
                        "output_tokens": len(content),
                    }
                    history.append(entry)
                    yield {"type": "model_completed", "entry": entry, "phase": "completed", "model_name": model_display_name, "message": f"✅ {model_display_name} 完成（{latency_ms}ms）" + (" 💡 新话题" if is_agent_initiated else ""), "completed": call_num}

                if provider == "ollama":
                    previous_ollama_model = model_id
                elif previous_ollama_model:
                    yield {"type": "status", "phase": "unloading", "model_name": previous_ollama_model, "message": f"⏳ 卸载 {previous_ollama_model}..."}
                    await unload_ollama_model(previous_ollama_model)
                    previous_ollama_model = None

            if truncated or cancelled:
                break
            yield {"type": "round_completed", "round": round_idx + 1}
            rounds_completed = round_idx + 1

    except asyncio.CancelledError:
        cancelled = True
        logger.info("[群聊] 核心执行器收到取消信号")
        yield {"type": "status", "phase": "cancelled", "message": "群聊已取消"}
    finally:
        if previous_ollama_model:
            try:
                yield {"type": "status", "phase": "unloading", "model_name": previous_ollama_model, "message": f"⏳ 卸载 {previous_ollama_model}..."}
            except Exception as exc:
                logger.debug("[GroupChatAPI] Suppressed: %s", exc)
            await unload_ollama_model(previous_ollama_model)

        # 跨会话记忆
        saved_memory = False
        if not cancelled and success_count > 0:
            try:
                yield {"type": "status", "phase": "memory_saving", "message": "📚 提取讨论记忆中..."}
                memory = await extract_session_memory(history)
                if memory and (memory.get("consensus") or memory.get("summary")):
                    await save_memory(topic_group, memory, message_count=len(history) - 1)
                    saved_memory = True
                    logger.info(f"[群聊] 跨会话记忆已保存: topic={topic_group}")
            except Exception as e:
                logger.warning(f"[群聊] 保存跨会话记忆失败: {e}")

        # Usage 汇总（不阻塞主链路）
        usage_summary = None
        if usage_cap is not None:
            try:
                usage_summary = dict(usage_cap)
            except Exception as exc:
                logger.debug("[GroupChatAPI] Suppressed: %s", exc)

        yield {
            "type": "complete",
            "success": not cancelled,
            "cancelled": cancelled,
            "conversation": history,
            "total_messages": len(history),
            "rounds_completed": rounds_completed,
            "error_count": error_count,
            "success_count": success_count,
            "truncated": truncated,
            "saved_memory": saved_memory,
            "topic_group": topic_group,
            "usage": usage_summary,
            "message": ("🚫 群聊已取消" if cancelled else f"🎉 群聊完成：{success_count} 成功，{error_count} 失败") + ("，记忆已保存" if saved_memory else ""),
        }


# ========== SSE 适配器 ==========

async def _run_group_chat_with_sse(
    models: List[Dict],
    user_question: str,
    rounds: int,
    temperature: float,
    max_tokens: int,
    messages: List[Dict],
    parallel: bool = False,
    collaboration_mode: str = "",
    reviewer_model_id: str = "",
):
    def sse(data: dict) -> str:
        return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"

    async for ev in _run_group_chat_core(
        models, user_question, rounds, temperature, max_tokens,
        parallel=parallel, collaboration_mode=collaboration_mode,
        reviewer_model_id=reviewer_model_id,
    ):
        t = ev.get("type")
        if t == "status":
            yield sse({"event": "status", "phase": ev.get("phase"), "mode": ev.get("mode"), "requested_mode": ev.get("requested_mode"), "model_name": ev.get("model_name"), "model_id": ev.get("model_id"), "provider": ev.get("provider"), "role_label": ev.get("role_label"), "role_color": ev.get("role_color"), "round": ev.get("round"), "completed": ev.get("completed"), "total_calls": ev.get("total_calls"), "message": ev.get("message")})
        elif t == "model_started":
            yield sse({"event": "status", "phase": "thinking", "model_name": ev.get("model_name"), "role_label": ev.get("role_label"), "message": f"💭 {ev.get('model_name')}（{ev.get('role_label')}）正在思考..."})
        elif t == "model_completed":
            entry = ev.get("entry", {})
            yield sse({
                "event": "response",
                "model_id": entry.get("model_id"),
                "model_name": entry.get("model_name"),
                "role_label": entry.get("role_label"),
                "role_color": entry.get("role_color"),
                "round": entry.get("round"),
                "content": entry.get("content"),
                "fragments": entry.get("fragments"),
                "truncated": entry.get("truncated"),
                "duplicate_warning": entry.get("duplicate_warning"),
                "duplicate_level": entry.get("duplicate_level"),
                "is_agent_initiated": entry.get("is_agent_initiated"),
                "is_aggregator": entry.get("is_aggregator"),
                "latency_ms": entry.get("latency_ms"),
                "completed": ev.get("completed"),
                "message": ev.get("message"),
            })
        elif t == "model_error":
            # 兼容前端对 quota/vram 的特殊 phase 展示
            phase = ev.get("phase", "error")
            entry = ev.get("entry", {})
            yield sse({
                "event": "status",
                "phase": phase,
                "model_id": entry.get("model_id"),
                "model_name": ev.get("model_name"),
                "role_label": entry.get("role_label"),
                "role_color": entry.get("role_color"),
                "round": entry.get("round"),
                "message": ev.get("message"),
                "completed": ev.get("completed"),
            })
            # 同时附带一个错误entry供前端收集（不推送response事件，避免混淆）
        elif t == "round_started":
            yield sse({"event": "status", "phase": "round_started", "round": ev.get("round"), "message": f"第 {ev.get('round')} 轮开始"})
        elif t == "round_completed":
            yield sse({"event": "status", "phase": "round_completed", "round": ev.get("round"), "message": f"第 {ev.get('round')} 轮完成"})
        elif t == "complete":
            yield sse({
                "event": "complete",
                "success": ev.get("success", True),
                "cancelled": ev.get("cancelled", False),
                "conversation": ev.get("conversation"),
                "total_messages": ev.get("total_messages"),
                "rounds_completed": ev.get("rounds_completed"),
                "error_count": ev.get("error_count"),
                "success_count": ev.get("success_count"),
                "truncated": ev.get("truncated"),
                "saved_memory": ev.get("saved_memory"),
                "topic_group": ev.get("topic_group"),
                "usage": ev.get("usage"),
                "message": ev.get("message"),
            })


@router.post("/chat/stream")
async def group_chat_stream(request: dict):
    models: List[Dict] = request.get("models", [])
    messages: List[Dict] = request.get("messages", [])
    rounds: int = request.get("rounds", 2)
    temperature: float = request.get("temperature", 0.7)
    max_tokens: int = request.get("max_tokens", 2000)

    if not models:
        return {"success": False, "msg": "未指定参与群聊的模型"}
    if not messages:
        return {"success": False, "msg": "未提供消息内容"}

    user_question = ""
    for msg in reversed(messages):
        if msg.get("role") == "user":
            user_question = msg.get("content", "")
            break
    if not user_question:
        return {"success": False, "msg": "未找到用户提问内容"}

    tmp_dir = None
    return StreamingResponse(
        _run_group_chat_with_sse(
            models, user_question, rounds, temperature, max_tokens, messages,
            parallel=bool(request.get("parallel")),
            collaboration_mode=str(request.get("mode") or ""),
            reviewer_model_id=str(request.get("reviewer_model_id") or ""),
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )

@router.post("/chat")
async def group_chat(request: dict):
    models: List[Dict] = request.get("models", [])
    messages: List[Dict] = request.get("messages", [])
    rounds: int = request.get("rounds", 2)
    temperature: float = request.get("temperature", 0.7)
    max_tokens: int = request.get("max_tokens", 2000)

    if not models:
        return {"success": False, "msg": "未指定参与群聊的模型", "conversation": []}
    if not messages:
        return {"success": False, "msg": "未提供消息内容", "conversation": []}

    user_question = ""
    for msg in reversed(messages):
        if msg.get("role") == "user":
            user_question = msg.get("content", "")
            break
    if not user_question:
        return {"success": False, "msg": "未找到用户提问内容", "conversation": []}

    # 消费核心执行器，聚合为最终 JSON 响应（与SSE语义一致）
    final_ev = None
    async for ev in _run_group_chat_core(
        models, user_question, rounds, temperature, max_tokens,
        parallel=bool(request.get("parallel")),
        collaboration_mode=str(request.get("mode") or ""),
        reviewer_model_id=str(request.get("reviewer_model_id") or ""),
    ):
        if ev.get("type") == "complete":
            final_ev = ev

    if not final_ev:
        return {"success": False, "msg": "群聊未完成", "conversation": []}

    if final_ev.get("cancelled"):
        return {
            "success": False,
            "cancelled": True,
            "conversation": final_ev.get("conversation", []),
            "total_messages": final_ev.get("total_messages", 0),
            "rounds_completed": final_ev.get("rounds_completed", 0),
            "error_count": final_ev.get("error_count", 0),
            "success_count": final_ev.get("success_count", 0),
            "msg": "群聊已取消",
        }

    result = {
        "success": True,
        "conversation": final_ev.get("conversation", []),
        "total_messages": final_ev.get("total_messages", 0),
        "rounds_completed": final_ev.get("rounds_completed", 0),
        "error_count": final_ev.get("error_count", 0),
        "success_count": final_ev.get("success_count", 0),
        "saved_memory": final_ev.get("saved_memory", False),
        "topic_group": final_ev.get("topic_group", ""),
        "usage": final_ev.get("usage"),
    }
    if final_ev.get("truncated"):
        result["truncated"] = True
        result["reason"] = f"整体超时（{OVERALL_TIMEOUT}s）或失败率过高"
    return result


@router.post("/chat/single")
async def single_model_retry(request: dict):
    model: Dict = request.get("model", {})
    messages: List[Dict] = request.get("messages", [])
    temperature: float = request.get("temperature", 0.7)
    max_tokens: int = request.get("max_tokens", 2000)

    if not model:
        return {"success": False, "msg": "未指定模型"}
    if not messages:
        return {"success": False, "msg": "未提供消息内容"}

    config = load_model_config()
    api_key, base_url, model_id, provider = resolve_model_credentials(model, config)
    model_display_name = model.get("name") or model.get("id") or "模型"

    logger.info(f"[群聊-单模型重试] {model_display_name}/{provider}/{model_id}")

    content, latency_ms, error_msg, error_type = await call_llm_with_retry(
        context_messages=messages,
        model_id=model_id,
        provider=provider,
        temperature=temperature,
        max_tokens=max_tokens,
        api_key=api_key,
        base_url=base_url,
    )

    if error_msg:
        return {
            "success": False,
            "content": "",
            "error_msg": error_msg,
            "error_type": error_type,
            "model_id": model.get("id", ""),
            "model_name": model_display_name,
            "provider": provider,
            "latency_ms": latency_ms,
        }

    if len(content) > MAX_RESPONSE_CHARS:
        content = content[:MAX_RESPONSE_CHARS] + "..."

    return {
        "success": True,
        "content": content,
        "model_id": model.get("id", ""),
        "model_name": model_display_name,
        "provider": provider,
        "latency_ms": latency_ms,
    }


# ========== 跨会话记忆 API ==========

@router.get("/memory/list")
async def list_memories(limit: int = 20):
    try:
        memories = await list_all_memories(limit)
        return {"success": True, "memories": memories, "count": len(memories)}
    except Exception as e:
        logger.error(f"[群聊] 获取记忆列表失败: {e}")
        return {"success": False, "msg": str(e), "memories": []}


@router.get("/memory/{topic_group}")
async def get_memory(topic_group: str):
    try:
        memory = await load_memory(topic_group)
        if memory:
            return {"success": True, "memory": memory}
        return {"success": False, "msg": "未找到该主题的记忆"}
    except Exception as e:
        logger.error(f"[群聊] 获取记忆失败: {e}")
        return {"success": False, "msg": str(e)}


@router.delete("/memory/{topic_group}")
async def delete_memory(topic_group: str):
    try:
        import aiosqlite
        from app.core.paths import DATABASE_PATH
        db = await aiosqlite.connect(str(DATABASE_PATH), timeout=30.0)
        try:
            await db.execute("DELETE FROM cross_session_memory WHERE topic_group = ?", (topic_group,))
            await db.commit()
            return {"success": True, "msg": "记忆已删除"}
        finally:
            await db.close()
    except Exception as e:
        logger.error(f"[群聊] 删除记忆失败: {e}")
        return {"success": False, "msg": str(e)}
