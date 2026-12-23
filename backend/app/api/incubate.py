"""
梨最好食小说创作软件 - 作品孵化中心 AI API（V22.19 孵化中心完整实施）

端点（统一前缀 /api/incubate）：
- generate-stage：AI 全自动孵化单步生成（Phase 1，分阶段流水线的后端能力）
- assistant：统一 AI 助手结构化输出（Phase 2：AI分析 / AI建议 / AI候选）
- quality-check：孵化完成质量门 AI 检查（Phase 7：跨模块一致性 / 商业潜力 / 创新度 / 冲突检测）
- draw：AI 抽卡（Phase 3：基于卡池+锚点的组合生成与融合解释）
- fuse：多方案融合解释（Phase 3）
- pool-source：动态卡池素材来源（Phase 4：AI 生成 / 扫榜 / 拆书 / 排行榜 → 卡片）

边界（规则 167/168）：本文件只实现已确认的基础架构与已冻结生成约束；
未冻结算法（权重公式 / 评级 / 淘汰 / 抽卡概率）不在此实现，前端 cardEngine 保持接口化。
"""

import aiosqlite
import asyncio
import json
import logging
import os
import re
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Request

from app.middleware.auth import require_destructive_auth
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.core.llm_helper import (
    DEFAULT_MODEL,
    call_llm,
    fallback_candidate_labels,
    validate_and_resolve_model,
    _stream_with_key_rotation,
)
from app.core.paths import CRAWLER_DB_PATH, DATA_DIR
from app.core.session_journal import new_session_id
from app.services.llm_result_cache import cache_get, cache_put, normalize_novel_text, sha1_text
from app.services.incubate_prose_quality import assess_prose_quality
from app.services.guards.human_texture_quality import CLICHE_FIX_HINTS, CLICHE_PATTERNS
from app.services.field_shape import check_field, has_criteria, rewrite_directive, split_module_document
from app.services.commercial_benchmark import (
    CLASH_FAIL,
    soul_defects,
    _COLON_PAT,
    _PERSON,
    _NUMBER_PAT,
    CommercialProfile,
    Score,
    board_title_pool,
    generation_brief,
    homogeneity_of,
    intro_defects,
    library_template_repeats,
    load_profile,
    rewrite_instructions,
    score_intro,
    score_title,
)
from app.services import title_review as title_vote_svc
from app.services.title_hooks import (
    TITLE_BATCH_FIRST,
    TITLE_BATCH_SUPPLEMENT,
    TITLE_TOTAL,
    batch_block,
    compose_rename_fallback,
    dedupe_against,
    detect_batch,
    fingerprint_block,
    hook_prompt_block,
    hook_state,
    normalize_hook,
    normalize_reference_titles,
    reference_fingerprint,
)
from app.services.title_fusion import (
    TITLE_COUNT_DEFAULT,
    collect_fusion_books,
    count_block,
    fusion_block,
    fusion_meta,
    normalize_title_count,
)
from app.core.prompt_registry import get_prompt
from app.core.reasoning_quality_pilot import (
    check_prose_section_guard,
    run_focused_pilot,
)
from app.services.incubation_channel_guards import (
    anchors_no_cp,
    blueprint_no_cp,
    cp_filter_note,
    filter_cp_evidence,
    intro_channel_directive,
    title_channel_directive,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/incubate", tags=["作品孵化中心"])


async def _call_llm_active(messages: List[Dict[str, str]], **kwargs) -> str:
    """使用系统当前激活的默认模型调用 LLM，杜绝硬编码 deepseek 导致的鉴权/模型不匹配。

    payload 临时覆盖经 kwargs 传入：api_key_override / base_url_override 只在
    解析出的 provider 与绑定 provider 一致（或未声明绑定）时才盖上去，
    解析落到别家时不串 key，改用该家配置凭据。
    """
    _override_key = str(kwargs.pop("api_key_override", "") or "").strip()
    _override_url = str(kwargs.pop("base_url_override", "") or "").strip()
    _bound_provider = str(kwargs.get("provider", "") or "").strip().lower()
    prov, m_id, a_key, b_url, _ = validate_and_resolve_model(
        model_id=kwargs.pop("model", ""),
        provider=kwargs.pop("provider", ""),
    )
    if (_override_key or _override_url) and (
        not _bound_provider or _bound_provider == str(prov or "").strip().lower()
    ):
        if _override_key:
            a_key = _override_key
        if _override_url:
            b_url = _override_url
    elif _override_key or _override_url:
        logger.warning(
            "[Incubate] payload 临时覆盖绑定 provider=%s，解析落到 %s，未注入（不串 key）",
            _bound_provider, prov,
        )
    return await call_llm(
        messages,
        model=m_id or DEFAULT_MODEL,
        provider=prov or "deepseek",
        api_key=a_key,
        base_url=b_url,
        **kwargs,
    )


# T-310：这里原本有一个「孵化对话是否走 Python 只读工具循环」的环境开关
# （T-013d 引入，常量 + 读取函数各一处）和它驱动的那条只读工具循环实现。
# T-297 把助手引擎收敛成只剩 dsh 之后，孵化 chat 整轮交给内核，那条 Python 循环
# 再没有调用方 ⇒ 开关与函数同刀删除（留着一个拧不动的开关就是会撒谎的开关）。

# 孵化会话标识：仅用于会话作品围栏（防写串作品）与内核 profile 选择，
# 不是用户权限档位——权限已统一一套（放手程度 + 只看不改 + 工单确认）。
INCUBATE_ENTRY = "incubate_assistant"


def _incubate_entry_tier() -> str:
    return "incubation"


# INCUBATE_TOOL_LOOP：阶段生成是否接入 DSH 内核工具循环（灰度开关，默认 0 / 关闭）
INCUBATE_TOOL_LOOP = os.getenv("INCUBATE_TOOL_LOOP", "0").lower() in ("1", "true", "yes")


async def _call_incubate_generation(
    messages: List[Dict[str, str]],
    *,
    model_id: str = "",
    provider: str = "",
    api_key_override: str = "",
    base_url_override: str = "",
    **kwargs,
) -> str:
    """孵化生成统一调用网关：
    支持 INCUBATE_TOOL_LOOP 灰度开关：
    - 开启时，优先走 DSH 内核任务循环（具备 Agent 工具感知能力）；
    - 关闭或 DSH 返回非成功状态时，平滑降级至基础 _call_llm_active。
    payload 临时 key/baseUrl 两条路都带（不落盘、按 provider 绑定）。
    """
    if INCUBATE_TOOL_LOOP:
        try:
            from app.core import dsh_bridge
            from app.api.ai import _flatten_messages_for_dsh

            _dsh_res = await dsh_bridge.run_assistant_task(
                _flatten_messages_for_dsh(messages),
                tier=_incubate_entry_tier(),
                timeout_s=float(kwargs.get("timeout_seconds", 120.0)),
                novel_id=None,
                model_id=(model_id or "").strip() or None,
                provider=(provider or "").strip() or None,
                api_key=api_key_override,
                override_provider=(provider or "").strip(),
                base_url=base_url_override,
            )
            if (
                _dsh_res.ok
                and _dsh_res.status == dsh_bridge.STATUS_OK
                and _dsh_res.text.strip()
            ):
                return _dsh_res.text
            logger.warning(
                "[IncubateGeneration] DSH 返回非成功状态 (%s)，平滑回退至基础调用",
                getattr(_dsh_res, "status", "unknown"),
            )
        except Exception as e:
            logger.warning("[IncubateGeneration] DSH 执行异常 (%s)，平滑回退至基础调用", e)

    return await _call_llm_active(
        messages,
        model=model_id,
        provider=provider,
        api_key_override=api_key_override,
        base_url_override=base_url_override,
        **kwargs,
    )


def _engine_neutral_text(status: str) -> str:
    """内核路径失败时给用户看的**中性文案**（与全局/创作入口同一份定义）。

    延迟导入：api/ai.py 是个很重的模块，孵化域不需要在导入期把它拉起来；更重要的是
    "文案只有一份" —— 三条入口的失败表现必须一致，不允许在这里抄第二份字面量。
    """
    from app.api.ai import _engine_user_message

    return _engine_user_message(status)


# T-310：这里原本是那条「开关打开就走 Python 只读工具循环」的两个实现
# （事件适配器 + 循环取证函数）。T-297 之后它们 0 调用方（孵化 chat 整轮交给
# 内核），随开关一起删除。保留死实现只会让下一个人以为还能切回去。


# AI 助手/来源提炼单次喂给模型的内容上限（字符）。
# 原为硬性 3000：扫榜书+拆书结果+灵感卡一多，模型只看到最前面一小段，提炼结论严重失真。
# 60000 的依据：实测单次 9 万字调用（22s）质量良好；此值同时决定「要点合并稿」能否
# 不经二次压缩就直接交给模型——定得太小（如 20000）会触发二级 map-reduce 把细节压没。
ASSISTANT_MAX_CONTENT = int(os.getenv("INCUBATE_ASSISTANT_MAX_CONTENT", "60000"))

# 超长素材走 map-reduce：先分块提取要点，压缩到单次预算内，保证「全文都被看过」
ASSISTANT_MAP_CHUNK = int(os.getenv("INCUBATE_ASSISTANT_MAP_CHUNK", "30000"))
# 预算默认 20：配合 30k 单块可覆盖约 60 万字而仍保持「要点不被压扁」的粒度
# （实测 30k/块能保住细节；块被放大到 50k 时细节就开始丢失）
ASSISTANT_MAP_MAX = int(os.getenv("INCUBATE_ASSISTANT_MAP_MAX", "20"))
ASSISTANT_MAP_CONCURRENCY = int(os.getenv("INCUBATE_ASSISTANT_MAP_CONCURRENCY", "4"))
# 单块要点的输出预算（token）：不设的话 call_llm 默认 2000，会把要点硬截成 ~1600 字
ASSISTANT_MAP_MAX_TOKENS = int(os.getenv("INCUBATE_ASSISTANT_MAP_MAX_TOKENS", "4096"))
# 助手终稿的输出预算：analysis + advice + 3 条完整候选方案，实测吃 2000 默认值时
# 正好在第三条候选中途被切断（2026-09-26：4m46s / 3.3k tkn 换回 0 条方案）
ASSISTANT_MAX_TOKENS = int(os.getenv("INCUBATE_ASSISTANT_MAX_TOKENS", "8000"))
# 阶段整批生成的输出预算：金手指 13 格 / 世界观 10 格的 JSON 远超 call_llm 默认 2000，
# 实测「AI 生成书名」等调用正好停在 2000 out 被截断，接口仍返回 200 + 空，界面静默无写入。
STAGE_GEN_MAX_TOKENS = int(os.getenv("INCUBATE_STAGE_GEN_MAX_TOKENS", "16000"))
# 整模块一轮的等待预算：默认 120s 不够——实测带真实 hint 的 10 节文稿，
# 主模型 429 后落到 nvidia 一档要 103.1s 才回（差 17 秒就整轮白烧），
# 120s 一到就被 asyncio 掐死。上限压在 240s：前端 aiClient 是 300s（规则 D），
# 再长就是让浏览器先放弃、后端还在计费。
MODULE_ROUND_TIMEOUT_SECONDS = float(os.getenv("INCUBATE_MODULE_ROUND_TIMEOUT", "240"))
# map 缓存版本：map 提示词或模型路由变更时 +1
ASSISTANT_MAP_CACHE_VER = "v1"

# map 阶段提示词：目标是「保真压缩」而不是「概括大意」——
# 来源提炼要靠具体书名/套路/设定/原文细节做判断，泛泛而谈的摘要会丢掉全部可用信息。
_ASSISTANT_MAP_SYSTEM_DEFAULT = (
"你是网文素材提炼助理。任务：把给定素材片段压缩为结构化要点清单，供后续统一分析。"
    "硬性要求：\n"
    "1. 保留全部具体信息：书名、作者、分类、标签、具体设定、金手指机制、剧情节点、人物特征、"
    "原文中的独特写法与金句、出现的数据（热度/字数）。\n"
    "2. 不要泛泛概括（禁止「讲述了精彩的故事」这类空话），不要遗漏任何一段素材。\n"
    "3. 不要编造片段里没有的内容。\n"
    "4. 用简体中文，纯文本输出（不要 JSON），分条列出，每条一行。"
)

_ASSISTANT_MAP_USER = (
    "下面是一部作品孵化项目的素材（第 {idx}/{total} 段，共 {chars} 字）。"
    "请提取这段素材的全部要点：\n\n{material}"
)


async def _assistant_map_reduce(content: str, task_hint: str) -> tuple:
    """超长内容 map-reduce：分块提取要点 → 合并 → 压缩进单次预算。

    Returns: (effective_content, stats)
        stats: {chars, chunks, reduced, levels, cached_chunks}
    """
    # 无损省 token 第一步：空白规范化（实测 ~5% 字符），再决定是否需要 reduce
    content = normalize_novel_text(content)
    stats = {"chars": len(content), "chunks": 0, "reduced": False, "levels": 0, "cached_chunks": 0}
    if len(content) <= ASSISTANT_MAX_CONTENT:
        return content, stats

    async def _map_one(idx: int, total: int, piece: str) -> str:
        # 分块缓存：同一段素材（逐字相同）的要点只提取一次。
        # 典型命中场景：素材不变再提炼一次 / 同一本书在拆书与提炼两处都用 / 增量升级。
        cache_key = f"assistant_map:{ASSISTANT_MAP_CACHE_VER}:{DEFAULT_MODEL}:{sha1_text(piece)}"
        cached = cache_get(cache_key)
        if cached is not None:
            stats["cached_chunks"] += 1
            return f"—— 第 {idx}/{total} 段要点（缓存） ——\n{cached}"
        try:
            raw = await _call_llm_active(
                [
                    {"role": "system", "content": get_prompt("assistant_map", _ASSISTANT_MAP_SYSTEM_DEFAULT)},
                    {
                        "role": "user",
                        "content": _ASSISTANT_MAP_USER.format(
                            idx=idx, total=total, chars=len(piece), material=piece
                        ),
                    },
                ],
                temperature=0.2,
                # 必须显式放大：call_llm 默认 max_tokens=2000，会把每块要点硬截成
                # ~1600 字——素材在摘要环节被二次丢信息，前面保证「全文都发出去」就白做了。
                max_tokens=ASSISTANT_MAP_MAX_TOKENS,
            )
            digest = (raw or "").strip()
            if digest:
                cache_put(cache_key, digest)
            return f"—— 第 {idx}/{total} 段要点 ——\n{digest}"
        except Exception as e:
            logger.error("assistant map 失败 chunk=%s/%s: %s", idx, total, e)
            # 该段要点提取失败时退回截断原文，保证这段素材至少被部分看到
            return f"—— 第 {idx}/{total} 段（要点提取失败，原文片段）——\n{piece[:4000]}"

    async def _reduce(text: str, level: int) -> str:
        pieces = _split_material(text, ASSISTANT_MAP_CHUNK, ASSISTANT_MAP_MAX)
        logger.info(
            "assistant map-reduce L%s: %s 字 → %s 块", level, len(text), len(pieces)
        )
        sem = asyncio.Semaphore(max(1, ASSISTANT_MAP_CONCURRENCY))

        async def _guarded(i: int, p: str) -> str:
            async with sem:
                return await _map_one(i, len(pieces), p)

        digests = await asyncio.gather(*[_guarded(i, p) for i, p in enumerate(pieces, 1)])
        stats["chunks"] += len(pieces)
        stats["levels"] = level
        return "\n\n".join(d for d in digests if d and d.strip())

    reduced = await _reduce(content, 1)
    # 摘要仍超预算时再压一层（极长素材，如整本小说 + 大量素材卡）
    if len(reduced) > ASSISTANT_MAX_CONTENT:
        reduced = await _reduce(reduced, 2)
    stats["reduced"] = True
    logger.info(
        "assistant map-reduce 完成 task=%s: %s 字 → %s 字（%s 块，%s 层）",
        task_hint, len(content), len(reduced), stats["chunks"], stats["levels"],
    )
    return reduced, stats


def _pieces_of_text(text: str, sep: str, chunk_size: int) -> List[str]:
    """把素材切成 ≤ chunk_size 的片段。

    关键：单份素材本身可能就很大（用户上传的整本小说动辄几十万字），
    若不先硬切，它会被整体当作一块塞进模型，被网关/上下文截断后等于只看了开头。
    """
    parts = [p for p in text.split(sep) if p.strip()] or [text]
    pieces: List[str] = []
    for p in parts:
        body = p.strip() + sep
        if len(body) <= chunk_size:
            pieces.append(body)
        else:
            pieces.extend([body[i:i + chunk_size] for i in range(0, len(body), chunk_size)])
    return pieces


def _pack_pieces(pieces: List[str], chunk_size: int) -> List[str]:
    """相邻小片段尽量打包，减少调用次数（让每份素材尽量不被拆散）。"""
    chunks: List[str] = []
    buf = ""
    for p in pieces:
        if buf and len(buf) + len(p) > chunk_size:
            chunks.append(buf)
            buf = p
        else:
            buf += p
    if buf.strip():
        chunks.append(buf)
    return chunks


def _split_material(text: str, chunk_size: int, max_chunks: int) -> List[str]:
    """切分素材：优先在素材分隔线处断开，超长素材硬切成多块。

    目标是在 max_chunks 次调用内覆盖**全文**；单块大小会按需放大，绝不静默丢尾部。
    """
    sep = "\n\n---\n\n"
    size = max(1, chunk_size)
    pieces = _pieces_of_text(text, sep, size)
    # 片段数 = 实际调用次数。切分后每份素材会多出「向上取整」的开销，
    # 所以按 len/chunk_size 估算会低估；这里按真实片段数迭代放大单块，直到装进预算。
    grew = False
    for _ in range(8):
        pieces = _pieces_of_text(text, sep, size)
        if len(pieces) <= max_chunks:
            break
        size = int(size * 1.3) + 1
        grew = True
    if grew:
        logger.info(
            "assistant 素材超出单次预算，单块放大到 %s 字（%s 块）以覆盖全文",
            size, len(pieces),
        )
    return _pack_pieces(pieces, size)[:max_chunks]

# ---------- 卡片标题规范化 + 查重（规则 10 的卡片侧落地） ----------

# 卡片标题字数上限：15 字以内即可（与 generate-stage 的书名限制保持一致）。
# 注意：这是「上限」不是「目标值」，不要求模型刻意写短——上限之内越有信息量越好。
CARD_TITLE_MAX = 15

# 标题里的「功能标签词」——这些是卡片分类信息，不该占标题字数。
# 用逐个剥离而非单条正则交替：模型会输出「爽点设计：」「金手指设计：」这类
# 组合标签，单条 `^(?:A|B)` 只能吃掉前缀里的一段，会残留「设计：」。
_TITLE_LABEL_WORDS = (
    "书名级卖点", "一句话卖点", "核心卖点", "书名", "卖点",
    "世界变量", "世界观设定", "世界观变量", "世界观",
    "金手指设计", "金手指",
    "人物设计", "角色设计", "人设", "人物", "角色",
    "核心冲突", "冲突设计", "冲突升级", "冲突",
    "前三章钩子", "前三章开篇", "前三章", "开篇钩子", "剧情钩子", "剧情", "情节", "钩子",
    "读者爽点", "核心爽点", "爽点设计", "爽点",
    "为何现在能火", "为什么能火", "差异化竞争", "差异化", "创新点",
    "设计", "升级",
    "题材", "流派", "标签", "分类",
)


def _clean_card_title(raw: str) -> str:
    """规范化卡片标题：剥功能前缀 → 去书名号/引号 → 收紧空白 → 截断到上限。

    模型习惯输出「书名级卖点：《系统想让我当反派，我反手将其上交国家》」这类
    26 字标题，前缀是功能冗余（分类信息已由 category 表达）且不整齐，这里剥掉。
    只在**超过上限**时才截断；上限之内一律保留原样，不做任何缩短。
    """
    t = (raw or "").strip()
    if not t:
        return ""
    # 反复剥离「标签词 + 分隔符」直到不再变化（可跨多层，如「书名级卖点：金手指：xxx」）
    for _ in range(8):
        before = t
        t = t.lstrip(" \t　:：、,，。.-—·")
        for w in _TITLE_LABEL_WORDS:
            if t.startswith(w):
                t = t[len(w):]
                t = t.lstrip(" \t　:：、,，。.-—·")
                break
        if t == before:
            break
    # 去包裹符号：书名号、各类引号、括号
    t = t.strip("《》〈〉【】[]〔〕（）()\"'“”‘’")
    # 前后残留的冒号/顿号/空格
    t = t.strip(":：、,，。. 　-—·")
    # 收紧内部空白
    t = re.sub(r"\s+", " ", t)
    if len(t) > CARD_TITLE_MAX:
        t = t[:CARD_TITLE_MAX].rstrip(":：、,，。. 　")
    return t


def _normalize_for_compare(text: str) -> str:
    """查重归一化：只保留汉字/字母/数字，屏蔽标点与功能词干扰。"""
    t = re.sub(r"[\s\W_]+", "", text or "")
    # 去掉跨卡片必然重复的功能性连接词，避免它们推高相似度误判
    for w in (
        "核心卖点", "金手指", "开篇钩子", "前三章", "读者爽点", "爽点",
        "差异点", "差异化", "为何现在能火", "为什么能火", "对比", "参考",
        "世界观", "人设", "冲突", "剧情", "设计", "升级", "系统",
    ):
        t = t.replace(w, "")
    return t


def _char_jaccard(a: str, b: str) -> float:
    """字符级 Jaccard（用于中文短文本查重，无需分词）。"""
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def _dedup_cards(cards: List[Dict[str, Any]], threshold: float = 0.72) -> List[Dict[str, Any]]:
    """卡片查重：标题归一化后完全重复的丢弃；高度相似（≥threshold）保留信息更多的那张。

    原实现无任何查重，模型反复吐「同一套路的换皮卡」会直接进池，
    导致用户看到高重复率的卡池。
    """
    kept: List[Dict[str, Any]] = []
    seen_titles: Dict[str, int] = {}
    for c in cards:
        title_key = _normalize_for_compare(c.get("title", ""))
        content_key = _normalize_for_compare(c.get("content", ""))
        if not title_key and not content_key:
            continue

        # 1) 标题完全重复 → 保留信息量更大的那张
        if title_key and title_key in seen_titles:
            prev_idx = seen_titles[title_key]
            prev = kept[prev_idx]
            prev_len = len(prev.get("content", "")) + len(prev.get("title", ""))
            cur_len = len(c.get("content", "")) + len(c.get("title", ""))
            if cur_len > prev_len:
                kept[prev_idx] = c
            continue

        # 2) 与已保留卡片高度相似 → 保留信息量更大的那张
        dup_of = -1
        for idx, k in enumerate(kept):
            k_title = _normalize_for_compare(k.get("title", ""))
            k_content = _normalize_for_compare(k.get("content", ""))
            sim_title = _char_jaccard(title_key, k_title) if (title_key and k_title) else 0.0
            sim_content = _char_jaccard(content_key, k_content) if (content_key and k_content) else 0.0
            # 标题或内容任一高度重合即视为重复
            if sim_title >= threshold or sim_content >= threshold:
                dup_of = idx
                break
        if dup_of >= 0:
            prev = kept[dup_of]
            prev_len = len(prev.get("content", "")) + len(prev.get("title", ""))
            cur_len = len(c.get("content", "")) + len(c.get("title", ""))
            if cur_len > prev_len:
                kept[dup_of] = c
                if title_key:
                    seen_titles[title_key] = dup_of
            continue

        seen_titles[title_key] = len(kept)
        kept.append(c)
    return kept


# ---------- 请求模型 ----------

class IncubateContext(BaseModel):
    """单步生成的上下文：蓝图 + 各阶段内容 + AI 生成/已确认内容 + 来源资料文本"""
    blueprint: Dict[str, Any] = {}
    stage_contents: Dict[str, Any] = {}
    ai_content: Dict[str, Any] = {}
    sources_text: str = ""


class FieldTarget(BaseModel):
    """单格生成的目标维度。

    表单分节的中文名与问法只有前端知道（SECTIONS 是唯一权威），所以由前端把
    label/hint 一起传进来，而不是在后端再抄一份 38 项的字典——抄了就会漂移
    （#80 修的就是这种漂移）。
    """
    key: str
    label: str = ""
    hint: str = ""
    placeholder: str = ""
    # 这一格现有的草稿（非空时按「推翻重写」处理）
    current: str = ""
    # 同模块已确定的其它维度（label：内容），用来保证单格不与整模块打架
    siblings: str = ""
    # true = 这一轮只补没过的几件（自动重写的第 2..N 轮）；
    # false = 用户点的「AI 重写这格」，可以整格推翻。有草稿不等于要保留草稿，
    # 两者搞混会让用户点了"重写"却拿回一份只打补丁的旧稿。
    revise: bool = False


class StageRevise(BaseModel):
    """重写轮带回的上一版结论：不告诉模型上一批废在哪，「重新生成」就只是再赌一次同样的套话。"""
    directive: str = ""
    rejected: List[str] = []


class TitleHook(BaseModel):
    """书名钩子三问（T-199 前移阶段）：只收会进书名的三项，可跳过。

    顺序来自竞品实证：先锁定「世界/舞台、能力或资源钩子、核心对立或卖点」再起名；
    书名放在九项世界观之后时，模型只能从定位反推卖点，钩子必然空。
    """
    stage: str = ""     # 世界/舞台
    hook: str = ""      # 能力或资源钩子
    conflict: str = ""  # 核心对立或卖点
    skipped: bool = False


class GenerateStageRequest(BaseModel):
    stage: str  # category | title | intro | world | gold_finger | characters | outline
    context: IncubateContext = IncubateContext()
    # 有值时只生成这一个维度（分区字段型阶段专用），不再要求整批 JSON
    target_field: Optional[FieldTarget] = None
    # 有值时一次生成整模块全篇再切回这些维度：让模型在同一篇里自己看见"这话前面说过"
    targets: List[FieldTarget] = []
    # 书名/简介的重写轮：上一批被否的候选 + 本地判据算出的处方
    revise: Optional[StageRevise] = None
    # 书名前移的钩子三问（缺省时回落到 context.blueprint["title_hook"]）
    title_hook: Optional[TitleHook] = None
    # 参考书名（<=8 条）：只用于抽结构指纹 + 撞梗闸门，原文不进提示词
    reference_titles: List[str] = []
    # 候选分批：first = 第一批 5 条（精修）；supplement = 再补 7 条
    title_batch: str = ""
    # 补批要去重的已有候选（第一批那 5 条）
    existing_titles: List[str] = []
    # 已有候选各自的手法（A/B/C/D）：补批要按整轮配额补缺
    existing_formulas: List[str] = []
    # 书名：爆款熔炉融合——把多本对标书拆开重熔（A 机制 + B 反差 + C 开篇），不是拼书名
    fuse: bool = False
    # 熔炉参与的书名（<=3）：空则后端按素材卡自动挑（料最足的在前）
    fuse_books: List[str] = []
    # 书名：本轮要几条；0 = 沿用提示词默认 12 条，只认 3 / 6 / 12 三档
    title_count: int = 0
    # 推理模型高质量办法（瘦身提示词+独立评审证据校验+定向重写）：默认开，
    # 只有显式 False 才关（短篇/熔炉等专用路不走这条，见 generate_stage）。
    reasoning_pilot: Optional[bool] = None
    # 模型选择 + payload 临时覆盖（与 AssistantRequest 同口径）：apiKey/baseUrl
    # 只进本轮子进程 env/直连请求、不落盘，按 provider 绑定，回退别家不串。
    model_id: str = ""
    provider: str = ""
    apiKey: str = ""
    baseUrl: str = ""


class AssistantRequest(BaseModel):
    stage: str
    content: str
    action: str = "analyze"  # analyze | problems | suggest | improve | regenerate | draft | chat
    # 作品定位上下文（频道/分类/流派/标签/书名/一句话概念）：
    # 阶段草稿为空时，AI 依据定位直接起草，而不是要求用户先写内容
    anchors: Dict[str, Any] = {}
    # 多轮对话历史（action=chat 时使用）：[{role: user|assistant, content: str}]，按时间升序
    history: List[Dict[str, str]] = []
    # 孵化阶段上下文（前端构建的全文摘要：蓝图 + 各阶段内容 + 来源资料），
    # 让 AI 助手能识别当前孵化进度并做跨阶段诊断，而不是只看当前阶段一段文字
    context_text: str = ""
    # 矛盾状态注入（action=chat 时按 novel_id 查 story_contradictions 落库数据，
    # 把最新主要矛盾/停滞状态注入 system，让 Copilot 对话能引用矛盾分析结论）
    novel_id: str = ""
    # 模型选择（与全局/创作 AI 同步能力）：空串 = 用系统激活的默认模型
    model_id: str = ""
    # payload 临时覆盖（此前无字段、带了也被 pydantic 忽略，孵化永远用配置
    # key）：apiKey/baseUrl 只进本轮、不落盘、绕常驻，按 provider 绑定。
    provider: str = ""
    apiKey: str = ""
    baseUrl: str = ""
    # 联网搜索（与全局/创作 AI 同步能力）：三态与全局 ai.py 的 web_flag 同口径 ——
    #   None（不传）= 自判：检索由内核工具面按需发起，本进程不预取；
    #   True        = 强制：本进程先检索，把真实来源注入 system（与全局面板「强制」同一件事）；
    #   False       = 关闭：**工具面级**禁网（T-404）+ 一条禁用联网的指令（双保险）。
    web_search: Optional[bool] = None
    # P1-7：作者规则本轮开关（两态，与全局/创作 AI 同一口径）——
    #   只有显式 False 才关（前端 authorRulesPayload 只在 off 携带 author_rules=false）；
    #   None/True 都开（默认），行为与「没这个开关」之前逐位一致。
    author_rules: Optional[bool] = None
    # P1-8：会话账本的归属键（与全局/创作 AI 同一语义）——
    #   空串 = 本轮没有可归属的会话，账本拒绝无主记录（等于没记，不是悄悄丢进公共池）。
    chat_session_id: str = ""
    # 记忆隔离：孵化项目 id（召回/写入按 project:<id> 归属；已转化带 novel_id 时 novel 优先）
    project_id: str = ""
    # 注：长素材瘦身曾计划新增（熔炉借鉴 P2-③），审查发现既有 _assistant_map_reduce
    # 已对来源提炼的超长素材做分块提取+压缩，功能重复，故不再实现。


class QualityCheckRequest(BaseModel):
    blueprint: Dict[str, Any] = {}
    stage_contents: Dict[str, Any] = {}


class ProseCheckRequest(BaseModel):
    """成品质感检测（0 token 本地计算）：来源卡用于查重与书名撞梗比对"""
    blueprint: Dict[str, Any] = {}
    stage_contents: Dict[str, Any] = {}
    source_cards: List[Dict[str, Any]] = []
    # 只检这一格（阶段级黄牌）；留空则检整案
    only_stage: Optional[str] = None
    # 直接检这段文本：AI 生成弹窗里要判的是**还没采纳**的那份内容。
    # 只传 project 会检到上一版，用户在弹窗里看到的黄牌和自己正要采纳的文字对不上。
    text: Optional[str] = None


class DrawRequest(BaseModel):
    """AI 抽卡：卡池 + 锚点 → 一组方案（含融合解释）"""
    anchors: Dict[str, Any] = {}
    pool: List[Dict[str, Any]] = []
    count: int = 5
    mode: str = "associated"  # random | associated


class FuseRequest(BaseModel):
    """多方案融合解释"""
    plans: List[Dict[str, Any]] = []
    anchors: Dict[str, Any] = {}


class PoolSourceRequest(BaseModel):
    """卡池素材来源：ai / scan_ranking / deconstruct / ranking"""
    source: str = "ai"
    anchors: Dict[str, Any] = {}
    market: Dict[str, float] = {}
    # 真实来源资料（灵感箱/扫榜/拆书/素材文本），非空时作为提炼依据而非凭空模拟
    materials: List[str] = []
    # 用户强制包含的创作要素（如「末世」「国家」「学姐」「多子多福」）。
    # 这些是硬性前提，每张卡片都必须在设定里落地，不是"可参考"。
    must_include: List[str] = []
    # 用户排除的要素（如「不想要系统」「不要金手指」）
    must_exclude: List[str] = []
    # 自定义额外要求（自由文本，叠加在系统提示词之后）
    custom_prompt: str = ""
    # 创造性（LLM 温度）。0-1，越高越发散；None 表示用默认值
    temperature: Optional[float] = None
    # 期望产出卡片数量
    count: int = 0
    # 前端生成的请求 ID：用于进度存储心跳（GET /pool-source/progress/{request_id} 轮询）
    request_id: str = ""
    # 生成策略（灵感构思 v2）：what_if / mashup / flip / collision / limit / emotion。
    # 空串 = 后端按请求自动轮换（再生成 = 换视角，而不是同一路径重摇骰子）。
    strategy: str = ""


class MarketCognitionRequest(BaseModel):
    """市场认知数据包请求（AI 熔炼前端预取）：按篇幅分流读榜单 + 昨日首秀 + 对标书正文。"""
    story_length: str = "long"
    channel: str = ""
    category: str = ""
    genres: List[str] = []
    tags: List[str] = []
    chapter_start: int = 1
    chapter_end: int = 10
    include_chapters: bool = True


# ---------- 工具 ----------

def _json_from_llm(text: str) -> Optional[Dict[str, Any]]:
    """从 LLM 输出中提取 JSON 对象（容忍 markdown 围栏与前后缀文本）"""
    if not text:
        return None
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError as exc:
        logger.debug("[Incubate] Suppressed: %s", exc)
    # 找第一个 { 到最后一个 } 的区间再试
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start >= 0 and end > start:
        try:
            obj = json.loads(cleaned[start : end + 1])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError as exc:
            logger.debug("[Incubate] Suppressed: %s", exc)
    return None


# 短篇导语机械信号（与前端 incubationCheck 同口径）：只证明字面信号存在，
# 不给假分、不判定「冲突够不够强」；零冲突+零钩子才判疑似流水账拦截。
_SHORT_LEAD_BANNED = ("金手指", "系统", "签到", "连载", "百万字", "日更", "世界观", "境界突破", "苟道流", "无毒不慢热")
_SHORT_LEAD_CONFLICT = ("逼", "夺", "抢", "赶出", "离婚", "退婚", "背叛", "威胁", "打骂", "殴打", "打我", "骂我", "去死", "死后", "重病", "病危", "欠债", "欠钱", "曝光", "秘密", "弹幕", "净身出户", "断绝", "下跪", "报警", "证据", "录音", "遗物", "火葬场", "反杀", "清算", "滚出", "不许", "必须", "否则", "火灾", "逃命", "反咬", "算计", "陷害", "污蔑")
_SHORT_LEAD_HOOK = ("没想到", "直到", "原来", "竟然", "忽然", "突然", "却", "真相", "秘密", "证据", "录音", "账本", "遗物", "弹幕", "不要", "千万别", "最后", "消失", "尸体", "遗照", "求救", "敲门", "一模一样", "反杀", "清算", "当众", "婚礼", "协议", "藏了", "等了", "那一刻", "才明白", "才知道", "上辈子", "重生", "再睁眼", "惊醒", "浓烟")


def _short_lead_problems(text: str) -> List[str]:
    """短篇导语硬口径（合同 4.10：第一人称强冲突、现场困境、反转钩子前置）。

    机械层只查可核信号：字数/黑名单/第一人称 + 冲突与钩子信号是否双零。
    双零判疑似流水账拦截并明示补法；有信号不等于质量过关，不造假分。
    """
    t = str(text or "").strip()
    problems: List[str] = []
    if len(t) < 100 or len(t) > 300:
        problems.append(f"导语须 100~300 字（当前 {len(t)} 字）")
    banned = [w for w in _SHORT_LEAD_BANNED if w in t]
    if banned:
        problems.append("含长篇套话「" + "」「".join(banned) + "」")
    if t.count("我") < 2 or "我" not in t[:30]:
        problems.append("未用第一人称「我」（须出现至少 2 次且前 30 字内出现）")
    if t and not any(w in t for w in _SHORT_LEAD_CONFLICT) and not any(w in t for w in _SHORT_LEAD_HOOK):
        problems.append(
            "未检出强冲突与反转钩子信号（疑似流水账）：前三句须直给贴身压迫/退无可退的现场困境，"
            "末句卡在证据底牌或悬念反转上；机械检查只看字面信号，有信号也不等于冲突够强"
        )
    return problems


def _salvage_fields_json(text: str) -> Dict[str, str]:
    """抢救被截断/带说明前缀的 fields JSON：逐个抽已写完的 "key":"value"。

    实测模型输出「JSON 合法。直接输出结果：{...」且中途截断，整段解析失败后
    旧兜底把原文前 300 字塞进付费卡点格（JSON 污染需人工救火）。这里只救
    完整闭合的字符串值，截断的最后一格丢弃，宁缺毋污染。
    """
    if not text or "{" not in text:
        return {}
    out: Dict[str, str] = {}
    i = text.find("{")
    n = len(text)
    while i < n:
        while i < n and text[i] != '"':
            i += 1
        if i >= n:
            break
        j = i + 1
        while j < n:
            if text[j] == "\\":
                j += 2
                continue
            if text[j] == '"':
                break
            j += 1
        if j >= n:
            break
        try:
            key = json.loads(text[i:j + 1])
        except json.JSONDecodeError:
            break
        k = j + 1
        while k < n and text[k] in " \t\r\n":
            k += 1
        if k >= n or text[k] != ":":
            i = j + 1
            continue
        k += 1
        while k < n and text[k] in " \t\r\n":
            k += 1
        if k >= n or text[k] != '"':
            i = k
            continue
        m = k + 1
        closed = False
        while m < n:
            if text[m] == "\\":
                m += 2
                continue
            if text[m] == '"':
                closed = True
                break
            m += 1
        if not closed:
            break
        try:
            val = json.loads(text[k:m + 1])
        except json.JSONDecodeError:
            i = m + 1
            continue
        if isinstance(key, str) and isinstance(val, str) and val.strip():
            out[key] = val.strip()
        i = m + 1
    return out


def _looks_like_raw_json(text: str) -> bool:
    t = str(text or "")
    return "{" in t and bool(re.search(r'"[A-Za-z_][A-Za-z0-9_]*"\s*:', t))


def _clean_field_value(val: str) -> str:
    """剥字段值里的说明前缀/围栏；值本身是嵌套 JSON 时由调用方抢救合并。"""
    v = str(val or "").strip()
    v = re.sub(r"^```(?:json)?\s*", "", v)
    v = re.sub(r"\s*```$", "", v)
    v = re.sub(r"^(?:JSON\s*合法[。.]?\s*)?(?:直接输出结果|输出结果|结果如下|以下是[^：:]{0,12})[：:]\s*", "", v)
    return v.strip()


def _salvage_truncated_cards(text: str) -> List[Dict[str, Any]]:
    """V26.5: JSON 被输出 token 截断时的兜底抢救。

    按「"cards": [ ... 」定位数组起点，逐对花括号切出已完成的卡片对象；
    截断处之后的残卡自然丢弃。能救回几张是几张（≥3 张即可用）。
    """
    if not text or '"cards"' not in text:
        return []
    m = re.search(r'"cards"\s*:\s*\[', text)
    if not m:
        return []
    out: List[Dict[str, Any]] = []
    depth = 1  # 进入 '[' 后
    obj_start = None
    for i in range(m.end(), len(text)):
        ch = text[i]
        if ch == "{":
            if depth == 1:
                obj_start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 1 and obj_start is not None:
                frag = text[obj_start : i + 1]
                try:
                    card = json.loads(frag)
                    if isinstance(card, dict) and str(card.get("title") or "").strip():
                        out.append(card)
                except json.JSONDecodeError as exc:
                    logger.debug("[Incubate] Suppressed: %s", exc)
                obj_start = None
        elif ch == "]" and depth == 1:
            break
    return out


def _salvage_truncated_candidates(text: str) -> List[str]:
    """AI 助手输出的 JSON 被 token 上限切断时，把 "candidates": [ ... ] 里已写完的字符串救回来。

    截断只砍尾，前面的候选是完整的、可直接用的；整批扔掉等于让用户白等一次生成。
    """
    if not text or '"candidates"' not in text:
        return []
    m = re.search(r'"candidates"\s*:\s*\[', text)
    if not m:
        return []
    out: List[str] = []
    i = m.end()
    while i < len(text):
        while i < len(text) and text[i] in " \n\r\t,":
            i += 1
        if i >= len(text) or text[i] != '"':
            break
        j = i + 1
        closed = False
        while j < len(text):
            if text[j] == "\\":
                j += 2
                continue
            if text[j] == '"':
                closed = True
                break
            j += 1
        if not closed:
            break  # 最后一条被截断，丢弃
        try:
            item = json.loads(text[i : j + 1])
        except json.JSONDecodeError:
            break
        if str(item).strip():
            out.append(str(item).strip())
        i = j + 1
    return out


def _json_array_from_llm(text: str) -> Optional[List[Dict[str, Any]]]:
    """从 LLM 输出中提取 JSON 数组（容忍 markdown 围栏与前后缀文本）；非数组返回 None"""
    if not text:
        return None
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, list):
            return [x for x in obj if isinstance(x, dict)]
    except json.JSONDecodeError as exc:
        logger.debug("[Incubate] Suppressed: %s", exc)
    start, end = cleaned.find("["), cleaned.rfind("]")
    if start >= 0 and end > start:
        try:
            obj = json.loads(cleaned[start : end + 1])
            if isinstance(obj, list):
                return [x for x in obj if isinstance(x, dict)]
        except json.JSONDecodeError as exc:
            logger.debug("[Incubate] Suppressed: %s", exc)
    return None


def _stage_label(stage: str) -> str:
    labels = {
        "category": "分类与标签",
        "title": "书名",
        "intro": "作品简介",
        "world": "世界观",
        "gold_finger": "金手指",
        "characters": "核心人设",
        "outline": "主线大纲",
    }
    return labels.get(stage, stage)


def _fact_sheet(ctx: IncubateContext, stage: str) -> str:
    """已拍板事实表：用「禁令」措辞锁死人物/称谓/设定/走向，而不是当"参考资料"塞进去。

    为什么要单独一层：描述性的上下文，模型会"参考着写"；实测它会顺手改名、换称谓、另起人物、
    或者把世界观里的铁则当成可选建议。事实表把已确定的项变成**硬约束**，每次生成前重新声明一遍。
    只列"已经确定"的东西（blueprint + 各阶段 fields），当前阶段自身的草稿不进事实表
    —— 正在改的东西还没定，不能反过来约束自己。
    """
    bp = ctx.blueprint or {}
    rows: List[str] = []
    title = str(bp.get("title") or "").strip()
    if title and stage != "title":
        rows.append(f"书名：《{title}》")
    genre = str(bp.get("genre") or "").strip()
    if genre:
        rows.append(f"分类：{genre}")

    def _fields(name: str) -> dict:
        return (ctx.stage_contents.get(name) or {}).get("fields") or {}

    ch = _fields("characters")
    if stage != "characters" and ch:
        names: List[str] = []
        prot = str(ch.get("protagonist") or "").strip()
        if prot:
            names.append(f"主角：{prot[:400]}")
        for key, label in (("supporting", "核心配角"), ("rival", "核心对手/反派")):
            val = str(ch.get(key) or "").strip()
            if val:
                names.append(f"{label}：{val[:200]}")
        if names:
            rows.append("主要角色：" + "；".join(names))

    wd = _fields("world")
    for key, label in (("core_variable", "核心差异变量"), ("iron_rules", "世界观铁则")):
        val = str(wd.get(key) or "").strip()
        if stage != "world" and val:
            rows.append(f"{label}：{val[:600]}")

    ol = _fields("outline")
    if stage != "outline" and ol:
        picked = []
        for key, label in (("core_conflict", "核心冲突"), ("main_goal", "主要目标"),
                           ("payoff_rhythm", "爽点节奏"), ("foreshadow_ledger", "伏笔台账"),
                           ("toxicity_list", "毒性清单")):
            val = str(ol.get(key) or "").strip()
            if val:
                picked.append(f"{label}：{val[:300]}")
        if picked:
            rows.append("主线大纲（展开总纲/卷纲与写正文时以此为准）：" + "；".join(picked))

    if not rows:
        return ""
    rows.append(
        "一致性要求：后续所有产出（世界观、金手指、人设、大纲、正文）中的人物名、称谓、"
        "设定细节必须与本表完全一致；同一人物禁止改名、简写或另起称呼；"
        "不得另起人物、另设走向；与本表冲突的内容一律作废。"
    )
    return "<fact_sheet>\n" + "\n".join(rows) + "\n</fact_sheet>"


def _ctx_text(ctx: IncubateContext, stage: str) -> str:
    """把蓝图、既有阶段内容与 AI 生成/已确认内容转成上下文文本（供后续步骤参考，避免生成重复/矛盾）"""
    bp = ctx.blueprint or {}
    parts: List[str] = []
    # 事实表必须排在最前：模型对越靠前的指令服从度越高（放末尾实测会被后面的长文冲淡）。
    _sheet = _fact_sheet(ctx, stage)
    if _sheet:
        parts.append(_sheet)
    if bp.get("genre"):
        parts.append(f"分类与标签：{bp.get('genre')}")
    if bp.get("core_genres"):
        parts.append(f"流派：{', '.join(bp['core_genres'])}")
    if bp.get("key_tags"):
        parts.append(f"标签：{', '.join(bp['key_tags'])}")
    if bp.get("title"):
        parts.append(
            f"现有书名（这一轮要出更好的，不要照抄它的词）：{bp['title']}"
            if stage == "title" else f"书名：{bp['title']}"
        )
    if bp.get("intro") and stage not in ("intro", "title"):
        # 书名也不送旧简介：它是上一轮的成品，送进去模型就回炒它的词（实测「直播」「被恨」这么来的）
        # 重写简介时旧简介绝不进上下文：实测带着它连说"严禁照抄"都会逐字复读（两次输出完全相同）。
        # 上一版为什么被否，走 request.revise.directive 那条路，而不是把旧稿再端一遍。
        parts.append(f"简介：{bp['intro']}")
    # 书名阶段只要"卖点三件套"：整段世界观 12k 字会把模型压成回炒表层词
    TITLE_KEYS = {
        "world": ("core_variable", "iron_rules"),
        "gold_finger": ("mechanism", "external_form", "inner_core"),
        "characters": ("protagonist",),
        "outline": ("core_conflict",),
    }
    for s, label in [("world", "世界观"), ("gold_finger", "金手指"), ("characters", "核心人设"), ("outline", "主线大纲")]:
        if s == stage:
            continue  # 当前步骤的既有内容由前端决定是否携带
        fields = (ctx.stage_contents.get(s) or {}).get("fields") or {}
        if stage == "title":
            # 书名阶段仍以"卖点三件套"为主，但不再把其它字段**整段丢掉**：
            # 旧做法只留 TITLE_KEYS 里的键，导致"改书名时看不到别处写的金手指/伏笔"，
            # 用户觉得这一步和前面填的东西无关。现改为：优先键全量 + 其余键收短摘要（长篇长文世界认知除外）。
            keep = TITLE_KEYS.get(s, ())
            primary = {k: v for k, v in fields.items() if k in keep and v}
            rest = {k: str(v)[:120] for k, v in fields.items() if k not in keep and k != "cognition" and v}
            fields = {**primary, **rest}
        if fields:
            # 截断口径（T-061 断点④）：原来每字段 200 字、整段 600 字，世界观写 3000 字时
            # 生成下一步只看得到前 600 字 —— 产出的金手指/人设与刚写的世界观冲突。
            # 现放大到每字段 400、整段 1800，并对"定调类"关键字段不截断。
            no_cut = {"iron_rules", "core_variable", "protagonist", "mechanism"}
            joined = "；".join(
                f"{k}：{str(v) if k in no_cut else str(v)[:400]}"
                for k, v in fields.items() if v
            )
            if joined:
                parts.append(f"{label}：{joined[:1800]}")
    # AI 生成/已确认内容（流水线连续执行时 project 闭包不更新，前端经 latestRef 传入最新值）：
    # accepted = 用户已确认的最终内容（最高优先级）；generated = 前序步骤刚生成的 AI 草稿
    for s, label in [("world", "世界观"), ("gold_finger", "金手指"), ("characters", "核心人设"), ("outline", "主线大纲")]:
        if s == stage:
            continue
        ai = (ctx.ai_content.get(s) or {})
        accepted = (ai.get("accepted") or "").strip()
        generated = (ai.get("generated") or "").strip()
        if accepted:
            parts.append(f"{label}（已确认）：{accepted[:1500]}")
        elif generated:
            parts.append(f"{label}（AI 草稿）：{generated[:1500]}")
    # 书名/简介的 AI 生成内容（v2 顺序下它们先于世界观生成，后续阶段要能引用）
    for s, label in [("title", "书名"), ("intro", "简介")]:
        if s == stage:
            continue
        ai = (ctx.ai_content.get(s) or {})
        accepted = (ai.get("accepted") or "").strip()
        generated = (ai.get("generated") or "").strip()
        if accepted:
            parts.append(f"{label}（已确认）：{accepted[:500]}")
        elif generated:
            parts.append(f"{label}（AI 草稿）：{generated[:500]}")
    # ===== 其余阶段（创作来源 / 分类与标签 / 书名与简介）的已填内容也要进上下文 =====
    # 背景：上面的循环只覆盖 world / gold_finger / characters / outline 四个框架阶段，
    # 于是"写分类时看不到已定的世界观""改书名时看不到别处写的卖点"都发生过。
    # 这里按**阶段无关**的方式收一遍：谁填了就收谁，只跳过当前阶段（避免模型回炒自己的稿子）。
    # 因此上下文是双向的 —— 生成前序步骤时，后续步骤已填的内容同样在册。
    others: List[str] = []
    for s, label in [("source", "创作来源"), ("category", "分类与标签"),
                     ("title", "书名与简介"), ("complete", "孵化汇总")]:
        if s == stage:
            continue
        c = (ctx.stage_contents.get(s) or {})
        fields = c.get("fields") or {}
        draft = (c.get("draft") or c.get("text") or "").strip()
        if isinstance(fields, dict) and fields:
            _internal_field_keys = {"inspiration_refs", "diagnosis"}
            joined_other = "；".join(
                f"{k}：{str(v)[:400]}"
                for k, v in fields.items()
                if v and k not in _internal_field_keys
            )
            if joined_other:
                others.append(f"{label}：{joined_other[:1200]}")
        if draft:
            others.append(f"{label}：{draft[:1200]}")
    if others:
        parts.append("其他步骤已填写的内容（含前后各步，必须与之一致）：" + "；".join(others))

    if ctx.sources_text.strip():
        # V26.9: 维度选择与预算的唯一权威在前端 composeSourcesText（STAGE_INJECT_CEILING=24000），
        # 后端总闸对齐为 24000，避免前端按阶段配好的 24000 字情报在后端被腰斩。
        parts.append(f"创作来源资料：{ctx.sources_text[:24000]}")
    return "\n".join(parts) if parts else "（暂无既有内容，从零开始）"


def _fields_of(ctx: IncubateContext, stage: str) -> Dict[str, str]:
    return (ctx.stage_contents.get(stage) or {}).get("fields") or {}


# ---------- 各阶段生成 Prompt（已冻结生成约束） ----------

# 阶段前置依赖（v2 流水线顺序，2026-09-17 用户确认，与前端 STAGE_PREREQS 一致）：
# category → title → intro → world → gold_finger → characters → outline
# 书名与简介是合并 UI 阶段（数据层仍分 title/intro），依赖链上相邻。
PREREQ_STAGES: Dict[str, List[str]] = {
    "title": ["category"],
    "intro": ["title"],
    "world": ["title", "intro"],
    "gold_finger": ["world"],
    "characters": ["gold_finger"],
    "outline": ["characters"],
}

# 生成输出中的「元话术」标志：模型在抱怨上下文缺失而不是产出内容。
# 命中即判定本次生成无效（宁可不返回，也不让解释文字污染用户内容）。
_META_OUTPUT_MARKERS = ("未提供", "请提供", "由于您", "由于你", "无法生成", "请先完善", "请先补充", "待补充", "待提供")

# 英文思考旁白：模型偶尔不产出内容，而是产出"我要怎么处理这个需求"的分析笔记
# （实测两种：`Here's a thinking process: 1. **Analyze User Input:** …` 与
# `We need to output JSON with keys: cognition, …`）。中文元话守卫早就有，英文这一路一直是空的。
# 注：A/B 显示这种旁白**两侧都会出现**（不加规则段的 before 也出过一次），不是规则段引起的。
_META_OUTPUT_MARKERS_EN = (
    "here's a thinking", "here is a thinking", "let me think", "let's break down",
    "analyze user input", "we need to output", "i will now", "as an ai",
    "i cannot", "i can't", "step by step",
)


def _is_meta_output(text: Any) -> bool:
    """这段文字是在「谈产出」而不是「产出」吗？中文元话术 + 英文思考旁白一并判"""
    t = str(text or "")
    if not t.strip():
        return False
    if any(m in t for m in _META_OUTPUT_MARKERS):
        return True
    return any(m in t[:400].lower() for m in _META_OUTPUT_MARKERS_EN)


def _stage_has_content(ctx: IncubateContext, stage: str) -> bool:
    """前置阶段是否已有内容：AI 生成(含未采纳 generated) / draft / fields / 已确认 / 蓝图字段任一非空

    AI generated 也算：全自动流水线连续执行时不做「采纳」，若只认蓝图/fields，
    第 2 步起就会被门禁拦死（generated 本身会经 _ctx_text 传给后续步骤，作前置是合理的）。
    """
    ai = (ctx.ai_content.get(stage) or {})
    if str(ai.get("accepted") or "").strip() or str(ai.get("generated") or "").strip():
        return True
    if stage == "category":
        bp = ctx.blueprint or {}
        if bp.get("story_length") == "short":
            # 短篇不分男女频：只要求题材，频道为空不是缺前置
            return bool(str(bp.get("category") or "").strip())
        return bool(str(bp.get("channel") or "").strip() and str(bp.get("category") or "").strip())
    sc = ctx.stage_contents.get(stage) or {}
    if str(sc.get("draft") or "").strip():
        return True
    fields = sc.get("fields") or {}
    if isinstance(fields, dict) and any(str(v).strip() for v in fields.values() if isinstance(v, str)):
        return True
    # 书名/简介的正式内容在蓝图上
    bp = ctx.blueprint or {}
    if stage == "intro" and bp.get("story_length") == "short":
        return bool(str(bp.get("lead") or bp.get("intro") or "").strip())
    return bool(str(bp.get(stage) or "").strip()) if stage in ("title", "intro") else False


def _missing_prereqs(ctx: IncubateContext, stage: str) -> List[str]:
    """返回未满足的前置阶段中文名列表（空列表 = 可生成）"""
    is_short = (ctx.blueprint or {}).get("story_length") == "short"
    missing: List[str] = []
    for pre in PREREQ_STAGES.get(stage, []):
        if is_short and pre in ("world", "gold_finger"):
            continue
        if not _stage_has_content(ctx, pre):
            missing.append(_stage_label(pre))
    return missing


def _short_story_directive(ctx: IncubateContext, stage: str) -> str:
    """短篇/中短篇孵化模式的专属阶段约束（对齐知乎盐选/番茄短篇真实爆款格式）。"""
    bp = ctx.blueprint or {}
    if bp.get("story_length") != "short":
        return ""
    sec_cnt = int(bp.get("short_section_count") or 0)
    target_w = int(bp.get("short_target_words") or 0)
    tier_map = {
        "under_1w": f"1万字内（快节奏高反转超短篇，约 {sec_cnt or 8} 节 × {round((target_w or 8000) / max(1, sec_cnt or 8))} 字）",
        "1w_3w": f"1~3万字（知乎盐选/番茄主流黄金短篇，约 {sec_cnt or 8} 节 × {round((target_w or 12000) / max(1, sec_cnt or 8))} 字）",
        "3w_8w": f"3~8万字（中短篇多反转结构，约 {sec_cnt or 16} 节 × {round((target_w or 30000) / max(1, sec_cnt or 16))} 字）",
    }
    tier_desc = tier_map.get(str(bp.get("word_count_tier") or "1w_3w"), tier_map["1w_3w"])
    stage_focus = {
        "category": "严禁推荐长篇网文流派/标签（禁止系统流、苟道流、凡人流、金手指、扮猪吃虎等）。请严格推荐短篇专属流派（如弹幕剧透文、第一人称虐恋、追妻火葬场、极品亲戚反杀、重生不拦放任、悬疑拼图、规则怪谈、发疯文学等）与短篇标签。",
        "title": "【最高优先级覆盖长篇 15 字规则】短篇标题上限为 25 字（强烈推荐 16~25 字），请按知乎盐选/番茄短篇爆款公式直给「人物关系 + 核心事件 + 情绪结果」（如《我死后，前夫在我的遗物里疯了》《全家逼我认错时，弹幕先哭了》），鼓励第一人称「我」，杜绝抽象文艺谜语标题。",
        "intro": (
            "【最高优先级覆盖长篇 500 字简介规则】这不是长篇作品简介！请按【三段导语公式】写 150~280 字的「短篇开篇导语」（将直接作为短篇开头引子）：\n"
            "1. 第一段（强钩子）：用一个违背常识的异常局面或突发事故直接开场，不写天气/梦境/身世背景；\n"
            "2. 第二段（核心冲突）：立刻点明主角被谁压迫（贴身关系如亲人/伴侣/闺蜜/上司）、为什么退无可退、退了会失去什么；\n"
            "3. 第三段（人设亮点）：写主角主动、锋利、带记忆点的反常动作或底牌端倪（绝不写「她很坚强」这类空标签），最后一句死卡在强悬念/反杀动作上；\n"
            "排版必须竖屏短句高频换行（每段不超 3 行、两行一行交替），使用第一人称「我」与中文引号“”。"
        ),
        "characters": (
            "短篇人物必须极度精简（仅聚焦 2~4 个贴身强关系人物：主角 + 核心压迫者 + 1~2 名关键证人/盟友），不写长篇多线成长弧。"
            "重点写清：① 主角的身份落差、真实欲望与不可逆底线；② 反派的具体利益诉求、恐惧软肋与体面需求（严禁写成只会咆哮的纸片人）；"
            "③ 决定中后段大反转的前置物证/信息差（账本、录音、遗物、监控、弹幕漏洞等）。"
        ),
        "outline": (
            f"严禁按长篇卷/章结构写大纲！请严格按纯数字节号（1、2、3…，共 {sec_cnt or 8} 节）规划现代高密度反转短篇骨架（适配目标体量「{tier_desc}」）：\n"
            "- **拒绝过时的前 4000 字纯憋屈铺垫**，按现代 2026 爆款高密度节拍推进：事故开场（第 1 节前 100 字直入冲突）→ 第一次反击（第 1~2 节即亮底线给即时爽感）→ 关系加压 → 第一反转（揭开首张底牌或颠覆前文认知）→ 布局反杀（靠具体物证/证据链/盟友）→ 公开对峙（搬到众人面前让反派无法私了）→ 最大反转与彻底清算 → 短场景余味收束（不讲大道理）；\n"
            "- 每节必须明确写出：核心事件、情绪价值（爽/虐/悬/笑）、前置伏笔或物证、节尾钩子，保证每个大反转前文均有铺垫。"
        ),
    }.get(stage, "请严格按短篇快节奏、强情绪、高反转密度构思，避免长篇注水。")
    return f"【短篇创作模式硬约束（优先级高于上方长篇规则）】\n- 目标篇幅：{tier_desc}\n- 本阶段要求：{stage_focus}"


class _RegistryStagePrompts(dict):
    """STAGE_PROMPTS：dict 语义原样（键集合 = 内置默认 Prompt 的阶段），读取时经 Prompt Registry——
    config/prompts/incubate_stage_{key}.md 存在即覆盖（版本化发布即生效，mtime 缓存）。

    - `in` / 键集合 / 迭代仍看内置默认：文件只是覆盖通道，不会新增阶段键；
    - dict.get 不走 __getitem__（C 实现直读存储），必须一并覆写，否则 .get() 拿到的
      是未过 Registry 的裸默认——generate_stage 恰好走 .get()，漏了就白接。
    """

    _STAGE_JSON_SHELL = {
        "title": "\n\n【后台孵化流水线输出壳】请严格只输出 JSON 数组，不要输出任何额外解释文字。",
        "intro": "\n\n【后台孵化流水线输出壳】请严格只输出 JSON 对象，不要输出任何额外解释文字。",
    }

    def __getitem__(self, key: str) -> str:
        default = dict.__getitem__(self, key)
        prompt = get_prompt(f"incubate_stage_{key}", default)
        shell = self._STAGE_JSON_SHELL.get(key)
        if shell and "【后台孵化流水线输出壳】" not in prompt:
            return prompt + shell
        return prompt

    def get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        if key in self:
            return self[key]
        return default


STAGE_PROMPTS: Dict[str, str] = _RegistryStagePrompts({
    "category": """你是网文爆款选题策划主编。请基于当前频道、分类、创作来源与作者偏好，一次给出 **3 套彻底差异化** 的【流派与标签搭配方案】。
硬性要求：
1. **严格紧扣当前分类**：所有流派与标签必须贴合当前分类（如科幻末世严禁出现退婚逆袭、商战博弈、宫斗宅斗等跑偏标签；若已指定分类/频道必须沿用）。
2. **严禁内部逻辑打架**：同一套方案内严禁出现互斥标签（如「穿越/穿书/重生」最多选 1 个；「无女主/单女主/多女主」最多选 1 个；「暗黑/虐文」不与「甜宠/治愈」混用）。
3. **3 套方案走不同策略且互相去重**：
   - 方案 1（`爆款稳妥`）：当下市场验证度最高的稳健爆款搭配；
   - 方案 2（`反差混搭`）：熟悉外壳叠加反差机制/人设，记忆点强；
   - 方案 3（`冷门黑马`）：切入细分赛道与新颖卖点，避开内卷红海。
   3 套方案之间尽量不要重复流派与标签，少用「爽文/金手指/系统」这类万金油空词，优先给具体细分真卖点（如囤物资、公路求生、词条合成、规则怪谈、机械飞升、信息差打脸等）。
4. 每套方案给 **3~4 个核心流派** + **5~6 个关键标签** + **一句话故事方向 pitch（30~55字，大白话说清主角靠什么在当前分类里打出核心爽点）**。
5. **结合已选书籍与选题方向**：上下文若带「推荐依据」（作者在百书熔炼选的参考书、拆书基因、AI 自由发散定的选题方向），流派与标签必须能追溯到这些依据，不要只按分类泛推；每套方案加 "basis" 数组逐项写清「流派/标签名 ← 《参考书名》或选题方向的什么基因」，追溯不到的写「分类通用」。没带依据时 basis 逐项写「分类通用」，严禁编造参考书来源。
只输出严格 JSON（不要 markdown 代码块或额外解释）：
{"channel":"男频","category":"科幻末世","genres":["灾变流","进化流","避难所流"],"tags":["囤物资","基因进化","公路求生","末世","智斗"],"schemes":[{"strategy":"爆款稳妥","pitch":"...","genres":["...","...","...","..."],"tags":["...","...","...","...","...","..."],"basis":["流派名 ← 《参考书名》的什么基因","标签名 ← 分类通用"]},{"strategy":"反差混搭","pitch":"...","genres":["..."],"tags":["..."]},{"strategy":"冷门黑马","pitch":"...","genres":["..."],"tags":["..."]}]}""",
    "title": """你是番茄小说爆款书名专家。请基于作品定位生成 12 个差异化书名候选（输出 JSON 数组，不要其他文字）。
12 条要抓 12 个不同卖点或不同切入物件。

【番茄八股硬性配额（来自书名课程「小白无脑爽文八股文」，先满足配额再谈差异化）】
核心逻辑四条：身份标签化（主角身份明确且自带反差：战神/赘婿/神豪级）、结果前置（3 秒告诉读者主角能拿到什么：
开局满级/无敌/赚翻/打脸/成首富）、情绪暴力（夸张词放大爽感：杀疯了/碾压全场/全网震惊/血洗/横扫）、
算法适配（织入平台热搜词：开局/签到/重生/满级/全民/全网）。
五大公式（12 条中 ≥6 条必须命中其一）：
  1. 身份+结果（最常用）：[自带反差的身份] + [逆袭结果]
  2. 数字+夸张结果：[数字] + [极端爽感]
  3. 动作+情绪词：[暴力动词] + [情绪放大词]
  4. 热点词组合：[符号/数字] + [平台热搜词]
  5. 平台特供：[平台热搜词] + [无脑爽点]
配额细则：≥3 条含情绪暴力词（按题材转译成该世界的说法）；≥4 条结果前置；
反差冷幽默流（B/D 公式）合计最多 4 条——反差是佐料不是主菜，番茄读者要的是直给爽感。
**配额只能用本分类有先例的词凑**：热点词/公式词以下方注入的「主流动作词」那条为准，
「零先例套路词」那一栏里列出的词（每个分类不同，以那一栏为准）写进去直接判不过，不许拿它们凑配额条数。
噱头组装法：先把本书最大噱头总结成 5 个字，再加环境/身份，制造反差。

四条命名公式（**只给结构式**：示例书名会被换皮抄走，撞梗池只比得上榜上书名、比不了提示词里的例子，
所以这里一个成品书名都不放）：
  A 直球流 = [题材背景] + [主角靠什么动作拿到什么收益]
  B 反差流 = [别人怎样/社会要求怎样] + [我反着来，还赢了]
  C 数据流 = [机制名词] + [一个不可能的数字或倍数]
  D 日常×宏大 = [一件小到不能再小的日常动作或物件] + [一个大得离谱的结果]
字数预算（15 字是硬上限，实测模型会写成 16-20 字被砍成半句话，所以预算拆到每一段）：
- **每段具体写几个字，照下方注入的「长度」那条算**：两段相加必须落进本分类长度带，
  低于带子下限的书名在验收时直接丢一项分（实测一批 12 条里 8 条栽在这一项上）；
- 用冒号分段时：冒号前只放 2-4 字题材词（高武/末世/江城武考这种），冒号后按下方注入的本分类长度预算写满，
  只放**一个动作或一个物件**，不写成完整句子（不写"我怎样怎样"整句，改成"我靠 X 活着""X 比 Y 值钱"这种短语）；
- 不用冒号时：前段点处境、后段给结果，两段相加同样照长度带写满，不许停在带子下限以下；
- **输出前逐条数字数**（汉字、数字、标点都算 1）：超 15 字必须自己删修饰语删到 15 字以内，
  宁可少一个信息点，也不许留着被系统截断成读不通的半句话。
先杀第一个想法（文件「反套路协议」：第一个最符合套路的创意是"陈腐原型"，只能当反面教材）：
- 先在第 1 个对象里交出一个"最老套、最像 AI 会起的"书名，放进 "cliche" 字段（它不会被采纳，只当靶子）；
- 剩下 12 条必须各用至少一种重构法把它推翻：元素替换 / 跨界嫁接 / 视角颠覆 / 尺度变换，
  并且不许出现"cliche 换个词"的结果（那还是第一个想法）；
- **注意：反套路杀的是「同质化」，不是杀「爽感」**——八股配额里的直给爽名（开局满级/十日赚够百亿）
  与陈腐原型的区别在于具体物件和数字，不在于是不是直给；把爽感也反掉就是自废武功。
写法要求：
- 不许用出戏的 IT/游戏词（解析、面板、属性点、经验值、缓存、加载、删除键、服务器、权限、算法、数据流、Bug）：
  修仙/玄幻/高武/历史题材里必须转译成本世界的法则说法（如 因果抹除、大道缺口、天机推演、功德、命数）；
- 书名卖的是下方"情绪内核"那句**情绪/处境**，不是机制说明书（"XX 协议/XX 标签/XX 血滴"这种是描述机制，不算钩子）；
- 优先用「题材：卖点」冒号分段（本分类真实占比见下方注入），其次逗号分段；
- 尾巴写「还没解决的事」（被人误会、被追着跑、系统出故障、身份藏不住），
  不写「境界/地位」自我评价（登顶、无敌、最强、成神、称王、逆袭、杀穿这类）；
- 12 条要覆盖 A/B/C/D 四种手法（每种至少 2 条），别 12 条全用同一个句式；
- **先填 sell 再填 title**：sell 是一句口语化大白话（20 字以内，像跟朋友推荐这书时说的"它到底爽在哪"），
  title 必须能落回 sell 里那个具体物件或动作，不许各写各的。
输出格式（严格 JSON 数组，无其他文字）：
[{"cliche": "第一个最套路的书名（靶子，不会被采纳）", "sell": "一句话卖点（20 字以内，口语大白话）", "title": "书名", "formula": "所用公式（A 直球流 / B 反差流 / C 数据流 / D 日常×宏大 四选一）", "hook": "一句话说明这个书名的钩子", "image": "书名里最具体的那个意象词，2-6 字，必须原样出现在书名里"}]

硬性要求：
- 每个书名最多 15 字（15 字是上限不是目标，主流长度照下方注入的本分类真实分位写，越具体越有画面感越好）；
- 卖点前置：必须包含或强烈暗示至少一个核心卖点，别写成只有你自己懂的暗号；
- 至少含 1 个具体名词或数字（具体性制造真实感，忌抽象形容词；榜上的落点是人皇幡、旱地拔葱、糯米、带蓝玉要饭这种一眼看得见的东西）；
- 禁止小众梗与黑话：圈内才懂的拼音缩写、英文缩写、术语一律不用（全榜 2220 本书名里带英文的只占 1.9%）；
- 禁止把讲给编辑听的元词汇写进书名：爽点、伏笔、人设、剧情、大纲、金手指在榜上书名里几乎不出现；
- **12 条不许是同一句话换词**：只换个同义词的两条会被判成"同质"（相似度 ≥0.38 直接判废），
  等于只给了你一个方案；宁可让某几条平平，也不要 12 条互相像；
- **不许把下方榜上真实书名换两三个字复读**：撞梗与同质用同一把尺子判，超线的那条不进推荐；
- image 必须是书名里真有的、能一眼看见的东西（物件/生物/职业/地点/数字），系统会核验它在不在书名里；
  「无敌/天命/众生/巅峰」这类抽象词不算意象；
- 题材热词要织进钩子里（推荐按字面匹配）；**要不要用「分类名：」当前缀，照下方本分类的真实比例定**——
  有的分类 0 例（写了就是废形），有的分类七成在榜书名都这么写（不写反而不合群），别按印象拍；
- 禁止：文艺抽象词、纯设定名词堆砌、空泛俩字书名（如 仙途/凡人）、流派名词罗列凑数；
- **书名里不许出现「时光」「岁月」「命运」这三个词**（检测逐条判，命中直接不给推荐）：
  全榜 2220 条在榜书名里「时光」0 条、「岁月」0 条、「命运」1 条——它们是写给作者自己看的情绪词，不是卖点。
请结合已有分类、流派、标签与创作来源素材生成（此时尚无世界观/金手指正文，从定位与素材反推卖点）。只输出 JSON 数组。""",
    "intro": """你是番茄小说爆款简介专家。请基于书名与作品定位生成 1 份简介（输出 JSON 对象，不要其他文字）。

【爽感直给总纲（书名课程「越白越好，越骚越有人看」）】
- 简介是产品的第二广告位，唯一任务=再次强化书名承诺的卖点，把好奇心转成点击确定性；
- 爽点描写必须结果前置、粗暴直给（百倍返还/横推全场/三天登顶），禁止绕机制讲原理；
- 简介不是设定文档：规则/禁令/系统条款最多出现 3 条（规则清单流也只是「用离谱禁令反推主角破坏力」，
  写 4 条以上规则堆砌就是设定说明书，直接废品）；
- 情绪暴力词按书名同标准直给（杀疯了/碾压/全网震惊的题材内转译），全文至少出现 1 处直给爽感结果。

四段式结构（按顺序写；禁止正文式描写与文学化抒情）：
① 起点定格：1-2 句交代主角开局身份 + 核心困境或致命危机，先建立代入感；
② 钩子投喂：立刻抛出核心转折点——金手指出现或改变命运的机遇，制造期待感；
③ 主线预演：用具体、直观甚至粗暴的案例或系统提示音，演一遍主角怎么靠金手指解决问题拿到爽感（这是简介的核心）；
④ 结局展望：一句话给出值得期待的未来承诺。
第三段可选一种榜上真在用的写法（照下方注入的本分类样例选，别硬凑）：
对话采访流（借他人之口装无形之逼）、规则清单流（一串离谱禁令反推主角破坏力）、
场景切片流（零铺垫直接切矛盾爆发点）、公文反馈流（主角上供→系统/国家机器万倍回馈）。
输出格式（严格 JSON 对象，无其他文字）：
{"text": "简介正文", "self_check": {"前50字含核心冲突": "是/否+依据", "字数": "实际字数", "踩雷区": ["无"]}}

硬性要求：
- 字数照下方「本分类在榜实测形状」给的 P25-P75 写（前 50 字必须抛出核心冲突，折叠线下也要先看到钩子）；
- 语言纯净度铁律（检测逐条判，命中直接不给推荐）：
  ① 去说明化——禁止「故事讲述了」「本书讲述」「小说讲述」「本书主角」这类上帝视角解释，简介必须就是故事本身；
  ② 禁止把编辑话术写进正文——爽点、伏笔、大纲、卡文、毒点、钩子、期待感、铺垫、支线、剧情走向
     都是写给编辑看的词，榜上 2171 条简介正文里最高只有 0.18% 出现；
  ③ 正文不许漏英文词——只有本榜真用过的英文词（galgame、debuff 这类）才算正常，
     把模型思考里的英文单词漏进中文句子（如「书架自动 rearranged」）就是废品；
  ④ 禁止虚构荣誉与状态声明——「已完结老书保证」「新书榜前三」「实体书已出版」「百万读者追更」
     这类无法证实的荣誉/榜单/完结/销量声明一律禁止（这是欺骗读者，不是营销）；
  ⑤ 去游戏化——正文不许出现「收割」「刷怪」这种打怪术语（本分类在榜书名与简介零先例才判，
     有先例的分类放行）。**注意：不许改用「歼灭/清除/镇压/抹除」来顶替**，
     那四个词在全榜简介里也只有 0.0%-1.1%，换过去还是出戏——要写这个世界里的人自己怎么说这件事。
- 结尾钩子不点破，但**别用空洞疑问句收尾**：「她该何去何从？」「是 A 还是 B？」这类不带信息的提问是官方点名的反面写法；要用两难就把筹码写进句子（签了七天丧命，不签明天断医药费）；
- 复用书名与定位中的题材关键词（算法打标签 + 读者预期一致性）；书名承诺的那个玩法必须在第三段真的演一遍——
  书名、简介、开篇是同一句承诺，读者点进来对不上就走；
- 首行给【标签串】：写完标签再换行进正文。**要不要用【a】+【b】+ 这种加号串，照下方本分类真实样例定**
  （全榜只有 3.2% 用加号串，多数是直接一行【无系统】【单女主】或一整串【a+b+c】）；
  **标签用词照下方「本分类在榜实测形状」给的本分类真实样例写**——
  排雷话术是分频道、分分类的，跨分类抄例子会让算法打不上本分类标签，读者也看不到本分类的爽点契约；
- 「本书又名：」「注：」这类反向营销全榜只有 2.1%，只有反套路、乐子文才可考虑，正剧用了就是误导读者；
- 结尾前给一句读者承诺（写不写、用哪种话术，同样按下方的实际占比与本分类真实样例定）；
- 五雷区逐条禁绝：①文艺病——堆辞藻无重点，砍掉形容词，每句留 1 个核心动作；②流水账——剧透全文，重大悬念绝不进简介；③自嗨式——「本书绝非无脑爽文」类宣言；④文不对题——写进简介的卖点必须是定位里真有的；⑤过于详细——只写开局承诺，不写中后期走向。
请结合已有分类、流派、标签、书名与创作来源素材生成（此时尚无世界观/金手指/人设/大纲正文，基于书名与定位合理演绎）。只输出 JSON 对象。""",
    "world": """你是世界观架构师。请按九项结构生成【世界观】（保持与既有内容一致，不要自相矛盾）。
输出 JSON，键必须严格为以下 9 个（每个值 50-150 字）：
- cognition：世界认知核心（这个世界的人如何理解现实，核心命题/价值判断）
- core_variable：核心差异变量（成熟模板 + 一个反常识变量 + 推演链条）
- iron_rules：世界观铁则（至少 3 条，每条一行，如"灵气总量守恒"）
- three_layers：三层世界设定（核心层：开书必需 / 扩展层：随剧情生长 / 留白层：保持未知）
- rule_story_binding：世界规则与剧情绑定（每条规则制造什么冲突与机会）
- protagonist_binding：世界与主角绑定（规则如何成为主角困境与优势来源）
- society_life：社会运行与生活落地（规则如何重塑普通人的生活）
- evolution_blank：世界观演化与留白（当前留白区域）
- self_check：世界观自检（对照五大死局自查结论）
只输出 JSON 对象，不要输出其他文字。""",
    "gold_finger": """你是金手指设计专家。请生成【金手指】设计（与世界观、人设一致）。
输出 JSON，键必须严格为以下 4 个：
- external_form：外在形式（系统/血脉/道具/体质…）
- mechanism：运作机制（如何触发、如何成长、限制条件）
- inner_core：内核（金手指成立的底层逻辑/信息差来源）
- protagonist_fit：与主角适配（为什么只有主角能用、与主角目标/性格的绑定）
只输出 JSON 对象，不要输出其他文字。""",
    "characters": """你是人物设计专家。请生成【核心人设】（与世界观、金手指一致）。
输出 JSON，键必须严格为以下 2 个：
- protagonist：主角设定（身份/起点/核心性格/核心目标，50-150 字）
- growth_path：成长弧（从什么状态走向什么状态，性格与实力的双重成长线）
只输出 JSON 对象，不要输出其他文字。""",
    "outline": """你是剧情架构师。请生成【主线大纲】（与世界观、金手指、人设一致）。
输出 JSON，键必须严格为以下 5 个：
- starting_point：开篇起点（主角开局处境与第一个冲突）
- core_conflict：核心冲突（贯穿全书的根本矛盾）
- main_goal：主要目标（主角要达成什么）
- development_stages：发展阶段（开局→发展→高潮→结局 的 3-5 个阶段）
- final_direction：最终方向（结局走向与主题落点）
只输出 JSON 对象，不要输出其他文字。""",
})


# ---------- 来源使用纪律（V28.1）----------
# 为什么要有这一段：《末日供应商：我卖方案给全小区》实测——素材只有 5 张扫榜卡
# （零拆书），模型拿到的对标信息就是 5 行榜单书名 + 简介，于是把「小区 × 方案 × 供应商」
# 当作设定依据复述成世界观；成品抽象词 21.28/千字（真人语料 p99 的 5.4 倍）、
# 陈词滥调 25 处（p99 的 18 倍）、书名与对标书《末日生存方案供应商》Dice 0.400。
# 各阶段 Prompt 冻结的是"产出什么结构"，对"来源能用来做什么"零约束，所以补在这一层
# （压尾——长上下文中间段最容易被读丢）。

# 禁句清单直接从守卫判据生成：提示词里禁的与事后扣分的必须是同一批，
# 否则会出现「提示词没禁、检测却判不合格」的坑（新手看不到任何前因）。
BANNED_CLICHE_LINES: tuple = tuple(
    f"{label} → {CLICHE_FIX_HINTS.get(label, '换成可观察的人物、动作、物件或数字')}"
    for _pattern, label in CLICHE_PATTERNS
)

SOURCE_USAGE_RULES = (
    "【来源使用纪律】\n"
    "- 上下文里的对标材料分两种：标「拆书情报」的是机制级分析，可学其结构与节奏；"
    "标「仅标题参考」的只进了榜单书名与简介，没有机制分析——"
    "不得把它们的名词、人物、专有设定当作本书设定依据复述（连世界观都算盲写），"
    "只可参考其卖点说法与题材热词。\n"
    "- 学结构不学表层：换皮照搬（撞梗）的判定是场景、金手指、主角身份三项中有两项以上"
    "与同一本对标书重合。对标书是邻居不是模板，本书必须写出它们都没有的一个具体差异点。\n"
    "- 抽象评价句不算设定：每条设定都要落到可观察的人物、动作、物件或数字"
    "（「灵气总量守恒」不如「每月交不出 30 斤灵米就得腾出一个劳动力名额」）。\n"
    "- 禁句（实测负例，命中即判陈词滥调，必须按箭头改写）：\n"
    + "\n".join(f"  · {line}" for line in BANNED_CLICHE_LINES)
)

# 压尾重申输出格式：末位是模型读得最牢的位置。实测把 800 字规则段放这里会让
# 模型改成"边分析边说"——合规 JSON 从 9/10 掉到 3/11，质量没有可测提升。
# 因此进提示词的只有下面这条短句，且放在开头；完整的「来源使用纪律 + 禁句清单」
# （SOURCE_USAGE_RULES / BANNED_CLICHE_LINES）留给界面与文档给人看。
SOURCE_RULES_FOR_MODEL = (
    "【素材使用红线】标「仅标题参考」的对标书只有榜单书名与简介、没有机制分析："
    "不得把它们的名词/人物/专有设定当作本书设定依据复述；场景、金手指、主角身份"
    "三项中有两项以上与同一本重合即算撞梗，本书要写出一个它们都没有的具体差异点；"
    "每条设定落到可观察的人物、动作、物件或数字。"
)

_OUTPUT_FORMAT_REMINDER = "只输出规定的 JSON 对象：第一个字符必须是 {，不要输出分析、思考过程、键名清单或任何说明文字。"

# 简介正文的候选键：提示词要求 text，但实测模型会换成 summary/intro/简介。
# 只认 text 的后果是把整段裸 JSON 当简介铺进预览（2026-09-25 实测 {"summary": ""} 14 字符）。
_INTRO_TEXT_KEYS = ("text", "intro", "summary", "简介", "作品简介")
# 短到这个数就不可能是「能用的简介」，直接报错而不是让用户采纳（榜上简介普遍 100 字起）
_INTRO_MIN_CHARS = 40

# ---------- 单格（单维度）生成 ----------

# 只有「分区字段型」阶段有格子可补；书名/简介/分类是整块内容，不适用
FIELD_STAGES: tuple = ("world", "gold_finger", "characters", "outline")
FIELD_MIN_CHARS = 15
FIELD_MAX_CHARS = 500
# 单格形状不过时自动重写的次数上限（含首版）。
# 为什么不是用户拍定的 5 轮：aiClient 超时 300s，而单格一次实测 40s~4.5min（agnes 429 回退
# nvidia 120s×2），2 轮已贴近上限；剩下的轮次交给前端「再补一次」按钮，用户看得见进度。
FIELD_SHAPE_MAX_ROUNDS = 5


def _strip_field_echo(text: str, label: str) -> str:
    """剥掉模型把维度名/序号当正文回显的前缀（「限制：…」「6. 限制 —— …」）与代码围栏。"""
    t = re.sub(r"^```(?:\w+)?\s*", "", (text or "").strip())
    t = re.sub(r"\s*```$", "", t).strip()
    t = t.strip("“”\"『」』 \n")
    lab = re.escape(label)
    for _ in range(2):
        before = t
        t = re.sub(
            rf"^\s*(?:第?\s*\d+\s*[.、,，:：\-—]*\s*)?{lab}\s*(?:这一项|这一格|维度|是指)?\s*[:：\-—、]\s*",
            "", t,
        ).strip()
        t = re.sub(rf"^\s*[【\[]{lab}[】\]]\s*[:：]?\s*", "", t).strip()
        if before == t:
            break
    return t


def _field_prompt(
    stage: str, target: FieldTarget, ctx: IncubateContext, directive: str = ""
) -> str:
    label = (target.label or "").strip() or target.key.strip()
    is_short = (ctx.blueprint or {}).get("story_length") == "short"
    short_dir = _short_story_directive(ctx, stage) if is_short else ""
    bits: List[str] = [SOURCE_RULES_FOR_MODEL, ""]
    if short_dir:
        bits.append(short_dir)
        bits.append("")
    bits.append(
        f"你是中文网文策划。请只为这部作品补写「{_stage_label(stage)}」模块中的「{label}」这一项，不要动其它维度。"
    )
    if (target.hint or "").strip():
        bits.append(f"这一项要回答什么：{target.hint.strip()}")
    if (target.placeholder or "").strip():
        bits.append(f"落笔方向：{target.placeholder.strip()}")
    cadence_rule = (
        "- 刻度用短篇纯数字分节与具体事件表达（如第 1 节承接导语、每 2~3 节一次反转、中段付费卡点），禁止写长篇卷/章体系；\n"
        if is_short
        else "- 刻度用代价与后果表达（第几章、每几章一次、违反则失去什么），不许用 +9999、百分之五十这类游戏数值冒充精确；\n"
    )
    bits.append(
        "硬性要求：\n"
        f"- 只输出「{label}」这一项：不要 JSON、不要键名/标题/序号，也不要输出其它维度或任何解释；\n"
        f"- 40-{FIELD_MAX_CHARS} 字，必须落到可观察的人物、动作、物件或数字，"
        "「有完善的限制体系」这类通用套话一律不要；\n"
        "- 与下面「已确定的内容」保持一致，不得自相矛盾，也不要复述它们。\n"
        # 这四条与 field_shape 的 AI 味判定同源：检测扣分的，提示词必须先禁掉，
        # 否则就是"我们教它这么写、再判它这么写不合格"
        "- 不许把提示词里的小标题抄进正文（如「推演A：」「核心变量：」「落点观察：」「具体表现为：」）；\n"
        "- 不许与「已确定的内容」里任何一句逐字重复，需要引用就换成新信息或指明因果；\n"
        + cadence_rule
        + "- 少用引号造概念：一段里「」或“”包起来的词不超过 3 个，能直接写进句子就别加引号。\n"
    )
    if directive.strip():
        # 下一轮：只补缺的那几件。以前这里在**一个请求里**自动重打最多 5 次模型，
        # 实测 agnes 429 后落到 nvidia 一档要 100s 上下 → 必超前端 300s，还停不下来。
        # 现在轮次归调用方驱动，处方由后端用同一套判据现算（不信前端回传的缺项）。
        bits.append(f"上一版正文在下面，它没通过形状检查。{directive.strip()}\n")
        bits.append(f"上一版正文：\n{(target.current or '').strip()[:FIELD_MAX_CHARS]}\n")
    elif (target.current or "").strip():
        bits.append(
            f"这一格现有的草稿（可以推翻重写，但不要照抄一遍）：\n{target.current.strip()[:FIELD_MAX_CHARS]}\n"
        )
    if (target.siblings or "").strip():
        bits.append(f"同模块已确定的其它维度：\n{target.siblings.strip()[:2000]}\n")
    bits.append(f"当前作品上下文：\n{_ctx_text(ctx, stage)}\n")
    bits.append(f"直接输出这一项（{label}）的正文。")
    return "\n".join(bits)


async def _generate_one_field(request: GenerateStageRequest) -> Dict[str, Any]:
    """只生成一个维度的正文：补一空格子不必重跑整阶段（实测重跑一次 3 分钟、一次 6.5 分钟）"""
    stage = request.stage
    target = request.target_field
    if stage not in FIELD_STAGES:
        raise HTTPException(
            status_code=400,
            detail=f"「{_stage_label(stage)}」没有分区格子，不能只补一维，请改用整阶段生成。",
        )
    if not target.key.strip():
        raise HTTPException(status_code=400, detail="缺少要补写的维度名，无法只生成这一项。")
    label = (target.label or "").strip() or target.key.strip()
    key = target.key.strip()
    sibling_fields = {
        k: v for k, v in ((request.context.stage_contents.get(stage) or {}).get("fields") or {}).items()
        if k != key and isinstance(v, str)
    }
    # 上一版正文的缺项由后端用同一套 0-token 判据现算——不信前端回传的结论
    # 短篇模式字段语义与长篇不同（如 growth_path=隐藏秘密与信息差、main_goal=付费卡点反转），跳过长篇形状判据
    is_short = (request.context.blueprint or {}).get("story_length") == "short"
    prev = (target.current or "").strip()
    prev_directive = (
        ""
        if is_short
        else (
            rewrite_directive(key, check_field(key, prev, sibling_fields), label)
            if (prev and target.revise)
            else ""
        )
    )
    messages = [
        {"role": "system", "content": get_prompt("novel_creation_output_only", "你是专业的中文网文创作助手，只输出要求的内容，不要解释。")},
        {"role": "user", "content": _field_prompt(stage, target, request.context, prev_directive)},
    ]
    raw = await _call_incubate_generation(
        messages,
        model_id=request.model_id, provider=request.provider,
        api_key_override=request.apiKey, base_url_override=request.baseUrl,
    )
    text = _strip_field_echo(raw, label)
    if _is_meta_output(text):
        raise HTTPException(
            status_code=502,
            detail=f"AI 没有给出「{label}」的内容——它交回的是思考过程或说明文字，不是这一项本身。"
            "请重试；连续出现时请改回整阶段重新生成。",
        )
    if len(text) < FIELD_MIN_CHARS:
        raise HTTPException(
            status_code=502,
            detail=f"AI 这次给的「{label}」只有 {len(text)} 字，太短，不能当设定用。请重试。",
        )
    # 形状验收：短篇跳过长篇字段形状判据（避免将短篇信息差/付费卡点误判成长篇成长弧）
    missing = [] if is_short else check_field(key, text, sibling_fields)
    criteria = False if is_short else has_criteria(key)
    return {
        "code": 0,
        "message": "success",
        "data": {
            "stage": stage,
            "field": key,
            "text": text[:FIELD_MAX_CHARS],
            "shape": {
                "criteria": criteria,
                # 没有判据的格子如实报 None：不假装"已通过验收"
                "passed": (None if not criteria else not missing),
                "missing": missing,
                "rounds": 1,
            },
            "max_rounds": FIELD_SHAPE_MAX_ROUNDS,
            "directive": rewrite_directive(key, missing, label) if criteria else "",
        },
    }


def _module_prompt(
    stage: str,
    targets: List[FieldTarget],
    ctx: IncubateContext,
    complaints: Optional[List[str]] = None,
    drafts: Optional[Dict[str, str]] = None,
) -> str:
    is_short = (ctx.blueprint or {}).get("story_length") == "short"
    short_dir = _short_story_directive(ctx, stage) if is_short else ""
    lines = [
        SOURCE_RULES_FOR_MODEL,
        "",
        *([short_dir, ""] if short_dir else []),
        f"你是中文网文策划。请为这部作品一次性写出「{_stage_label(stage)}」模块的完整设定，"
        f"共 {len(targets)} 节，写成一篇前后连贯、彼此不重复的文稿。",
        "",
        "逐节要求：",
    ]
    for t in targets:
        hint = (t.hint or t.placeholder or "").strip()
        lines.append(f"- 【{t.label}】{('：' + hint) if hint else ''}")
    cadence_line = (
        "- 落到可观察的人物、动作、现场冲突与短篇纯数字分节节奏（1/2/3…，每 2~3 节一次反转），禁止出现长篇卷/章结构；"
        if is_short
        else "- 落到可观察的人物、动作、物件与可验证的刻度（第几章、每几章一次、违反则失去什么），"
             "不许用 +9999 这类游戏数值冒充精确，也不要用「某种/神秘/种种」占位；"
    )
    lines += [
        "",
        "硬性要求：",
        f"- 每一节以【节名】单独起行，节名必须与上面完全一致；每节 40-{FIELD_MAX_CHARS} 字；",
        "- 同一个机制、同一条代价只在一个节里讲透，其它节需要时改写成"
        "它带来的新后果或新场景，禁止出现与其它节连续的 12 字以上相同片段；",
        cadence_line,
        "- 少用引号造概念，一节里「」或“”包起来的词不超过 3 个；",
        "- 只输出这篇文稿：不要 JSON、不要序号、不要任何解释或寒暄。",
    ]
    if complaints and drafts:
        # 修订模式：上一版已经写出来的部分不许重来，只补没过的件——
        # 缺项是后端用同一套 0-token 判据现算的，不接受前端回传的结论（防漂）
        lines += [
            "",
            "上一版已有草稿（按节列出）。没被点名的节要原样保留，被点名的节只补缺的件，不要重写别的节：",
            "\n\n".join(f"【{label}】\n{drafts[label]}" for label in drafts),
            "",
            "上一版没通过验收的节与缺件：",
            "\n".join(complaints),
            # 实测修订第 3 轮只交回 8/10 节——模型把"没改的节"整节丢了，
            # 漏写会被前端算成"这一格还没填"，越修越退，所以这句必须显式要
            "",
            f"重写后仍要输出全部 {len(targets)} 节，一节都不能少：没改的节也要把原文抄回来，"
            "只输出这篇文稿，不要解释。",
        ]
    lines += [
        "",
        f"当前作品上下文：\n{_ctx_text(ctx, stage)}",
        "",
        "现在开始输出全篇。",
    ]
    return "\n".join(lines)


async def _generate_module(request: GenerateStageRequest):
    """一次请求 = 一轮整模块生成 → 切回格子 → 整篇一起验收 → 处方随响应带回。

    与逐格生成的关键差别：模型在同一篇里能看见自己前面写过什么，
    重复才有机会在生成时就被避开；验收反馈也是整篇一起给它，而不是每格各说各话。

    轮次为什么搬到调用方（2026-09-26 实测）：把「5 轮直到达标」写进这个函数，
    等于一次点击要打 5 次模型——2 节 189.8s、10 节 287.9s 后被回退链掐死（502），
    而前端 aiClient 的上限是 300s。过程还全被藏起来：界面没有"第几轮"，
    点停止要等整批跑完才生效。改成每轮一次请求后，轮次、进度、中断都是真的。
    """
    stage = request.stage
    targets = request.targets
    sections_meta = [{"key": t.key, "label": t.label or t.key} for t in targets]
    by_key = {s["key"]: s["label"] for s in sections_meta}
    # 上一版的草稿（非空 = 修订模式）。缺项由后端用同一套 0-token 判据现算，
    # 不信前端回传的结论——判据换版时老结论会把下一版带偏。
    prior = {t.key: (t.current or "").strip() for t in targets}
    filled = {k: v for k, v in prior.items() if v}
    drafts = {by_key[k]: v for k, v in filled.items()} if any(t.revise for t in targets) else {}
    is_short = (request.context.blueprint or {}).get("story_length") == "short"
    complaints: List[str] = []
    if not is_short:
        for k, v in filled.items():
            miss = check_field(k, v, filled)
            if miss:
                complaints.append(f"【{by_key[k]}】" + "；".join(miss))
    messages = [{"role": "user", "content": _module_prompt(stage, targets, request.context, complaints, drafts)}]
    try:
        raw = await _call_incubate_generation(
            messages,
            model_id=request.model_id, provider=request.provider,
            api_key_override=request.apiKey, base_url_override=request.baseUrl,
            max_tokens=STAGE_GEN_MAX_TOKENS, timeout_seconds=MODULE_ROUND_TIMEOUT_SECONDS,
        )
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"整模块生成失败：{str(e)[:160]}")
    fields = split_module_document(raw, sections_meta)
    if not fields:
        raise HTTPException(
            status_code=502,
            detail="AI 这次没有按【节名】结构输出，整篇设定无法切回各格。请重试；"
            "若反复出现，请缩短「创作来源资料」后再生成。"
            # 没有这段原文就只能反复猜：实测连续两次 502，看不出是模型没写标题、
            # 还是标题写法仍不在切分器的容忍范围内
            + f"（本轮输出前 200 字：{raw[:200]}）",
        )
    missing_labels = [s["label"] for s in sections_meta if not fields.get(s["key"])]
    shapes: Dict[str, Dict[str, Any]] = {}
    unresolved: List[str] = []
    for s in sections_meta:
        text = fields.get(s["key"], "")
        if not text:
            continue
        miss = [] if is_short else check_field(s["key"], text, fields)
        crit = False if is_short else has_criteria(s["key"])
        shapes[s["key"]] = {
            "criteria": crit,
            "passed": (not miss) if crit else None,
            "missing": miss,
            "rounds": 1,
        }
        if miss:
            unresolved.append(f"【{s['label']}】" + "；".join(miss))
    directive = ""
    if unresolved or missing_labels:
        lines = ["这一版没通过形状验收：" + ("；".join(unresolved) or "（各节形状都过了）")]
        if missing_labels:
            lines.append(f"这些节在文稿里找不到，必须补写：{'、'.join(missing_labels)}")
        lines.append("下一轮只改上面点到的节，其余节原样保留，不许把别的节的句子搬过来。")
        directive = "\n".join(lines)
    return {
        "code": 0,
        "message": "success",
        "data": {
            "stage": stage,
            "fields": fields,
            "shapes": shapes,
            "rounds": 1,
            "max_rounds": FIELD_SHAPE_MAX_ROUNDS,
            "revised": bool(drafts),
            "unfilled": missing_labels,
            "unresolved": unresolved,
            "directive": directive,
        },
    }


def _library_titles() -> List[str]:
    """同一作者库里已有的书名——跨项目的自我重复只有在这里看得见，榜上判据看不见。"""
    path = os.path.join(str(DATA_DIR), "incubation.db")
    if not os.path.exists(path):
        return []
    import sqlite3

    try:
        con = sqlite3.connect("file:%s?mode=ro" % path.replace(os.sep, "/"), uri=True)
    except sqlite3.Error:
        return []
    out: List[str] = []
    try:
        rows = con.execute(
            "select data from incubation_projects where is_deleted=0"
        ).fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        con.close()
    for (raw,) in rows:
        try:
            bp = (json.loads(raw or "{}").get("blueprint") or {})
        except (ValueError, TypeError):
            continue
        t = str(bp.get("title") or "").strip()
        if t:
            out.append(t)
    return out


def _title_repeats(category: str) -> List[tuple]:
    """库里用过 ≥2 次、且**本分类在榜**命中率低（<5%）的说法。

    实测：7 本生成书名里「逆袭」占 3 本，而它在科幻末世在榜只有 0.8%——
    每一本单独看都"达本分类线"，摆在一起才发现是同一个模子。
    「开局」库里也用了 3 次，但科幻末世在榜 17.5%、玄幻脑洞 20%，那是真主流，不算。
    """
    titles = _library_titles()
    pool = board_title_pool(category) if category else []
    if len(titles) < 2 or not pool:
        return []
    return library_template_repeats(titles, lambda w: sum(1 for n in pool if w in n) / len(pool))


def _board_brief(stage: str, ctx: IncubateContext) -> str:
    """书名/简介阶段：把本书分类的榜上实测形状端给模型。

    判定侧（score_title/score_intro）一直是按分类现算的，生成侧以前只给一段通用套路话，
    于是模型不知道本分类长什么样：《兵王签到：从被退婚到镇压众生》结构分 2/7、榜上第 6 百分位，
    而「签到」在都市高武新书榜 30 本里零先例。数字与禁令同源，才不会出现"提示词没禁、判定却扣分"。
    无该分类榜单数据时返回空串——不编一份形状给模型。
    """
    if stage not in ("title", "intro"):
        return ""
    category = str((ctx.blueprint or {}).get("category") or "").strip()
    brief = generation_brief(category, kind=stage) if category else ""
    if stage == "title":
        reps = _title_repeats(category)
        if reps:
            brief += (
                "\n- 【自我重复禁令】这些说法你已经用在本书库的其他书名里，"
                "且本分类在榜几乎没人这么写，本书再用来就是自己跟自己撞车："
                + "、".join(f"「{w}」（已用 {n} 次，本分类在榜 {r * 100:.1f}%）" for w, n, r in reps)
            )
    return brief


def _benchmark_meta(p: Optional[CommercialProfile], kind: str) -> Dict[str, Any]:
    """评级要连基准本身一起端出去：只给"5/7"不说是按哪个分类多少本算的，用户没法信。"""
    if p is None:
        return {
            "available": False,
            "reason": "本分类在榜样本不足（未同步或 <20 本），没有榜单基准可用；"
                      "先到「AI 扫榜」同步该分类榜单再评级。",
        }
    is_title = kind == "title"
    return {
        "available": True,
        "category": p.category,
        "sample_n": p.sample_n,
        "synced_at": p.synced_at,
        "floor_line": p.title_p25 if is_title else p.intro_p25,
        "median_line": p.title_p50 if is_title else p.intro_p50,
        "length_band": [p.title_len_p10, p.title_len_p90] if is_title else [p.intro_len_p25, p.intro_len_p75],
    }


def _score_pack(s: Score) -> Dict[str, Any]:
    return {
        "score": s.score,
        "max_score": s.max_score,
        "line": s.line,
        "percentile": s.percentile,
        "missing": s.missing,
        # 扣分必须写到脸上：缺哪一件 + 这一件的榜上依据，而不是只报一个分数
        "missing_detail": [f"{m}｜{s.hits_detail.get(m, '')}" for m in s.missing],
    }


def _title_verdicts(
    category: str, cand_list: List[Dict[str, Any]], incumbent: str = "", is_short: bool = False
) -> Dict[str, Any]:
    """给这一批书名候选打榜上结构分 + 判撞梗/同质（0 token），并按"能不能进推荐"排序。

    为什么生成时就要判：以前只把 3 条候选铺出来让用户挑，榜上第 6 百分位的
    《兵王签到：从被退婚到镇压众生》和第 100 百分位的候选在界面上长得一样；
    而 data["text"] 取模型给的第一条，等于把碰运气的顺序当推荐。
    撞梗判据（相似度 ≥0.38）与第三道门同源，防止"喂了榜上形状反而产出换皮复读"。
    """
    pool = board_title_pool(category) if category else []
    homo = homogeneity_of([c["title"] for c in cand_list], pool) if pool else {}
    p = load_profile(category) if category else None
    reps = _title_repeats(category)
    rows: List[Dict[str, Any]] = []
    for c in cand_list:
        t = c["title"]
        image = str(c.get("image", "")).strip()
        row = dict(c)
        # 短篇自定公式 16~25 字（人物关系+核心事件+情绪结果）：机械校验写到脸上，
        # 偏离公式的候选不进推荐并排后面，不靠提示词自觉（实测 12 条多为 8~13 字）。
        row["length_ok"] = (16 <= len(t) <= 25) if is_short else None
        # 模型自称的"钩子意象"要在书名里真找得到，否则等于让它随便编一个词交差
        row["image_ok"] = bool(image) and image in t
        row["has_colon"] = bool(_COLON_PAT.search(t))
        row["has_number"] = bool(_NUMBER_PAT.search(t))
        # 异源词（文件《风骨转译协议》）：古典语境里冒出的 IT/游戏说法
        row["soul_defects"] = soul_defects(category, t)
        # 库内自我重复：榜上判据与同批判重都看不见"你另外 6 本书已经这么写过"
        used = [f"{w}（库里已用 {n} 次，本分类在榜 {r * 100:.1f}%）" for w, n, r in reps if w in t]
        row["library_repeats"] = used
        h = homo.get(t)
        clash = h["clash"] if h else {"sim": None, "with": "", "threshold": CLASH_FAIL}
        dup_of = h["duplicate_of"] if h else None
        row["clash"] = clash
        row["duplicate_of"] = dup_of
        if p is None or is_short:
            # 短篇无短故事榜单基准时不借长篇分类榜给假评级；只按 16~25 公式+
            # 撞梗/同质/意象真伪机械判定推荐与否，明示不给榜上分。
            detail: List[str] = []
            if is_short and not row["length_ok"]:
                detail.append(f"偏离短篇公式：{len(t)} 字，须 16~25 字（人物关系+核心事件+情绪结果），补上关系与结果再采纳")
            if is_short and image and not row["image_ok"]:
                detail.append(f"钩子意象「{image}」不在标题里，算空话")
            if dup_of:
                detail.append(f"与同批《{dup_of}》同质")
            row.update({"score": None, "max_score": None, "line": None, "percentile": None,
                        "missing": [], "missing_detail": detail,
                        "recommended": bool(row["length_ok"]) and dup_of is None
                        and not (clash["sim"] or 0) >= CLASH_FAIL and not row.get("truncated")
                        if is_short else None})
        else:
            s = score_title(p, t)
            row.update(_score_pack(s))
            row["missing_detail"] += [f"自我重复：{u}" for u in used]
            row["missing_detail"] = (row.get("soul_defects") or []) + row["missing_detail"]
            if row.get("truncated"):
                row["missing_detail"] = [row["truncated_detail"]] + row["missing_detail"]
            row["recommended"] = (
                s.line != "below"
                and not (clash["sim"] or 0) >= CLASH_FAIL
                and dup_of is None
                and not used
                and not row.get("truncated")
                and not row.get("soul_defects")
            )
        rows.append(row)
    if is_short:
        rows.sort(key=lambda r: (not r["recommended"], not r.get("length_ok")))
    elif p is not None:
        rows.sort(key=lambda r: (not r["recommended"], -r["score"], -r["percentile"]))
    directive = ""
    if p is not None and rows and not any(r["recommended"] for r in rows):
        # 整批都不达标：把缺项与撞梗编译成下一轮的处方，而不是让用户再盲点一次「重新生成」
        worst = rows[0]
        bits = rewrite_instructions(score_title(p, worst["title"]))
        if (worst["clash"]["sim"] or 0) >= CLASH_FAIL:
            bits.append(f"换皮：与在榜《{worst['clash']['with']}》相似度 {worst['clash']['sim']}，要换一个本分类没写过的具体意象")
        if not any(r["image_ok"] for r in rows):
            bits.append("每个候选点名一个书名里真有的具体意象词（物件/生物/职业/数字），不要只堆抽象词")
        rep_words = sorted({u.split("（")[0] for r in rows for u in r["library_repeats"]})
        if rep_words:
            bits.append("换掉这些你库里已经用滥的说法：" + "、".join(rep_words))
        over = [r for r in rows if r.get("truncated")]
        if over:
            # 不点名长度，下一轮照样写 18-20 字：截断是"整批判废"的头号原因，
            # 而缺项处方（疑问句/反差/意象）里没有一条能修它。
            lens = "、".join(str(r.get("raw_len") or len(r["title"]) + 1) for r in over[:3])
            bits.append(
                f"这几条写超了（{lens} 字，上限 15 字）：整句压进 15 字以内，"
                "删掉一个修饰语或把前半句换成更短的说法，不许砍尾留半句话"
            )
        directive = "；".join(bits)
    if is_short and rows and not any(r["recommended"] for r in rows):
        lens = "、".join(str(len(r["title"])) for r in rows[:6])
        directive = (
            f"上一批标题字数（{lens}）偏离短篇公式：每条必须 16~25 字，"
            "按「人物关系+核心事件+情绪结果」写满（如关系冲突在前、反杀/清算结果在后），"
            "逐条数字数，标点也算 1 字；不许交 8~13 字短题"
        )
    # 整批覆盖度：某手法在本分类是主流（≥20%）而一批 12 条里一条都没有，那是"没尽力"。
    # 它只进批次提示与处方，**绝不罚单独某条**（把低先例当缺陷已经错过四次）。
    cov: List[str] = []
    # 5 条是第一批的条数（T-199 分批之后每批只有 5 条）：批次级覆盖提示必须在这条线上就生效，
    # 否则第一批永远拿不到「整批零冒号式」这类处方，补批也无从补起。
    if p is not None and not is_short and len(rows) >= TITLE_BATCH_FIRST:
        for rate, key, tip in (
            (p.colon_rate, "has_colon",
             "一批 %d 条里没有一条用「题材：卖点」冒号分段——本分类 %.0f%% 的在榜书名这么写"),
            (p.number_rate, "has_number",
             "一批 %d 条里没有一条带具体数字/倍数（百亿、百倍、第 7 天这种）——本分类 %.0f%% 这么写"),
        ):
            if rate < 0.20 or any(r.get(key) for r in rows):
                continue
            cov.append(tip % (len(rows), rate * 100))
    # 第一人称挤满一批 = 最刺眼的模板指纹（榜上只有 33%，我们 8/8 全带「我」）
    if p is not None and not is_short and len(rows) >= TITLE_BATCH_FIRST:
        mine = sum(1 for r in rows if _PERSON.search(r["title"]))
        if mine == len(rows):
            cov.append(
                "一批 %d 条全部带「我/咱」——榜上只有 33%%、本分类 %.0f%%；"
                "至少 4 条改成不用第一人称的写法（如「题材：别人…我…」或纯事件句）" % (
                    len(rows), (p.title_rates.get("第一人称") or 0.0) * 100)
            )
    # 异源词与"过线与否"无关：一条出戏的书名即使形状分够，也不该留在候选里
    alien = [d for r in rows for d in (r.get("soul_defects") or [])]
    if alien:
        cov.append("这些词在这个题材里出戏，按风骨转译换成本世界的法则说法：" + "；".join(alien[:3]))
    if cov:
        directive = "；".join([directive] + cov) if directive else "；".join(cov)
    inc_pack = None
    downgrade = False
    inc_soul: List[str] = []
    downgrade_head = ""
    downgrade_note = ""
    if p is not None and incumbent and not is_short:
        si = score_title(p, incumbent)
        inc_soul = soul_defects(category, incumbent)
        inc_pack = {"title": incumbent, **_score_pack(si)}
        best = rows[0] if rows else None
        best_score = int(best["score"]) if best and best.get("score") is not None else -1
        best_clean = bool(best and best.get("recommended"))
        # 换书名不许比现有这条更差：分数一样也算没变好，不许静默替换
        # （实测为了消一个模板词，把更有画面感的书名换成了空泛的那条，分没跌所以当时看不出来；
        #  09-28 都市高武又是一次同分顶替：《…我靠被讨厌登顶江城》被换成《…我靠全网唾弃登顶榜首》）
        # 但护栏本身要先过同一套检测：现名被自己判「不进推荐」时再拿它的分数当上限，
        # 等于一边说这条不该用、一边挡掉所有干净候选（09-28 玄幻脑洞实测）。
        downgrade = bool(rows) and best_score <= si.score and not (inc_soul and best_clean)
        default_title = rows[0]["title"] if rows else ""
        if downgrade:
            downgrade_head = "这批书名不比现在这条更好"
            downgrade_note = (
                f"这批最高只有 {best_score}/{inc_pack['max_score']}，不比现在这条（"
                f"{inc_pack['score']}/{inc_pack['max_score']}）更好——"
                + (
                    "同分只算打平：要换就得拿出比它更具体、更有画面感的那条，"
                    "别用它换掉现名（分数一样不代表钩子一样）"
                    if best_score == si.score else
                    "保留现名，别换更差的"
                )
            )
        elif inc_soul:
            n_clean = sum(1 for r in rows if r.get("recommended"))
            downgrade_head = "现在这条书名自己就不进推荐"
            downgrade_note = (
                f"{inc_soul[0]}。同批有 {n_clean} 条不带这个词的候选，最高 "
                f"{best_score}/{inc_pack['max_score']}，比现名（{inc_pack['score']}/{inc_pack['max_score']}）"
                f"低 {si.score - best_score} 项形状分：换名要丢形状分，不换就继续顶着一条出戏的名字——这条得你拍。"
            )
    else:
        default_title = rows[0]["title"] if rows else ""
    if inc_pack and (downgrade or inc_soul):
        rows.insert(0, {
            "title": inc_pack["title"],
            "formula": "现在这条（保留）" if downgrade else "现在这条（不进推荐）",
            "hook": "", "image": "",
            "score": inc_pack["score"], "max_score": inc_pack["max_score"], "line": inc_pack["line"],
            "percentile": inc_pack["percentile"], "missing": inc_pack["missing"],
            "missing_detail": inc_pack["missing_detail"], "clash": {"sim": None, "with": "", "threshold": CLASH_FAIL},
            "duplicate_of": None, "library_repeats": [], "image_ok": False,
            # 保留行也必须过同一套检测：否则一条违规旧名会顶着"形状合群"排在第一排
            "soul_defects": inc_soul,
            "truncated": False,
            "recommended": inc_pack["line"] != "below" and not inc_soul,
            "incumbent": True,
        })
        if inc_soul:
            rows[0]["missing_detail"] = inc_soul + list(rows[0]["missing_detail"])
    return {
        "candidates": rows,
        "text": inc_pack["title"] if downgrade and inc_pack else default_title,
        "benchmark": (
            {"available": False,
             "reason": "短篇暂无短故事/盐言榜单基准，本批只按自定 16~25 字公式与撞梗机械校验，不给榜上评级。"}
            if is_short else _benchmark_meta(p, "title")
        ),
        "directive": directive,
        "incumbent": inc_pack,
        "downgrade": downgrade,
        "downgrade_head": downgrade_head,
        "downgrade_note": downgrade_note,
        "max_rounds": FIELD_SHAPE_MAX_ROUNDS,
    }


def _intro_verdict(category: str, title: str, intro: str) -> Dict[str, Any]:
    """简介同样要按本分类现算的结构分；不达标时给出下一轮处方。"""
    p = load_profile(category) if category else None
    if p is None:
        return {"intro_score": None, "benchmark": _benchmark_meta(None, "intro"), "directive": "",
                "max_rounds": FIELD_SHAPE_MAX_ROUNDS}
    s = score_intro(p, title, intro)
    defects = intro_defects(intro, category=category)
    bits = rewrite_instructions(s) if s.line == "below" else []
    # 缺陷与分数无关：形状够了也可能正文里漏着「rearranged」「爽点不断」，
    # 这类必须一起进下一轮处方，否则重写五轮都在原地打转。
    directive = "；".join(bits + defects)
    out = {"intro_score": _score_pack(s), "benchmark": _benchmark_meta(p, "intro"),
           "intro_defects": defects, "defect_free": not defects,
           "directive": directive, "max_rounds": FIELD_SHAPE_MAX_ROUNDS}
    return out


def _revise_block(rev: Optional[StageRevise]) -> str:
    """重写轮把上一批被否的写法和缺项处方端回去（首轮为空串，不污染提示词）"""
    if not rev:
        return ""
    lines: List[str] = []
    if rev.rejected:
        lines.append("- 上一版被否掉的写法：" + "、".join(f"《{t.strip()[:20]}》" for t in rev.rejected[:6]))
    if rev.directive.strip():
        lines.append("- 没过关的原因与改法：" + rev.directive.strip())
    if not lines:
        return ""
    return "【上一版没达到本分类的榜上线，这一批必须逐条避开】\n" + "\n".join(lines)



# ---------- 书名阶段（T-199）：钩子三问 / 分批 / 参考书名指纹 ----------

def _merge_title_hook(ctx: IncubateContext, req_hook: Optional[TitleHook]) -> Dict[str, Any]:
    """钩子三问合并口径：蓝图里存的值打底，请求里**非空**的字段覆盖它。

    不能直接 dict 合并：请求体里的空串会把蓝图里已填的钩子擦掉
    （前端每次生成都会带 title_hook 对象，未填项是空串）。
    """
    base = normalize_hook((ctx.blueprint or {}).get("title_hook") or {})
    req = normalize_hook(req_hook.model_dump() if hasattr(req_hook, "model_dump") else (req_hook or {}))
    for key in ("stage", "hook", "conflict"):
        if req.get(key):
            base[key] = req[key]
    base["skipped"] = bool(req.get("skipped") or base.get("skipped"))
    return base


def _title_hook_of(request: GenerateStageRequest) -> Dict[str, Any]:
    return _merge_title_hook(request.context, request.title_hook)


def _normalize_batch_flag(raw: Any) -> str:
    """title_batch 宽容解析：None/空串/0/false/none 一律当「没要分批」；supplement 原样；其余真值＝第一批。"""
    text = str(raw if raw is not None else "").strip().lower()
    if text in ("", "0", "false", "none", "no", "off"):
        return ""
    return "supplement" if text == "supplement" else "first"


def _title_batch_of(request: GenerateStageRequest) -> Tuple[str, List[str]]:
    """返回 (batch, 已有候选)；batch 为 "" 表示调用方没要分批。

    只有显式要分批才进分批：传了 title_batch（first/supplement/数字真值），
    或重写指令里明说「再补 7 条」这类话。未传（None/空串/0）时不分批，
    调用方拿到完整候选集（与 T-199 之前一致，最多 TITLE_TOTAL 条）。
    """
    existing = [str(t).strip() for t in (request.existing_titles or []) if str(t).strip()]
    instruction = str(getattr(request.revise, "directive", "") or "") if request.revise else ""
    requested = _normalize_batch_flag(request.title_batch)
    if not requested:
        # 传空 existing：只有指令自己说了「再补 N 条」时它才返回 supplement，
        # 避免「带了 existing_titles 但没说要补批」被隐式判成补批而截到 7 条。
        if detect_batch(instruction, [], "") != "supplement":
            return "", existing
    return detect_batch(instruction, existing, requested), existing


def _title_formula_mix(request: GenerateStageRequest) -> Dict[str, int]:
    """补批时把「已有 5 条的手法分布」端回去：不给分布，模型只会重复最顺手那一种。"""
    mix: Dict[str, int] = {}
    for item in getattr(request, "existing_formulas", None) or []:
        key = str(item or "").strip()[:1].upper()
        if key in ("A", "B", "C", "D"):
            mix[key] = mix.get(key, 0) + 1
    return mix


def _fusion_books_of(request: GenerateStageRequest) -> List[Dict[str, Any]]:
    """熔炉参与的对标书：请求点名的优先（只认素材库里真实存在的），否则按素材卡自动挑。"""
    if not request.fuse:
        return []
    return collect_fusion_books(request.context.ai_content, request.fuse_books)


def _title_stage_extra(request: GenerateStageRequest) -> str:
    """书名阶段独有的附加：钩子三问（全给不截断）+ 分批指令 + 熔炉 + 参考书名指纹 + 本轮条数。

    顺序不是随手排的：条数块放最后，因为 STAGE_PROMPTS 里写死「12 个」，
    覆盖它的话只能压在这之后说；熔炉块在指纹之前，指纹只约束字面形状。
    """
    hook = _title_hook_of(request)
    batch, existing = _title_batch_of(request)
    is_short = (request.context.blueprint or {}).get("story_length") == "short"
    blocks = [
        # 钩子三问是长篇世界/能力口径，短篇标题走 16~25 公式，不注入
        "" if is_short else hook_prompt_block(hook),
        # 不分批时这里为空：走 STAGE_PROMPTS 里整轮「12 个」的口径，
        # 不许留「只要 5 条」的收口——那句话会让模型自己只交 5 条（T-248 修的回归）。
        batch_block(batch, existing, _title_formula_mix(request)) if batch else "",
    ]
    # 熔炉：书不够两本时 fusion_block 返回空串，这里就什么也不加（不硬熔、不编书）
    if request.fuse:
        blocks.append(fusion_block(_fusion_books_of(request)))
    fp_block = "" if is_short else fingerprint_block(reference_fingerprint(request.reference_titles))
    if fp_block:
        blocks.append(fp_block)
    blocks.append(count_block(normalize_title_count(request.title_count)))
    return "\n\n".join(b for b in blocks if b)


def _apply_title_batch(
    request: GenerateStageRequest, cand_list: List[Dict[str, Any]]
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], str]:
    """分批收口：第一批只留 5 条；补批 7 条且与已有候选去重（同名/一字之差/相似度过线）。

    调用方没要分批（batch 为空）时原样返回完整候选集，不截断、不丢候选。
    """
    batch, existing = _title_batch_of(request)
    if not batch:
        return list(cand_list), [], ""
    dropped: List[Dict[str, Any]] = []
    if batch == "supplement":
        dedupe = dedupe_against(existing, cand_list)
        kept = dedupe["kept"]
        dropped = list(dedupe["dropped"])
        if len(kept) > TITLE_BATCH_SUPPLEMENT:
            dropped += [{"title": c["title"], "reason": "超出补批条数"}
                        for c in kept[TITLE_BATCH_SUPPLEMENT:]]
        kept = kept[:TITLE_BATCH_SUPPLEMENT]
    else:
        kept = cand_list[:TITLE_BATCH_FIRST]
        dropped = [{"title": c["title"], "reason": "超出第一批条数"}
                   for c in cand_list[TITLE_BATCH_FIRST:]]
    return kept, dropped, batch


def _apply_title_count(request: GenerateStageRequest, cand_list: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """本轮条数收口：用户选了 3 条而模型交了 12 条时在这里砍。

    不砍的话界面上那句「本轮出 3 条」就是个假数字——用户按 3 条的额度选了 3 条，
    却要在一屏 12 条里挑，等于没得选。未指定（0）时原样返回，默认行为不变。
    """
    count = normalize_title_count(request.title_count)
    if not count:
        return list(cand_list)
    return list(cand_list)[:count]


# 全自动孵化每步质检门：合同机械检查（完整性/降级/榜上判据），不合格由前端自动重生成，
# 重试耗尽明示降级——不许低质静默进阶段。只判结构与既有判据，不编造质量分。
_STAGE_REQUIRED_FIELDS: Dict[str, List[str]] = {
    "world": ["cognition", "core_variable", "iron_rules", "three_layers",
              "rule_story_binding", "protagonist_binding", "society_life"],
    "gold_finger": ["external_form", "mechanism", "inner_core", "protagonist_fit"],
    "characters": ["protagonist", "growth_path"],
    "outline": ["starting_point", "core_conflict", "main_goal",
                "development_stages", "final_direction"],
}
_STAGE_REQUIRED_SHORT: Dict[str, List[str]] = {
    "characters": ["protagonist", "antagonist", "relationships", "growth_path"],
    "outline": ["starting_point", "core_conflict", "main_goal",
                "development_stages", "final_direction"],
}


def _stage_quality(stage: str, data: Dict[str, Any], is_short: bool = False) -> Dict[str, Any]:
    issues: List[str] = []
    if data.get("degraded"):
        issues.append("本步为降级产出（结构不完整或抢救回填）")
    if data.get("missing_fields"):
        issues.append("缺字段：" + "、".join(str(x) for x in data["missing_fields"]))
    if stage == "category":
        f = data.get("fields") or {}
        if not str(f.get("core_genres") or f.get("genres") or "").strip():
            issues.append("缺流派搭配")
        if not str(f.get("key_tags") or f.get("tags") or "").strip():
            issues.append("缺标签")
        if not data.get("schemes"):
            issues.append("未产出差异化方案组")
    elif stage == "title":
        cands = data.get("candidates") or []
        if cands:
            if not any(c.get("recommended") for c in cands):
                issues.append("本批书名无一进推荐（榜上结构/撞梗/公式未过）")
        elif not str(data.get("text") or "").strip():
            issues.append("未产出书名")
    elif stage == "intro":
        if data.get("intro_defects"):
            issues.append("简介硬缺陷：" + "；".join(str(x) for x in data["intro_defects"][:3]))
        sc = data.get("intro_score") or {}
        if sc.get("line") == "below":
            issues.append("简介未达本分类榜上线")
        if len(str(data.get("text") or "")) < _INTRO_MIN_CHARS:
            issues.append("简介过短")
    else:
        req = (_STAGE_REQUIRED_SHORT if is_short else _STAGE_REQUIRED_FIELDS).get(stage, [])
        f = data.get("fields") or {}
        missing = [k for k in req if len(str(f.get(k) or "").strip()) < 20]
        if missing:
            issues.append("必填格缺失或过薄：" + "、".join(missing))
    return {"passed": not issues, "issues": issues, "degraded": bool(issues)}


@router.post("/generate-stage")
async def generate_stage(request: GenerateStageRequest):
    """AI 全自动孵化单步生成：按阶段生成内容（前端流水线逐步调用，支持暂停/继续/重新生成）

    前置门禁：前置孵化阶段没有内容时拒绝生成（400），
    避免模型拿空上下文产出「由于您未提供……」这类把解释当内容的垃圾。
    """
    stage = request.stage
    prompt = STAGE_PROMPTS.get(stage)
    if not prompt and stage != "opening":
        raise HTTPException(status_code=400, detail=f"未知阶段: {stage}")
    is_short_req = (request.context.blueprint or {}).get("story_length") == "short"
    if is_short_req and stage in ("world", "gold_finger"):
        raise HTTPException(
            status_code=400,
            detail="短篇创作模式不包含世界观与金手指阶段，请直接进行人设与节拍大纲孵化。",
        )
    # 前置门禁：宁可不生成，也不基于空上下文产出垃圾
    missing = _missing_prereqs(request.context, stage)
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"前置阶段未完成：{ '、'.join(missing) } 还没有内容。"
            f"请先完成前面的孵化阶段（填写或 AI 生成后采纳），再生成「{_stage_label(stage)}」。",
        )
    # 单格模式：只补这一个维度（前置门禁同样适用，两条路径共用上面的检查）
    if request.target_field is not None:
        return await _generate_one_field(request)
    # 整模块模式：一次生成全篇再切回格子。逐格独立生成不收敛——
    # 实测两轮都把重复越改越大（26 字 → 118-125 字），因为每格各自重述同一批世界事实。
    # 只剩 1 格也要走这条路：老批处理路返回的是阶段级键名（self_check 之类），
    # 前端按空格子清单过滤后写入 0 格却仍报"全部通过"。
    if request.targets:
        return await _generate_module(request)
    # 推理模型高质量办法（默认开）：书名/简介/开篇走瘦身提示词+好坏样板+
    # 独立评审抄原文证据+程序校验引文+不合格定向重写。开篇重写上限 1 次
    # （用户定），书名/简介上限 2 次。短篇有专用公式提示词、熔炉有专用
    # 融合路，这两条不走试点；显式 reasoning_pilot=False 或环境变量设 0 才关。
    _pilot_on = (
        stage in ("title", "intro", "opening")
        and not is_short_req
        and not request.fuse
        and request.reasoning_pilot is not False
        and os.getenv("LZH_REASONING_QUALITY_PILOT", "1").lower() not in ("0", "false", "no")
    )
    if _pilot_on:
        bp_p = request.context.blueprint or {}
        _hook = _title_hook_of(request) if stage == "title" else {}
        _hook_txt = "；".join(
            str(_hook.get(k) or "") for k in ("stage", "hook", "conflict") if _hook.get(k)
        )
        _avoid = "、".join(
            [str(x)[:20] for x in ((request.revise.rejected if request.revise else []) or [])[:6]]
            + [str(x)[:20] for x in (request.existing_titles or [])[:8]]
        )
        _facts = {
            "channel": str(bp_p.get("channel") or ""),
            "category": str(bp_p.get("category") or ""),
            "no_cp": blueprint_no_cp(bp_p),
            "title": str(bp_p.get("title") or ""),
            "premise": str(bp_p.get("concept") or bp_p.get("one_liner") or request.context.sources_text or "")[:320],
            "protagonist": str(((request.context.stage_contents.get("characters") or {}).get("fields") or {}).get("protagonist") or "")[:180],
            "gold_finger": str(((request.context.stage_contents.get("gold_finger") or {}).get("fields") or {}).get("mechanism") or "")[:180],
            "board_shape": _board_brief(stage, request.context)[:360] if stage in ("title", "intro") else "",
            "avoid": _avoid,
            "revise": str(request.revise.directive or "")[:240] if request.revise else "",
            "title_count": normalize_title_count(request.title_count) or 12,
            # 钩子三问原样全给不截断；参考书名只给结构指纹数字不给原文；
            # 分批说明与频道口径覆盖段照旧注入，试点瘦身不丢这些真约束。
            "hook_block": hook_prompt_block(_hook) if stage == "title" and _hook else "",
            "fingerprint_block": (
                fingerprint_block(reference_fingerprint(request.reference_titles))
                if stage == "title" and request.reference_titles else ""
            ),
            "batch_note": (
                "【分批】本轮是第一批：先出精修候选，补批再出剩余条数。"
                if stage == "title" and _title_batch_of(request)[0] == "first"
                else "【分批】本轮是补批：避开已有候选，不许同名或一字之差。"
                if stage == "title" and _title_batch_of(request)[0] == "supplement"
                else ""
            ),
            "channel_directive": (
                title_channel_directive(
                    str(bp_p.get("channel") or ""), story_length="long",
                    no_cp=blueprint_no_cp(bp_p),
                ) if stage == "title" else
                intro_channel_directive(
                    str(bp_p.get("channel") or ""), story_length="long",
                    no_cp=blueprint_no_cp(bp_p),
                ) if stage == "intro" else ""
            ),
        }

        async def _pilot_call(msgs: List[Dict[str, str]], kw: Dict[str, Any]) -> str:
            return await _call_incubate_generation(
                msgs,
                model_id=request.model_id, provider=request.provider,
                api_key_override=request.apiKey, base_url_override=request.baseUrl,
                **kw,
            )

        pilot_res = await run_focused_pilot(
            stage, _facts, _pilot_call,
            max_rewrites=1 if stage == "opening" else 2,
        )
        data_p: Dict[str, Any] = {
            "stage": stage,
            "text": pilot_res["output_text"],
            "degraded": pilot_res["degraded"],
            "degraded_reasons": pilot_res["degraded_reasons"],
            "pilot_gate": {
                "passed": pilot_res["passed"],
                "degraded": pilot_res["degraded"],
                "degraded_reasons": pilot_res["degraded_reasons"],
                "rewrite_count": pilot_res["rewrite_count"],
                "llm_calls": pilot_res["llm_calls"],
                "elapsed_s": pilot_res["elapsed_s"],
                "history": pilot_res["history"],
                "verdict": pilot_res["verdict"],
            },
            "quality": {
                "passed": pilot_res["passed"],
                "issues": pilot_res["degraded_reasons"],
                "degraded": pilot_res["degraded"],
            },
        }
        if stage == "title":
            cand_list = [
                {"title": c[:15], "formula": "", "hook": "", "image": "",
                 "truncated": len(c) > 15, "raw_len": len(c),
                 "truncated_detail": "", "fusion": ""}
                for c in (pilot_res["candidates"] or [])
                if c and not any(m in c for m in _META_OUTPUT_MARKERS)
            ]
            if not cand_list:
                raise HTTPException(
                    status_code=502,
                    detail="AI 这次没有给出可用书名候选（独立评审与机械守卫均未放行），请点「重新生成」。",
                )
            cand_list = _apply_title_count(request, cand_list)
            cand_list, batch_dropped, batch = _apply_title_batch(request, cand_list)
            hook_pack = hook_state(_title_hook_of(request))
            data_p["title_ready"] = hook_pack["title_ready"]
            data_p["title_hook_missing"] = hook_pack["missing"]
            data_p["title_hook_skipped"] = hook_pack["skipped"]
            data_p["title_batch"] = batch
            data_p["title_batch_count"] = len(cand_list)
            data_p["title_total_target"] = TITLE_TOTAL
            data_p["title_count_target"] = normalize_title_count(request.title_count) or TITLE_COUNT_DEFAULT
            data_p["batch_dropped"] = batch_dropped
            data_p["fusion"] = fusion_meta(_fusion_books_of(request), request.fuse)
            data_p["reference_fingerprint"] = reference_fingerprint(request.reference_titles)
            category_t = str(bp_p.get("category") or "")
            data_p.update(_title_verdicts(
                category_t, cand_list, str(bp_p.get("title") or "").strip(), is_short=False,
            ))
            clash = title_vote_svc.guards_report(
                cand_list,
                normalize_reference_titles(request.reference_titles),
                board_title_pool(category_t) if category_t else [],
            )
            data_p["clash_guard"] = clash
            blocked_titles = {str(cand_list[h["index"]].get("title")) for h in clash["dup_hit"]}
            if blocked_titles:
                for row in data_p["candidates"]:
                    if row["title"] in blocked_titles:
                        row["recommended"] = False
                        row["missing_detail"] = list(row.get("missing_detail") or []) + [
                            "撞梗：与参考书名/榜书同名或一字之差，先换掉这一条"
                        ]
            # 试点评审挑中的那条优先作 text（没撞梗时），否则用打分推荐
            if pilot_res["output_text"][:15] in {c["title"] for c in cand_list} \
                    and pilot_res["output_text"][:15] not in blocked_titles:
                data_p["text"] = pilot_res["output_text"][:15]
            data_p["degraded"] = bool(pilot_res["degraded"] or data_p.get("degraded"))
        elif stage == "intro":
            intro_text = pilot_res["output_text"].strip()
            if len(intro_text) < _INTRO_MIN_CHARS:
                raise HTTPException(
                    status_code=502,
                    detail=f"AI 这次给的「简介」只有 {len(intro_text)} 字，短得不可能是能用的简介，请点「重新生成」。",
                )
            data_p["text"] = intro_text[:500]
            data_p.update(_intro_verdict(
                str(bp_p.get("category") or ""), str(bp_p.get("title") or ""), data_p["text"],
            ))
            data_p["degraded"] = bool(pilot_res["degraded"] or data_p.get("degraded"))
        return {"code": 0, "message": "success", "data": data_p}
    try:
        context_text = _ctx_text(request.context, stage)
        # 短篇分类不是长篇榜分类，借长篇榜形状会把标题拉回 15 字内；短篇不注入
        board_brief = "" if is_short_req else _board_brief(stage, request.context)
        revise_block = _revise_block(request.revise)
        # 书名阶段：钩子三问（全给不截断）+ 分批条数 + 参考书名结构指纹
        title_extra = _title_stage_extra(request) if stage == "title" else ""
        short_directive = _short_story_directive(request.context, stage)
        if is_short_req and stage == "title":
            # 短篇标题专用提示词：长篇提示词写死 15 字/番茄八股，与短篇 16~25 公式
            # 自相矛盾（实测候选多为 8~13 字）。整段替换，不叠加冲突指令。
            prompt = (
                "你是知乎盐选/番茄短故事爆款标题专家。请生成短篇标题候选（输出 JSON 数组，不要其他文字）。\n"
                "硬性公式：每条 16~25 字（汉字+数字+标点都算 1 字，不含《》），结构=人物关系 + 核心事件 + 情绪结果，"
                "保留自然逗号停顿；鼓励第一人称「我」与贴身关系（丈夫/婆婆/闺蜜/上司/亲妈等），"
                "结果须直给反杀/清算/社死/抽身等情绪落点，杜绝 8~13 字短题与抽象文艺谜语标题。\n"
                "输出前逐条数字数：不足 16 字补关系或结果，超 25 字删修饰语，不许留半句话。\n"
                "每条字段：title（标题）、formula（写「人物关系+核心事件+情绪结果」）、"
                "hook（一句话钩子，须落到标题里的具体事件）、image（标题里真有的具体意象词 2-6 字，必须原样出现在标题里）。\n"
                '输出格式：[{"title":"...","formula":"人物关系+核心事件+情绪结果","hook":"...","image":"..."}]，只输出 JSON 数组。'
            )
        if is_short_req and stage == "outline":
            _sec = int((request.context.blueprint or {}).get("short_section_count") or 8)
            prompt = (
                "你是短篇节拍大纲专家。请生成【节拍与反转大纲】（与标题、导语、人设一致）。\n"
                "输出 JSON，键必须严格为以下 5 个（缺一不可）：\n"
                "- starting_point：开篇切入与导语承接（第 1 节前 100 字直入冲突的现场与对话）\n"
                "- core_conflict：核心矛盾与情绪拉扯（单一主冲突、退无可退的原因）\n"
                "- main_goal：中段付费卡点与核心反转（全文 35%~45% 的颠覆揭秘/初次反杀 + 终局底牌）\n"
                f"- development_stages：纯数字分节节拍表（共 {_sec} 节，逐节写「N：事件+情绪+节尾钩子」，严禁章节标题）\n"
                "- final_direction：高潮清算与情绪闭环结局（当众清算/抽身收束）\n"
                "每格 80~400 字（节拍表可更长）；只输出 JSON 对象，第一个字符必须是 {，不要任何说明文字。"
            )
        if is_short_req and stage == "characters":
            # 短篇人设必填四格：基础提示词只产 protagonist/growth_path，
            # 必填的 antagonist（核心对手）永远缺席——短篇换专用提示词。
            prompt = (
                "你是短篇人物设计专家。请生成【核心人设与冲突】（与标题、导语一致，2~4 人聚焦）。\n"
                "输出 JSON，键必须严格为以下 4 个（缺一不可）：\n"
                "- protagonist：主角人设（第一人称困境、身份落差、真实欲望、不可逆底线，50-150 字）\n"
                "- antagonist：核心对手与压迫源（贴身关系、具体利益诉求、恐惧软肋与体面需求，50-150 字）\n"
                "- relationships：关系网（主角与对手/证人/盟友的利益与情感对立）\n"
                "- growth_path：隐藏秘密与信息差（决定中后段反转的前置物证/秘密）\n"
                "只输出 JSON 对象，不要输出其他文字。"
            )
        if stage in ("title", "intro"):
            _bp_ch = request.context.blueprint or {}
            _no_cp_ch = blueprint_no_cp(_bp_ch)
            _directive = (
                title_channel_directive(
                    str(_bp_ch.get("channel") or ""),
                    story_length=str(_bp_ch.get("story_length") or "long"),
                    no_cp=_no_cp_ch,
                )
                if stage == "title"
                else intro_channel_directive(
                    str(_bp_ch.get("channel") or ""),
                    story_length=str(_bp_ch.get("story_length") or "long"),
                    no_cp=_no_cp_ch,
                )
            )
            if _directive:
                prompt = prompt + "\n\n" + _directive
        messages = [
            {
                "role": "system",
                "content": get_prompt("novel_creation_output_only", "你是专业的中文网文创作助手，只输出要求的内容，不要解释。"),
            },
            {
                "role": "user",
                "content": (
                    f"{SOURCE_RULES_FOR_MODEL}\n\n{prompt}\n\n"
                    + (f"{short_directive}\n\n" if short_directive else "")
                    # 书名/简介要照着本分类的榜上实测形状写，其它阶段这里为空串
                    + (f"{board_brief}\n\n" if board_brief else "")
                    + (f"{title_extra}\n\n" if title_extra else "")
                    + (f"{revise_block}\n\n" if revise_block else "")
                    + f"当前作品上下文：\n{context_text}\n\n"
                    "【重要】即使上下文中缺少某项信息，也必须基于已有定位直接产出内容；"
                    "严禁在输出中提及「未提供/缺失/请先完善」等解释性文字，严禁输出任何说明。\n\n"
                    # 实测（15 臂 A/B）：把 800 字「来源使用纪律」压到这里会让模型改成
                    # "边分析边说"，合规 JSON 从 9/10 掉到 3/11，质量没有可测提升——
                    # 规则短句改放开头，末位只留给输出格式。
                    f"{_OUTPUT_FORMAT_REMINDER}"
                ),
            },
        ]
        stage_max_tokens = 3072 if stage == "category" else STAGE_GEN_MAX_TOKENS
        raw = await _call_incubate_generation(
            messages,
            model_id=request.model_id, provider=request.provider,
            api_key_override=request.apiKey, base_url_override=request.baseUrl,
            max_tokens=stage_max_tokens,
        )
        data: Dict[str, Any] = {"stage": stage}
        if stage == "title":
            # v2：模型按公式产出 3 个候选（title/formula/hook），前端点选采纳
            cand_raw = _json_array_from_llm(raw)
            cand_list: List[Dict[str, Any]] = []
            if cand_raw:
                seen: set = set()
                for c in cand_raw:
                    t = str(c.get("title", "")).strip().strip("《》").strip()
                    if not t:
                        continue
                    # 元话术守卫：候选里混进解释文字 → 丢弃该候选
                    if any(m in t for m in _META_OUTPUT_MARKERS):
                        continue
                    raw_len = len(t)
                    is_short_title = (request.context.blueprint or {}).get("story_length") == "short"
                    max_title_len = 25 if is_short_title else 15
                    t = t[:max_title_len]
                    if t in seen:
                        continue
                    seen.add(t)
                    cand_list.append(
                        {
                            "title": t,
                            "formula": str(c.get("formula", "")).strip()[:30],
                            "hook": str(c.get("hook", "")).strip()[:60],
                            "image": str(c.get("image", "")).strip()[:12],
                            "truncated": raw_len > max_title_len,
                            "raw_len": raw_len,
                            "truncated_detail": (
                                f"模型写的标题 {raw_len} 字，超 {max_title_len} 字上限，截断后不成句"
                                if raw_len > max_title_len else ""
                            ),
                            # 熔炉：这条熔的是哪几味料（A 的机制 + B 的反差）。没勾熔炉时为空串，
                            # 界面据此不显示——不许在没熔的时候挂一个看起来像熔过的标签。
                            "fusion": str(c.get("fusion", "")).strip()[:60],
                        }
                    )
            # 本轮条数收口（用户选 3/6/12；未指定时不动）
            cand_list = _apply_title_count(request, cand_list)
            # 分批收口（T-199）：第一次只出 5 条精修；「再补 7 条」与已有候选去重
            cand_list, batch_dropped, batch = _apply_title_batch(request, cand_list)
            hook_pack = hook_state(_title_hook_of(request))
            data["title_ready"] = hook_pack["title_ready"]
            data["title_hook_missing"] = hook_pack["missing"]
            data["title_hook_skipped"] = hook_pack["skipped"]
            data["title_batch"] = batch
            data["title_batch_count"] = len(cand_list)
            data["title_total_target"] = TITLE_TOTAL
            data["title_count_target"] = normalize_title_count(request.title_count) or TITLE_COUNT_DEFAULT
            data["batch_dropped"] = batch_dropped
            # 熔炉实况：熔了哪几本、每本带了什么料；书不够时给 reason，不假装熔过
            data["fusion"] = fusion_meta(_fusion_books_of(request), request.fuse)
            data["reference_fingerprint"] = reference_fingerprint(request.reference_titles)
            if cand_list:
                # 候选打分/排序/处方：0 token，见 _title_verdicts
                bp_t = request.context.blueprint or {}
                category_t = str(bp_t.get("category") or "")
                data.update(
                    _title_verdicts(
                        category_t,
                        cand_list,
                        str(bp_t.get("title") or "").strip(),
                        is_short=is_short_req,
                    )
                )
                # 参考书名 + 榜池的撞梗硬闸门（T-199）：同名/一字之差一律不进推荐。
                # 既有 homogeneity_of 对「候选本身就是榜书」那一条是**跳过**的（自比对必得 1.0），
                # 于是抄榜的那一条以前能顶着「形状合群」被采纳；参考书名更是完全没接闸门。
                clash = title_vote_svc.guards_report(
                    cand_list,
                    normalize_reference_titles(request.reference_titles),
                    board_title_pool(category_t) if category_t else [],
                )
                data["clash_guard"] = clash
                blocked_titles = {
                    str(cand_list[h["index"]].get("title")) for h in clash["dup_hit"]
                }
                if blocked_titles:
                    for row in data["candidates"]:
                        if row["title"] in blocked_titles:
                            row["recommended"] = False
                            row["missing_detail"] = list(row.get("missing_detail") or []) + [
                                "撞梗：与参考书名/榜书同名或一字之差，先换掉这一条"
                            ]
                    if data.get("text") in blocked_titles:
                        data["text"] = next(
                            (r["title"] for r in data["candidates"] if r.get("recommended")), ""
                        )
            else:
                # 降级：模型未按 JSON 输出 → 整体当一个书名（degraded 提示前端）
                title = raw.strip().strip("《》").strip()
                hit = next((m for m in _META_OUTPUT_MARKERS if m in title), None)
                if hit:
                    raise HTTPException(
                        status_code=502,
                        detail=f"AI 未返回有效书名（输出中含「{hit}」，疑似把解释文字当内容）。请补全前置阶段内容后重新生成。",
                    )
                # 把整段散文砍到上限字数当书名，等于往用户书名框里塞半句话——
                # 不像书名的（带句读/换行/超长）一律报出来，让界面说清而不是演成功
                max_title_len = 25 if is_short_req else 15
                if len(title) > max_title_len or re.search(r"[。！？!?；;\n]", title):
                    raise HTTPException(
                        status_code=502,
                        detail="AI 这次没有按候选结构返回书名，输出的是一段说明文字"
                        f"（{len(title)} 字，开头「{title[:18]}」）。请点「重新生成」；"
                        "若反复出现，多为输出被截断或模型未接上，请换模型再试。",
                    )
                data["text"] = title[:max_title_len]
                data["degraded"] = True
        elif stage == "intro":
            # v2：模型按三段式输出 {text, self_check}，自检结果如实返回前端展示
            obj = _json_from_llm(raw)
            intro_text = ""
            if obj:
                sc = obj.get("self_check")
                if isinstance(sc, dict) and sc:
                    data["self_check"] = {str(k): str(v) for k, v in sc.items() if str(v).strip()}
                # 模型换了键名不等于没产出：实测它把正文写在 summary 键里，而旧代码只认 text，
                # 于是把整段裸 JSON 当简介铺进预览（「采纳写入」还能点）。按别名取最长的一段真内容。
                intro_text = max(
                    (str(obj.get(k, "")).strip() for k in _INTRO_TEXT_KEYS), key=len, default=""
                )
            if not intro_text:
                if obj is not None:
                    raise HTTPException(
                        status_code=502,
                        detail="AI 这次没有给出简介正文——返回的 JSON 里 "
                        f"{'、'.join(_INTRO_TEXT_KEYS)} 全是空的。请点「重新生成」；"
                        "连续出现时请缩短「创作来源资料」后重试。",
                    )
                # 完全没出 JSON：可能是散文式简介，兜底入库并如实标降级
                intro_text = raw.strip()
                data["degraded"] = True
            hit = next((m for m in _META_OUTPUT_MARKERS if m in intro_text), None)
            if hit and len(intro_text) < 120:
                raise HTTPException(
                    status_code=502,
                    detail=f"AI 未返回有效简介（输出疑似解释文字：含「{hit}」）。请补全前置阶段内容后重新生成。",
                )
            if len(intro_text) < _INTRO_MIN_CHARS:
                raise HTTPException(
                    status_code=502,
                    detail=f"AI 这次给的「简介」只有 {len(intro_text)} 字，短得不可能是能用的简介"
                    "（本分类在榜简介普遍 100 字起）。请点「重新生成」。",
                )
            if (request.context.blueprint or {}).get("story_length") == "short":
                # 短篇导语硬口径与完成检查同一把尺（含流水账双零信号拦截）
                _problems = _short_lead_problems(intro_text)
                if _problems:
                    raise HTTPException(
                        status_code=502,
                        detail="AI 这次的短篇导语不合格：" + "；".join(_problems) + "。请点「重新生成」。",
                    )
            # V28: 模型偶发把换行双重转义成字面 "\n"（JSON 解析后仍是反斜杠+n 两个字符），
            # 不解码就会原样渲染进简介。解码一次（真实的 "\n" 字面量在本阶段不该出现）。
            if "\\n" in intro_text:
                intro_text = intro_text.replace("\\n", "\n")
            is_short_intro = (request.context.blueprint or {}).get("story_length") == "short"
            max_intro_len = 300 if is_short_intro else 500
            data["text"] = intro_text[:max_intro_len]  # 短篇导语 300 字 / 长篇简介 500 字硬限制
            bp = request.context.blueprint or {}
            data.update(
                _intro_verdict(
                    str(bp.get("category") or ""), str(bp.get("title") or ""), data["text"]
                )
            )
        else:
            obj = _json_from_llm(raw)
            if obj is None:
                # 自动清洗/抢救：带说明前缀或中途截断的 JSON 先逐格救回完整字段，
                # 不再把原文塞进某一格等人工救火（实测付费卡点格装满原始 JSON）。
                salvaged = _salvage_fields_json(raw)
                if len(salvaged) >= 2:
                    obj = salvaged
                    data["degraded"] = True
                    data["salvaged"] = True
                elif _is_meta_output(raw) or _looks_like_raw_json(raw) or is_short_req:
                    # 救不回足够字段：明示失败让用户重新生成，绝不污染格子
                    raise HTTPException(
                        status_code=502,
                        detail=f"AI 未返回「{'节拍与反转大纲' if is_short_req and stage == 'outline' else _stage_label(stage)}」的完整结构化内容"
                        f"（输出疑似截断/说明文字，只救回 {len(salvaged)} 格，已拦截未写入）。"
                        "请点「重新生成」；若反复出现，请缩短「创作来源资料」后重试。",
                    )
                else:
                    # 长篇散文式设计内容才兜底入库，并如实标 degraded
                    data["fields"] = {"self_check": raw.strip()[:500]} if stage == "world" else {"main_goal": raw.strip()[:300]}
                    data["degraded"] = True
            if obj is not None:
                if stage == "category":
                    def _join_tag_field(val: Any) -> str:
                        if isinstance(val, list):
                            return ", ".join(str(x).strip() for x in val if str(x).strip())
                        if isinstance(val, str):
                            return val.strip()
                        return ""

                    def _list_tag_field(val: Any) -> List[str]:
                        if isinstance(val, list):
                            return [str(x).strip() for x in val if str(x).strip()]
                        if isinstance(val, str):
                            return [x.strip() for x in re.split(r"[,，、;；/|]+", val) if x.strip()]
                        return []

                    raw_schemes = obj.get("schemes")
                    schemes_out: List[Dict[str, Any]] = []
                    default_strategies = ["爆款稳妥", "反差混搭", "冷门黑马"]
                    if isinstance(raw_schemes, list):
                        for idx, sc in enumerate(raw_schemes[:3]):
                            if not isinstance(sc, dict):
                                continue
                            sc_genres = _list_tag_field(sc.get("genres") if sc.get("genres") is not None else sc.get("core_genres"))
                            sc_tags = _list_tag_field(sc.get("tags") if sc.get("tags") is not None else sc.get("key_tags"))
                            if not sc_genres and not sc_tags:
                                continue
                            strategy = str(sc.get("strategy") or default_strategies[idx % 3]).strip()[:12]
                            pitch = str(sc.get("pitch") or sc.get("reason") or "").strip()[:120]
                            # 逐项依据：哪个流派/标签来自哪本参考书或选题方向
                            raw_basis = sc.get("basis") if sc.get("basis") is not None else sc.get("依据")
                            if isinstance(raw_basis, list):
                                basis = [str(x).strip()[:80] for x in raw_basis if str(x).strip()][:8]
                            elif isinstance(raw_basis, str) and raw_basis.strip():
                                basis = [x.strip()[:80] for x in re.split(r"[；;\n]+", raw_basis) if x.strip()][:8]
                            else:
                                basis = []
                            schemes_out.append({
                                "id": f"ai_sc_{idx + 1}",
                                "strategy": strategy,
                                "pitch": pitch,
                                "genres": sc_genres[:6],
                                "tags": sc_tags[:8],
                                "basis": basis,
                            })

                    top_genres = _join_tag_field(obj.get("genres") if obj.get("genres") is not None else obj.get("core_genres"))
                    top_tags = _join_tag_field(obj.get("tags") if obj.get("tags") is not None else obj.get("key_tags"))
                    if not top_genres and schemes_out:
                        top_genres = ", ".join(schemes_out[0]["genres"])
                    if not top_tags and schemes_out:
                        top_tags = ", ".join(schemes_out[0]["tags"])

                    data["fields"] = {
                        "channel": str(obj.get("channel", "")),
                        "category": str(obj.get("category", "")),
                        # 两套键名同时给：采纳逻辑认 core_genres/key_tags，
                        # 只给 genres/tags 时全自动分类采纳不回填蓝图（字段名不对齐）
                        "genres": top_genres,
                        "tags": top_tags,
                        "core_genres": top_genres,
                        "key_tags": top_tags,
                    }
                    if schemes_out:
                        data["schemes"] = schemes_out
                else:
                    _cleaned: Dict[str, str] = {}
                    for _k, _v in obj.items():
                        if not isinstance(_v, (str, int, float)) or not str(_v).strip():
                            continue
                        _val = _clean_field_value(str(_v))
                        if _looks_like_raw_json(_val):
                            # 值里嵌了整段 JSON：抢救合并到各格，本格不留原始 JSON
                            for _sk, _sv in _salvage_fields_json(_val).items():
                                _cleaned.setdefault(_sk, _clean_field_value(_sv))
                            continue
                        _cleaned[_k] = _val
                    data["fields"] = _cleaned
                    if is_short_req and stage == "outline":
                        _miss = [k for k in ("starting_point", "core_conflict", "main_goal", "development_stages", "final_direction") if not str(data["fields"].get(k) or "").strip()]
                        if len(_miss) >= 4:
                            raise HTTPException(
                                status_code=502,
                                detail=f"AI 这次的短篇大纲只救回 {5 - len(_miss)}/5 格（缺 {'、'.join(_miss)}），已拦截未写入。请点「重新生成」。",
                            )
                        if _miss:
                            data["degraded"] = True
                            data["missing_fields"] = _miss
                    if is_short_req and stage == "characters":
                        _missing_keys = [k for k in ("protagonist", "antagonist", "growth_path") if not str(data["fields"].get(k) or "").strip()]
                        if _missing_keys:
                            raise HTTPException(
                                status_code=502,
                                detail=f"AI 这次的短篇人设缺必填格：{'、'.join(_missing_keys)}（核心对手 antagonist 是必填）。请点「重新生成」。",
                            )
        data["quality"] = _stage_quality(stage, data, is_short_req)
        return {"code": 0, "message": "success", "data": data}
    except HTTPException:
        # 前置门禁 400 / 输出无效 502 是**故意抛给前端看**的，不能被下面的兜底改写成 500
        # （实测原有的 title/intro 502 元话守卫一直被打成 500，前端只能看到"AI生成失败"）
        raise
    except Exception as e:
        logger.error("generate-stage 失败 stage=%s: %s", stage, e)
        raise HTTPException(status_code=500, detail=f"AI生成失败: {str(e)}")


class TitleHookRequest(BaseModel):
    context: IncubateContext = IncubateContext()
    title_hook: TitleHook = TitleHook()


@router.post("/title/hook")
async def title_hook_check(request: TitleHookRequest):
    """钩子三问的 0-token 状态查询：三项齐才 title_ready=true。

    只给状态、不追问：用户跳过也能起名（前端不拦），只是标成未 ready。
    """
    hook = _merge_title_hook(request.context, request.title_hook)
    state = hook_state(hook)
    return {"code": 0, "message": "success", "data": {
        "title_ready": state["title_ready"],
        "missing": state["missing"],
        "present": state["present"],
        "skipped": state["skipped"],
        "hook": state["hook"],
        "prompt_block": hook_prompt_block(hook),
        "can_skip": True,
    }}


class TitleRenameRequest(BaseModel):
    """改书名：instruction 很可能只是「改书名」，没有目标值 —— 那种情况禁止追问"""
    context: IncubateContext = IncubateContext()
    current_title: str = ""
    instruction: str = ""
    title_hook: Optional[TitleHook] = None
    reference_titles: List[str] = []


def _outline_field(ctx: IncubateContext, key: str) -> str:
    fields = (ctx.stage_contents.get("outline") or {}).get("fields") or {}
    return str(fields.get(key) or "")


@router.post("/title/rename")
async def title_rename(request: TitleRenameRequest):
    """用户说「改书名」但没给值：**不追问**，综合设定自拟新值 + 1-2 句依据。"""
    ctx = request.context
    bp = ctx.blueprint or {}
    hook = _merge_title_hook(ctx, request.title_hook)
    current = (request.current_title or str(bp.get("title") or "")).strip()
    fields = {
        "category": str(bp.get("category") or ""),
        "sell_point": str(bp.get("sell_point") or bp.get("one_line") or bp.get("genre") or ""),
        "core_conflict": _outline_field(ctx, "core_conflict"),
        "hook": str(hook.get("hook") or hook.get("conflict") or hook.get("stage") or ""),
        "current_title": current,
    }
    refs = normalize_reference_titles(request.reference_titles)
    fp_block = fingerprint_block(reference_fingerprint(refs))
    is_short_rename = bp.get("story_length") == "short"
    max_rename_len = 25 if is_short_rename else 15
    messages = [
        {"role": "system", "content": "你是中文爆款标题专家，只输出 JSON，不要追问、不要解释。"},
        {"role": "user", "content": (
            "用户说：「%s」。若这句话没说清要改成什么（例如只说「改书名」），**不要反问**，"
            "综合下列设定自己拟定一个更有点击钩子的新标题（保留核心冲突与爽点，%d 字以内）：\n"
            "- 类型：%s\n- 主题/核心对立：%s\n- 卖点：%s\n- 核心钩子：%s\n- 现有标题：%s\n%s\n"
            '只输出 JSON：{"title": "新标题（不要书名号）", "basis": "1-2 句依据，说明用了哪些设定"}'
            % (
                (request.instruction or "改书名").strip()[:120],
                max_rename_len,
                fields["category"] or "未定", fields["core_conflict"] or "未定",
                fields["sell_point"] or "未定", fields["hook"] or "未定",
                current or "未定", (fp_block + "\n") if fp_block else "",
            )
        )},
    ]
    title, basis, source = "", "", "local"
    try:
        raw = await _call_llm_active(messages, max_tokens=300, temperature=0.5)
        obj = _json_from_llm(raw) or {}
        title = str(obj.get("title") or "").strip().strip("《》").strip()
        basis = str(obj.get("basis") or obj.get("reason") or "").strip()
        hit = next((m for m in _META_OUTPUT_MARKERS if m in title), None)
        if hit:
            title = ""
        if len(title) > max_rename_len:
            title = title[:max_rename_len]
        if title:
            source = "model"
    except Exception as exc:  # noqa: BLE001 - 模型不可用也要给出可用值，绝不空手
        logger.warning("title/rename 模型不可用，走本地兜底：%s", exc)
    if not title or not basis:
        fallback = compose_rename_fallback(fields)
        title = title or fallback["title"]
        basis = basis or fallback["basis"]
    board_titles = board_title_pool(fields["category"]) if fields["category"] else []
    guards = title_vote_svc.guards_report([{"title": title}], refs, board_titles)
    return {"code": 0, "message": "success", "data": {
        "title": title,
        "text": title,
        "basis": basis,
        "source": source,
        "asked_question": False,
        "current_title": current,
        "guards": guards,
        "reference_fingerprint": reference_fingerprint(refs),
    }}


class TitleVoteBrief(BaseModel):
    category: str = ""
    channel: str = ""
    sell_point: str = ""
    core_conflict: str = ""
    hook_world: str = ""


class TitleVoterConfig(BaseModel):
    count: int = title_vote_svc.DEFAULT_VOTER_COUNT
    personas_source: str = "board_corpus"
    seed: int = 0


class TitleVoteRequest(BaseModel):
    novel_id: str = ""
    candidates: List[Dict[str, Any]] = []
    brief: TitleVoteBrief = TitleVoteBrief()
    reference_titles: List[str] = []
    mode: str = "title_only"
    voters: TitleVoterConfig = TitleVoterConfig()


@router.post("/title/vote")
async def title_vote(request: TitleVoteRequest):
    """虚拟读者投票 + 与本地结构分融合（T-199 最值钱的一层）。

    三条硬纪律：
    1. 人设只能来自榜池语料；语料不够就 unavailable，且**不返回任何票**（不造票、不编人设）；
    2. 榜单书名不许混进候选（进了会被闸门判负并排除出融合），榜池只做人设与分布基线；
    3. 模型不可用时显式返回原因，同样不造票。
    """
    candidates = [
        c for c in request.candidates
        if str((c or {}).get("title") or (c or {}).get("name") or "").strip()
    ]
    brief = request.brief.model_dump()
    category = str(brief.get("category") or "").strip()
    refs = normalize_reference_titles(request.reference_titles)
    count = max(1, min(12, int(request.voters.count or title_vote_svc.DEFAULT_VOTER_COUNT)))
    seed = int(request.voters.seed or title_vote_svc.DEFAULT_SEED)
    stats = title_vote_svc.board_pool_stats()
    persona_pack = title_vote_svc.build_personas(
        stats, count=count, seed=seed,
        personas_source=request.voters.personas_source, brief=brief,
    )
    board_titles = board_title_pool(category) if category else []
    guards = title_vote_svc.guards_report(candidates, refs, board_titles)
    p = load_profile(category) if category else None
    local: List[Dict[str, Any]] = []
    for i, c in enumerate(candidates):
        text = str(c.get("title") or c.get("name"))
        if p is not None:
            s = score_title(p, text)
            local.append({"index": i, "title": text, "score": s.score,
                          "max_score": s.max_score, "percentile": s.percentile})
        else:
            local.append({"index": i, "title": text, "score": None,
                          "max_score": None, "percentile": None})
    quota = title_vote_svc.quota_check(
        candidates,
        lengths_band=(p.title_len_p10, p.title_len_p90) if p is not None else None,
    )
    pool_size = int(persona_pack["persona_source"].get("pool_size") or 0)
    data: Dict[str, Any] = {
        "candidates": [{"index": i, "title": str(c.get("title") or c.get("name"))}
                       for i, c in enumerate(candidates)],
        "persona_source": persona_pack["persona_source"],
        "personas": persona_pack["personas"],
        "mode": request.mode if request.mode in title_vote_svc.VOTE_MODES else "title_only",
        "weights": {
            "w_local": title_vote_svc.W_LOCAL,
            "w_vote": title_vote_svc.W_VOTE,
            "formula": "final = w_local * local_score + w_vote * vote_norm",
            "vote_norm": "votes / max(votes)",
        },
        "guards": {**guards, "quota_check": quota},
        "local_scores": local,
        "unavailable": persona_pack.get("unavailable"),
        "voters": [],
        "tally": [],
        "fusion": [],
        "disclaimer": title_vote_svc.vote_disclaimer(pool_size),
    }
    if not candidates:
        data["unavailable"] = {"reason": "no_candidates", "detail": "没有候选书名可投"}
        return {"code": 0, "message": "success", "data": data}
    if data["unavailable"]:
        return {"code": 0, "message": "success", "data": data}

    async def ask(messages: List[Dict[str, str]]) -> str:
        # temperature 压到 0.2：投票要的是可重复，不是文采
        return await _call_llm_active(messages, max_tokens=200, temperature=0.2)

    collected = await title_vote_svc.collect_votes(
        candidates, persona_pack["personas"], ask, brief, data["mode"]
    )
    by_id = {str(p_i.get("id")): p_i for p_i in persona_pack["personas"]}
    data["voters"] = [
        {**vote,
         "identity": (by_id.get(str(vote.get("voter"))) or {}).get("identity", ""),
         "taste": (by_id.get(str(vote.get("voter"))) or {}).get("taste", [])}
        for vote in collected["votes"]
    ]
    data["vote_errors"] = collected["errors"]
    if not collected["valid"]:
        data["unavailable"] = {
            "reason": "model_unavailable",
            "detail": "投票模型不可用：" + ("；".join(collected["errors"][:3]) or "无有效票"),
        }
        return {"code": 0, "message": "success", "data": data}
    tally = title_vote_svc.tally_votes(
        candidates, collected["valid"], len(persona_pack["personas"])
    )
    data["tally"] = tally["tally"]
    data["votes_cast"] = tally["votes_cast"]
    data["voter_count"] = tally["voter_count"]
    data["fusion"] = title_vote_svc.fuse(
        candidates, local, tally["tally"], len(persona_pack["personas"]),
        guards["blocked_indexes"],
    )
    return {"code": 0, "message": "success", "data": data}


class FieldShapeCheckRequest(BaseModel):
    """整模块形状验收（0 token 本地判定）：把橙牌和「只补缺项」的入口还给重进阶段的用户"""
    stage: str
    fields: Dict[str, str] = {}


@router.post("/field-shape-check")
async def field_shape_check(request: FieldShapeCheckRequest):
    """一次算回整模块每格的缺项。

    验收结果原本只活在面板的 useState 里，刷新即消失：实测重进世界观阶段后
    12 个格子全在、橙牌 0 条、「只补缺项」按钮 0 个，尽管后端判定仍有 21 格不过。
    缺陷从脸上消失 = 用户以为它过了；而没有验收态就没有重写入口。
    """
    cells: List[Dict[str, Any]] = []
    no_criteria: List[str] = []
    failed: List[str] = []
    for key, raw in (request.fields or {}).items():
        text = str(raw or "").strip()
        criteria = has_criteria(key)
        if not text:
            continue
        if not criteria:
            no_criteria.append(key)
            cells.append({"key": key, "criteria": False, "passed": None, "missing": []})
            continue
        missing = check_field(key, text, request.fields)
        if missing:
            failed.append(key)
        cells.append(
            {
                "key": key,
                "criteria": True,
                "passed": not missing,
                "missing": missing,
                "directive": rewrite_directive(key, missing),
            }
        )
    notes: List[str] = []
    if no_criteria:
        notes.append(
            f"这 {len(no_criteria)} 格还没有可机械检查的判据（{'、'.join(no_criteria)}）——未检测不等于通过"
        )
    return {
        "code": 0,
        "message": "success",
        "data": {
            "stage": request.stage,
            "cells": cells,
            "failed": len(failed),
            "checked": len(cells),
            "tokens_spent": 0,
            "notes": notes,
        },
    }


# ============ 双流派融合④：上下文自动压缩（滚动摘要） ==============================
# agentic 对话流没有流水线的「阶段边界」，聊到第 20 轮时会同时踩三个坑：
#   ① token 预算被历史吃掉（后端硬截 12 条，等于悄悄丢上下文）；
#   ② 模型注意力被稀释，越聊越像在敷衍；
#   ③ 每次都把整段历史重发一遍，同样的钱花第二遍。
# 对策：超出预算就把「较早的历史」压成一段滚动摘要留着，只让最近几轮走原文。
# 摘要按「被压缩内容的 sha1」缓存——前缀不变就不重复烧模型（同一轮多刷页面也不重算）。
_CTX_COMPRESS_MIN_CHARS = 6000       # 历史总字数超过这个值才值得压缩
_CTX_KEEP_RECENT_TURNS = 6           # 最近 N 条保留原文，不进摘要
_CTX_COMPRESS_BATCH = 4              # 压缩边界按 4 条对齐：每来一条就重压等于白压
_CTX_SUMMARY_CACHE_CAP = 128         # 摘要缓存条目上限（LRU）

_ctx_summary_cache: "OrderedDict[str, str]" = OrderedDict()


def _ctx_summary_key(stage: str, older: List[Dict[str, str]]) -> str:
    """摘要缓存键：只要被压缩的那段前缀没变，摘要就可以复用。"""
    joined = "\n".join(f"{h.get('role', '')}:{h.get('content', '')}" for h in older)
    return sha1_text(f"{stage}|{joined}")[:20]


async def compress_chat_history(
    history: List[Dict[str, str]],
    stage_label: str = "",
) -> Tuple[List[Dict[str, str]], str]:
    """把长对话压成「滚动摘要 + 最近若干轮原文」。

    返回 (送进模型的 history, 摘要文本)。未触发压缩时摘要为空串、history 原样返回。
    """
    if not history:
        return history, ""
    total_chars = sum(len(str(h.get("content") or "")) for h in history)
    if total_chars < _CTX_COMPRESS_MIN_CHARS or len(history) <= _CTX_KEEP_RECENT_TURNS:
        return history, ""

    # 压缩边界按 batch 对齐：否则每来一条新消息前缀就整体挪一格，
    # 摘要缓存全部作废——等于每轮都重新烧一遍模型（还不如不压缩）。
    compressable = len(history) - _CTX_KEEP_RECENT_TURNS
    if compressable < _CTX_COMPRESS_BATCH:
        return history, ""
    split = (compressable // _CTX_COMPRESS_BATCH) * _CTX_COMPRESS_BATCH
    older = history[:split]
    recent = history[split:]

    key = _ctx_summary_key(stage_label, older)
    cached = _ctx_summary_cache.get(key)
    if cached:
        _ctx_summary_cache.move_to_end(key)
        return recent, cached

    transcript = "\n".join(
        f"{'作者' if h.get('role') == 'user' else 'AI'}：{str(h.get('content') or '')[:600]}"
        for h in older
    )
    messages = [
        {
            "role": "system",
            "content": (
                "你在为一段小说孵化对话做滚动摘要，供后续轮次续接上下文用。"
                "只输出摘要正文，不要标题、不要客套、不要复述指令。"
            ),
        },
        {
            "role": "user",
            "content": (
                f"阶段：{stage_label or '未知'}\n\n"
                f"【对话记录】\n{transcript}\n\n"
                "请用 300 字以内压缩这段对话，必须保留：\n"
                "1) 已确定的结论与决定（书名/设定/方向，必须带具体值，不许写成「讨论了创作方向」）；\n"
                "2) 悬而未决的问题与正在推进的方向；\n"
                "3) 作者的偏好与禁忌（明确说过不要什么的，必须逐条留下来）。\n"
                "丢弃客套、重复试探和被否决的方案。"
            ),
        },
    ]
    try:
        summary = await _call_llm_active(messages)
    except Exception as e:  # 压缩失败不应该让对话挂掉：退回原样，宁可多花 token
        logger.warning("chat 上下文压缩失败 stage=%s: %s", stage_label, e)
        return history, ""
    # T-312：摘要原样透传（用户原话「思考过程必须完整」）。
    # 上游给什么就进什么：不删行、不替换、不翻译，只判空。
    summary = summary or ""
    if not summary.strip():
        return history, ""

    _ctx_summary_cache[key] = summary
    _ctx_summary_cache.move_to_end(key)
    while len(_ctx_summary_cache) > _CTX_SUMMARY_CACHE_CAP:
        _ctx_summary_cache.popitem(last=False)
    logger.info(
        "chat 上下文压缩：%d 轮 %d 字 → 摘要 %d 字 + 最近 %d 轮原文",
        len(older), total_chars, len(summary), len(recent),
    )
    return recent, summary


def reset_ctx_summary_cache() -> None:
    """测试用：清空摘要缓存。"""
    _ctx_summary_cache.clear()


# ---------- T-364：孵化对话的联网三态（与全局 ai.py:1889 的 web_flag 同口径） ----------
# 关闭档两层：① 工具面级（T-404）—— web_search=False 随 spawn 进内核，
# 插件据此不注册浏览器工具 + 拒绝 web_search/web_fetch，模型根本调不动；
# ② 提示词级（T-364 原样保留）—— 再给一条明确指令，让模型如实说「需要联网」而不是硬编来源。
_WEB_OFF_DIRECTIVE = (
    "\n\n【本轮联网已关闭】用户关掉了联网检索：不要调用任何联网工具"
    "（web_search / web_fetch / reach_* 一律不用），只用已有知识与上文内容回答；"
    "如果问题确实需要外部最新资料，就直说需要联网，不要编造来源。"
)


async def _forced_web_evidence(query: str) -> str:
    """强制联网档：本进程先检索，把**真实**来源连同引用要求注入 system。

    为什么不在内核里「强制」：内核的 web 工具是「模型自己决定要不要调」的工具，
    「强制」要求的是**这一轮一定发生过一次检索**（哪怕模型不打算搜），所以只在本进程里
    先检索、把真实来源写进 system。（T-404 之后 run_assistant_task 有了 web_search 参数，
    但它只会把「关」落到实处，不会让内核替我们强制检索。）
    检索失败如实降级为空块，绝不编造来源（宁可回「没查到」也不假引用）。
    """
    try:
        from app.services.local_browser_search import web_search_payload

        payload = await web_search_payload(query, max_results=5)
    except Exception as e:  # noqa: BLE001 - 检索失败不得影响对话本身
        logger.warning("[IncubateChat] 强制联网检索失败：%s", type(e).__name__)
        return ""
    rows = payload.get("results") or []
    if not rows:
        logger.info("[IncubateChat] 强制联网检索无结果，按无来源回答")
        return ""
    lines = ["\n\n【联网检索结果】（用户选择了强制联网：回答必须引用下列来源，并写出链接）"]
    for idx, row in enumerate(rows[:5], 1):
        lines.append(
            f"{idx}. {row.get('title', '')} — {row.get('url', '')}\n"
            f"   {(row.get('snippet') or '')[:200]}"
        )
    logger.info("[IncubateChat] 强制联网检索到 %d 条来源", min(len(rows), 5))
    return "\n".join(lines)


def _incubate_memory_scope(request: "AssistantRequest") -> str:
    """孵化面板本轮记忆归属：已转化 novel 优先，其次 project，兜底解析会话键。"""
    from app.core.memory_scope import resolve_scope

    project_id = (getattr(request, "project_id", "") or "").strip()
    if not project_id:
        csid = (getattr(request, "chat_session_id", "") or "").strip()
        if csid.startswith("incubation-"):
            project_id = csid[len("incubation-"):]
    return resolve_scope(
        novel_id=(getattr(request, "novel_id", "") or "").strip() or None,
        project_id=project_id or None,
    )


async def _prepare_incubate_chat_messages(request: AssistantRequest) -> tuple[list[dict[str, str]], str]:
    """组装孵化助手对话的完整上下文与提示词（供流式与非流式统一共用）。"""
    anchors = request.anchors or {}
    anchor_bits = [
        f"频道：{anchors.get('channel', '')}" if anchors.get("channel") else "",
        f"分类：{anchors.get('category', '')}" if anchors.get("category") else "",
        f"核心流派：{'、'.join(anchors.get('genres') or [])}" if anchors.get("genres") else "",
        f"关键标签：{'、'.join(anchors.get('tags') or [])}" if anchors.get("tags") else "",
        f"书名：{anchors.get('title', '')}" if anchors.get("title") else "",
        f"一句话概念：{anchors.get('one_liner', '')}" if anchors.get("one_liner") else "",
    ]
    anchor_text = "；".join([b for b in anchor_bits if b])

    context_block = ""
    ctx = (request.context_text or "").strip()
    if ctx:
        context_block = f"\n\n【孵化上下文（本项目已确定的内容，诊断时必须交叉对照，发现前后矛盾要明确指出）】\n{ctx[:6000]}"

    user_msg = (request.content or "").strip() or "（用户没有输入文字）"
    stage_content = user_msg
    stage_label = _stage_label(request.stage)

    # 快捷指令/结构化动作统一支持流式处理
    action_meta = {
        "analyze": ("分析当前内容", "分析它是什么、亮点与不足"),
        "problems": ("发现问题", "逐条列出问题与风险点"),
        "suggest": ("提出建议", "给出具体可执行的改进建议"),
        "improve": ("帮我完善", "把内容完善得更完整具体"),
        "regenerate": ("重新生成", "换个角度重新生成一份建议"),
        "draft": ("起草本阶段内容", "依据作品定位直接起草 3 个可直接采用的候选方案"),
    }
    _action_extra = ""
    if request.action in action_meta:
        meta = action_meta[request.action]
        if request.action == "draft":
            if not user_msg or user_msg in ("（用户没有输入文字）", "（当前阶段还没有内容）"):
                stage_content = f"任务：{meta[0]}——{meta[1]}。\n\n当前阶段还没有内容，请依据作品定位与上下文，直接为当前「{stage_label}」阶段起草 3 个完整、具体、可直接采用的候选方案。"
            else:
                stage_content = f"任务：{meta[0]}——{meta[1]}。\n\n当前「{stage_label}」内容：\n{user_msg}\n\n请在保留核心创意的基础上进一步强化并给出 3 个方向明显不同且可直接采用的候选方案。"
            _action_extra = (
                "\n\n【起草硬性要求】"
                "\n- 3 个候选必须方向明显不同：一个稳妥变体、一个大胆颠覆、一个跨界嫁接，禁止同质化。"
                "\n- 禁止套路名词堆砌；每个候选必须落到具体的设定/机制/冲突上，不许空喊概念。"
                "\n- 说明创作思路与取舍理由。"
            )
            if request.stage == "source":
                _action_extra += (
                    "\n- 每条候选 100-160 字，必须包含三层："
                    "①反常识的核心设定或金手指（具体可操作，必须写明它的代价/限制）；"
                    "②由此产生的主要冲突与爽点钩子（谁在压制主角、主角靠什么反击）；"
                    "③一句话点明与市面同类的差异点。"
                )
        else:
            stage_content = f"任务：{meta[0]}——{meta[1]}。\n\n当前「{stage_label}」内容：\n{user_msg}"
            _action_extra = (
                "\n\n【输出格式规范】"
                "\n- 请分层清晰输出：首先给出【AI分析】，客观指出亮点与核心问题；然后给出【AI建议】；最后给出序号排列的【AI候选方案】（若适用）。"
            )

    history: list[dict[str, str]] = []
    for h in (request.history or [])[-12:]:
        role = str(h.get("role", "")).strip()
        text = str(h.get("content", "")).strip()
        if role in ("user", "assistant") and text:
            history.append({"role": role, "content": text[:2000]})
    history, rolling_summary = await compress_chat_history(history, stage_label)
    summary_block = (
        f"\n\n【前面对话的滚动摘要（更早轮次已压缩）】\n{rolling_summary}"
        if rolling_summary
        else ""
    )
    methodology_block = ""
    if (request.novel_id or "").strip():
        try:
            from app.services.methodology.context_provider import (
                build_copilot_methodology_context,
            )
            methodology_block = await build_copilot_methodology_context(
                request.novel_id.strip(), user_msg
            )
        except Exception as e:
            logger.warning("assistant chat 注入方法论上下文失败 novel_id=%s: %s", request.novel_id, e)

    # 记忆隔离：同项目新对话共享 project 归属情节+策展+global 作者级记忆，
    # 不同项目互不可见（此前孵化面板完全不注入长期记忆）。
    memory_block = ""
    try:
        from app.api.ai import _memory_recall_for_turn

        memory_block, _mem_ledger = _memory_recall_for_turn(
            user_msg, scope_key=_incubate_memory_scope(request))
    except Exception as e:
        logger.warning("assistant chat 注入记忆失败: %s", e)

    web_evidence_block = ""
    if request.web_search is True:
        web_evidence_block = await _forced_web_evidence(user_msg)
    elif request.web_search is False:
        web_evidence_block = _WEB_OFF_DIRECTIVE

    from app.core.prompt_skeletons import INCUBATE_ASSISTANT_CHAT, render_skeleton
    from app.core.prompt_registry import get_prompt
    _chat_persona = get_prompt("incubate_assistant_chat", INCUBATE_ASSISTANT_CHAT)
    _critic_preamble = (
        "\n\n【立场要求 —— 你是挑剔的资深主编，不是捧场的读者】"
        "\n- 禁止空洞夸奖（「很棒」「很有创意」「非常好」一律不许出现）；先找问题，再谈可取之处。"
        "\n- 每次回复必须至少指出 1 个真实存在的问题、风险或可强化的点；用用户内容中的具体细节作为依据。"
        "\n- 发现根本性缺陷时直说「建议重做这一块」，不要委婉绕弯；用户的想法有问题就要明说为什么有问题。"
        "\n- 与「孵化上下文」矛盾的内容必须点名指出（哪个阶段冲突、冲突在哪）。"
    )
    _injected_context = (
        (f"\n作品定位：{anchor_text}。" if anchor_text else "")
        + (
            f"\n\n【当前「{stage_label}」阶段内容】\n{(request.context_text or '')[:4000]}"
            if not ctx and request.stage != "source"
            else ""
        )
        + context_block
        + summary_block
        + methodology_block
        + (f"\n\n{memory_block}" if memory_block else "")
        + web_evidence_block
        + _critic_preamble
        + _action_extra
    )
    system_text = render_skeleton(
        _chat_persona, INCUBATE_ASSISTANT_CHAT,
        stage_label=stage_label,
        injected_context=_injected_context,
    )
    messages: list[dict[str, str]] = [{"role": "system", "content": system_text}]
    messages.extend(history)
    messages.append({"role": "user", "content": stage_content})
    return messages, stage_content


@router.post("/assistant/stream")
async def assistant_stream(request: AssistantRequest):
    """统一 AI 助手（SSE 真流式）：打字机逐字出字 + 思考过程与工具状态下发。"""
    import dataclasses as _dc
    import json as _json
    from fastapi.responses import StreamingResponse
    from app.core import dsh_bridge
    from app.api.ai import _flatten_messages_for_dsh
    from app.core.llm_helper import (
        OPENAI_COMPATIBLE_PROVIDERS,
        _stream_with_key_rotation,
        get_active_model_id,
        get_model_credentials,
        load_model_config,
        refresh_credentials,
        stream_ollama_native,
    )

    messages, _ = await _prepare_incubate_chat_messages(request)

    def _json_safe(obj):
        if _dc.is_dataclass(obj) and not isinstance(obj, type):
            return _dc.asdict(obj)
        if isinstance(obj, dict):
            return {k: _json_safe(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [_json_safe(v) for v in obj]
        return obj

    def _resolve_fallback_model() -> tuple[str, str, str, str]:
        refresh_credentials()
        cfg = load_model_config()
        target_id = (request.model_id or "").strip() or get_active_model_id() or cfg.get("activeModelId", "") or cfg.get("defaultModelId", "")
        matched = None
        for m in cfg.get("models", []):
            if target_id and (m.get("id") == target_id or m.get("modelId") == target_id):
                matched = m
                break
        _want_provider = (request.provider or "").strip().lower()
        if matched is None and _want_provider:
            for m in cfg.get("models", []):
                if str(m.get("provider") or "").strip().lower() == _want_provider:
                    matched = m
                    break
        if matched is None:
            for m in cfg.get("models", []):
                if m.get("isDefault"):
                    matched = m
                    break
        if matched is None and cfg.get("models"):
            matched = cfg["models"][0]
        prov = str((matched or {}).get("provider") or "deepseek")
        mod = str((matched or {}).get("modelId") or (matched or {}).get("id") or "")
        key = str((matched or {}).get("apiKey") or "")
        url = str((matched or {}).get("baseUrl") or "")
        actual_key, actual_url, actual_model = get_model_credentials(prov, mod)
        _key_out = key or actual_key
        _url_out = url or actual_url
        # payload 临时覆盖只盖绑定 provider（未声明绑定则盖解析出的这家）
        if not _want_provider or _want_provider == prov.strip().lower():
            if (request.apiKey or "").strip():
                _key_out = request.apiKey.strip()
            if (request.baseUrl or "").strip():
                _url_out = request.baseUrl.strip()
        return prov, _key_out, _url_out, (actual_model or mod)

    async def _event_generator():
        emitted_content = False
        need_fallback = False
        answer_parts: list[str] = []
        try:
            async for evt in dsh_bridge.run_assistant_stream(
                _flatten_messages_for_dsh(messages),
                tier=_incubate_entry_tier(),
                timeout_s=110.0,
                novel_id=(request.novel_id or "").strip() or None,
                web_search=request.web_search,
                author_rules=(request.author_rules is not False),
                chat_session_id=(
                    (request.chat_session_id or "").strip()
                    or new_session_id("incubate")
                ),
                model_id=(request.model_id or "").strip() or None,
                model_provider=(request.provider or "").strip() or None,
                api_key=(request.apiKey or "").strip(),
                override_provider=(request.provider or "").strip(),
                base_url=(request.baseUrl or "").strip(),
            ):
                evt_type = (evt or {}).get("type") if isinstance(evt, dict) else ""
                # 孵化流式 step usage 落账（残留第 6 项）：此前消费端不处理
                # step_end，孵化流量整段不进 llm_token_logs。
                if (
                    evt_type == "status"
                    and str((evt or {}).get("phase") or "") == "step_end"
                ):
                    dsh_bridge.record_dsh_step_usage(
                        evt.get("usage"),
                        model_id=(request.model_id or "").strip(),
                        provider=(request.provider or "").strip(),
                    )
                if evt_type == "content" and (evt or {}).get("content"):
                    emitted_content = True
                    answer_parts.append(str(evt.get("content") or ""))
                if (
                    evt_type == "error"
                    and not emitted_content
                    and str((evt or {}).get("status") or "") in (
                        dsh_bridge.STATUS_SPAWN_ERROR,
                        dsh_bridge.STATUS_CAPABILITY_GAP,
                        dsh_bridge.STATUS_NONZERO_EXIT,
                    )
                ):
                    logger.warning(
                        "[IncubateAssistantStream] DSH 内核暂不可用 (status=%s)，自动回退至 llm_helper 流式对话",
                        (evt or {}).get("status"),
                    )
                    need_fallback = True
                    break
                yield f"data: {_json.dumps(_json_safe(evt), ensure_ascii=False, default=str)}\n\n"
        except Exception as e:
            logger.error("[IncubateAssistantStream] DSH 流式异常: %s", e)
            if not emitted_content:
                need_fallback = True
            else:
                err_frame = {"type": "error", "content": "AI 对话暂时不可用，请稍后重试"}
                yield f"data: {_json.dumps(err_frame, ensure_ascii=False)}\n\n"
                return

        if not need_fallback:
            # 记忆写入按项目归属（同项目新对话可召回；失败不影响已下发回复）
            try:
                from app.api.ai import _remember_assistant_turn

                _remember_assistant_turn(
                    (request.content or "").strip(),
                    "".join(answer_parts),
                    novel_id=(request.novel_id or "").strip() or None,
                    session_key=(request.chat_session_id or "").strip() or None,
                    scope_key=_incubate_memory_scope(request),
                )
            except Exception as e:
                logger.warning("assistant stream 记忆写入失败: %s", e)
            return

        # 降级通道：直接走 llm_helper 统一流式网关
        try:
            prov, actual_key, actual_url, actual_model = _resolve_fallback_model()
            if prov == "ollama":
                async for chunk in stream_ollama_native(actual_url, actual_model, messages, 0.7):
                    yield chunk
            elif prov in OPENAI_COMPATIBLE_PROVIDERS or prov == "google":
                stream_url = actual_url
                if prov == "google" and "generativelanguage.googleapis.com" in (stream_url or "").lower():
                    trimmed = stream_url.rstrip("/")
                    if not trimmed.endswith("/openai"):
                        stream_url = trimmed + ("/v1beta/openai" if trimmed.endswith(".com") else "/openai")
                async for chunk in _stream_with_key_rotation(
                    actual_key,
                    stream_url,
                    actual_model,
                    messages,
                    temperature=0.7,
                    max_tokens=4096,
                    provider=prov,
                ):
                    yield chunk
            else:
                yield f"data: {_json.dumps({'type': 'error', 'content': '当前模型暂不支持流式对话，请切换其他模型重试'}, ensure_ascii=False)}\n\n"
                yield f"data: {_json.dumps({'type': 'done'}, ensure_ascii=False)}\n\n"
        except Exception as fb_err:
            logger.error("[IncubateAssistantStream] 回退流式异常: %s", fb_err)
            yield f"data: {_json.dumps({'type': 'error', 'content': 'AI 对话暂时不可用，请稍后重试'}, ensure_ascii=False)}\n\n"
            yield f"data: {_json.dumps({'type': 'done'}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        _event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/assistant")
async def assistant(request: AssistantRequest):
    """统一 AI 助手：结构化输出（AI分析 / AI建议 / AI候选 三分区）+ 多轮对话（action=chat）"""
    action_meta = {
        "analyze": ("分析当前内容", "分析它是什么、亮点与不足"),
        "problems": ("发现问题", "逐条列出问题与风险点"),
        "suggest": ("提出建议", "给出具体可执行的改进建议"),
        "improve": ("帮我完善", "把内容完善得更完整具体"),
        "regenerate": ("重新生成", "换个角度重新生成一份建议"),
        # 起草：阶段内容为空时也能用——AI 依据作品定位直接产出本阶段初稿候选
        "draft": ("起草本阶段内容", "依据作品定位直接起草 3 个可直接采用的候选方案"),
    }
    meta = action_meta.get(request.action, action_meta["analyze"])

    # 作品定位上下文：让 AI 输出贴合频道/分类/流派/标签，而不是泛泛而谈
    anchors = request.anchors or {}
    anchor_bits = [
        f"频道：{anchors.get('channel', '')}" if anchors.get("channel") else "",
        f"分类：{anchors.get('category', '')}" if anchors.get("category") else "",
        f"核心流派：{'、'.join(anchors.get('genres') or [])}" if anchors.get("genres") else "",
        f"关键标签：{'、'.join(anchors.get('tags') or [])}" if anchors.get("tags") else "",
        f"书名：{anchors.get('title', '')}" if anchors.get("title") else "",
        f"一句话概念：{anchors.get('one_liner', '')}" if anchors.get("one_liner") else "",
    ]
    anchor_text = "；".join([b for b in anchor_bits if b])

    # 孵化阶段上下文（蓝图 + 各阶段内容 + 来源资料摘要）：
    # 让助手识别当前孵化进度，做跨阶段诊断，而不是孤立地看当前阶段一段文字
    context_block = ""
    ctx = (request.context_text or "").strip()
    if ctx:
        context_block = f"\n\n【孵化上下文（本项目已确定的内容，诊断时必须交叉对照，发现前后矛盾要明确指出）】\n{ctx[:6000]}"

    # 反盲从立场（所有动作共享）：主编式挑剔反馈，禁止无脑赞同
    _critic_preamble = (
        "\n\n【立场要求 —— 你是挑剔的资深主编，不是捧场的读者】"
        "\n- 禁止空洞夸奖（「很棒」「很有创意」「非常好」一律不许出现）；先找问题，再谈可取之处。"
        "\n- 每次回复必须至少指出 1 个真实存在的问题、风险或可强化的点；用用户内容中的具体细节作为依据。"
        "\n- 发现根本性缺陷时直说「建议重做这一块」，不要委婉绕弯；用户的想法有问题就要明说为什么有问题。"
        "\n- 与「孵化上下文」矛盾的内容必须点名指出（哪个阶段冲突、冲突在哪）。"
    )
    # 空输入起草场景：没有内容可挑剔，挑剔立场换成创意标准（否则模型只会输出四平八稳的保守点子）
    _is_blank_draft = request.action == "draft" and not (request.content or "").strip()
    _critic_for_action = "" if _is_blank_draft else _critic_preamble

    # 起草场景的创意标准：所有阶段通用底线
    _draft_extra = ""
    if request.action == "draft":
        _draft_extra = (
            "\n\n【起草硬性要求】"
            "\n- 3 个候选必须方向明显不同：一个稳妥变体、一个大胆颠覆、一个跨界嫁接，禁止同质化。"
            "\n- 禁止套路名词堆砌；每个候选必须落到具体的设定/机制/冲突上，不许空喊概念。"
            "\n- analysis 字段用于说明创作思路与取舍理由（不是挑用户毛病）。"
        )
        if request.stage == "source":
            # 灵感构思：网文创意的具体质量标准
            _draft_extra += (
                "\n- 每条候选 100-160 字，必须包含三层："
                "①反常识的核心设定或金手指（具体可操作，必须写明它的代价/限制）；"
                "②由此产生的主要冲突与爽点钩子（谁在压制主角、主角靠什么反击）；"
                "③一句话点明与市面同类的差异点。"
                "\n- 禁止把泛滥设定（无敌流、签到、系统送礼、龙王赘婿式打脸）直接当创意；"
                "如用户想法含此类元素，必须做一层反转或跨界嫁接改造后再给。"
                "\n- 可参考素材库中榜单书的题材趋势，但创意必须与它们错位，不是模仿它们。"
            )
            if not _is_blank_draft:
                # 用户已有文字：扩展必须长在用户的想法上，不许另起炉灶
                _draft_extra += (
                    "\n- 用户已写下自己的想法：3 个候选必须保留其核心创意，"
                    "做具体化与强化（把金手指/冲突落到可执行的机制上、补上代价与差异点），"
                    "而不是另起炉灶给三个不相关的新点子。"
                )

    # V28: 书名与简介阶段专项——上榜硬门槛（诊断宁严勿松、输出精简、重写带候选）
    # V28.1: 阈值经 2220 本番茄在榜书实证校准——书名超 15 字仅 0.05%；简介中位 315 字、
    # 80% 超 200 字（原 ≤200 门槛会误杀在榜主流简介）；AI 套话句式在真实简介出现率 0%；
    # 真实简介共性 = 主角有名有姓 + 具体数字/场景 + 标签行开场（【求生+群像+卡牌】式）
    _ti_block = ""
    if request.stage == "title":
        if request.action in ("analyze", "problems"):
            _ti_block = (
                "\n\n【书名与简介·上榜硬门槛（依据 2220 本番茄在榜书实证统计，宁严勿松）】"
                "\nanalysis 第一行必须是判定：「上榜判定：不达标」或「上榜判定：勉强达标」——没有「达标」这个选项，拿不准就判不达标。"
                "\n判定依据（analysis 逐条对照，每条一句话+引用原稿具体字句为证，最多 5 条；advice 一句话指出离上榜最远的一项；candidates 留空数组）："
                "\n书名（在榜实证：中位 14 字，超 15 字占比 0.05%）：①≤15 字且含具体名词/题材信号（泛词堆叠即不达标）②有记忆点（反差/悬念/冲突至少其一；在榜常见句式=冒号双段式 32%、开局/我在类身份词 15%、问号 10%）③与同赛道在榜书名有区分度（撞梗即不达标）。"
                "\n简介（在榜实证：中位 315 字、80% 超 200 字）：①首句必须是钩子（危机/反差/悬念）或高信息密度标签行（【求生+群像+卡牌+王道】式），纯背景说明铺陈即不达标 ②主角有名有姓，且至少含一个具体数字或具体场景（在榜惯例：七天后没人信/百亿物资/钢铁洪流——全抽象宣言即不达标）③金手指具体可见且写明代价 ④≤500 字且无设定堆砌 ⑤出现「在这个…的世界」「谁掌握…谁就是…」等套话句式即不达标（在榜真实简介出现率 0%）。"
            )
        elif request.action in ("improve", "regenerate"):
            _ti_block = (
                "\n\n【书名与简介·重写硬要求（依据 2220 本在榜书实证校准）】"
                "\nanalysis：≤3 条指出原稿致命伤（对照硬门槛，引用原稿字句），不超过 100 字。"
                "\n硬门槛——书名：≤15 字、含具体名词/题材信号、有反差或悬念记忆点、避开同赛道在榜书名（可参考在榜句式：冒号双段式/开局体/问号体）；"
                "简介：250~400 字（在榜主流区间）、主角有名有姓、首句钩子或标签行开场、至少一个具体数字或场景、金手指具体含代价；"
                "禁止泛词堆叠、禁止纯背景铺陈开场、禁止「在这个…的世界」「谁掌握…谁就是…」类套话（在榜简介 0% 使用）。"
                "\ncandidates：书名给 5 个候选（全部 ≤15 字、方向各异，每个后附 ≤10 字说明踩中哪个记忆点）；"
                "简介给 2 个完整重写（每个 250~400 字：有名有姓的主角+首句钩子+具体金手指+代价+至少一个具体场景/数字）。"
                "\nadvice：一句话说明这批候选的上榜逻辑。解释文字必须比候选短。"
            )

    # 多轮对话（action=chat）：真实调用模型，携带完整对话历史 + 孵化上下文
    if request.action == "chat":
        # ---- T-137：引擎选择点（孵化对话入口）----
        #   T-297：引擎只剩 dsh —— 整轮对话交给内核（agent 流）；未设开关 / 历史取值
        #   （含 legacy）/ 拼错的值都由 dsh_bridge 统一按 dsh 解析（+ 一条中性日志）。
        #   T-304：解析器不再抛配置错误，原来那圈 except 守卫不可达，已删。
        #   T-310：里面那层「_chat_engine 是不是 dsh」的守卫恒真（取值只剩 dsh），已去掉；
        #          引擎解析这一次调用保留（旧配置值回落时记一条中性日志），算出来的值
        #          直接进响应体的 engine 字段。
        #   档位永远按入口取（INCUBATE_ENTRY → incubation），请求体里的 tier 无人读取。
        from app.core import dsh_bridge

        _chat_engine = dsh_bridge.assistant_engine_for_entry(INCUBATE_ENTRY)
        messages, stage_content = await _prepare_incubate_chat_messages(request)
        try:
            # ---- dsh：整轮交给内核（与全局/创作同一条思考链路）----
            # 上下文只做形状转换（system 段 + 历史 + 本轮用户话），不重建、不裁剪。
            from app.api.ai import _flatten_messages_for_dsh, _gate_payload, _kernel_failure

            _req_model = (request.model_id or "").strip()
            _dsh_res = await dsh_bridge.run_assistant_task(
                _flatten_messages_for_dsh(messages),
                # 档位按入口（incubation），不写死、不读请求体
                tier=_incubate_entry_tier(),
                timeout_s=110.0,
                model_id=(_req_model or None),
                # T-132：当前作品随会话进内核（插件以控制字段 scope_novel_id 回门禁）
                novel_id=(request.novel_id or "").strip() or None,
                # T-404：把「关」从提示词级变成工具面级。三态原样交下去，只有 False 会真禁网
                # （None 自判 / True 强制都不改 spawn env，行为与改动前一致）。
                web_search=request.web_search,
                author_rules=(request.author_rules is not False),
                chat_session_id=(
                    (request.chat_session_id or "").strip()
                    or new_session_id("incubate")
                ),
                provider=(request.provider or "").strip() or None,
                api_key=(request.apiKey or "").strip(),
                override_provider=(request.provider or "").strip(),
                base_url=(request.baseUrl or "").strip(),
            )
            if not (
                _dsh_res.ok
                and _dsh_res.status == dsh_bridge.STATUS_OK
                and _dsh_res.text.strip()
            ):
                _k_status, _k_reason = _kernel_failure(_dsh_res)
                # 结构化明细只进日志（地址/异常名/开关名都不许出现在给用户的话里）
                logger.error(
                    "[IncubateChat] 内核路径失败（不回落，靠显式改配置回滚）："
                    "status=%s reason=%s gate=%s",
                    _k_status,
                    _k_reason,
                    _gate_payload(_dsh_res),
                )
                raise HTTPException(
                    status_code=502, detail=_engine_neutral_text(_k_status)
                )
            logger.info("[IncubateChat] 回复来源=内核 DSH（%.1fs）", _dsh_res.elapsed_s)
            try:
                from app.api.ai import _remember_assistant_turn

                _remember_assistant_turn(
                    (request.content or "").strip(),
                    _dsh_res.text.strip(),
                    novel_id=(request.novel_id or "").strip() or None,
                    session_key=(request.chat_session_id or "").strip() or None,
                    scope_key=_incubate_memory_scope(request),
                )
            except Exception as e:
                logger.warning("assistant chat 记忆写入失败: %s", e)
            return {
                "code": 0,
                "message": "success",
                "data": {
                    "reply": _dsh_res.text.strip(),
                    "action": "chat",
                    # 新增键（不改既有键集）：本回复由哪个引擎产出
                    "engine": _chat_engine,
                },
            }
        except HTTPException:
            # 内核路径已经给出**中性**结构化失败（502 + 中性文案）：原样上抛，
            # 不许被下面那句"带上异常原文"的兜底改写（那会把内部细节漏给界面）。
            raise
        except Exception as e:
            logger.error("assistant chat 失败 stage=%s: %s", request.stage, e)
            raise HTTPException(status_code=502, detail=f"AI 对话失败（模型调用不可用）: {str(e)}")

    # 结构化动作（analyze/problems/suggest/improve/regenerate/draft）
    # 起草场景：内容为空时不要把「空」丢给模型，改为明确要求它产出初稿
    content = (request.content or "").strip()
    if request.action == "draft" and not content:
        content = "（当前阶段还没有内容）"
    try:
        # 超长素材（多份扫榜书 + 拆书结果 + 上传正文）先做 map-reduce：
        # 分块提取要点再压缩进单次预算，保证「全文内容都参与分析」而不是只看到前 2 万字。
        fed_content, coverage = await _assistant_map_reduce(
            content, f"{request.stage}/{request.action}"
        )
        # ③ 迁移：persona 从 Registry 取，动态 context 继续代码注入
        from app.core.prompt_skeletons import INCUBATE_ASSISTANT_DRAFT, render_skeleton
        from app.core.prompt_registry import get_prompt
        _draft_persona = get_prompt("incubate_assistant_draft", INCUBATE_ASSISTANT_DRAFT)
        _empty_instruction = (
            "\n本阶段还没有内容，你必须依据作品定位直接起草，"
            "candidates 给出 3 个完整、具体、可直接采用的候选方案（不要写占位说明）。"
            if content == "（当前阶段还没有内容）"
            else ""
        )
        # 原拼接顺序：head → anchor → empty → context → critic → draft_extra → ti
        #   → 合规判别 → JSON 尾段；JSON 尾段在 Registry 模板内，此处组中间动态段
        _injected_context = (
            (f"\n作品定位：{anchor_text}。" if anchor_text else "")
            + _empty_instruction
            + context_block
            + _critic_for_action
            + _draft_extra
            + _ti_block
            # 来源提炼专项：拆书素材的合规判别（番茄官方口径——≥2 本书共有的元素
            # 才是套路可放心借鉴；只看一本照着写就是连环撞梗/融梗）
            + (
                "\n\n【拆书素材合规判别（本阶段专用）】"
                "\n- 素材含 2 本及以上书籍时，必须区分两类可借鉴信息：「共通套路」（≥2 本书都出现的结构/节奏/设定/手法，属赛道通用打法，可放心借鉴）与「单本独家」（仅 1 本书出现的核心创意/剧情线/专属设定，直接照搬有撞梗融梗风险，只能学其设计思路再自己重造）。"
                "\n- analysis 中每个可借鉴点都要标注属于哪类；标「单本独家」时注明来源书名。"
                "\n- 素材只含 1 本书时，明确提醒：单本拆书无法判定元素是套路还是独家，结论仅供参考。"
                "\n- advice 末尾附一行「对标建议」：这批拆书记录适合作为什么赛道新书的对标（学它的什么、避开它的什么）。"
                if request.stage == "source"
                else ""
            )
        )
        messages = [
            {
                "role": "system",
                "content": render_skeleton(
                    _draft_persona, INCUBATE_ASSISTANT_DRAFT,
                    stage_label=_stage_label(request.stage),
                    injected_context=_injected_context,
                ),
            },
            {
                "role": "user",
                "content": (
                    f"任务：{meta[0]}——{meta[1]}。\n\n当前内容：\n{fed_content}"
                    + (
                        "\n\n（说明：素材过长，以上为全部素材分块提取后的要点合并稿，"
                        f"原文 {coverage['chars']} 字 / 拆 {coverage['chunks']} 段均已覆盖）"
                        if coverage.get("reduced")
                        else ""
                    )
                ),
            },
        ]
        # 灵感构思起草是发散创作：温度调高换创意广度（其余动作保持默认 0.7）
        _temperature = 0.9 if (request.action == "draft" and request.stage == "source") else 0.7
        raw = await _call_llm_active(
            messages,
            model=request.model_id,
            provider=request.provider,
            api_key_override=request.apiKey,
            base_url_override=request.baseUrl,
            temperature=_temperature,
            max_tokens=ASSISTANT_MAX_TOKENS,
        )
        obj = _json_from_llm(raw)
        if obj is None:
            salvaged = _salvage_truncated_candidates(raw)
            return {
                "code": 0,
                "message": "success",
                "data": {
                    "analysis": raw.strip()[:2000],
                    "advice": "",
                    "candidates": salvaged[:3],
                    "degraded": True,
                    "reason": (
                        f"模型输出被 {ASSISTANT_MAX_TOKENS} token 上限截断，JSON 没写完；"
                        + (
                            f"已抢救回 {len(salvaged)} 条完整候选，可直接用或重新生成"
                            if salvaged
                            else "一条完整的都没抢救回来，请重新生成"
                        )
                    ),
                    "coverage": coverage,
                },
            }
        candidates = obj.get("candidates") or []
        if not isinstance(candidates, list):
            candidates = [str(candidates)]
        candidates = [str(c) for c in candidates if str(c).strip()][:3]
        return {
            "code": 0,
            "message": "success",
            "data": {
                "analysis": str(obj.get("analysis", "")).strip(),
                "advice": str(obj.get("advice", "")).strip(),
                "candidates": candidates,
                "action": request.action,
                "coverage": coverage,
            },
        }
    except Exception as e:
        logger.error("assistant 失败 stage=%s: %s", request.stage, e)
        raise HTTPException(status_code=500, detail=f"AI助手失败: {str(e)}")


@router.post("/quality-check")
async def quality_check(request: QualityCheckRequest):
    """孵化完成质量门 AI 检查：跨模块一致性 / 商业潜力 / 创新度 / 冲突检测"""
    bp = request.blueprint or {}
    contents = request.stage_contents or {}
    fields_of = lambda s: (contents.get(s) or {}).get("fields") or {}
    world = fields_of("world")
    gf = fields_of("gold_finger")
    ch = fields_of("characters")
    ol = fields_of("outline")
    material = {
        "分类与标签": bp.get("genre") or f"{bp.get('channel','')} {bp.get('category','')} {bp.get('core_genres','')} {bp.get('key_tags','')}",
        "书名": bp.get("title", ""),
        "简介": bp.get("intro", ""),
        "世界观": "；".join(f"{k}:{v}" for k, v in world.items() if v),
        "金手指": "；".join(f"{k}:{v}" for k, v in gf.items() if v),
        "核心人设": "；".join(f"{k}:{v}" for k, v in ch.items() if v),
        "主线大纲": "；".join(f"{k}:{v}" for k, v in ol.items() if v),
    }
    try:
        messages = [
            {
                "role": "system",
                "content": (
                    get_prompt("incubate_system", "你是网文主编，对一部即将开书的作品做孵化完成质量检查。"
                    "输出 JSON，键必须为 checks / passed / summary："
                    "checks 是数组，每项 {name, passed, detail}，必须覆盖以下 4 项："
                    "跨模块一致性（世界观/金手指/人设/大纲/简介互相矛盾之处）、"
                    "商业潜力（题材热度、卖点清晰度、读者吸引力）、"
                    "创新度（核心差异是否成立、是否模板化）、"
                    "冲突检测（设定之间的硬冲突与铁则违反）。"
                    "passed 为整体是否通过（任一项未通过则 false）。"
                    "只输出 JSON 对象，不要其他文字。"
)                ),
            },
            {
                "role": "user",
                "content": f"待检查作品材料：\n{json.dumps(material, ensure_ascii=False, indent=1)}",
            },
        ]
        raw = await _call_llm_active(messages)
        obj = _json_from_llm(raw)
        if obj is None:
            # 解析失败 ≠ 检查未通过：标 degraded，passed=None，
            # 前端按 unavailable 处理（不阻断建书，可重试）。
            # 此前 passed=False 被当硬失败拦住标记完成/建书。
            return {
                "code": 0,
                "message": "success",
                "data": {"checks": [], "passed": None,
                         "summary": "未评分：AI 质检结果解析失败，未得出结论（不阻断，可重新检查）",
                         "degraded": True, "score_status": "unparsed"},
            }
        checks_raw = obj.get("checks") or []
        checks = []
        for c in checks_raw[:4]:
            if isinstance(c, dict) and c.get("name"):
                checks.append(
                    {
                        "name": str(c.get("name", "")),
                        "passed": bool(c.get("passed", False)),
                        "detail": str(c.get("detail", "")).strip()[:300],
                    }
                )
        if not checks:
            # 模型回了 JSON 但没有可判读的检查项：同样是无结论，不是未通过
            return {
                "code": 0,
                "message": "success",
                "data": {"checks": [], "passed": None,
                         "summary": "未评分：AI 质检未返回可判读的检查项，未得出结论（不阻断，可重新检查）",
                         "degraded": True, "score_status": "unparsed"},
            }
        overall_passed = bool(obj.get("passed", False)) and all(
            c.get("passed", False) for c in checks
        )
        return {
            "code": 0,
            "message": "success",
            "data": {
                "checks": checks,
                "passed": overall_passed,
                "summary": str(obj.get("summary", "")).strip()[:300],
                "score_status": "parsed",
            },
        }
    except Exception as e:
        # 模型不可用（503/熔断）≠ 检查未通过：明示降级未评分，不阻断建书，可重试。
        # 此前直接 500，前端只能报「检查失败」，与解析失败的 degraded 口径不一致。
        logger.error("quality-check 失败: %s", e)
        _code, _msg = _classify_llm_error(e)
        try:
            _fb_labels = fallback_candidate_labels()
        except Exception:
            _fb_labels = []
        return {
            "code": 0,
            "message": "success",
            "data": {
                "checks": [], "passed": None,
                "summary": f"未评分：{_msg}（已尝试回退链与备用池，未得出结论，不阻断，可重新检查）",
                "degraded": True, "score_status": "unavailable",
                "reason": {"code": _code, "msg": _msg},
                "fallback": {"attempted": True, "candidates": _fb_labels},
            },
        }


_PROSE_STAGE_LABELS = {
    "world": "世界观", "gold_finger": "金手指", "characters": "核心人设", "outline": "主线大纲",
}


def _prose_fields(
    bp: Dict[str, Any], contents: Dict[str, Any], only_stage: Optional[str]
) -> Dict[str, str]:
    """把蓝图/阶段内容摊成"标签 → 文本"。只检一格时必须只算那一格，
    否则在阶段里点"检测"会看到全案分数，作者不知道自己在不在正轨上。"""
    fields: Dict[str, str] = {}
    if only_stage:
        zh = _PROSE_STAGE_LABELS.get(only_stage)
        if not zh:
            raise HTTPException(status_code=400, detail=f"该阶段没有可检测的分区内容：{only_stage}")
        fields[zh] = "；".join(
            str(v) for v in ((contents.get(only_stage) or {}).get("fields") or {}).values() if v
        ) or str((contents.get(only_stage) or {}).get("draft") or "")
        return fields
    fields["书名"] = str(bp.get("title") or "")
    fields["简介"] = str(bp.get("intro") or "")
    fields["分类与标签"] = " ".join(
        str(x) for x in (bp.get("category"), bp.get("core_genres"), bp.get("key_tags")) if x
    )
    for stage, zh in _PROSE_STAGE_LABELS.items():
        vals = [str(v) for v in ((contents.get(stage) or {}).get("fields") or {}).values() if v]
        if not vals:
            vals = [str((contents.get(stage) or {}).get("draft") or "")]
        fields[zh] = "；".join(v for v in vals if v.strip())
    return fields


@router.post("/prose-check")
async def prose_check(request: ProseCheckRequest):
    """孵化成品质感检测：套话密度 / 抽象词密度 / 纯结论句 / 仿写查重 / 书名撞梗。

    存在理由：机械门只查"填没填"，AI 门只查"自不自洽"，一部 25 处设定腔套话、
    抽象词是真人正文 5.5 倍的拼贴方案两道门全绿。**零 token、纯本地，只提示不阻断。**
    """
    fields = (
        {"本次生成内容": request.text}
        if (request.text or "").strip()
        else _prose_fields(request.blueprint or {}, request.stage_contents or {}, request.only_stage)
    )
    cards = request.source_cards or []
    blurbs = [
        str(c.get("description") or "")
        for c in cards
        if c.get("type") in ("ranking", "book_analysis") and str(c.get("description") or "").strip()
    ]
    titles = [
        str(c.get("book_title") or "")
        for c in cards
        if c.get("type") in ("ranking", "book_analysis") and str(c.get("book_title") or "").strip()
    ]
    try:
        # 长度判别而非新增字段：拿到 3000 字以上才可能是正文，简介量级的东西不能冒充"比过正文"
        kind = "full" if any(len(b) >= 3000 for b in blurbs) else "intro"
        return {
            "code": 0, "message": "success",
            "data": assess_prose_quality(fields, blurbs, titles, kind),
        }
    except Exception as e:
        logger.error("prose-check 失败 stage=%s: %s", request.only_stage, e)
        raise HTTPException(status_code=500, detail=f"成品质感检测失败: {str(e)}")


@router.post("/draw")
async def draw(request: DrawRequest):
    """AI 抽卡：基于卡池卡片 + 锚点生成一组创作方案（含融合解释与冲突提示）"""
    if not request.pool:
        raise HTTPException(status_code=400, detail="卡池为空，请先补充卡片")
    try:
        pool_text = "\n".join(
            f"- [{c.get('category', '')}] {c.get('title', '')}：{c.get('content', '')}" for c in request.pool[:40]
        )
        anchors = request.anchors or {}
        anchor_text = (
            f"频道 {anchors.get('channel', '')} / 分类 {anchors.get('category', '')} / "
            f"流派 {', '.join(anchors.get('genres') or [])} / 标签 {', '.join(anchors.get('tags') or [])}"
        )
        mode_text = "完全随机灵感组合" if request.mode == "random" else "关联随机（围绕已定方向组合）"
        messages = [
            {
                "role": "system",
                "content": (
                    get_prompt("incubate_system_2", "你是网文灵感抽卡引擎。从给定卡池中挑选卡片组成一组创作方案。"
                    "输出 JSON：{cards: [{category, title, content}], fusion: 融合解释, conflict_warnings: [冲突提示]}。"
                    "cards 选取 5 张（优先不同类别，覆盖世界变量/金手指/人物/冲突/剧情/爽点等）；"
                    "fusion 用 80-150 字解释这组卡片如何融合成一个自洽且有爽点的故事；"
                    "conflict_warnings 列出明显冲突（没有则空数组）。只输出 JSON。"
)                ),
            },
            {
                "role": "user",
                "content": f"模式：{mode_text}\n锚点：{anchor_text}\n卡池：\n{pool_text}\n请抽 {request.count} 张组成方案。",
            },
        ]
        raw = await _call_llm_active(messages)
        obj = _json_from_llm(raw)
        if obj is None:
            return {"code": 0, "message": "success", "data": {"cards": [], "fusion": raw.strip()[:500], "conflict_warnings": [], "degraded": True}}
        cards_raw = obj.get("cards") or []
        cards = [
            {"category": str(c.get("category", "")), "title": str(c.get("title", "")), "content": str(c.get("content", "")).strip()[:200]}
            for c in cards_raw
            if isinstance(c, dict) and c.get("title")
        ][:request.count]
        warnings = [str(w) for w in (obj.get("conflict_warnings") or []) if str(w).strip()][:3]
        return {
            "code": 0,
            "message": "success",
            "data": {
                "cards": cards,
                "fusion": str(obj.get("fusion", "")).strip(),
                "conflict_warnings": warnings,
            },
        }
    except Exception as e:
        logger.error("draw 失败: %s", e)
        raise HTTPException(status_code=500, detail=f"AI抽卡失败: {str(e)}")


@router.post("/fuse")
async def fuse(request: FuseRequest):
    """多方案融合：LLM 生成融合解释（前端 fusePlans 已做基础合并，此处补语义解释）"""
    if not request.plans:
        raise HTTPException(status_code=400, detail="方案为空")
    try:
        plan_text = ""
        for i, p in enumerate(request.plans):
            cards = p.get("cards") or []
            plan_text += f"方案{i + 1}：{', '.join(c.get('title', '') for c in cards)}\n"
        messages = [
            {
                "role": "system",
                "content": (
                    get_prompt("incubate_system_3", "你是网文编辑。把多组抽卡方案融合成一个最优创作方案。"
                    "输出 JSON：{fusion: 融合思路(100-200字), notes: 取舍说明(50-100字)}。只输出 JSON。"
)                ),
            },
            {
                "role": "user",
                "content": f"请融合以下方案：\n{plan_text}",
            },
        ]
        raw = await _call_llm_active(messages)
        obj = _json_from_llm(raw)
        if obj is None:
            return {"code": 0, "message": "success", "data": {"fusion": raw.strip()[:500], "notes": "", "degraded": True}}
        return {
            "code": 0,
            "message": "success",
            "data": {
                "fusion": str(obj.get("fusion", "")).strip(),
                "notes": str(obj.get("notes", "")).strip(),
            },
        }
    except Exception as e:
        logger.error("fuse 失败: %s", e)
        raise HTTPException(status_code=500, detail=f"AI融合失败: {str(e)}")


# ---------- 商业级来源：真实榜单数据实证 ----------

def _build_filter_terms(anchors: Dict[str, Any]) -> List[str]:
    """从锚点（分类/流派/标签）推导榜单过滤词，用于命中 ranking_books 中的真实分类。"""
    terms: set = set()
    for val in (anchors.get("category"), * (anchors.get("genres") or []), * (anchors.get("tags") or [])):
        val = str(val or "").strip()
        if val and len(val) <= 6:  # 过长不做字面匹配，避免误命中
            terms.add(val)
    return [t for t in terms if t]


async def _fetch_ranking_evidence(
    anchors: Dict[str, Any], limit: int = 12,
) -> tuple:
    """从番茄榜真实快照（ranking_books）拉取目标分类 TOP 书，返回 (材料文本行, 结构化证据)。

    - 材料文本行：供 LLM 提炼的商业级「书名/作者/字数/热度/标签/简介」实证；
    - 结构化证据：供前端展示「这次扫榜基于哪几本真实书」。
    拉取不到真实数据时返回空，由调用方按「宁缺毋滥」阻断。
    """
    terms = _build_filter_terms(anchors)
    if not terms:
        return [], []
    try:
        # 生成精确 IN + 关键词 LIKE 双命中，按热度倒序取商业实证（收藏列当前采集为0，以热度衡量）
        placeholders = ",".join("?" for _ in terms)
        like_clause = " OR ".join(["category LIKE ?"] * len(terms))
        seed_like = [f"%{t}%" for t in terms]
        async with aiosqlite.connect(str(CRAWLER_DB_PATH), timeout=15.0) as db:
            db.row_factory = aiosqlite.Row
            sql = (
                f"SELECT rank, name, author, category, words, heat, tags, description, updated_at "
                f"FROM ranking_books "
                f"WHERE platform='fanqie' AND name IS NOT NULL AND name<>'' "
                f"AND (category IN ({placeholders}) OR ({like_clause})) "
                f"ORDER BY CAST(heat AS INTEGER) DESC "
                f"LIMIT ?"
            )
            rows = await (await db.execute(sql, (*terms, *seed_like, limit))).fetchall()
        if not rows:
            return [], []
        from app.services.pua_mapping import clean_ranking_text as _clean

        materials = []
        evidence = []
        for r in rows:
            name = _clean(str(r["name"] or ""))
            author = _clean(str(r["author"] or ""))
            category = _clean(str(r["category"] or ""))
            words = r["words"] or 0
            heat = r["heat"] or 0
            desc = _clean(str(r["description"] or "")).strip().replace("\n", " ")[:80]
            tags = _clean(str(r["tags"] or ""))
            heat_txt = f"热度{heat}" if heat else "热度未知"
            words_txt = f"{round(int(words) / 10000, 1)}万字" if words else ""
            line = f"《{name}》(作者:{author}, 分类:{category}, 字数:{words_txt}, {heat_txt}, 标签:{tags}, 简介:{desc})"
            if line not in materials and len(materials) < limit:
                materials.append(line)
            evidence.append({
                "name": name,
                "author": author,
                "category": category,
                "words": int(words),
                "heat": int(heat),
                "tags": tags,
            })
        return materials, evidence[:limit]
    except Exception as e:
        logger.warning("拉取榜单实证失败: %s", e)
        return [], []


def _classify_llm_error(e: Exception) -> "tuple[str, str]":
    """把 LLM 失败归类为可对用户解释的 (code, 中文原因)，用于「宁缺毋滥」阻断提示。"""
    low = str(e).lower()
    if "circuit" in low or "熔断" in str(e) or "冷却" in str(e):
        _m = re.search(r"冷却剩余约\s*(\d+)\s*秒", str(e))
        _wait = f"（冷却剩余约{_m.group(1)}秒）" if _m else ""
        return ("circuit", f"模型服务连续失败正在熔断冷却{_wait}：已尝试回退链与备用池，仍不可用")
    if any(k in low for k in ("429", "rate", "限流", "too many", "quota", "thrott", "frequency")):
        return ("rate_limit", "模型限流(429)：请求过于频繁或额度用尽")
    if any(k in low for k in ("503", "服务暂时不可用", "暂时不可用", "service unavailable", "temporarily", "暂不可用", "高峰")):
        return ("unavailable", "AI 服务暂不可用(503)：可能为高峰期限流或服务临时故障")
    if any(k in low for k in ("timeout", "timed out", "超时", "deadline", "connection reset", "连接")):
        return ("timeout", "AI 响应超时或连接中断")
    if any(k in low for k in ("json", "parse", "无法解析", "returned no card", "未返回卡片", "为空")):
        return ("parse", "AI 未生成有效结果（返回为空或无法解析）")
    if any(k in low for k in ("401", "403", "key", "密钥", "unauthorized", "鉴权", "authoriz")):
        return ("auth", "模型密钥无效或未通过鉴权")
    if any(k in low for k in ("network", "dns", "proxy", "代理", "ssl", "tls")):
        return ("network", "网络或代理异常，无法连接模型服务")
    # 上游返回了可读的中文原因时直接透出，避免被泛化成千篇一律的"服务异常"
    if "：" in str(e) or ":" in str(e):
        msg = str(e).strip()
        return ("service", msg[:120])
    return ("llm_error", "AI 服务异常，请检查模型连接后重试")


@router.get("/pool-source/progress/{request_id}")
async def pool_source_progress(request_id: str):
    """生成心跳轮询：复用 novel_downloader 进度存储（key=pool_{request_id}）。

    前端生成期间每 2-3 秒拉一次；心跳停止更新即视为后端失联。
    """
    from app.services.novel_downloader import novel_downloader

    p = await novel_downloader.get_download_progress(f"pool_{request_id}")
    return {"code": 0, "message": "success", "data": p}


_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


async def _prepare_pool_source(request: "PoolSourceRequest") -> Dict[str, Any]:
    """pool-source 共享前置：素材汇总/约束拼装/系统提示词构造。

    同步端点（/pool-source）与流式端点（/pool-source/stream）共用，
    保证两条链路的提示词、约束与阻断逻辑完全一致（防提示词漂移）。
    """
    source = request.source
    anchors = request.anchors or {}
    # 商业级：所有来源都自动拉取目标分类真实榜单书作为实证依据（扫榜/排行榜为核心必用）
    real_materials, evidence = await _fetch_ranking_evidence(anchors, limit=12)
    # 无CP发散：CP向榜单书不得污染证据（B线实测 12 本多为 CP 言情）。
    # 剔除必须明示（进 constraint_text 给模型 + cp_filter 回前端），不静默。
    no_cp = anchors_no_cp(anchors, request.must_include, request.custom_prompt)
    cp_filter: Dict[str, Any] = {"no_cp": no_cp, "removed": [], "kept": len(evidence), "note": ""}
    if no_cp and evidence:
        _kept_ev, _removed_ev = filter_cp_evidence(evidence)
        if _removed_ev:
            _kept_names = {str(k.get('name') or '') for k in _kept_ev}
            real_materials = [
                m for m in real_materials
                if any(f"《{n}》" in m for n in _kept_names if n)
            ]
            evidence = _kept_ev
            cp_filter = {
                "no_cp": True,
                "removed": [
                    {"name": r.get("name") or r.get("title") or "", "cp_signal": r.get("cp_signal") or ""}
                    for r in _removed_ev
                ],
                "kept": len(_kept_ev),
                "note": cp_filter_note(_removed_ev, len(_kept_ev)),
            }
            logger.info("[pool-source] 无CP过滤：剔除 CP 向证据 %d 本，剩余 %d 本",
                        len(_removed_ev), len(_kept_ev))
    frontend_materials = [m.strip() for m in (request.materials or []) if m and m.strip()]
    # 扫榜/排行榜：真实榜单即主证据；灵感构思：真实榜单提供「榜热绑定」，前端素材作补充
    is_scan = source in ("scan_ranking", "ranking")
    if is_scan:
        materials = real_materials + frontend_materials
    else:
        # V26.5: 灵感构思——用户在扫榜/拆书阶段已选定的素材才是创意主依据；
        # 真实榜单证据降级为「市场背景」（≤3 条、明确标记非用户选书），
        # 防止模型围着随机榜单书展开而忽略用户钦点的书
        background = [f"【市场热度背景·仅作题材参考，非用户选书】{m[:200]}" for m in real_materials[:3]]
        materials = frontend_materials + background
    market_text = ""
    if request.market:
        top = sorted(request.market.items(), key=lambda kv: kv[1], reverse=True)[:8]
        market_text = "热门题材热度：" + "、".join(f"{k}({v})" for k, v in top)
    if anchors.get("story_length") == "short":
        anchor_text = (
            f"篇幅 短篇（不分男女频） / 短篇题材 {anchors.get('category', '')} / "
            f"流派 {', '.join(anchors.get('genres') or [])} / 标签 {', '.join(anchors.get('tags') or [])}"
        )
    else:
        anchor_text = (
            f"频道 {anchors.get('channel', '')} / 分类 {anchors.get('category', '')} / "
            f"流派 {', '.join(anchors.get('genres') or [])} / 标签 {', '.join(anchors.get('tags') or [])}"
        )

    # 用户硬性创作要素：作为整组卡片的硬性前提（不要求每张卡都塞满全部要素，
    # 否则 60-120 字的单卡会被塞成关键词罗列，失去设计感）
    must_include = [s.strip() for s in (request.must_include or []) if s and s.strip()]
    must_exclude = [s.strip() for s in (request.must_exclude or []) if s and s.strip()]
    constraint_text = ""
    if must_include:
        constraint_text += (
            "\n【必须包含的创作要素 —— 硬性前提，不可省略、不可替换】\n"
            + "、".join(must_include)
            + "\n落地要求：这组卡片合起来必须把上述每一项都真实设计进去"
            "（体现为具体情节、人物关系或世界规则），不得漏项、不得替换成近义概念。"
            "单张卡只负责它所属维度的那部分，不要为了凑词把全部要素硬塞进同一张卡"
            "（那会退化成关键词罗列）。"
            "至少要有 1 张卡直接承载核心设定，其余卡片从各自维度展开并与之自洽。"
        )
    if must_exclude:
        constraint_text += (
            "\n【必须避免的要素 —— 出现即为不合格】\n"
            + "、".join(must_exclude)
            + "\n注意：不仅不能正向使用，也不要写「无需"
            + must_exclude[0]
            + "」「没有"
            + must_exclude[0]
            + "」这类否定式提及——只要字面出现即视为不合格，请直接绕开该概念。"
        )
    if cp_filter.get("note"):
        constraint_text += "\n" + str(cp_filter["note"])
    if no_cp:
        constraint_text += (
            "\n【无CP硬约束】本轮定位无CP大女主：创意卖点不得落在感情线上，"
            "不得设计男主/夫君/追妻/宠溺类结构；榜单证据已按此过滤，"
            "剩余证据只借题材热度与非感情线结构。"
        )
    custom_prompt = (request.custom_prompt or "").strip()
    if custom_prompt:
        # 多平台爆款榜对标（4~5 平台 × Top5 完整简介约 6000~12000 字）须完整送入，禁止 1000 字截断导致后半榜单丢失
        constraint_text += "\n【用户额外要求与对标清单】\n" + custom_prompt[:16000]

    # 扫榜必须拿到真实书目，否则宁缺毋滥直接阻断
    blocked: Optional[Dict[str, Any]] = None
    if is_scan and not materials:
        blocked = {
            "code": 1,
            "message": "暂无该分类真实榜单数据，无法给出实证扫榜结论",
            "data": {
                "cards": [], "evidence": [], "degraded": True, "blocked": True,
                "reason": {"code": "no_data", "msg": "暂无该分类的真实榜单数据；可先到「扫榜」页触发一次实时抓取后重试。"},
            },
        }
    # AI 发散：自动拉取市场认知数据包（榜单 + 昨日首秀 + 对标书选定章节正文），失败不影响生成
    market_cognition_meta: Optional[Dict[str, Any]] = None
    market_cognition_text = ""
    if source == "ai":
        try:
            from app.services.wangwen_cognition import build_market_cognition

            _pack = await build_market_cognition(
                story_length=str(anchors.get("story_length") or "long"),
                channel=str(anchors.get("channel") or ""),
                category=str(anchors.get("category") or ""),
                genres=[str(x) for x in (anchors.get("genres") or [])],
                tags=[str(x) for x in (anchors.get("tags") or [])],
                chapter_start=int(anchors.get("chapter_start") or 1),
                chapter_end=int(anchors.get("chapter_end") or anchors.get("chapter_range_end") or 10),
            )
            market_cognition_text = str(_pack.get("markdown") or "")
            market_cognition_meta = _pack.get("meta") or {}
        except Exception as _mc_exc:
            logger.warning("[pool-source] 市场认知数据包构建失败（降级为无数据包）: %s", _mc_exc)

    source_meta = {
        "ai": ("AI 脑洞构思", "新书立项前的多维度脑洞发散（仅创意素材，不含书名与简介）"),
        "scan_ranking": ("扫榜分析", "基于真实榜单TOP书，做竞品爆款结构分析与差异化机会"),
        "deconstruct": ("拆书分析", "基于真实拆书资料，提炼经典作品结构卡"),
        "ranking": ("排行榜分析", "基于真实排行榜，提炼题材趋势与机会"),
    }
    meta = source_meta.get(source, source_meta["ai"])

    # 灵感构思 v2：AI 脑洞来源必须挂一条生成策略（无则自动轮换），杜绝「永远走最常见路径」
    strategy_info: Dict[str, str] = {}
    strategy_text = ""
    if source == "ai":
        strategy_info = _pick_pool_strategy(request.strategy)
        strategy_text = (
            f"\n【本轮生成策略 —— {strategy_info['label']}，必须真实执行而非点缀】\n"
            + strategy_info["hint"]
            + "\n这组卡片要能看出该策略的思维痕迹；同时避开该分类的陈词滥调"
            "（天选之子、无脑无敌碾压、纯堆数值升级、圣父感动世界这类一眼烂俗的组合）。"
        )
    system_prompt_map = {
        "ai": (
            "你是" + ("女频" if ("女" in str(anchors.get('channel') or '')
                                 or str(anchors.get('channel') or '').strip().lower() == "female")
                      else "男频")
            + "网文资深主编，正在帮作者做新书立项前的【脑洞构思】。目标分类："
            + f"{anchors.get('category','')}（频道 {anchors.get('channel','')}）。"
            "基于【真实热门题材热度】与【真实榜单代表书目】的市场认知，"
            "围绕同一个核心创意，产出 6-8 张【不同设计维度】的脑洞卡"
            "（世界变量/金手指/人物/冲突/剧情钩子/爽点等），供作者在后续阶段组合筛选。"
            "\n【阶段定位 —— 脑洞发散，不是成书】"
            "\n这是孵化流程最前端的创意素材阶段，只产出各设计维度的脑洞；"
            "书名、简介、完整故事线、人物名单属于后面的蓝图/书名/简介阶段，本阶段一律不做。"
            "\n【硬性约束 —— 违反即为不合格输出】"
            "\n1) title 是脑洞卡的名字（核心意象），不是书名。"
            f"字数上限 {CARD_TITLE_MAX} 字——这是上限不是目标，写得越具体、越有画面感越好。"
            "严禁输出《xxx》这种成书书名格式；严禁使用冒号；"
            "严禁加「书名级卖点」「金手指」「前三章钩子」「读者爽点」这类功能前缀"
            "（分类已由 category 字段表达）。"
            "\n2) 好脑洞名要带具体的意象、动作或反差（如「上交系统」「截胡重生者囤货」"
            "「芯片禁运反杀」），而不是「核心卖点」「差异化机会」这类空泛标签，"
            "也不要是「凡人升级无敌流」这类流派名词堆砌。"
            "\n3) content 是 60-120 字的脑洞本身：讲清这个设定/创意是什么、"
            "反差或张力在哪、能衍生什么玩法。写成设定描述，"
            "不是作品简介或推文文案——严禁「本书讲述」「简介：」「文案：」"
            "「这是一个关于」这类成书叙述口吻。"
            "不要复述 title，不要堆砌形容词，禁止空泛概念（如「认知差」「格局」等无画面词汇）。"
            "\n4) 每张卡片必须互相独立、不可互换：不同的卡要讲不同的设计点，"
            "严禁把同一套路换几个近义词重复输出；严禁多张卡都用「XX的YY」同一句式。"
            "\n【质量法则 —— 源自全网爆款方法论调研，违反即为不合格】"
            "\n1) 熟悉+陌生公式：读者熟悉的题材框架 × 陌生的专业知识/职业/时代细节——"
            "既降阅读门槛又给新鲜感。已验证方向（2025-2026 爆款实证）：跨界知识流（文史博士写考据流）、"
            "诡异规则×职业视角（数学建模通关怪谈、殡葬店老板看鬼怪）、上交国家流（国家当靠山的"
            "集体主义安全感）、生活流烟火气、情绪解构发疯流、年代考据流。本组至少 2 张卡落在这些方向。"
            "\n2) 金手指六法则：一句话能讲清 / 弱开局强成长 / 阶段性解锁绑剧情 / "
            "必须有限制和代价（触发条件/能力边界/代价反噬至少一项）/ 服务剧情不喧宾夺主 / "
            "金手指的本质是给读者「主角一定能翻盘」的确定性。"
            "\n3) 代价产生张力：读者要的不是无敌，是「明明有挂还差点翻车，最后靠自己拼回来」。"
            "\n4) 句式禁令：同组卡片严禁共用同一叙述模板——「他没有选择 X，而是 Y」"
            "「别人都 XX，只有他 XX」这类模板句全组最多出现 1 次；"
            "每张卡的开头句式、叙述视角必须各不相同。"
            "\n【素材锚定 —— 最高优先级，优先于一切灵感发散】"
            "\n用户在扫榜阶段已经亲手选定了若干本书（条目标记为「扫榜选中的书·用户钦点」），"
            "其中一部分已拆解出手法的条目标记为「拆书手法」。"
            "本组创意必须从这些书的市场要素出发——沿它们的题材/读者群/爽点结构/金手指思路"
            "做差异化延伸或补位，让作者看得见「这批方案和我选的书在同一赛道上」。"
            "标记为「市场热度背景」的条目不是用户选的书，仅用于校准题材热度，严禁围绕它们展开。"
        ),
        # ③ 迁移：scan_ranking persona 单一真源在 Registry（config/prompts/
        # incubate_ranking_scan.md），此处不再保留静态副本，避免双份语义源。
        "scan_ranking": "",
        "ranktech": "",  # unused placeholder
    }
    from app.core.prompt_skeletons import INCUBATE_RANKING_SCAN, render_skeleton
    from app.core.prompt_registry import get_prompt
    _ranking_persona = get_prompt("incubate_ranking_scan", INCUBATE_RANKING_SCAN)
    if source == "scan_ranking":
        system_prompt_map["scan_ranking"] = render_skeleton(
            _ranking_persona, INCUBATE_RANKING_SCAN,
            category=anchors.get('category', ''),
            channel=anchors.get('channel', ''),
            card_title_max=CARD_TITLE_MAX,
        )
    system_prompt = system_prompt_map.get(source)
    if not system_prompt:
        system_prompt = system_prompt_map["ai"]
    materials_prompt = ""
    if materials:
        chap_mats = [m for m in materials[:30] if m.startswith("【对标书真实")]
        chap_per_book_cap = max(1800, min(6800, 48000 // max(1, len(chap_mats))))
        materials_prompt = (
            "\n真实榜单/素材资料（必须以这份实证为依据，禁止编造数据外内容）：\n"
            + "\n".join(
                (m[:chap_per_book_cap] if m.startswith("【对标书真实") else m[:1000])
                for m in materials[:30]
            )
        )
    if market_cognition_text:
        materials_prompt += (
            "\n\n（以下是本次生成自动检索的市场认知数据包：必须作为八大维度拆解与市场分析参考的唯一数据依据，"
            "引用时使用其中真实书名/数字，禁止编造数据外内容）\n"
            + market_cognition_text[:22000]
        )
    # 期望数量：支持 1~30 个（不再硬卡 3~12 导致选 1/2 或 15/20 退回默认）
    want = max(1, min(30, int(request.count))) if (request.count or 0) > 0 else 0
    return {
        "source": source,
        "market_cognition": market_cognition_meta,
        "market_reference": (market_cognition_meta or {}).get("market_reference") or {},
        "market_cognition_text": market_cognition_text,
        "anchors": anchors,
        "evidence": evidence,
        "meta": meta,
        "system_prompt": system_prompt,
        "want": want,
        "must_include": must_include,
        "must_exclude": must_exclude,
        "market_text": market_text,
        "anchor_text": anchor_text,
        "constraint_text": constraint_text,
        "materials_prompt": materials_prompt,
        "strategy": strategy_info.get("key", ""),
        "strategy_label": strategy_info.get("label", ""),
        "strategy_text": strategy_text,
        "include_meta": source == "ai",
        "blocked": blocked,
        "no_cp": no_cp,
        "cp_filter": cp_filter,
    }


# 灵感构思 v2 —— 生成策略库（docs/灵感构思方法论研究.md）
# 同质化的根源是「模型永远走最常见路径」；强制每次换一条生成路径 = 再生成变成换视角。
POOL_STRATEGIES: Dict[str, Dict[str, str]] = {    "what_if": {
        "label": "What-If 递进",
        "hint": (
            "以「如果……会怎样？」为引擎：先取该分类下读者最熟悉的普通情境，注入一个异常元素，"
            "然后连续追问 2-3 层「如果再进一步会怎样」把它推向极端——扭曲必须改变剧情走向，"
            "而不只是换个装饰性设定。"
        ),
    },
    "mashup": {
        "label": "混搭嫁接",
        "hint": (
            "X meets Y：把两个本不相干的题材/职业/时代/体系强制融合成一个设定"
            "（如 凶宅试睡员×诡异规则、种田系统×星际时代），融合后要能自然长出新的玩法与冲突。"
        ),
    },
    "flip": {
        "label": "翻转套路",
        "hint": (
            "先在心里列出该分类最常见的 3-5 个套路开局/设定（如 无敌流碾压、天选之子、圣父救赎），"
            "然后逐个反转其核心假设（无敌→越强越受限、天选→被天道嫌弃、系统→摆烂系统）。"
            "注意：反转必须落到具体的机制、代价与玩法上，不得停留在句式反转——"
            "如果整组卡都写成「他没有选择 X，而是 Y」的同一个句式，即为不合格。"
        ),
    },
    "collision": {
        "label": "对立碰撞",
        "hint": (
            "把两个绝不可能共处的身份/阵营/性格强行放进同一个故事张力场"
            "（刽子手×慈悲、顶级富豪×一文不名、宿敌×唯一知己），冲突要从身份本身长出来。"
        ),
    },
    "limit": {
        "label": "极端限制",
        "hint": (
            "给主角或世界加一条极端限制（主角不能说谎/只剩 7 天记忆/全世界只有他能死一次），"
            "创意从限制里长出来——限制越具体、代价越真实，玩法越锋利。"
        ),
    },
    "emotion": {
        "label": "情绪赛道先行",
        "hint": (
            "先锁定一种底层读者情绪（代偿感/降维打击/可控感/被看见/意难平），"
            "再倒推最能有效触发它的题材载体与设定，卡片的爽点必须明确落在该情绪上。"
        ),
    },
}


# V26.5: 按维度的「工艺钉子」——源自全网爆款方法论调研（金手指六法则、
# 熟悉+陌生公式、2025-2026 已验证题材方向）。每张卡按自己的 category 领取
# 专属工艺要求，从根上治「整组卡共用同一骨架/同一句式」的模板塌缩。
CATEGORY_CRAFT: Dict[str, str] = {
    "world_variable": (
        "世界变量卡（What-If 递进）：写清改变了世界的哪条规则、注入了什么异常，"
        "以及它连锁出的至少 2 个具体后果（落在制度/行业/人际层面，不要停留在氛围）。"
    ),
    "gold_finger": (
        "金手指卡必须四钉齐全：①机制一句话能讲清（可量化、可增长）；"
        "②限制或代价（触发条件/能力边界/代价反噬 至少一项——没有代价的能力必然崩盘）；"
        "③成长空间（阶段解锁与剧情绑定）；④它制造的选择压力（用了怕什么、不用亏什么——"
        "金手指给机会，选择与后果归主角）。"
    ),
    "character": (
        "人物卡：身份反差（两个不相容的身份/气质叠加）+ 明确欲望 + 挡在欲望前的具体障碍；"
        "人物要有道德模糊的真实感，禁止圣父/伟光正/纯工具人。"
    ),
    "conflict": (
        "冲突卡：写出具体对手（有名有脸，不是抽象势力）+ 明确赌注（输了失去什么）"
        "+ 双方筹码差；冲突必须从身份或设定本身长出来，不能靠误会凑。"
    ),
    "plot": (
        "剧情钩子卡：给一条可连载的开局事件链（前 3 章会发生什么），"
        "并说明每章结尾的卡点设计；可参考已验证框架（专业打脸 / 诡异规则×职业视角 / 温情单元）。"
    ),
    "satisfaction": (
        "爽点卡：先锁定一种底层读者情绪（代偿感/降维打击/可控感/被看见/意难平/发疯解压），"
        "再设计能写出「画面」的具体爽点场景——禁止「会很爽」「很解气」这类空话。"
    ),
    "genre": (
        "题材嫁接卡：用「熟悉+陌生」公式——读者熟悉的题材框架 × 陌生的"
        "专业知识/职业/时代细节（已验证方向：文史知识流、诡异规则×职业、科幻×修仙文明流、"
        "生活流烟火气、年代考据流），既降阅读门槛又给新鲜感。"
    ),
    "tag": (
        "标签卡：给出 2-3 个可直接上架的差异化标签组合，并说明这个组合为什么在当前市场是蓝海"
        "（避开已内卷的标签海域）。"
    ),
}


def _pick_pool_strategy(requested: str) -> Dict[str, str]:
    """选定本轮生成策略：用户指定优先，否则随机轮换（再生成 = 换视角）"""
    import random as _random

    if requested and requested in POOL_STRATEGIES:
        entry = POOL_STRATEGIES[requested]
        return {"key": requested, "label": entry["label"], "hint": entry["hint"]}
    key = _random.choice(list(POOL_STRATEGIES.keys()))
    entry = POOL_STRATEGIES[key]
    return {"key": key, "label": entry["label"], "hint": entry["hint"]}


def _resolve_ideation_sampling(temperature: Optional[float]) -> tuple[float, float, float, str]:
    """根据前端「创造性」滑块（0.0-1.0）自动联动采样参数与稳态护栏：
    - 调高（>=0.85）时：软上限 0.95 + 收紧 top_p=0.82 砍掉乱码长尾 + presence_penalty=0.28 跳出陈词滥调 + 注入高创意锁定位护栏；
    - 调低（<=0.50）时：偏贴榜稳健微创新；
    - 中间值（0.50-0.85）：均衡发散与稳定。
    """
    t = max(0.0, min(1.0, float(temperature))) if temperature is not None else 0.8
    if t >= 0.85:
        guard = (
            "\n【高创造性稳态护栏】当前处于高创意发散档：禁止复用本分类最老套的开局"
            "（如无脑退婚、通用签到系统），强制每张卡采用反差/错位/规则反转切口；"
            "但严禁偏离既定频道与分类定位，严格遵守必含/排除要素，且必须输出合法 JSON。"
        )
        return (min(0.95, t), 0.82, 0.28, guard)
    if t <= 0.5:
        guard = "\n【稳健贴榜模式】优先沿用当前分类已被市场验证的成熟爽点结构，做稳妥微创新，保证过签率与可读性。"
        return (t, 0.85, 0.0, guard)
    return (t, 0.88, 0.15, "")


async def _repair_pool_cards_json(
    raw_text: str, *, want: int, is_ai_source: bool
) -> Optional[List[Dict[str, Any]]]:
    """高温度下若模型写出好创意但 JSON 格式损坏，用 temperature=0.2 做一次无损结构化整理兜底。"""
    snippet = (raw_text or "").strip()
    if len(snippet) < 40:
        return None
    schema = (
        '{"cards":[{"category":"plot","title":"爆款书名（不带书名号）","content":"**融合卖点公式**：\\n【...】+【...】+【...】\\n\\n**200字简介**：\\n...\\n\\n**黄金前三章节奏**：\\n- **第1章：...**\\n  ...\\n- **第2章：...**\\n  ...\\n- **第3章：...**\\n  ..."}]}'
        if is_ai_source
        else '{"cards":[{"category":"world_variable","title":"卡名","content":"60-120字描述"}]}'
    )
    repair_msgs = [
        {
            "role": "system",
            "content": (
                "你是严格 JSON 结构整理器。把用户提供的小说脑洞草稿无损整理为合法 JSON，"
                f"保留原有创意内容不删改，最多输出 {max(1, want or 6)} 张卡。"
                f"只输出纯 JSON（不要 markdown 代码块、不要解释）：{schema}"
            ),
        },
        {"role": "user", "content": snippet[:12000]},
    ]
    try:
        repaired = await _call_llm_active(
            repair_msgs,
            temperature=0.2,
            max_tokens=8000,
            timeout_seconds=90,
        )
        obj = _json_from_llm(repaired)
        cards = (obj or {}).get("cards") if obj else None
        if isinstance(cards, list) and cards:
            return cards
        salvaged = _salvage_truncated_cards(repaired)
        return salvaged or None
    except Exception as exc:
        logger.warning("[pool-source] 低温 JSON 修复兜底失败: %s", exc)
        return None


def _pool_source_messages(
    ctx: Dict[str, Any],
    half: Optional[Dict[str, Any]] = None,
    creativity_guard: str = "",
) -> List[Dict[str, str]]:
    """构造 pool-source 的 messages。

    half 为空：整组单次生成（原行为）；
    half 非空：双路并行生成中的半组——限定该半组的 category 白名单与张数，
    并说明另一半组由并行任务负责，防止两路互相越界重复。
    """
    want = ctx["want"]
    want_n = want or 3
    if ctx.get("source") == "ai" and half is None:
        is_short = (ctx.get("anchors") or {}).get("story_length") == "short"
        title_limit = 25 if is_short else 15
        const_text = ctx.get("constraint_text") or ""
        independent_mode = "独立原创发散，不强制多书熔炉缝合" in const_text
        # 解析前端「融合侧重」偏好
        _style_hints = {
            "快节奏强爽感": (
                "【本轮融合侧重：偏快节奏强爽感】优先吸收「直给情绪宣泄 + 高密度正反馈 + 开篇300字瞬间翻盘/打脸」基因，"
                "第一章必须落地首个明确爽点，第三章必须引爆全场级高潮，节奏紧凑绝不拖沓。"
            ),
            "强脑洞规则流": (
                "【本轮融合侧重：偏强脑洞规则流】优先吸收「异常世界规则/怪谈/系统漏洞 + 高智商破局 + 规则反杀」基因，"
                "金手指必须有清晰边界、限制条件或代价，靠钻漏洞与认知差制造降维打击的爽感。"
            ),
            "极致人设反差": (
                "【本轮融合侧重：偏极致人设反差】优先吸收「边缘/日常/弱势表面职业 × 顶级掌控力/隐藏身份」或「正常人逻辑硬刚离谱世界」基因，"
                "让主角的行为方式与周围人的认知落差成为持续笑点、爽点与人物记忆点。"
            ),
            "悬念伏笔长线": (
                "【本轮融合侧重：偏悬念伏笔长线】优先吸收「扎实世界观体系 + 成长纵深 + 命运谜团/幕后黑手」基因，"
                "开篇既要给即时爽点，更要在第1~3章埋下足以支撑 50 万字主线的强悬念钩子。"
            ),
        }
        style_directive = ""
        for _k, _v in _style_hints.items():
            if f"【融合侧重：{_k}】" in const_text:
                style_directive = _v + "\n"
                break
        if not style_directive and not independent_mode:
            style_directive = (
                "【本轮融合侧重：自动多配方混搭】每个选题主动采用截然不同的商业爽点路径"
                "（例如：小人物绝境翻盘与当众打脸、截胡机缘与信息差收割、底层搞钱/抢资源一路横推、市井烟火气×隐藏底牌反杀、考场/宗门/擂台实战碾压等），"
                "严禁所有选题扎堆写「规则/副本/系统代码/全球广播」等同类抽象概念。\n"
            )

        de_ai_rules = (
            "【去 AI 味 · 十年真人老作者网文铁律（最高红线，违反即判废稿）】\n"
            "1. **严禁悬空概念装逼**：除非用户明确要求规则怪谈，否则**严禁**把主角写成「规则本身 / 规则维护者 / 系统管理员 / 意识体 / 容器」等没有血肉的虚无概念；"
            "**严禁**动不动弹「全球广播」「全球频道炸了」「规则重启」「权限面板」强行制造全员震惊或让配角莫名下跪喊大人。\n"
            "2. **主角必须是有血有肉、有欲望的活人**：有具体到骨子里的现实处境与痛点（缺钱、被退婚、被抢名额、护家人、要活命、要报仇、要出人头地），"
            "有脾气、会算计、懂人情世故；**严禁**「面无表情」「站在天台吹风」「打了个哈欠」「不知道为什么在哭」这类端着架子装深沉的 AI 矫情戏。\n"
            "3. **冲突必须落到具体的人、具体的账、具体的场面**：写清楚是谁欺负/算计了主角、筹码是什么（多少钱、什么资源、谁的脸面）、"
            "主角怎么靠金手指与脑子当场连本带利讨回来，让读者直接感受到情绪宣泄与代入感。\n"
            "4. **严禁 AI 烂大街人名与翻译腔句式**：\n"
            "   - **禁用姓名**：苏衍、沈既白、陆沉舟、姜眠、林夜、顾沉、顾渊、萧辰、叶凡、周鹤年（改用真实接地气、带题材质感的普通人名或狠人名）；\n"
            "   - **禁用 AI 腔**：每份方案中「不是……而是……」句式最多出现 1 次；严禁「脚步顿了一下」「他没回头」「新规则，他写的」「像一把没有刻名的刀」这类文艺装腔短句；\n"
            "   - 全文用**一线网文老作者给主编讲故事的大白话**来写——直白、狠辣、有画面感、有烟火气，读完让人立刻想点下一章。\n"
        )

        core_method_rule = (
            "【核心方法：围绕用户输入方向独立原创发散】\n"
            "1. 直接紧扣用户输入的方向/灵感/题材进行深度原创发散，构建具体可落地的核心金手指/能力（含边界或触发条件）、鲜活人设反差与强情绪开篇冲突，不强制跨书拼装；如有对标书目仅作市场口味参考。\n"
            "2. 每个选题加入 1 处「熟悉框架 + 陌生惊喜」的实战型微创新，避开无脑神豪、纯堆数值、空洞概念流。\n"
            if independent_mode
            else (
                "【核心方法：6维爆款基因拆解 × 跨题材转译 × 接地气商业熔炉】\n"
                "1. **全榜通读与跨平台取材**：必须通读用户提供的**全部平台榜单、完整简介与免费正文**（严禁只盯着列表前 2~3 本书）。"
                "主动利用跨平台基因互补（如：番茄的强开篇钩子与直给情绪爽感 + 起点的扎实成长体系与世界纵深 + 七猫/飞卢的强矛盾冲突与高密度打脸），"
                "不同选题必须分散取材于不同平台与不同书目。\n"
                "2. **6维底层基因拆解（拆情绪与爽点，不抄表层壳子）**：从对标书中拆解真正让读者上头的底层引擎：\n"
                "   ① 核心金手指/发家机制（具体怎么用、怎么变现/变强、有什么条件）  ② 鲜活人设与身份反差  ③ 开篇300字实景钩子\n"
                "   ④ 情绪爽点引擎（信息差打脸/借势反杀/截胡机缘/护短清算/绝境翻盘等）  ⑤ 舞台冲突与利益格局  ⑥ 长线升级目标与悬念\n"
                "3. **母体锚定 + 跨题材本土化转译（杜绝缝合怪）**：强制以当前项目的「频道 + 分类 + 流派」作为唯一母体世界观；"
                "把跨题材对标书的底层爽点转译成当前分类下**接地气、合逻辑、有人情味**的新故事，"
                "让机制服务人物欲望、人物引爆具体冲突、冲突落地成真实爽点。\n"
                "4. **实战型微创新（不做矫情概念）**：每个选题在熟悉商业框架上加入 1 处让读者眼前一亮的玩法或反差（落在具体情节和手段上，而不是玩哲学概念或抽象规则）。\n"
                + style_directive
            )
        )
        formula_spec = (
            "**融合卖点公式**：\n"
            "【核心卖点】... + ... + ...\n"
            "【微创新亮点】（大白话说明打破套路的实战惊喜与爽点闭环，总计 80~120 字）\n\n"
            if independent_mode
            else (
                "**融合卖点公式**：\n"
                "【基因溯源】取《某对标书》的「底层爽点/机制」（本土化转译为……）+《另一对标书》的「人设/情绪反差」+《第三本书》的「开篇/打脸节奏」（必须点出真实参考书名与落地后的新写法）\n"
                "【化学反应与微创新】（40~70 字大白话：说明故事为何接地气自洽，以及相比原对标书最抓读者的 1 处新意）\n\n"
            )
        )
        from app.core.enhancement_prompts import DE_AI_WRITING_DISCIPLINE

        # 多本对标书拆解融合 / 独立原创发散 · 完整爆款选题方案（书名 + 融合卖点公式 + 200字简介 + 黄金前三章节奏）
        fusion_system = (
            "你是带出过多本番茄/起点百万在读爆款的资深网文主编，最痛恨端着架子、玩虚空概念的 AI 味废稿。\n"
            f"你的任务是严格按用户要求产出 **{want_n} 个** 接地气、强代入、高转化的全新原创爆款选题方案（数量必须严格等于 {want_n} 个，不得少出）。\n"
            + de_ai_rules
            + DE_AI_WRITING_DISCIPLINE + "\n"
            + core_method_rule
            + "【底线与差异化（严禁同批串台）】\n"
            "- 严禁照抄任何对标书的原书名、原主角名或原具体桥段；必须贴合当前频道与分类定位，并严格尊重用户在输入框与额外要求里写的自定义规则。\n"
            f"- 本次产出的 {want_n} 个选题必须**彻底独立、严禁同批串台**：不同选题之间绝不允许复用任何配角/反派姓名、前辈名号、招式/功法名、相同年限（如都写「十一年」）或相同冲突筹码（如都写「武考名额」）。\n"
            f"- **主角路线必须错开**：当产出 ≥2 个选题时，至少包含 1 个「真刀真枪能打能升级的实战爽文主角」，禁止把所有选题都写成「没修为的底层手艺人/裁判/后勤」；"
            "且多张卡的【化学反应与微创新】严禁共用「主角不是X，是Y」同一开头句式。\n"
            "【书名硬性规范 —— 违反即不合格】\n"
            + (
                f"- 短篇爆款标题总字数必须 **严格 ≤ {title_limit} 字**（**标点符号也占 1 字**，即中文+数字+标点总长度 ≤ {title_limit}，不含书名号《》），**强烈推荐 16~{title_limit} 字**（知乎盐言/番茄短故事强情绪悬念句式，如「事件触发，反差动作，结果反转」），**必须保留自然逗号停顿、严禁无标点一长串连写**，严禁带《》或「选题1：」前缀。\n"
                if is_short
                else (
                    f"- 书名总字数必须 **严格 ≤ {title_limit} 字**（**标点符号也占 1 字**，即中文+数字+标点总长度 ≤ {title_limit}，不含书名号《》），推荐 10~{title_limit} 字；\n"
                    "- 必须符合网文爆款书名节奏：可用自然逗号停顿（如「开局反差，核心爽点」）或精炼短句，严禁无标点一长串堆砌，严禁带《》或「选题1：」前缀。\n"
                )
            )
            + "【输出格式（纯文本分隔块，严禁输出 JSON，无需转义引号与换行）】\n"
            "每个选题严格按以下模板输出（每个选题都必须以 ===PITCH_START=== 开头、以 ===PITCH_END=== 结尾）：\n"
            "===PITCH_START===\n"
            + (
                f"书名：16~{title_limit} 字的短篇爆款标题（严格不超过 {title_limit} 字，不带书名号）\n"
                + formula_spec
                + "**开篇导语**：\n"
                "知乎盐言/番茄短故事标准第一人称「我」强代入导语（约 180~260 字，前 3 句直接抛出背叛/错位/悬念与核心反差，结尾留强钩子）\n\n"
                "**前三节节奏**（短篇按「节」推进，严禁出现「第X章」，每节写 70~100 字强冲突与反转梗概，严禁在正文中输出字数提示）：\n"
                "- **第1节：小节标题**\n"
                "开篇引爆核心矛盾 + 主角反常冷静或隐藏底牌露出端倪 + 第一重情绪钩子\n"
                "- **第2节：小节标题**\n"
                "对手步步紧逼/作死升级 + 关键证据或反转信息浮出水面 + 蓄力反杀\n"
                "- **第3节：小节标题**\n"
                "当众反转打脸/戳破真相 + 情绪高潮爽点引爆 + 抛出中后段更大反转悬念\n"
                "===PITCH_END==="
                if is_short
                else (
                    f"书名：不超过 {title_limit} 字的爆款书名（不带书名号）\n"
                    + formula_spec
                    + "**200字简介**：\n"
                    "高转化商业简介（约 180~210 字，开局冲突抓人、金手指/反差清晰、结尾留强钩子）\n\n"
                    "**黄金前三章节奏**（每章写 70~100 字剧情梗概，严禁在正文中输出「70~100字」等字数提示）：\n"
                    "- **第1章：章节标题**\n"
                    "开篇强冲突钩子 + 核心机制激活或反转 + 首个小爽点\n"
                    "- **第2章：章节标题**\n"
                    "冲突升级 + 核心人物/反派登场 + 铺垫蓄力\n"
                    "- **第3章：章节标题**\n"
                    "首个大高潮爽点引爆 + 彻底打脸/翻盘 + 留钩子引出后续主线\n"
                    "===PITCH_END==="
                )
            )
            + ("" if not ctx.get("include_meta") else (
                "\n【本轮市场认知输出契约 —— 必须遵守，顺序不可乱】\n"
                "第 1 步（整轮只输出一次，放在所有选题之前）：先输出 ===META_START=== ... ===META_END=== 包裹的市场认知块，内含：\n"
                "① 【市场分析参考】\n题材：…\n脑洞：…\n点子方向：…（各写 2~4 条，必须引用数据包里的真实书名/分类/标签；区分「数据侧参考」与你的判断）\n"
                "② 【思考过的脑洞清单】列出 6~10 个你考虑过的脑洞方向，逐条写一句「留着/淘汰 + 理由」\n"
                "③ 【选中最合适的脑洞】说明为什么选它（结合八大维度：题材风口/书名包装/简介卖点/开篇黄金三章/金手指机制/主角人设/世界观规则/剧情循环与爽点节奏）\n"
                "④ 【脑洞完整概括（20项）】严格按以下 20 项逐条编号输出，缺项视为不合格：\n"
                "1.书名  2.一句话高概念  3.频道与分类标签  4.目标读者与情绪代偿  5.核心卖点  6.200字简介  7.世界观  8.金手指（含触发条件/限制/代价）"
                "  9.主角（欲望/恐惧/缺陷）  10.核心反差  11.核心对手  12.关键配角关系  13.开篇危机  14.黄金前三章节奏  15.剧情循环框架"
                "  16.爽点机制与频率  17.长线期待  18.成长体系  19.中后期高潮与地图  20.商业评估（含短剧/漫剧改编适配）\n"
                "第 2 步：再按下方 ===PITCH_START=== 模板输出选题方案卡（每张卡的书名/机制必须与第④块选中的脑洞一致）。\n"
            ))
            + (ctx.get("strategy_text") or "")
            + creativity_guard
        )
        return [
            {"role": "system", "content": fusion_system},
            {
                "role": "user",
                "content": (
                    f"请严格产出 {want_n} 个差异化爆款选题方案（每个书名严格 ≤ {title_limit} 字）。\n"
                    f"锚点：{ctx['anchor_text']}"
                    f"{ctx['constraint_text']}"
                    f"\n{ctx['market_text']}{ctx['materials_prompt']}"
                ),
            },
        ]
    if half is None:
        want_n = want or 6
        # V26.5: 固定维度序列——每张卡一个维度 + 专属工艺钉子（治模板塌缩）
        base_seq = ["world_variable", "gold_finger", "character", "conflict", "plot", "satisfaction"]
        while len(base_seq) < want_n:
            base_seq.append("genre" if len(base_seq) % 2 == 0 else "tag")
        seq = base_seq[:want_n]
        count_hint = f"产出 {want_n} 张"
        craft_lines = [
            f"第 {i + 1} 张（{cat}）→ {CATEGORY_CRAFT.get(cat, '')}" for i, cat in enumerate(seq)
        ]
        category_rule = "category 只能取：world_variable / gold_finger / character / conflict / plot / satisfaction / genre / tag；"
        assign = (
            "\n【本次卡片维度与工艺要求 —— 逐张对应，顺序与维度不可更改】\n"
            + "\n".join(craft_lines)
            + "\n六张卡的设定机制、叙述句式、题材切口必须互不相同（质量法则第 4 条）。"
        )
    else:
        n = half["count"]
        count_hint = f"产出 {n} 张" if n else "产出 3-4 张"
        cats = [c.strip() for c in half["categories"].split("/") if c.strip()]
        craft_lines = [
            f"第 {i + 1} 张（{cat}）→ {CATEGORY_CRAFT.get(cat, '')}" for i, cat in enumerate(cats)
        ]
        category_rule = f"category 只允许：{half['categories']}；"
        assign = (
            f"\n【并行分工 —— 严格遵守】本次{count_hint}卡片，全部落在上述 category 内，"
            "每张对应一个不同的 category；"
            f"另半组（{half['other']}）由并行任务负责，严禁越界输出对方维度的 category。"
            + ("\n【本半组工艺要求】\n" + "\n".join(craft_lines) if craft_lines else "")
        )
    # ai 来源：每张卡带「一句话卖点 + 熟悉感 + 陌生感」验证字段（灵感构思 v2 P0）
    schema = "{cards: [{category, title, content}]}"
    if ctx.get("source") == "ai":
        schema = "{cards: [{category, title, content, pitch, familiar, novelty}]}"
    strategy_part = ctx.get("strategy_text") or ""
    return [
        {
            "role": "system",
            "content": (
                ctx["system_prompt"]
                + strategy_part
                + f" 输出 JSON：{schema}；"
                + category_rule
                + f"title 是脑洞卡名（{CARD_TITLE_MAX} 字以内，上限而非目标值，是核心意象不是书名，"
                "无前缀、无书名号、无冒号），"
                "content 是 60-120 字的脑洞设定描述（不是作品简介，不用成书叙述口吻）。"
                + (
                    "每张卡额外带三个验证字段："
                    "pitch = 一句话卖点（≤30 字，按「谁 + 陷入什么死局 + 靠什么翻盘 + 爽点在哪」公式）；"
                    "familiar = 熟悉感（≤12 字，这张卡沿用了哪条已被市场验证的套路）；"
                    "novelty = 陌生感（≤15 字，具体新在哪里，禁止写「创新」这类空词）。"
                    if ctx.get("source") == "ai"
                    else ""
                )
                + assign
                + creativity_guard
            ),
        },
        {
            "role": "user",
            "content": (
                f"{ctx['meta'][1]}。\n锚点：{ctx['anchor_text']}"
                f"{ctx['constraint_text']}"
                + (
                    "\n【必含要素分工】上述必含要素由两半组共同覆盖："
                    "与你的 category 维度相关的要素必须由你真实落地；"
                    "确实无法归入你维度的才留给另一侧——禁止双方都默认对方会覆盖。"
                    if half
                    else ""
                )
                + f"\n{ctx['market_text']}{ctx['materials_prompt']}"
            ),
        },
    ]


def _trim_title_to_limit(raw_title: str, limit: int) -> str:
    """按前端 countTitleChars 严格同口径（中文/英文/数字/标点均计 1 字，仅书名号《》不计）截断书名。"""
    t = re.sub(r'^(?:选题\s*\d+\s*[：:]\s*|书名\s*[：:]\s*)', "", raw_title.strip())
    t = re.sub(r'^[《「『"\'\s]+|[》」』"\'\s]+$', "", t).strip()
    t = t.replace("《", "").replace("》", "")
    if len(t) <= limit:
        return t
    return t[:limit].rstrip("，,、：:。！？!?. ")


def _split_list_lines(block: str) -> List[str]:
    out: List[str] = []
    for line in (block or "").splitlines():
        s = line.strip()
        if not s:
            continue
        s = re.sub(r"^(?:[-*·•]+|\d+[.、)）])\s*", "", s).strip()
        if not s:
            continue
        out.append(s[:300])
    return out


def _extract_ideation_meta(raw_text: str) -> Optional[Dict[str, Any]]:
    """解析 AI 发散的 ===META_START=== 块：市场分析参考 / 思考过的脑洞 / 选中理由 / 20项概括。

    模型没按 META 标记输出但写了这些小节时，从首个 ===PITCH_START=== 之前尽力提取；都没有返回 None。
    """
    text = raw_text or ""
    start_tok, end_tok = "===META_START===", "===META_END==="
    block = ""
    i = text.find(start_tok)
    if i >= 0:
        j = text.find(end_tok, i)
        if j > i:
            block = text[i + len(start_tok): j]
        else:
            k = text.find("===PITCH_START===", i)
            block = text[i + len(start_tok): k if k > i else len(text)]
    else:
        k = text.find("===PITCH_START===")
        head = text[:k] if k > 0 else text
        if ("脑洞完整概括" in head or "市场分析参考" in head) and "===PITCH_START===" not in head[:50]:
            block = head
    if not block.strip() or ("市场分析" not in block and "脑洞" not in block):
        return None

    def _section(names: List[str]) -> str:
        for name in names:
            m = re.search(r"【" + re.escape(name) + r"[^】]*】", block)
            if not m:
                continue
            rest = block[m.end():]
            nxt = re.search(r"\n\s*【[^】]+】", rest)
            return (rest[: nxt.start()] if nxt else rest).strip()
        return ""

    market_block = _section(["市场分析参考", "市场分析"])
    themes: List[str] = []
    brainholes_model: List[str] = []
    directions: List[str] = []
    if market_block:
        parts = re.split(r"\n\s*(?=(?:题材|类型|脑洞|点子方向|方向)[：:])", market_block)
        for part in parts:
            s = part.strip()
            if not s:
                continue
            m = re.match(r"^(题材|类型|脑洞|点子方向|方向)[：:]\s*(.*)$", s, re.S)
            if not m:
                continue
            label, body = m.group(1), m.group(2).strip()
            items = _split_list_lines(body)
            if label in ("题材", "类型"):
                # 「都市高武、玄幻脑洞」这种单行并列要拆开
                for it in items:
                    parts_list = [x.strip() for x in re.split(r"[、；;]|(?<=\S)\s{2,}", it) if x.strip()]
                    themes.extend(parts_list or [it])
            elif label == "脑洞":
                brainholes_model.extend(items)
            else:
                directions.extend(items)
    ideas = _split_list_lines(_section(["思考过的脑洞清单", "思考过的脑洞", "脑洞清单"]))
    chosen = _section(["选中最合适的脑洞", "选中的脑洞", "最终选择", "选中理由"]).strip()[:1200]
    summary_block = _section(["脑洞完整概括（20项）", "脑洞完整概括(20项)", "脑洞完整概括", "脑洞概况"])
    summary: List[Dict[str, Any]] = []
    for line in (summary_block or "").splitlines():
        s = line.strip()
        if not s:
            continue
        m = re.match(r"^(\d+)\s*[.、:：)）]\s*(.+)$", s)
        if not m:
            continue
        idx = int(m.group(1))
        body = m.group(2).strip()
        fm = re.match(r"^([^：:]{1,20})[：:]\s*(.*)$", body)
        if fm:
            summary.append({"index": idx, "field": fm.group(1).strip(), "content": fm.group(2).strip()[:600]})
        else:
            summary.append({"index": idx, "field": "", "content": body[:600]})
        if len(summary) >= 20:
            break
    if not (themes or brainholes_model or directions or ideas or chosen or summary):
        return None
    return {
        "themes": themes[:8],
        "brainholes": brainholes_model[:8],
        "idea_directions": directions[:8],
        "ideas_considered": ideas[:15],
        "chosen_idea": chosen,
        "brainhole_summary": summary,
        "summary_item_count": len(summary),
        "raw": block.strip()[:8000],
    }


def _market_extras(ctx: Dict[str, Any], meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """把数据侧市场参考与模型 META 块合并成可回传前端的附加字段。"""
    data_ref = ctx.get("market_reference") or {}
    meta = meta or {}
    analysis = {
        "themes": meta.get("themes") or data_ref.get("themes") or [],
        "brainholes": meta.get("brainholes") or data_ref.get("brainholes") or [],
        "idea_directions": meta.get("idea_directions") or data_ref.get("idea_directions") or [],
        "source": "model+database" if meta else "database",
        "note": "市场分析参考（题材/脑洞/点子方向），数据侧来自真实榜单与昨日首秀统计",
    }
    out: Dict[str, Any] = {
        "cp_filter": ctx.get("cp_filter") or {},
        "market_analysis": analysis,
        "market_cognition": ctx.get("market_cognition") or {},
    }
    if meta:
        out.update({
            "ideas_considered": meta.get("ideas_considered") or [],
            "chosen_idea": meta.get("chosen_idea") or "",
            "brainhole_summary": meta.get("brainhole_summary") or [],
            "summary_item_count": meta.get("summary_item_count") or len(meta.get("brainhole_summary") or []),
        })
    return out


def _finalize_pool_cards(
    cards_raw: List[Any],
    *,
    source: str,
    want: int,
    must_include: List[str],
    must_exclude: List[str],
    evidence: List[Any],
    is_short: bool = False,
) -> Dict[str, Any]:
    """pool-source 共享后处理：标题清洗/查重/约束自检（同步与流式端点共用）。"""
    title_limit = 25 if is_short else 15
    cards = []
    for c in cards_raw or []:
        if not isinstance(c, dict):
            continue
        raw_title = str(c.get("title", "")).strip()
        if source == "ai":
            title = _trim_title_to_limit(raw_title, title_limit)
        else:
            title = _clean_card_title(raw_title)
        content = str(c.get("content", "")).strip()
        if not title or not content:
            continue
        if source == "ai":
            # 清理模型偶发回显的提示词字数标注，如「（70~100字）」「(180~210字)」
            content = re.sub(r"[（(]\s*\d+\s*[~～\-—]\s*\d+\s*字\s*[）)]\s*", "", content)
        card = {
            "category": str(c.get("category", "plot")),
            "title": title,
            "content": content[:2600] if source == "ai" else content[:400],
        }
        if source == "ai":
            card["pitch"] = str(c.get("pitch", "")).strip()[:60]
            card["familiar"] = str(c.get("familiar", "")).strip()[:24]
            card["novelty"] = str(c.get("novelty", "")).strip()[:40]
        cards.append(card)
    raw_count = len(cards)
    max_cards = want if want else 8
    cards = _dedup_cards(cards)[:max_cards]
    deduped = raw_count - len(cards)

    # 约束自检：给用户如实反馈「哪些硬性要求没被满足」，而不是默默交付不合格结果
    violations: List[str] = []
    if must_exclude:
        for c in cards:
            blob = f"{c.get('title','')}{c.get('content','')}"
            hit = [w for w in must_exclude if w in blob]
            if hit:
                violations.append(f"卡片「{c.get('title','')}」出现排除词：{'、'.join(hit)}")
    if must_include:
        allblob = "".join(f"{c.get('title','')}{c.get('content','')}" for c in cards)
        missing = [w for w in must_include if w not in allblob]
        if missing:
            violations.append(f"整组卡片未覆盖必含要素：{'、'.join(missing)}")
    return {"cards": cards, "evidence": evidence, "deduped": deduped, "violations": violations}


_BANNED_AI_NAMES_RE = re.compile(r"苏衍|沈既白|陆沉舟|姜眠|林夜|顾沉|顾渊|萧辰|叶凡|周鹤年")


def _card_needs_de_ai_wash(content: str) -> Tuple[bool, List[str]]:
    """复用编辑器 anti_ai_guard 对单张选题卡做 0 延迟 AI 味体检，仅超标时返回 True。"""
    if not content or len(content) < 60:
        return False, []
    reasons: List[str] = []
    try:
        from app.services.proseforge.guards.anti_ai_guard import check_anti_ai
        score, findings = check_anti_ai(content)
        if score >= 30:
            codes = sorted({str(f.get("code") or "") for f in findings[:6] if f.get("code")})
            reasons.append(f"AI腔评分={score}({','.join(codes)})")
    except Exception as _guard_err:
        logger.debug("anti_ai_guard check skipped: %s", _guard_err)
    dash_cnt = content.count("——")
    if dash_cnt >= 5:
        reasons.append(f"破折号过多({dash_cnt}处)")
    hit_names = sorted(set(_BANNED_AI_NAMES_RE.findall(content)))
    if hit_names:
        reasons.append(f"命中AI高频人名({'/'.join(hit_names)})")
    return bool(reasons), reasons


async def _de_ai_wash_cards_if_needed(
    cards: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], int]:
    """对 AI 味超标的选题卡并发做一次轻量去 AI 味润色（保留全部设定与 3 大结构模块），正常卡 0 延迟放行。"""
    from app.core.enhancement_prompts import DE_AI_WRITING_DISCIPLINE

    flagged: List[Tuple[int, List[str]]] = []
    for idx, c in enumerate(cards):
        need, reasons = _card_needs_de_ai_wash(str(c.get("content") or ""))
        if need:
            flagged.append((idx, reasons))
    if not flagged:
        return cards, 0

    async def _wash_one(idx: int, reasons: List[str]) -> Tuple[int, Optional[str]]:
        orig = str(cards[idx].get("content") or "")
        wash_msgs = [
            {
                "role": "system",
                "content": (
                    "你是十年一线网文老作者与主编，负责给选题方案做【轻量去 AI 味润色】。\n"
                    "要求：\n"
                    "1. 严格保留原有的书名核心创意、3 大结构标题（**融合卖点公式**、**200字简介**、**黄金前三章节奏**）与所有对标书溯源，不删减核心卖点；\n"
                    "2. 重点清理以下 AI 味毛病：" + "；".join(reasons) + "；\n"
                    "3. 彻底消除「不是…而是…」、多余破折号（——）、装深沉短句、俗套比喻与 AI 高频姓名（如苏衍/沈既白/陆沉舟/姜眠/林夜/顾沉等，直接替换为真实接地气的普通人名）；\n"
                    "4. 用接地气、有烟火气和情绪张力的网文大白话重写，只输出润色后的完整方案正文，不要任何解释或前缀。\n"
                    + DE_AI_WRITING_DISCIPLINE
                ),
            },
            {"role": "user", "content": orig},
        ]
        try:
            washed = await _call_llm_active(
                wash_msgs,
                temperature=0.55,
                max_tokens=2400,
                timeout_seconds=45,
            )
            cleaned = (washed or "").strip()
            cleaned = re.sub(r"[（(]\s*\d+\s*[~～\-—]\s*\d+\s*字\s*[）)]\s*", "", cleaned)
            if len(cleaned) >= max(120, int(len(orig) * 0.5)) and "**" in cleaned:
                return idx, cleaned[:2600]
        except Exception as exc:
            logger.warning("[pool-source] 第 %d 张卡去 AI 味润色跳过: %s", idx + 1, exc)
        return idx, None

    results = await asyncio.gather(*[_wash_one(idx, reasons) for idx, reasons in flagged])
    updated = [dict(c) for c in cards]
    washed_count = 0
    for idx, cleaned in results:
        if cleaned:
            updated[idx]["content"] = cleaned
            washed_count += 1
    return updated, washed_count


def _parse_pitch_blocks(raw_text: str) -> List[Dict[str, str]]:
    """零转义分隔块解析器：按 ===PITCH_START=== / ===PITCH_END=== 解析完整选题；
    同时兼容 Markdown「### 选题 N」格式与传统 JSON 格式，彻底根治高温度对话引号/截断导致的 JSON 解析失败。
    """
    text = (raw_text or "").strip()
    if not text:
        return []

    def _extract_title_and_body(block: str) -> Optional[Dict[str, str]]:
        b = block.strip()
        if len(b) < 60:
            return None
        lines = b.splitlines()
        title = ""
        body_lines: List[str] = []
        title_found = False
        for ln in lines:
            s = ln.strip()
            if not title_found:
                m1 = re.match(r"^(?:\*{0,2})?书名(?:\*{0,2})?\s*[：:]\s*(.+)$", s)
                if m1:
                    title = m1.group(1).strip()
                    title_found = True
                    continue
                m2 = re.match(r"^(?:#{1,4}\s*)?(?:选题\s*\d+\s*[：:.\-—]?\s*)?《([^》\n]{2,35})》\s*$", s)
                if m2:
                    title = m2.group(1).strip()
                    title_found = True
                    continue
                if re.match(r"^#{1,4}\s*选题\s*\d+\s*$", s):
                    continue
            body_lines.append(ln)
        if not title:
            m_any = re.search(r"《([^》\n]{2,35})》", b[:200])
            if m_any:
                title = m_any.group(1).strip()
        body = "\n".join(body_lines).strip()
        title = re.sub(r"^[《「『\"'\*\s]+|[》」』\"'\*\s]+$", "", title).strip()
        if not title or len(body) < 50:
            return None
        return {"category": "plot", "title": title, "content": body}

    cards: List[Dict[str, str]] = []
    # 1) 主协议：===PITCH_START=== ... ===PITCH_END===（允许末尾一个未闭合块在内容足够完整时保留）
    if "===PITCH_START===" in text:
        parts = text.split("===PITCH_START===")[1:]
        for p in parts:
            if "===PITCH_END===" in p:
                blk = p.split("===PITCH_END===", 1)[0]
                parsed = _extract_title_and_body(blk)
                if parsed:
                    cards.append(parsed)
            else:
                # 若末尾块虽被截断但已包含三模块中的至少两块且 ≥ 180 字，仍可无损抢救
                blk = p.strip()
                if len(blk) >= 180 and any(k in blk for k in ("200字简介", "黄金前三章", "开篇导语", "前三节节奏")):
                    parsed = _extract_title_and_body(blk)
                    if parsed:
                        cards.append(parsed)
        if cards:
            return cards

    # 2) Markdown 回退：### 选题 1 / 选题 1 块分割
    md_parts = re.split(r"(?m)(?=^(?:#{1,4}\s*)?选题\s*\d+)", text)
    if len(md_parts) > 1:
        for p in md_parts:
            parsed = _extract_title_and_body(p)
            if parsed:
                cards.append(parsed)
        if cards:
            return cards

    # 3) 兼容旧 JSON 格式
    obj = _json_from_llm(text)
    if obj and isinstance(obj.get("cards"), list) and obj["cards"]:
        return obj["cards"]
    salvaged = _salvage_truncated_cards(text)
    if salvaged:
        return salvaged

    # 4) 单篇无分隔符兜底
    single = _extract_title_and_body(text)
    return [single] if single else []


@router.post("/pool-source")
async def pool_source(request: PoolSourceRequest):
    """动态卡池素材来源：AI 生成 / 扫榜分析 / 拆书分析 / 排行榜分析 → 候选卡片

    - 商业级实证：扫榜/排行榜/灵感构思会优先自动注入「该分类番茄榜真实TOP书」为提炼依据，
      结论必须基于真实书目，禁止凭空幻想；
    - 宁缺毋滥：LLM 不可用或拉不到真实数据时，明确阻断并告知原因，不产出占位/充数内容。
    """
    ctx = await _prepare_pool_source(request)
    if ctx["blocked"] is not None:
        return ctx["blocked"]
    source = ctx["source"]
    evidence = ctx["evidence"]
    want = ctx["want"]
    must_include = ctx["must_include"]
    must_exclude = ctx["must_exclude"]
    try:
        # 创造性滑块自动联动采样参数与高创意稳态护栏
        llm_temp, _top_p, _presence_pen, creativity_guard = _resolve_ideation_sampling(request.temperature)
        messages = _pool_source_messages(ctx, creativity_guard=creativity_guard)

        # ===== 心跳上报：LLM 单次调用约 90 秒且无内部进度，靠后台任务每 3 秒
        # 把「已生成 X 秒」写进进度存储，前端轮询展示——证明后端活着，不是页面卡死 =====
        request_id = (request.request_id or "").strip()
        progress_key = f"pool_{request_id}" if request_id else ""
        want_label = f"{want} 个" if want else "6-8 个"

        def _report_progress(msg: str) -> None:
            if not progress_key:
                return
            try:
                from app.services.novel_downloader import novel_downloader

                novel_downloader._update_progress(progress_key, {
                    "status": "analyzing",
                    "percent": 0.0,
                    "message": msg,
                })
            except Exception as exc:
                logger.debug("[Incubate] Suppressed: %s", exc)

        import time as _time_mod

        _hb_start = _time_mod.time()

        async def _heartbeat() -> None:
            while True:
                await asyncio.sleep(3)
                _report_progress(f"AI 正在生成 {want_label}方案…已 {_time_mod.time() - _hb_start:.0f} 秒")

        _report_progress(f"已提交生成请求（{want_label}方案）…")
        hb_task = asyncio.create_task(_heartbeat()) if progress_key else None
        try:
            raw = await _call_llm_active(
                messages,
                temperature=llm_temp,
                max_tokens=16000,
                timeout_seconds=300,
            )
        finally:
            if hb_task:
                hb_task.cancel()
        _report_progress("AI 生成完成，正在解析与查重…")
        # AI 发散走 ===PITCH_START=== 纯文本协议（提示词明确禁止 JSON）：
        # 先按分隔块解析，避免把 META 块交给 JSON 修复模型（多一次调用且可能污染卡片）。
        cards_raw = _parse_pitch_blocks(raw) if source == "ai" else None
        if not cards_raw:
            obj = _json_from_llm(raw)
            cards_raw = (obj or {}).get("cards") if obj else None
        if not cards_raw:
            # V26.5: JSON 被输出 token 截断时按括号配对抢救已完成的卡片
            cards_raw = _salvage_truncated_cards(raw)
            if cards_raw:
                logger.warning(
                    "pool-source JSON 截断，抢救出 %d 张卡片（source=%s）", len(cards_raw), source
                )
        if not cards_raw:
            cards_raw = await _repair_pool_cards_json(raw, want=want, is_ai_source=(source == "ai"))
            if cards_raw:
                logger.info("pool-source 低温 JSON 整理兜底成功，恢复 %d 张卡片（source=%s）", len(cards_raw), source)
        if not cards_raw:
            raise ValueError("AI 未返回卡片")
        # 规范化标题（剥前缀/去括号/限字数）+ 查重 + 约束自检（与流式端点共享同一后处理）
        data = _finalize_pool_cards(
            cards_raw, source=source, want=want,
            must_include=must_include, must_exclude=must_exclude, evidence=evidence,
        )
        if not data["cards"]:
            raise ValueError("AI 返回卡片为空")
        if ctx.get("strategy"):
            data["strategy"] = ctx["strategy"]
            data["strategy_label"] = ctx["strategy_label"]
        if data["deduped"] > 0:
            logger.info("pool-source 查重过滤 %d 张重复卡片（source=%s）", data["deduped"], source)
        if data["violations"]:
            logger.info("pool-source 约束自检发现 %d 项偏差（source=%s）", len(data["violations"]), source)
        _sync_meta = _extract_ideation_meta(raw) if source == "ai" else None
        data.update(_market_extras(ctx, _sync_meta))
        return {"code": 0, "message": "success", "data": data}
    except Exception as e:
        logger.warning("pool-source LLM 失败（source=%s）: %s", source, e)
        code, msg = _classify_llm_error(e)
        # 回退链明示：主模型失败后 call_llm 已依次尝试手写回退链 + 备用池派生候选，
        # 仍失败才到这里。把尝试过的候选与本地证据如实回传，绝不编造候选卡片充数。
        try:
            _fb_labels = fallback_candidate_labels()
        except Exception:
            _fb_labels = []
        _suggestion = (
            "回退链与备用池均已尝试仍不可用：请等冷却结束或检查模型配置后重试；"
            "下方仅为本地榜单证据（未生成候选，未编造）。"
            if code == "circuit"
            else "已尝试回退链与备用池仍失败：请检查 AI 模型配置后稍后重试；"
                 "下方仅为本地榜单证据（未生成候选，未编造）。"
        )
        return {
            "code": 1,
            "message": msg,
            "data": {
                "cards": [],
                "evidence": evidence,
                "degraded": True,
                "blocked": True,
                "cp_filter": ctx.get("cp_filter") or {},
                "fallback": {
                    "attempted": True,
                    "candidates": _fb_labels,
                    "local_evidence_count": len(evidence),
                    "note": "主模型与回退候选均不可用，已降级为仅返回本地榜单证据，未编造候选。",
                },
                "reason": {
                    "code": code,
                    "msg": msg,
                    "suggestion": _suggestion,
                },
            },
        }


class BenchmarkChapterBook(BaseModel):
    id: str
    name: str = ""
    platform: str = "fanqie"


class BenchmarkChaptersRequest(BaseModel):
    books: List[BenchmarkChapterBook] = []
    chapters: int = 3


def _normalize_benchmark_novel_id(book_id: str, platform: str) -> Tuple[str, str]:
    """将榜单书 ID + 平台名规范化为 get_chapter_content 识别的 novel_id（支持番茄/起点/飞卢/晋江/七猫/盐言）。"""
    raw_id = str(book_id or "").strip()
    p = str(platform or "").strip().lower()
    alias = {
        "feilu": "faloo",
        "jinjiang": "jjwxc",
        "zhihu_yanyan": "yanyan",
        "zhihu": "yanyan",
    }
    p = alias.get(p, p)
    known_prefixes = ("fanqie_", "qidian_", "faloo_", "jjwxc_", "qimao_", "yanyan_")
    if any(raw_id.startswith(pref) for pref in known_prefixes):
        prefix = raw_id.split("_", 1)[0]
        return raw_id, prefix
    if p in ("qidian", "faloo", "jjwxc", "qimao", "yanyan"):
        return f"{p}_{raw_id}", p
    return raw_id, (p or "fanqie")


@router.post("/market-cognition")
async def get_market_cognition(request: MarketCognitionRequest):
    """AI 熔炼前置：按篇幅分流读榜单 + 昨日首秀统计 + 对标书选定章节正文，返回市场认知数据包。"""
    from app.services.wangwen_cognition import build_market_cognition

    pack = await build_market_cognition(
        story_length=request.story_length,
        channel=request.channel,
        category=request.category,
        genres=list(request.genres or []),
        tags=list(request.tags or []),
        chapter_start=request.chapter_start,
        chapter_end=request.chapter_end,
        include_chapters=bool(request.include_chapters),
    )
    return {
        "code": 0,
        "message": "success",
        "data": {
            "markdown": pack["markdown"],
            "meta": pack["meta"],
            "market_reference": (pack["meta"] or {}).get("market_reference") or {},
        },
    }


@router.post("/benchmark-chapters")
async def fetch_benchmark_opening_chapters(request: BenchmarkChaptersRequest):
    """按需并发抓取当前已抓取/所选对标书的免费前 N 章正文（支持番茄/起点/晋江/飞卢/七猫/盐言），短篇每本全读，长篇支持前 10 章。"""
    from app.api.v1.downloader import get_chapter_content

    max_books = 25
    max_chapters = max(1, min(10, int(request.chapters or 3)))
    target_books = [b for b in (request.books or []) if (b.id or "").strip()][:max_books]
    if not target_books:
        return {"code": 0, "data": {"books": [], "total_books_fetched": 0, "total_chapters_fetched": 0}}

    sem = asyncio.Semaphore(8)
    excerpt_limit = 2400 if max_chapters == 1 else (1400 if max_chapters <= 3 else 650)

    async def _fetch_one_chapter(novel_id: str, ch_no: int) -> Optional[Dict[str, Any]]:
        async with sem:
            try:
                res = await asyncio.wait_for(get_chapter_content(novel_id, ch_no), timeout=16.0)
            except Exception as exc:
                logger.warning("[benchmark-chapters] 拉取失败 (%s#%d): %s", novel_id, ch_no, exc)
                return None
            if not isinstance(res, dict):
                return None
            src = str(res.get("source") or "")
            if src.endswith("_vip_locked"):
                return None
            if src == "yanyan_protected" and not res.get("is_full_content"):
                return None
            raw_content = str(res.get("content") or "").strip()
            if len(raw_content) < 80:
                return None
            excerpt = re.sub(r"\n{3,}", "\n\n", raw_content)[:excerpt_limit].strip()
            return {
                "chapter_number": ch_no,
                "title": str(res.get("title") or f"第{ch_no}章").strip(),
                "excerpt": excerpt,
                "word_count": len(raw_content),
            }

    async def _fetch_book(b: BenchmarkChapterBook) -> Dict[str, Any]:
        novel_id, norm_platform = _normalize_benchmark_novel_id(b.id, b.platform)
        ch_results = await asyncio.gather(
            *[_fetch_one_chapter(novel_id, ch_no) for ch_no in range(1, max_chapters + 1)]
        )
        valid = [c for c in ch_results if c is not None]
        return {
            "id": b.id,
            "novel_id": novel_id,
            "name": b.name or b.id,
            "platform": norm_platform,
            "fetched_count": len(valid),
            "chapters": valid,
        }

    books_out = await asyncio.gather(*[_fetch_book(b) for b in target_books])
    total_books_fetched = sum(1 for item in books_out if item["fetched_count"] > 0)
    total_chapters_fetched = sum(item["fetched_count"] for item in books_out)
    return {
        "code": 0,
        "data": {
            "books": books_out,
            "total_books_fetched": total_books_fetched,
            "total_chapters_fetched": total_chapters_fetched,
        },
    }


@router.post("/pool-source/stream")
async def pool_source_stream(request: PoolSourceRequest):
    """流式版 pool-source（SSE）：思考/草稿实时下发。

    说明：曾实测「设定侧/剧情侧」双路并行——两路确实并发启动，但单 Key 的上游
    吞吐是共享瓶颈，6 张卡总耗时反而从 88 秒涨到 133-143 秒，且并发流偶发被
    截断导致半组静默丢卡。故回退为单路流式：整组一次生成（与 /pool-source
    完全相同的提示词语义），思考与草稿增量实时推给前端，用户不再对着转圈盲等。
    事件格式（data: JSON）：
      {"type":"delta","part":0,"label":"AI 构思","kind":"reasoning|content","content":"..."}
      {"type":"done","data":{...与 /pool-source 的 data 相同结构...}}
      {"type":"error","detail":"..."}
    """
    ctx = await _prepare_pool_source(request)
    if ctx["blocked"] is not None:
        blocked = ctx["blocked"]

        async def _blocked_gen():
            yield "data: " + json.dumps(
                {"type": "done", "code": blocked["code"], "message": blocked["message"], "data": blocked["data"]},
                ensure_ascii=False,
            ) + "\n\n"

        return StreamingResponse(_blocked_gen(), media_type="text/event-stream", headers=_SSE_HEADERS)

    # 动态解析系统当前活动/默认模型，杜绝硬编码锁死 deepseek 导致多模型用户流式报错
    try:
        _prov, model_id, api_key, base_url, _cid = validate_and_resolve_model(
            model_id=None, provider=None
        )
    except Exception as e:
        detail = str(e)

        async def _resolve_err_gen():
            yield "data: " + json.dumps({"type": "error", "detail": detail}, ensure_ascii=False) + "\n\n"

        return StreamingResponse(_resolve_err_gen(), media_type="text/event-stream", headers=_SSE_HEADERS)
    if not api_key and _prov not in ("ollama", "local-engine", "local", "lmstudio", "llama_server"):
        detail = f"未找到可用模型（{model_id or '默认模型'}）的 API Key，请在模型配置中设置"

        async def _key_err_gen():
            yield "data: " + json.dumps({"type": "error", "detail": detail}, ensure_ascii=False) + "\n\n"

        return StreamingResponse(_key_err_gen(), media_type="text/event-stream", headers=_SSE_HEADERS)

    llm_temperature, llm_top_p, llm_presence_penalty, creativity_guard = _resolve_ideation_sampling(
        request.temperature
    )
    label = "AI 构思"
    # V26.5: 流式路径必须显式给 max_tokens（默认 2000 会截断长方案）
    STREAM_MAX_TOKENS = 16000

    async def event_gen():
        try:
            is_short_proj = (ctx.get("anchors") or {}).get("story_length") == "short"
            if ctx["source"] == "ai":
                # 通用自适应计数调度器：支持任意 1~30 个方案，按模型实际产出自动缩放单批上限，
                # 使用零转义 ===PITCH_START=== 分隔块协议 + 逐批实时推卡（partial_cards），一劳永逸杜绝截断丢卡。
                want_n = int(ctx.get("want") or 3)
                batch_cap = min(3, want_n)
                max_rounds = want_n + 6
                round_idx = 0
                consecutive_empty = 0
                round_temp = llm_temperature
                all_raw_cards: List[Dict[str, Any]] = []
                data: Dict[str, Any] = {
                    "cards": [], "evidence": ctx["evidence"], "deduped": 0, "violations": [],
                }
                market_extra: Dict[str, Any] = _market_extras(ctx)
                data.update(market_extra)

                while len(data["cards"]) < want_n and round_idx < max_rounds and consecutive_empty < 3:
                    round_idx += 1
                    remaining = want_n - len(data["cards"])
                    batch_n = min(batch_cap, remaining)
                    round_ctx = {**ctx, "want": batch_n, "include_meta": round_idx == 1}
                    round_msgs = _pool_source_messages(round_ctx, creativity_guard=creativity_guard)
                    if data["cards"]:
                        existing_titles = [c["title"] for c in data["cards"]]
                        round_msgs[-1]["content"] += (
                            f"\n【已生成书名（严禁重复或相似套路，必须写出全新视角）】：{'、'.join(existing_titles)}"
                        )
                        yield "data: " + json.dumps({
                            "type": "delta", "part": 0, "label": label,
                            "kind": "reasoning",
                            "content": f"\n已完成 {len(data['cards'])}/{want_n} 个方案，正在生成下一批（本批 {batch_n} 个，自动避重）…\n",
                        }, ensure_ascii=False) + "\n\n"

                    round_buf: List[str] = []
                    try:
                        gen = _stream_with_key_rotation(
                            api_key,
                            base_url,
                            model_id,
                            round_msgs,
                            round_temp,
                            llm_top_p,
                            0.0,
                            llm_presence_penalty,
                            False,
                            STREAM_MAX_TOKENS,
                            provider=_prov,
                        )
                        async for chunk in gen:
                            if not chunk.startswith("data: "):
                                continue
                            try:
                                evt = json.loads(chunk[6:])
                            except Exception:
                                continue
                            etype = evt.get("type")
                            if etype == "error":
                                raise RuntimeError(str(evt.get("content", "流式调用失败")))
                            if etype in ("reasoning", "thinking"):
                                yield "data: " + json.dumps({
                                    "type": "delta", "part": 0, "label": label,
                                    "kind": "reasoning", "content": evt.get("content", ""),
                                }, ensure_ascii=False) + "\n\n"
                            elif etype == "content":
                                piece = evt.get("content", "")
                                round_buf.append(piece)
                                yield "data: " + json.dumps({
                                    "type": "delta", "part": 0, "label": label,
                                    "kind": "content", "content": piece,
                                }, ensure_ascii=False) + "\n\n"
                            elif etype == "done":
                                break
                        round_raw = "".join(round_buf)
                    except Exception as stream_err:
                        if round_buf:
                            round_raw = "".join(round_buf)
                        else:
                            logger.warning("pool-source/stream 第 %d 批流式失败，切统一网关重试: %s", round_idx, stream_err)
                            yield "data: " + json.dumps({
                                "type": "delta", "part": 0, "label": label,
                                "kind": "reasoning", "content": "模型响应较慢，已自动切换稳定通道重试，请稍候…\n",
                            }, ensure_ascii=False) + "\n\n"
                            round_raw = await _call_llm_active(
                                round_msgs,
                                max_tokens=STREAM_MAX_TOKENS,
                                temperature=round_temp,
                                timeout_seconds=120,
                            ) or ""

                    if round_idx == 1 and round_raw.strip():
                        _meta = _extract_ideation_meta(round_raw)
                        if _meta:
                            market_extra = _market_extras(ctx, _meta)
                            data.update(market_extra)
                    parsed_cards = _parse_pitch_blocks(round_raw)
                    if not parsed_cards and round_raw.strip():
                        yield "data: " + json.dumps({
                            "type": "delta", "part": 0, "label": label,
                            "kind": "reasoning", "content": "\n草稿已输出完毕，正在整理方案格式，请稍候…\n",
                        }, ensure_ascii=False) + "\n\n"
                        parsed_cards = await _repair_pool_cards_json(round_raw, want=batch_n, is_ai_source=True) or []

                    prev_count = len(data["cards"])
                    if parsed_cards:
                        all_raw_cards.extend(list(parsed_cards))
                        merged = _finalize_pool_cards(
                            all_raw_cards,
                            source=ctx["source"], want=want_n,
                            must_include=ctx["must_include"], must_exclude=ctx["must_exclude"],
                            evidence=ctx["evidence"], is_short=is_short_proj,
                        )
                        new_added = len(merged["cards"]) - prev_count
                        if new_added > 0:
                            merged.update(market_extra)
                            data = merged
                            consecutive_empty = 0
                            # 逐批实时推给前端展示，选 10/20 个时不用干等全部完成
                            yield "data: " + json.dumps({
                                "type": "partial_cards",
                                "data": {"cards": data["cards"], "want": want_n},
                            }, ensure_ascii=False) + "\n\n"
                            # 自适应单批上限：若本批实际有效产出少于请求数（说明模型触及输出上限），后续自动缩容
                            if new_added < batch_n:
                                batch_cap = max(1, new_added)
                        else:
                            consecutive_empty += 1
                            round_temp = min(round_temp, 0.72)
                    else:
                        consecutive_empty += 1
                        round_temp = min(round_temp, 0.72)
                        batch_cap = max(1, batch_cap - 1)

                if not data["cards"]:
                    raise ValueError("AI 未返回有效创意方案")
            else:
                stream_messages = _pool_source_messages(ctx, creativity_guard=creativity_guard)
                buffer: List[str] = []
                gen = _stream_with_key_rotation(
                    api_key,
                    base_url,
                    model_id,
                    stream_messages,
                    llm_temperature,
                    llm_top_p,
                    0.0,
                    llm_presence_penalty,
                    False,
                    STREAM_MAX_TOKENS,
                    provider=_prov,
                )
                try:
                    async for chunk in gen:
                        if not chunk.startswith("data: "):
                            continue
                        try:
                            evt = json.loads(chunk[6:])
                        except Exception:
                            continue
                        etype = evt.get("type")
                        if etype == "error":
                            raise RuntimeError(str(evt.get("content", "流式调用失败")))
                        if etype in ("reasoning", "thinking"):
                            yield "data: " + json.dumps({
                                "type": "delta", "part": 0, "label": label,
                                "kind": "reasoning", "content": evt.get("content", ""),
                            }, ensure_ascii=False) + "\n\n"
                        elif etype == "content":
                            piece = evt.get("content", "")
                            buffer.append(piece)
                            yield "data: " + json.dumps({
                                "type": "delta", "part": 0, "label": label,
                                "kind": "content", "content": piece,
                            }, ensure_ascii=False) + "\n\n"
                        elif etype == "done":
                            break
                except Exception as stream_err:
                    if buffer:
                        raise
                    logger.warning("pool-source/stream 主模型流式失败，按 fallbackChain 切至统一网关重试: %s", stream_err)
                    yield "data: " + json.dumps({
                        "type": "delta", "part": 0, "label": label,
                        "kind": "reasoning", "content": "模型响应较慢，已自动切换稳定通道重试，请稍候…\n",
                    }, ensure_ascii=False) + "\n\n"
                    fallback_raw = await _call_llm_active(
                        stream_messages,
                        max_tokens=STREAM_MAX_TOKENS,
                        temperature=llm_temperature,
                    )
                    if not fallback_raw:
                        raise stream_err
                    buffer.append(fallback_raw)
                    yield "data: " + json.dumps({
                        "type": "delta", "part": 0, "label": label,
                        "kind": "content", "content": fallback_raw,
                    }, ensure_ascii=False) + "\n\n"

                full_text = "".join(buffer)
                obj = _json_from_llm(full_text)
                cards_raw = (obj or {}).get("cards") if obj else None
                if not cards_raw:
                    cards_raw = _salvage_truncated_cards(full_text)
                if not cards_raw:
                    cards_raw = await _repair_pool_cards_json(full_text, want=ctx["want"], is_ai_source=False)
                if not cards_raw:
                    raise ValueError("AI 未返回卡片")
                data = _finalize_pool_cards(
                    cards_raw, source=ctx["source"], want=ctx["want"],
                    must_include=ctx["must_include"], must_exclude=ctx["must_exclude"],
                    evidence=ctx["evidence"], is_short=is_short_proj,
                )
            if not data["cards"]:
                raise ValueError("AI 返回卡片为空")
            if ctx.get("strategy"):
                data["strategy"] = ctx["strategy"]
                data["strategy_label"] = ctx["strategy_label"]
            if ctx["source"] != "ai":
                data.update(_market_extras(ctx))
            if ctx["source"] == "ai" and data.get("cards"):
                flagged_cnt = sum(1 for c in data["cards"] if _card_needs_de_ai_wash(str(c.get("content") or ""))[0])
                if flagged_cnt > 0:
                    yield "data: " + json.dumps({
                        "type": "delta", "part": 0, "label": label,
                        "kind": "reasoning",
                        "content": f"\n检测到 {flagged_cnt} 个方案存在轻微 AI 味，正在自动做轻量去 AI 味润色…\n",
                    }, ensure_ascii=False) + "\n\n"
                    washed_cards, washed_n = await _de_ai_wash_cards_if_needed(data["cards"])
                    data["cards"] = washed_cards
                    if washed_n > 0:
                        logger.info("pool-source/stream 自动去 AI 味润色完成 %d/%d 张卡片", washed_n, len(washed_cards))
            if data["deduped"] > 0:
                logger.info("pool-source/stream 查重过滤 %d 张重复卡片（source=%s）", data["deduped"], ctx["source"])
            yield "data: " + json.dumps({"type": "done", "data": data}, ensure_ascii=False) + "\n\n"
        except Exception as e:
            logger.warning("pool-source/stream 失败（source=%s）: %s", ctx["source"], e)
            _code, _msg = _classify_llm_error(e)
            try:
                _fb_labels = fallback_candidate_labels()
            except Exception:
                _fb_labels = []
            yield "data: " + json.dumps({
                "type": "error",
                "detail": _msg,
                "data": {
                    "cards": [], "evidence": ctx.get("evidence") or [],
                    "degraded": True, "blocked": True,
                    "cp_filter": ctx.get("cp_filter") or {},
                    "fallback": {
                        "attempted": True, "candidates": _fb_labels,
                        "local_evidence_count": len(ctx.get("evidence") or []),
                        "note": "主模型与回退候选均不可用，已降级为仅返回本地榜单证据，未编造候选。",
                    },
                    "reason": {"code": _code, "msg": _msg},
                },
            }, ensure_ascii=False) + "\n\n"

    return StreamingResponse(event_gen(), media_type="text/event-stream", headers=_SSE_HEADERS)


# ==================== 孵化项目云端同步（V26 跨浏览器数据同步，方案 A） ====================
# 背景：孵化项目此前只存浏览器 IndexedDB，按浏览器配置文件隔离——换浏览器/换页面互不可见，
# 且无后端备份（清浏览器数据=全丢）。本模块把后端 SQLite 变成唯一数据源：
# 前端所有写操作经 /sync/* 落库，所有页面轮询 version 变化后全量拉取，实现多浏览器/多页面实时同步。
# 协议约定：项目体以 JSON 字符串透传（data 字段），后端不解析不转换字段名，
# 前端序列化/反序列化——防止任何 axios 拦截器 key 转换破坏数据结构。
# 删除使用墓碑（is_deleted=1）+ 版本递增，使其它页面/浏览器能感知删除。
# 冲突策略：字段级合并 + rev CAS（_field_ts 逐叶子比时间，不同阶段并发编辑互不覆盖）。

from app.core.paths import DATA_DIR  # noqa: E402  （模块级常量，置于本段顶部便于维护）

INCUBATION_SYNC_DB_PATH = DATA_DIR / "incubation.db"

from datetime import datetime as _dt, timezone as _tz  # noqa: E402  （同步层的时间戳）


def _sync_now() -> str:
    return _dt.now(_tz.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")

_incubation_sync_lock = asyncio.Lock()


async def _open_incubation_sync_db() -> aiosqlite.Connection:
    db = await aiosqlite.connect(str(INCUBATION_SYNC_DB_PATH), timeout=15.0)
    await db.execute("PRAGMA journal_mode=WAL")  # 多页面并发读 + 单写友好
    await db.execute(
        """CREATE TABLE IF NOT EXISTS incubation_projects (
            project_id TEXT PRIMARY KEY,
            data TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            is_deleted INTEGER NOT NULL DEFAULT 0
        )"""
    )
    await db.execute(
        "CREATE TABLE IF NOT EXISTS incubation_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    )
    # 墓碑保留最后一份正文（见 incubation_sync_delete 的注释），所以要记得"什么时候删的"。
    # 老库没有这一列 → 幂等补上，不重建表。
    _cols = {r[1] for r in await (await db.execute("PRAGMA table_info(incubation_projects)")).fetchall()}
    if "deleted_at" not in _cols:
        await db.execute("ALTER TABLE incubation_projects ADD COLUMN deleted_at TEXT NOT NULL DEFAULT ''")
    if "rev" not in _cols:
        await db.execute("ALTER TABLE incubation_projects ADD COLUMN rev INTEGER NOT NULL DEFAULT 0")
    await db.execute(
        "INSERT OR IGNORE INTO incubation_meta(key, value) VALUES('version', '1')"
    )
    await db.commit()
    return db


async def _read_sync_version(db: aiosqlite.Connection) -> int:
    row = await (await db.execute("SELECT value FROM incubation_meta WHERE key='version'")).fetchone()
    try:
        return int(row[0])
    except (TypeError, ValueError):
        return 1


async def _bump_sync_version(db: aiosqlite.Connection) -> int:
    await db.execute(
        "UPDATE incubation_meta SET value = CAST(CAST(value AS INTEGER) + 1 AS TEXT) WHERE key='version'"
    )
    await db.commit()
    return await _read_sync_version(db)


class IncubationSyncPutBody(BaseModel):
    """项目体 JSON 字符串（前端 JSON.stringify 的原样透传，后端不转换任何字段名）"""
    data: str
    # CAS：客户端上次同步到的服务端修订号；过期则服务端字段级合并，不整包覆盖
    base_rev: Optional[int] = None


# 同步体积上限：真实项目（含素材卡）实测数百 KB；16MB 是防滥用天花板，不是正常额度
_SYNC_MAX_BYTES = 16 * 1024 * 1024
_SYNC_MAX_STRING = 2 * 1024 * 1024
_SYNC_STATUSES = {"not_started", "in_progress", "completed_pending", "completed_linked"}


def _validate_sync_project(parsed: Any, project_id: str) -> None:
    """sync PUT 的 schema 校验：结构不对/体积超限直接 400/413，不落库。"""
    if not isinstance(parsed, dict):
        raise HTTPException(status_code=400, detail="data 必须是 JSON 对象")
    inner_id = str(parsed.get("project_id") or "")
    if not inner_id or inner_id != project_id:
        raise HTTPException(status_code=400, detail="data.project_id 与 URL project_id 不一致")
    for key in ("blueprint", "stage_contents", "ai_content", "stage_progress"):
        if key in parsed and parsed[key] is not None and not isinstance(parsed[key], dict):
            raise HTTPException(status_code=400, detail=f"data.{key} 必须是对象")
    status = parsed.get("status")
    if status is not None and status not in _SYNC_STATUSES:
        raise HTTPException(status_code=400, detail="data.status 不在允许状态集内")
    bp = parsed.get("blueprint") or {}
    if isinstance(bp, dict):
        sl = bp.get("story_length")
        if sl is not None and sl not in ("long", "short"):
            raise HTTPException(status_code=400, detail="blueprint.story_length 只能是 long/short")
        for key in ("core_genres", "key_tags"):
            if key in bp and bp[key] is not None and not isinstance(bp[key], list):
                raise HTTPException(status_code=400, detail=f"blueprint.{key} 必须是数组")
    # 深度/字符串体积巡检（防嵌套炸弹与单字段灌爆）
    stack = [(parsed, 0)]
    seen = 0
    while stack:
        node, depth = stack.pop()
        seen += 1
        if seen > 200000 or depth > 24:
            raise HTTPException(status_code=413, detail="项目数据结构过深或节点过多")
        if isinstance(node, str):
            if len(node.encode("utf-8", "ignore")) > _SYNC_MAX_STRING:
                raise HTTPException(status_code=413, detail="项目数据单字段过大")
        elif isinstance(node, dict):
            stack.extend((v, depth + 1) for v in node.values())
        elif isinstance(node, list):
            if len(node) > 5000:
                raise HTTPException(status_code=413, detail="项目数据数组过长")
            stack.extend((v, depth + 1) for v in node)


def _flatten_leaves(obj: Any, prefix: str = "", out: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if out is None:
        out = {}
    if isinstance(obj, dict):
        if not obj and prefix:
            out[prefix] = obj
        for k, v in obj.items():
            if not prefix and k in ("_field_ts", "_sync_rev", "updated_at", "last_saved_at"):
                continue
            _flatten_leaves(v, f"{prefix}\x1f{k}" if prefix else str(k), out)
        return out
    if prefix:
        out[prefix] = obj
    return out


def _set_leaf(root: Dict[str, Any], path: str, value: Any) -> None:
    parts = path.split("\x1f")
    cur = root
    for k in parts[:-1]:
        if not isinstance(cur.get(k), dict):
            cur[k] = {}
        cur = cur[k]
    cur[parts[-1]] = value


def _merge_sync_projects(stored: Dict[str, Any], incoming: Dict[str, Any]) -> Dict[str, Any]:
    """字段级合并（与前端 utils/incubationGate.mergeIncubationProjects 同口径）：
    每片叶子比 _field_ts，新者胜；缺时间戳时取 updated_at 新的一边。"""
    a = _flatten_leaves(stored)
    b = _flatten_leaves(incoming)
    a_ts = stored.get("_field_ts") or {}
    b_ts = incoming.get("_field_ts") or {}
    incoming_newer = str(incoming.get("updated_at") or "") >= str(stored.get("updated_at") or "")
    merged: Dict[str, Any] = {}
    merged_ts: Dict[str, str] = {}
    for path in set(a) | set(b):
        if path in a and path not in b:
            winner, wts = a[path], str(a_ts.get(path) or "")
        elif path in b and path not in a:
            winner, wts = b[path], str(b_ts.get(path) or "")
        elif a[path] == b[path]:
            winner = a[path]
            wts = max(str(a_ts.get(path) or ""), str(b_ts.get(path) or ""))
        else:
            at, bt = str(a_ts.get(path) or ""), str(b_ts.get(path) or "")
            if at and bt and at != bt:
                winner, wts = (a[path], at) if at > bt else (b[path], bt)
            elif at and not bt:
                winner, wts = a[path], at
            elif bt and not at:
                winner, wts = b[path], bt
            else:
                winner, wts = (b[path], bt) if incoming_newer else (a[path], at)
        _set_leaf(merged, path, winner)
        if wts:
            merged_ts[path] = wts
    merged["project_id"] = incoming.get("project_id") or stored.get("project_id")
    merged["_field_ts"] = merged_ts
    merged["updated_at"] = max(str(stored.get("updated_at") or ""), str(incoming.get("updated_at") or ""))
    merged["last_saved_at"] = max(str(stored.get("last_saved_at") or ""), str(incoming.get("last_saved_at") or "")) or None
    return merged


@router.get("/sync/version")
async def incubation_sync_version():
    """全局数据版本号：前端每 15 秒轮询，变化即全量拉取（多页面/多浏览器同步的心跳）"""
    async with _incubation_sync_lock:
        db = await _open_incubation_sync_db()
        try:
            return {"version": await _read_sync_version(db)}
        finally:
            await db.close()


@router.get("/sync/projects", dependencies=[Depends(require_destructive_auth)])
async def incubation_sync_projects():
    """全量拉取所有未删除孵化项目（projects 为 JSON 字符串数组，前端自行解析）

    同时给出**墓碑清单** `deleted` 与每项目修订号 `revs`（CAS base_rev）。
    """
    async with _incubation_sync_lock:
        db = await _open_incubation_sync_db()
        try:
            rows = await (
                await db.execute(
                    "SELECT project_id, data, updated_at, rev FROM incubation_projects "
                    "WHERE is_deleted=0 ORDER BY updated_at DESC"
                )
            ).fetchall()
            gone = await (
                await db.execute(
                    "SELECT project_id, deleted_at FROM incubation_projects "
                    "WHERE is_deleted=1 ORDER BY deleted_at"
                )
            ).fetchall()
            return {
                "version": await _read_sync_version(db),
                "projects": [r[1] for r in rows],
                "revs": {r[0]: int(r[3] or 0) for r in rows},
                "deleted": [{"project_id": g[0], "deleted_at": g[1] or ""} for g in gone],
            }
        finally:
            await db.close()


@router.put("/sync/projects/{project_id}", dependencies=[Depends(require_destructive_auth)])
async def incubation_sync_put(project_id: str, body: IncubationSyncPutBody):
    """upsert 单个项目。base_rev 与服务端一致才整包写入；过期（并发改过）
    则字段级合并后落库并把合并结果回给客户端应用——不再整对象 last-write-wins。"""
    if len(body.data.encode("utf-8", "ignore")) > _SYNC_MAX_BYTES:
        raise HTTPException(status_code=413, detail="项目数据超过 16MB 上限")
    try:
        parsed = json.loads(body.data)
    except ValueError:
        raise HTTPException(status_code=400, detail="data 不是合法 JSON")
    _validate_sync_project(parsed, project_id)
    updated_at = str(parsed.get("updated_at") or "")
    async with _incubation_sync_lock:
        db = await _open_incubation_sync_db()
        try:
            cur_row = await (
                await db.execute(
                    "SELECT data, updated_at, is_deleted, deleted_at, rev FROM incubation_projects WHERE project_id=?",
                    (project_id,),
                )
            ).fetchone()
            merged_json: Optional[str] = None
            conflict = False
            data_to_store = body.data
            store_updated_at = updated_at
            cur_rev = 0
            if cur_row is not None:
                cur_data, cur_updated_at, cur_deleted, cur_deleted_at, cur_rev = (
                    str(cur_row[0] or ""),
                    str(cur_row[1] or ""),
                    int(cur_row[2] or 0),
                    str(cur_row[3] or ""),
                    int(cur_row[4] or 0),
                )
                # 防止已删除的项目被另一个后台标签页迟到的防抖请求静默复活
                if cur_deleted == 1 and cur_deleted_at and (not updated_at or updated_at <= cur_deleted_at):
                    return {"version": await _read_sync_version(db), "ok": True, "ignored": "tombstone", "rev": cur_rev}
                if cur_deleted == 0:
                    stale_base = body.base_rev is not None and int(body.base_rev) != cur_rev
                    # 老客户端不带 base_rev：只要两边都有字段时间戳也走合并，不整包盖
                    try:
                        stored_obj = json.loads(cur_data) if cur_data else {}
                    except ValueError:
                        stored_obj = {}
                    both_stamped = bool((stored_obj.get("_field_ts") or {})) and bool((parsed.get("_field_ts") or {}))
                    if stale_base or (body.base_rev is None and both_stamped and cur_data != body.data):
                        merged_obj = _merge_sync_projects(stored_obj, parsed)
                        merged_obj["_sync_rev"] = cur_rev + 1
                        merged_json = json.dumps(merged_obj, ensure_ascii=False)
                        data_to_store = merged_json
                        store_updated_at = str(merged_obj.get("updated_at") or updated_at)
                        conflict = True
                    elif cur_updated_at and updated_at and updated_at < cur_updated_at and body.base_rev is None and not both_stamped:
                        return {"version": await _read_sync_version(db), "ok": True, "ignored": "stale", "rev": cur_rev}
            new_rev = cur_rev + 1
            if not conflict:
                # 整包写入也要把 _sync_rev 对齐到新修订号，客户端下次 CAS 才对得上
                parsed["_sync_rev"] = new_rev
                data_to_store = json.dumps(parsed, ensure_ascii=False)
            await db.execute(
                "INSERT INTO incubation_projects(project_id, data, updated_at, is_deleted, rev) "
                "VALUES(?, ?, ?, 0, ?) "
                "ON CONFLICT(project_id) DO UPDATE SET data=excluded.data, "
                "updated_at=excluded.updated_at, is_deleted=0, deleted_at='', rev=excluded.rev",
                (project_id, data_to_store, store_updated_at, new_rev),
            )
            version = await _bump_sync_version(db)
            resp: Dict[str, Any] = {"version": version, "ok": True, "rev": new_rev}
            if conflict and merged_json is not None:
                resp["conflict"] = True
                resp["merged"] = merged_json
            return resp
        finally:
            await db.close()


@router.delete("/sync/projects/{project_id}", dependencies=[Depends(require_destructive_auth)])
async def incubation_sync_delete(project_id: str):
    """墓碑删除（与 GET/PUT 同鉴权）：其它页面轮询到版本变化后精确删除本地副本。
    正文留在墓碑行里，删错了还能从服务端捞回来。"""
    async with _incubation_sync_lock:
        db = await _open_incubation_sync_db()
        try:
            now = _sync_now()
            await db.execute(
                "INSERT INTO incubation_projects(project_id, data, updated_at, is_deleted, deleted_at, rev) "
                "VALUES(?, '{}', ?, 1, ?, 1) "
                "ON CONFLICT(project_id) DO UPDATE SET is_deleted=1, deleted_at=?, rev=rev+1",
                (project_id, now, now, now),
            )
            version = await _bump_sync_version(db)
            return {"version": version, "ok": True}
        finally:
            await db.close()


# ============================================================
# 创作方法论引擎 P1：矛盾结构分析
# 方法卡：.novel_assistant/skills/method_contradiction_mapping.md
# 服务：app.services.methodology.contradiction_service
# ============================================================

from app.services.methodology.contradiction_service import (
    escalation_chain,
    analyze_contradiction_text,
    build_contradiction_graph,
    list_contradictions,
)


class ContradictionAnalyzeBody(BaseModel):
    """矛盾结构分析请求（context_text 与 novel 章节正文 / 孵化阶段内容均可）"""
    context_text: str
    scope: str = "chapter"          # work | volume | chapter | scene
    scope_ref: str = ""             # 粒度标识（卷号/章节号）
    novel_id: str = ""              # 归属小说（可选）
    project_id: str = ""            # 归属孵化项目（可选）
    chapter_from: Optional[int] = None
    chapter_to: Optional[int] = None
    persist: bool = True            # 是否落库 story_contradictions
    focus: str = ""                 # 作者关注点


@router.post("/methodology/contradiction/analyze")
async def methodology_contradiction_analyze(body: ContradictionAnalyzeBody):
    """矛盾结构分析：主要/次要矛盾 + 矛盾主要方面 + 转化条件 + 五维 delta 空转判定"""
    if not str(body.novel_id or "").strip() and not str(body.project_id or "").strip():
        raise HTTPException(status_code=400, detail="novel_id 与 project_id 至少填一个，便于追溯")
    try:
        result = await analyze_contradiction_text(
            context_text=body.context_text,
            scope=body.scope,
            scope_ref=body.scope_ref,
            novel_id=body.novel_id,
            project_id=body.project_id,
            chapter_from=body.chapter_from,
            chapter_to=body.chapter_to,
            persist=body.persist,
            focus=body.focus,
        )
        return result
    except ValueError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except Exception as e:
        logger.error(f"[Methodology] 矛盾分析失败: {e}", exc_info=True)
        raise HTTPException(status_code=502, detail=f"矛盾分析失败: {e}")


@router.get("/methodology/contradiction/list")
async def methodology_contradiction_list(
    novel_id: str = "",
    project_id: str = "",
    scope: str = "",
    scope_ref: str = "",
    limit: int = 100,
):
    """查询已落库的矛盾记录（按 id 倒序）"""
    if not str(novel_id or "").strip() and not str(project_id or "").strip():
        raise HTTPException(status_code=400, detail="novel_id 与 project_id 至少填一个")
    try:
        items = await list_contradictions(
            novel_id=novel_id, project_id=project_id,
            scope=scope, scope_ref=scope_ref, limit=limit,
        )
        return {"items": items, "count": len(items)}
    except Exception as e:
        logger.error(f"[Methodology] 矛盾记录查询失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"矛盾记录查询失败: {e}")


@router.get("/methodology/contradiction/chain")
async def methodology_contradiction_chain(novel_id: str = ""):
    """主要矛盾升级链（沿 superseded_by 回溯）+ 停滞检测"""
    if not str(novel_id or "").strip():
        raise HTTPException(status_code=400, detail="novel_id 不能为空")
    try:
        return await escalation_chain(novel_id)
    except Exception as e:
        logger.error(f"[Methodology] 升级链查询失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"升级链查询失败: {e}")


@router.get("/methodology/contradiction/graph/{novel_id}")
async def methodology_contradiction_graph(novel_id: str):
    """矛盾关系图数据（规则 E 格式 {nodes, links}，含 power_balance 力量对比）"""
    try:
        return await build_contradiction_graph(novel_id)
    except Exception as e:
        logger.error(f"[Methodology] 矛盾图查询失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"矛盾图查询失败: {e}")


# ============================================================
# 创作方法论引擎 P6-E：认知事件候选（章末检测 → 用户确认 → 入轨迹）
# 服务：app.services.methodology.cognition_event_service
# 核心约束：只产候选不自动写轨迹；确认写入 0 LLM
# ============================================================

from app.services.methodology.cognition_event_service import (
    detect_cognition_events,
    list_candidates,
    resolve_candidate,
)


class CognitionEventResolveBody(BaseModel):
    """候选裁决：decision=confirmed 时写入认知轨迹（new_belief 可改写，缺省用建议值）"""
    candidate_id: int
    decision: str                 # confirmed | rejected
    new_belief: str = ""          # 确认时可改写新信条（缺省用检测建议值）


@router.get("/methodology/cognition-events/list")
async def methodology_cognition_event_list(
    novel_id: str = "",
    status: str = "pending",
    limit: int = 50,
):
    """认知事件候选列表（status: pending | confirmed | rejected | all）"""
    if not str(novel_id or "").strip():
        raise HTTPException(status_code=400, detail="novel_id 不能为空")
    try:
        items = await list_candidates(novel_id, status=status, limit=limit)
        return {"items": items, "count": len(items)}
    except Exception as e:
        logger.error(f"[Methodology] 认知事件候选查询失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"认知事件候选查询失败: {e}")


@router.post("/methodology/cognition-events/resolve")
async def methodology_cognition_event_resolve(body: CognitionEventResolveBody):
    """
    裁决候选：confirmed → 写入 character_cognition_nodes（0 LLM，用户确认即授权）；
    rejected → 仅标记。轨迹写入后自动成为下一阶段生成依据（P6-D 信条注入）。
    """
    try:
        result = await resolve_candidate(
            body.candidate_id, body.decision, body.new_belief,
        )
        if not result.get("ok"):
            raise HTTPException(status_code=400, detail=result.get("error", "裁决失败"))
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"[Methodology] 认知事件候选裁决失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"裁决失败: {e}")


# ============================================================
# 创作方法论引擎 P2：立场画像 / 认知轨迹 / 社会切片
# 方法卡：method_stakeholder_profiling / method_cognition_cycle / method_social_stratigraphy
# ============================================================

from app.services.methodology.stakeholder_service import (
    analyze_stakeholder,
    list_stakeholders,
)
from app.services.methodology.cognition_service import (
    analyze_cognition,
    list_cognition,
)
from app.services.methodology.social_strata_service import (
    analyze_strata,
    list_strata,
)


class StakeholderAnalyzeBody(BaseModel):
    context_text: str
    character_name: str = ""
    novel_id: str = ""
    project_id: str = ""
    updated_chapter: Optional[int] = None
    persist: bool = True
    focus: str = ""


class CognitionAnalyzeBody(BaseModel):
    context_text: str
    character_name: str = ""
    novel_id: str = ""
    project_id: str = ""
    persist: bool = True
    focus: str = ""


class StrataAnalyzeBody(BaseModel):
    context_text: str
    org_name: str = ""
    novel_id: str = ""
    project_id: str = ""
    persist: bool = True
    focus: str = ""


@router.post("/methodology/stakeholder/analyze")
async def methodology_stakeholder_analyze(body: StakeholderAnalyzeBody):
    """立场-利益-资源画像：由处境推导行为，替代标签人设"""
    if not str(body.novel_id or "").strip() and not str(body.project_id or "").strip():
        raise HTTPException(status_code=400, detail="novel_id 与 project_id 至少填一个，便于追溯")
    try:
        return await analyze_stakeholder(
            context_text=body.context_text,
            character_name=body.character_name,
            novel_id=body.novel_id,
            project_id=body.project_id,
            updated_chapter=body.updated_chapter,
            persist=body.persist,
            focus=body.focus,
        )
    except ValueError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except Exception as e:
        logger.error(f"[Methodology] 立场画像失败: {e}", exc_info=True)
        raise HTTPException(status_code=502, detail=f"立场画像失败: {e}")


@router.get("/methodology/stakeholder/list")
async def methodology_stakeholder_list(
    novel_id: str = "", project_id: str = "", character_name: str = "", limit: int = 100
):
    if not str(novel_id or "").strip() and not str(project_id or "").strip():
        raise HTTPException(status_code=400, detail="novel_id 与 project_id 至少填一个")
    try:
        items = await list_stakeholders(
            novel_id=novel_id, project_id=project_id,
            character_name=character_name, limit=limit,
        )
        return {"items": items, "count": len(items)}
    except Exception as e:
        logger.error(f"[Methodology] 立场画像查询失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"立场画像查询失败: {e}")


@router.post("/methodology/cognition/analyze")
async def methodology_cognition_analyze(body: CognitionAnalyzeBody):
    """实践-认识循环：人物认知轨迹 + 实时成长停滞检测"""
    if not str(body.novel_id or "").strip() and not str(body.project_id or "").strip():
        raise HTTPException(status_code=400, detail="novel_id 与 project_id 至少填一个，便于追溯")
    try:
        return await analyze_cognition(
            context_text=body.context_text,
            character_name=body.character_name,
            novel_id=body.novel_id,
            project_id=body.project_id,
            persist=body.persist,
            focus=body.focus,
        )
    except ValueError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except Exception as e:
        logger.error(f"[Methodology] 认知轨迹失败: {e}", exc_info=True)
        raise HTTPException(status_code=502, detail=f"认知轨迹失败: {e}")


@router.get("/methodology/cognition/list")
async def methodology_cognition_list(
    novel_id: str = "", project_id: str = "", character_name: str = "", limit: int = 200
):
    """认知节点（按角色分组、章节正序），附停滞检测"""
    if not str(novel_id or "").strip() and not str(project_id or "").strip():
        raise HTTPException(status_code=400, detail="novel_id 与 project_id 至少填一个")
    try:
        items = await list_cognition(
            novel_id=novel_id, project_id=project_id,
            character_name=character_name, limit=limit,
        )
        return {"items": items, "count": len(items)}
    except Exception as e:
        logger.error(f"[Methodology] 认知轨迹查询失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"认知轨迹查询失败: {e}")


@router.post("/methodology/strata/analyze")
async def methodology_strata_analyze(body: StrataAnalyzeBody):
    """社会结构切片：分层处境 + 运行逻辑归纳 + 大事件落地"""
    if not str(body.novel_id or "").strip() and not str(body.project_id or "").strip():
        raise HTTPException(status_code=400, detail="novel_id 与 project_id 至少填一个，便于追溯")
    try:
        return await analyze_strata(
            context_text=body.context_text,
            org_name=body.org_name,
            novel_id=body.novel_id,
            project_id=body.project_id,
            persist=body.persist,
            focus=body.focus,
        )
    except ValueError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except Exception as e:
        logger.error(f"[Methodology] 社会切片失败: {e}", exc_info=True)
        raise HTTPException(status_code=502, detail=f"社会切片失败: {e}")


@router.get("/methodology/strata/list")
async def methodology_strata_list(
    novel_id: str = "", project_id: str = "", org_name: str = "", limit: int = 200
):
    """社会分层（按组织分组、层级正序），附组织级结论"""
    if not str(novel_id or "").strip() and not str(project_id or "").strip():
        raise HTTPException(status_code=400, detail="novel_id 与 project_id 至少填一个")
    try:
        items = await list_strata(
            novel_id=novel_id, project_id=project_id, org_name=org_name, limit=limit,
        )
        return {"items": items, "count": len(items)}
    except Exception as e:
        logger.error(f"[Methodology] 社会切片查询失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"社会切片查询失败: {e}")


class GenerateShortDraftRequest(BaseModel):
    novel_id: str
    title: str = ""
    genre: str = ""
    word_count_tier: str = "1w_3w"
    intro: str = ""
    characters: str = ""
    outline: str = ""
    model: str = ""


@router.post("/generate-short-draft")
async def generate_short_draft(body: GenerateShortDraftRequest):
    """已下线：旧版写 chapters 表、节数 4/6/10 与工作区版两套口径，前端零调用。
    短篇成稿统一走 /short-draft/stream（工作区内成稿，不建正式作品）。"""
    raise HTTPException(status_code=410, detail="该端点已下线：短篇成稿请走孵化工作区「完整短篇成稿」（/incubate/short-draft/stream）")


class ShortDraftWorkspaceRequest(BaseModel):
    """孵化工作区内直接产出完整短篇成稿（不建正式作品、不写 chapters 表，支持续写与单节重写）。"""
    title: str = ""
    lead: str = ""
    genre: str = ""
    core_genres: List[str] = []
    key_tags: List[str] = []
    word_count_tier: str = "1w_3w"
    # 精确目标字数/分节数（定位卡设置，真生效；缺省才回退档位固定值）
    target_words: int = 0
    section_count: int = 0
    characters: str = ""
    outline: str = ""
    model: str = ""
    start_section: int = 1
    only_section: Optional[int] = None
    existing_sections: List[Dict[str, Any]] = []
    instruction: str = ""


@router.post("/short-draft/stream")
async def stream_workspace_short_draft(body: ShortDraftWorkspaceRequest, http_request: Request):
    """短篇孵化第 4 步专属：按知乎盐选/番茄短篇真实格式（无章节标题、纯数字分节 1/2/3…）流式生成完整短篇，支持断点续写与单节重写。
    门禁后备：标题/导语/人设/大纲缺一不生成（前端门禁之外再拦一道，防绕过）。"""
    from fastapi.responses import StreamingResponse
    from app.core.llm_helper import call_llm
    from app.services.prose_quality_gate import (
        net_words as _net_words,
        select_short_beats,
        validate_prose,
        word_deviation_issue,
    )

    tier_cfg = {
        "under_1w": (
            8,
            1000,
            [
                "承接导语·现场矛盾爆发", "对手步步紧逼·极致委屈", "主角暗中留手·初次试探",
                "第一重反转·信息差揭露", "局势升级·反派反扑", "绝境设局·关键证据到位",
                "终极高潮·当众清算打脸", "彻底抽身·情绪闭环余韵",
            ],
        ),
        "1w_3w": (
            12,
            1050,
            [
                "承接导语·现场冲突落地", "对手施压·荒诞/偏心升级", "隐藏细节·主角冷静观察",
                "初次交锋·小反杀立威", "第一重核心反转（付费卡点）", "阵营裂痕·对手察觉危机",
                "反派联手反扑·局势紧绷", "暗线伏笔回收·铁证成型", "第二重高能反转·身份/真相掉马",
                "彻底撕破脸·当众社死清算", "反派自食恶果·无圣母原谅", "余韵收束·完整情感闭环",
            ],
        ),
        "3w_8w": (
            18,
            1800,
            [
                "承接导语·极端冲突入局", "利益格局·压迫源全貌", "初次试探·隐藏秘密露角",
                "矛盾升级·第一次小高潮", "暗中布局·盟友/证据浮现", "中段第一重反转（付费卡点）",
                "反派反击·主角陷入危机", "信息差博弈·借力打力", "真相裂口·关键人动摇",
                "第二重核心反转·阵营洗牌", "绝境反杀·抢回主动权", "旧账翻出·情绪全面爆发",
                "对手困兽犹斗·终极陷阱", "第三重高能反转·底牌揭晓", "当众对质·铁证如山",
                "全面清算·恶有恶报", "尘埃落定·主角新生", "情绪余韵·首尾呼应闭环",
            ],
        ),
    }
    # 入参校验（门禁后备 + 体积上限）
    if not str(body.title or "").strip():
        raise HTTPException(status_code=400, detail="短篇标题未填写，不能生成成稿")
    _lead = str(body.lead or "").strip()
    _lead_problems = _short_lead_problems(_lead)
    if _lead_problems:
        raise HTTPException(status_code=400, detail="开篇导语未过短篇门禁：" + "；".join(_lead_problems) + "，不能生成成稿")
    if not str(body.characters or "").strip():
        raise HTTPException(status_code=400, detail="核心人设与冲突未填写，不能生成成稿")
    if not str(body.outline or "").strip():
        raise HTTPException(status_code=400, detail="节拍与反转大纲未填写，不能生成成稿")
    if len(body.existing_sections or []) > 60 or len(str(body.instruction or "")) > 2000:
        raise HTTPException(status_code=413, detail="请求体积超限")
    total_sections, words_per_sec, beat_names = tier_cfg.get(
        str(body.word_count_tier or "1w_3w"),
        tier_cfg["1w_3w"],
    )
    # 精确字数/分节真生效：定位卡设了就按它走，不再只认档位固定 8/12/18
    if body.section_count and int(body.section_count) > 0:
        total_sections = max(3, min(30, int(body.section_count)))
    target_total_words = words_per_sec * total_sections
    if body.target_words and int(body.target_words) > 0:
        target_total_words = max(3000, min(50000, int(body.target_words)))
        words_per_sec = max(400, round(target_total_words / total_sections))
    # 节拍抽样：首节/付费卡点节/末节必选（旧均匀抽样 12 选 8 会抽掉付费卡点）
    beat_names = select_short_beats(beat_names, total_sections)

    existing_map: Dict[int, str] = {}
    existing_issues: List[Dict[str, Any]] = []
    for item in body.existing_sections or []:
        if isinstance(item, dict) and item.get("index"):
            try:
                idx_num = int(item["index"])
                txt = str(item.get("content") or "").strip()
                if not txt:
                    continue
                # 存量成稿同样过质检：思考稿节不计入有效节数/字数，
                # 也不拿去做上一节承接（防思考稿污染后续生成）
                _check = validate_prose(txt, words_per_sec, min_ratio=0.3, max_ratio=2.2)
                if _check["blocking"]:
                    existing_issues.append({
                        "section": idx_num,
                        "issues": _check["issues"],
                    })
                    continue
                existing_map[idx_num] = _check["content"]
            except (TypeError, ValueError):
                continue

    if body.only_section is not None:
        sec_num = max(1, min(total_sections, int(body.only_section)))
        target_indices = [sec_num]
    else:
        start_num = max(1, min(total_sections, int(body.start_section or 1)))
        target_indices = list(range(start_num, total_sections + 1))

    def _ev(name: str, data: Dict[str, Any]) -> str:
        return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    async def _stream():
        from app.core.enhancement_prompts import DE_AI_WRITING_DISCIPLINE
        # 有效节数只数质检通过（非 blocking）的节：存量有效节 + 本轮新成节
        valid_existing = {k: v for k, v in existing_map.items() if k not in target_indices}
        total_words = sum(_net_words(txt) for txt in valid_existing.values())
        done_count = 0
        total_todo = len(target_indices)
        degraded_issues: List[Dict[str, Any]] = [
            {"section": e["section"], "issues": e["issues"]} for e in existing_issues
        ]
    
        def _valid_count() -> int:
            return len(valid_existing) + done_count
    
        for pos, sec_idx in enumerate(target_indices, start=1):
            if await http_request.is_disconnected():
                logger.info("[ShortDraftWorkspace] 客户端已断开连接，停止后续分节生成（止于第 %d 节）", sec_idx)
                return
            beat = beat_names[sec_idx - 1] if sec_idx - 1 < len(beat_names) else f"第 {sec_idx} 节推进"
            yield _ev("progress", {
                "section": sec_idx,
                "total": total_sections,
                "beat": beat,
                "percent": min(95, int(((pos - 1) / max(1, total_todo)) * 90) + 5),
                "message": f"正在撰写第 {sec_idx}/{total_sections} 节（{beat}）...",
            })
            prev_text = existing_map.get(sec_idx - 1, "")
            prev_tail = prev_text[-650:] if prev_text else ""
            next_text = existing_map.get(sec_idx + 1, "")
            next_head = next_text[:400] if next_text else ""
            prompt_parts = [
                f"{body.title or '未命名短篇'}",
                f"{body.genre or '短篇'}"
                + (f"｜流派：{'、'.join(body.core_genres)}" if body.core_genres else "")
                + (f"｜标签：{'、'.join(body.key_tags)}" if body.key_tags else ""),
                f"\n{body.lead or '（无）'}",
                f"\n{(body.characters or '')[:1600]}",
                f"\n{(body.outline or '')[:2200]}",
                f"撰写纯数字第 {sec_idx} 节（共 {total_sections} 节），本节节拍目标：{beat}，目标净字数 {words_per_sec} 字，须写满 {int(words_per_sec * 0.85)}~{int(words_per_sec * 1.15)} 字（低于 {int(words_per_sec * 0.7)} 字判不合格重写；分 4 拍推进、每拍约 {max(1, words_per_sec // 4)} 字，不要提前收尾）。",
            ]
            if prev_tail:
                prompt_parts.append(f"\n{prev_tail}")
            if next_head and body.only_section is not None:
                prompt_parts.append(f"\n{next_head}")
            if body.instruction and body.instruction.strip():
                prompt_parts.append(f"\n{body.instruction.strip()}")
            prompt_parts.append(
                "\n"
                "1. 竖屏呼吸排版：第一人称「我」强代入 + 中文引号“”，单段不超过 3 行（约 60 字），两行一行交替换行，强情绪单句独立成行，拒绝砖块大段。\n"
                "2. 高密度节拍：开篇前 100 字直入冲突/异常（严禁用天气、梦境、身世背景开场）；每 600~800 字至少换一个场景动作、对话施压或信息反转，严禁连续三段纯心理独白；反派要有真实利益算计与恐惧软肋，不写成只会吼叫的纸片人。\n"
                "3. 纯净输出：只输出本节纯小说正文。严禁输出思考过程、分析、构思、规划、节拍拆解、段落字数估算、自我纠正，以及「第X章」「第X节」「标题：」等章节头或任何元解释；第一个字就必须是小说正文。\n"
                "4. 爽点与收尾：杜绝注水说教与圣母原谅，每次大反转均须依托具体物证/言行伏笔；每节结尾留强悬念或情绪钩子且必须是完整句（末节除外，末节干脆清算后用具体短场景收束余味，严禁章末讲大道理）。"
            )
            messages = [
                {
                    "role": "system",
                    "content": (
                        "你是知乎盐选与番茄短篇一线爆款作者。"
                        "擅长第一人称强冲突叙事、竖屏两行一行交替排版、高密度对话交锋与物证级反转节奏，只输出纯小说正文，绝不输出思考或规划。\n"
                        + DE_AI_WRITING_DISCIPLINE
                    ),
                },
                {"role": "user", "content": "\n\n".join(prompt_parts)},
            ]
            check = None
            for attempt in range(3):
                try:
                    reply = await call_llm(
                        messages=messages,
                        model=body.model or None,
                        temperature=0.72,
                        # 推理模型先耗思考预算：给足思考+正文总预算并压低推理档，
                        # 防思考耗尽吐空/泄漏（试点实测 max_tokens<=2000 必空）。
                        max_tokens=max(6000, int(words_per_sec * 3)),
                        reasoning_effort="low",
                        novel_id="incubation_short_draft",
                        feature_domain="short_draft",
                        skip_auto_injection=True,
                        use_cache=False,
                    )
                    content = (reply if isinstance(reply, str) else str((reply or {}).get("content", ""))).strip()
                    content = re.sub(r"^(?:第\s*\d+\s*[章节][^\n]*|#+\s*[^\n]*|\d+)\s*\n+", "", content).strip()
                except Exception as exc:
                    logger.warning("[ShortDraftWorkspace] 第 %d 节生成失败: %s", sec_idx, exc)
                    yield _ev("error", {
                        "section": sec_idx,
                        "status": "incomplete",
                        "valid_sections": _valid_count(),
                        "total_sections": total_sections,
                        "total_words": total_words,
                        "target_words": target_total_words,
                        "message": f"第 {sec_idx} 节生成失败（有效 {_valid_count()}/{total_sections} 节，已保留前序已成稿节，可点击继续生成）",
                    })
                    return
                check = validate_prose(content, words_per_sec, min_ratio=0.45, max_ratio=1.7)
                # 推理模型试点守卫叠加：思考稿泄漏/半句截断整节拦截；
                # 字数低于目标 70% 触发重写，耗尽仍短则明示降级不假报达标。
                _guard_clean, _guard_issues = check_prose_section_guard(
                    check["content"], target_words=words_per_sec,
                )
                for _gi in _guard_issues:
                    _code = (
                        "thinking_leak" if "泄漏" in _gi
                        else "truncated" if "截断" in _gi and "过短" not in _gi
                        else "word_count_low"
                    )
                    if not any(i["code"] == _code for i in check["issues"]):
                        check["issues"].append({
                            "code": _code,
                            "message": _gi,
                            "severity": "blocking" if _code == "thinking_leak" else "degrading",
                        })
                check["blocking"] = any(i["severity"] == "blocking" for i in check["issues"])
                check["ok"] = not check["issues"]
                if not check["issues"] or attempt == 2:
                    break
                reasons = "；".join(i["message"] for i in check["issues"])
                logger.info("[ShortDraftWorkspace] 第 %d 节质检未过（第 %d 次），重写：%s", sec_idx, attempt + 1, reasons)
                yield _ev("progress", {
                    "section": sec_idx,
                    "total": total_sections,
                    "beat": beat,
                    "percent": min(95, int(((pos - 1) / max(1, total_todo)) * 90) + 5),
                    "message": f"第 {sec_idx} 节质检未过（{reasons}），正在重写…",
                })
                messages = messages + [{
                    "role": "system",
                    "content": (
                        f"上一次输出质检未过：{reasons}。整段作废重写本节："
                        f"只输出纯小说正文（第一个字就是正文，禁止思考/分析/规划/字数估算/自我纠正），"
                        f"净字数须落在 {int(words_per_sec * 0.7)}~{int(words_per_sec * 1.3)} 字，结尾必须是完整句。"
                    ),
                }]
            if check is None or check["blocking"]:
                reasons = "；".join(i["message"] for i in (check or {}).get("issues", [])) or "返回为空"
                yield _ev("error", {
                    "section": sec_idx,
                    "status": "incomplete",
                    "valid_sections": _valid_count(),
                    "total_sections": total_sections,
                    "total_words": total_words,
                    "target_words": target_total_words,
                    "issues": (check or {}).get("issues", []),
                    "message": f"第 {sec_idx} 节多次生成仍不合格（{reasons}），已拦截未进成稿；当前有效 {_valid_count()}/{total_sections} 节、{total_words} 字，请点击继续生成重试本节",
                })
                return
            content = check["content"]
            wc = check["words"]
            existing_map[sec_idx] = content
            total_words += wc
            done_count += 1
            sec_status = "degraded" if check["issues"] else "ok"
            if check["issues"]:
                degraded_issues.append({"section": sec_idx, "issues": check["issues"]})
            yield _ev("section", {
                "section": sec_idx,
                "total": total_sections,
                "beat": beat,
                "content": content,
                "words": wc,
                "total_words": total_words,
                "quality_status": sec_status,
                "issues": check["issues"],
                "percent": min(99, int((pos / max(1, total_todo)) * 95) + 4),
                "message": (
                    f"已完成第 {sec_idx}/{total_sections} 节（本节 {wc} 字，累计 {total_words} 字）"
                    if sec_status == "ok" else
                    f"第 {sec_idx} 节已保留但降级（本节 {wc} 字）："
                    + "；".join(i["message"] for i in check["issues"])
                ),
            })
        valid = _valid_count()
        all_issues = list(degraded_issues)
        if valid >= total_sections:
            dev = word_deviation_issue(total_words, target_total_words)
            if dev:
                all_issues.append({"section": None, "issues": [dev]})
        if valid < total_sections:
            status = "incomplete"
            message = (
                f"短篇成稿未完成：有效 {valid}/{total_sections} 节、{total_words} 字"
                f"（目标 {target_total_words} 字），缺节或不合格节请继续生成/重写"
            )
        elif all_issues:
            status = "degraded"
            flat = [i["message"] for e in all_issues for i in e["issues"]]
            message = (
                f"短篇成稿已生成但未达标（降级）：有效 {valid}/{total_sections} 节、"
                f"{total_words} 字（目标 {target_total_words} 字）；" + "；".join(flat[:4])
            )
        else:
            status = "completed"
            message = f"短篇成稿已完成（有效 {valid}/{total_sections} 节，共 {total_words} 字，目标 {target_total_words} 字）"
        yield _ev("done", {
            "status": status,
            "completed_sections": valid,
            "valid_sections": valid,
            "generated_sections": done_count,
            "total_sections": total_sections,
            "total_words": total_words,
            "target_words": target_total_words,
            "issues": all_issues,
            "message": message,
        })
    
    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
