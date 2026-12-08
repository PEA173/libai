"""ranking_insight_service.py — 榜单 AI 解读服务（分析 + 解读共用的后端契约）。

固定四步链路（AI 不直接读原始榜单，杜绝自己数数、编书）：
    1. ranking_stats_service 算出确定性统计（零 LLM）
    2. 统计块 + 带编号的榜单数据 一起喂给模型
    3. 模型只输出解读段落 + 引用编号（《书名》〔番茄3〕）
    4. 校验器逐条核对书名归属，不可回源的引用如实标记

纪律：
- prompt 走 prompt_registry（config/prompts/ranking_board_insight.md，可被
  skills/.overrides 用户层覆盖），不写在前端、不写死在代码里；
- LLM 一律走 llm_helper.call_llm（规则 C）；
- AI 失败时统计照常返回，解读给 ai_unavailable_reason，不用假报告填满。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# 引用标签的平台名映射（〔番茄3〕 = 番茄榜第 3 名）；未登记平台原样使用 id
PLATFORM_LABELS = {
    "fanqie": "番茄",
    "qidian": "起点",
    "qimao": "七猫",
    "faloo": "飞卢",
    "jjwxc": "晋江",
    "zhihu_yanyan": "盐言",
}

SECTIONS_SPEC = [
    ("conclusion", "核心结论"),
    ("genre", "题材风向"),
    ("selling_points", "高频卖点与设定"),
    ("title_intro", "书名与简介"),
    ("topics", "可切入的选题"),
    ("risks", "样本与风险"),
]

SECTION_TITLES = dict(SECTIONS_SPEC)

_CACHE_VERSION = "v1"
_CACHE_MAX_AGE = 6 * 3600


def _platform_label(platform: str) -> str:
    return PLATFORM_LABELS.get((platform or "").lower(), platform or "榜")


def _cache_dir() -> Path:
    from app.core.paths import CONFIG_DIR

    d = Path(CONFIG_DIR) / "cache" / "ranking_insight"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _fingerprint(books: List[Dict[str, Any]]) -> str:
    import hashlib

    raw = "\n".join(
        f"{b.get('name') or b.get('title')}|{b.get('rank')}|{b.get('heat')}"
        for b in books[:60]
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _book_label(b: Dict[str, Any]) -> str:
    name = str(b.get("name") or b.get("title") or "").strip()
    rank = b.get("rank")
    return f"《{name}》〔{_citation_rank(rank)}〕"


def _citation_rank(rank: Any) -> str:
    try:
        return str(int(rank))
    except (TypeError, ValueError):
        return "?"


def build_book_lines(books: List[Dict[str, Any]], platform: str, limit: int = 40) -> List[str]:
    """榜单数据行：A1 风格换成 平台+名次 锚点（番茄3），可读且可稳定解析。"""
    label = _platform_label(platform)
    lines: List[str] = []
    for i, b in enumerate((books or [])[:limit], start=1):
        name = str(b.get("name") or b.get("title") or "").strip()
        if not name:
            continue
        author = str(b.get("author") or "").strip() or "佚名"
        category = str(b.get("category") or "").strip()
        rank = b.get("rank") or i
        heat = b.get("heat")
        words = b.get("words")
        tags = b.get("tags")
        if isinstance(tags, str):
            tags = [t for t in tags.replace("，", ",").split(",") if t.strip()]
        tags_txt = "、".join(str(t) for t in (tags or [])[:4])
        parts = [f"{label}{i}", f"《{name}》", f"作者 {author}"]
        if category:
            parts.append(category)
        parts.append(f"第 {rank} 名")
        if isinstance(heat, int) and heat > 0:
            parts.append(f"在读 {heat}")
        if isinstance(words, int) and words > 0:
            parts.append(f"{words} 字")
        if tags_txt:
            parts.append(f"标签 {tags_txt}")
        lines.append(" | ".join(parts))
    return lines


def _default_system() -> str:
    try:
        from app.core.prompt_registry import get_prompt

        return get_prompt("ranking_board_insight", _FALLBACK_SYSTEM)
    except Exception:
        return _FALLBACK_SYSTEM


_FALLBACK_SYSTEM = (
    "你是网文市场分析师，替作者解读当前榜单。只依据【本地统计】和【榜单数据】里的书说话："
    "不编造榜上没有的书名、数字和平台规则；本地统计的数字直接引用，禁止重算、禁止"
    "「大约 / 偏多」式模糊化；只有一两本书的现象不叫趋势，归因写「可能」。"
    "点名书必须用《书名》〔锚点〕格式且锚点必须来自榜单数据；样本不足就写「样本不足」。"
    "输出严格 JSON，不要 Markdown 围栏，不要解释。"
)

_USER_TEMPLATES = {
    "board_summary": """【本地统计（程序算的，直接用，不要自己重数）】
{stats_block}

【榜单数据】
{book_lines}

【输出（mode=board_summary 单榜解读）】
严格 JSON：{{"sections": [{{"key": "conclusion", "title": "核心结论", "markdown": "..."}}, ...], "citations": [{{"label": "《书名》〔番茄3〕"}}]}}
六个 section 的 key 固定为：conclusion（核心结论，3 条，每条一句话不超过 40 字）、
genre（题材风向，3-5 条，哪些题材扎堆/起势，每条点名一两本榜上的书）、
selling_points（高频卖点与设定，3-5 条，反复出现的身份/金手指/开局/爽点）、
title_intro（书名与简介，两三种命名句式各带榜上例子、简介开头怎么钩人）、
topics（可切入的选题，3-5 个，每个写和榜上书的差别，引用对标书）、
risks（样本与风险，覆盖率、缺失字段、不可比的地方）。
markdown 里点名书一律写《书名》〔锚点〕，锚点照抄【榜单数据】里给出的编号。""",

    "trend": """【本地统计与跨期差分（程序算的，直接用，不要自己重数）】
{stats_block}

【榜单数据】
{book_lines}

【输出（mode=trend 跨轮趋势）】
严格 JSON：{{"sections": [{{"key": "conclusion", "title": "核心趋势", "markdown": "..."}}, ...], "citations": [{{"label": "《书名》〔番茄3〕"}}]}}
四个 section 的 key 固定为：conclusion（核心趋势，总结升降主线与留存变化）、
momentum（黑马动量与异动，点名新上榜与飙升最快的代表书）、
genre_shift（题材结构迁移，哪些赛道的权重在扩张或退潮）、
risks（样本波动与局限，无历史对比时必须明说"首次看该榜，不说升降"）。
markdown 里点名书一律写《书名》〔锚点〕，禁止编造榜外数据。""",

    "creation": """【本地统计（程序算的，直接用，不要自己重数）】
{stats_block}

【榜单数据】
{book_lines}

【输出（mode=creation 选题与孵化建议）】
严格 JSON：{{"sections": [{{"key": "conclusion", "title": "切入机会", "markdown": "..."}}, ...], "citations": [{{"label": "《书名》〔番茄3〕"}}]}}
四个 section 的 key 固定为：conclusion（市场空白与切入点总结）、
selling_points（高频金手指、人设与情绪爽点拆解）、
topics（2-3 个具体可立项的新书选题，每个包含：拟定书名、差异点、对标〔锚点〕、风险）、
title_patterns（书名命名句式与开篇黄金钩子做法）。
markdown 里点名书一律写《书名》〔锚点〕，禁止抄袭原书书名。""",
}

_USER_TEMPLATE = _USER_TEMPLATES["board_summary"]


def _extract_json(text: str) -> Optional[dict]:
    if not text:
        return None
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.M)
    try:
        obj = json.loads(cleaned)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, flags=re.S)
        if not match:
            return None
        try:
            obj = json.loads(match.group(0))
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            return None


def _is_pattern_placeholder(name: str) -> bool:
    """《XX：开局XX》是「书名与简介」段的句式模板，不是书目引用——校验器不误报。

    提示词只允许模型在句式示例里用 XX/×× 占位；真实书名不含字面 XX。
    """
    return bool(re.search(r"[Xx]{2}|××", name or ""))


def validate_citations(
    markdown: str, book_names: List[str]
) -> Dict[str, Any]:
    """核对解读里每个《书名》是否真的在本期榜单里。不可回源的如实列出，不静默吞掉。"""
    names = [n for n in book_names if n]
    known = {_match_key(n) for n in names}
    cited = re.findall(r"《([^》]{1,60})》", markdown or "")
    unverifiable = []
    for name in dict.fromkeys(cited):
        if _is_pattern_placeholder(name):
            continue
        if _match_key(name) not in known:
            unverifiable.append(name)
    return {
        "cited_total": len(dict.fromkeys(cited)),
        "unverifiable": unverifiable,
        "all_verifiable": not unverifiable,
    }


def validate_insight_contract(
    markdown: str,
    books: List[Dict[str, Any]],
    stats_payload: Dict[str, Any],
) -> Dict[str, Any]:
    """完整执行四项 AI 契约校验（方案第五节）：
    1. 每个《书名》能在本次 scope 的快照里找到（豁免《XX：开局XX》模板）；
    2. 文本中的大数值（如万字数、热度大数）必须能在 stats payload 或榜单行中找到；
    3. 出现“跨平台热度绝对值对比”直接判失败；
    4. 样本不足时标记 insufficient=True，防止强行输出趋势空话。
    """
    book_names = [str(b.get("name") or b.get("title") or "").strip() for b in books]
    citation_res = validate_citations(markdown, book_names)

    # 规则 2：收集所有合法可引用的数字（stats payload + 快照书籍指标）
    stats_numbers: set[str] = set()
    s_obj = (stats_payload or {}).get("stats") or {}
    sample_cnt = stats_payload.get("sample_count") or len(books)
    stats_numbers.add(str(sample_cnt))

    for b in books:
        r = b.get("rank")
        if r is not None:
            stats_numbers.add(str(r))
        w = b.get("words")
        if isinstance(w, int) and w > 0:
            stats_numbers.add(str(w))
            stats_numbers.add(f"{w / 10000:.1f}")
            stats_numbers.add(f"{int(round(w / 10000))}")
        h = b.get("heat")
        if isinstance(h, int) and h > 0:
            stats_numbers.add(str(h))
            stats_numbers.add(f"{h / 10000:.1f}")

    w_info = s_obj.get("words") or {}
    med_w = w_info.get("median")
    if med_w is not None:
        stats_numbers.add(str(med_w))
        stats_numbers.add(f"{med_w / 10000:.1f}")
        stats_numbers.add(f"{int(round(med_w / 10000))}")

    h_info = s_obj.get("heat") or {}
    if h_info.get("median") is not None:
        stats_numbers.add(str(h_info["median"]))
    if h_info.get("max") is not None:
        stats_numbers.add(str(h_info["max"]))

    deltas = (stats_payload or {}).get("deltas") or {}
    if deltas:
        for k in ("new_entries_total", "dropouts_total", "words_median_delta", "heat_median_delta"):
            if deltas.get(k) is not None:
                stats_numbers.add(str(abs(int(deltas[k]))))
        if deltas.get("max_rise"):
            stats_numbers.add(str(deltas["max_rise"].get("delta")))

    unverifiable_numbers: List[str] = []
    # 检查大整数 (>= 1000)，排除常见年份与整十/整百万字数阈值描述
    for m in re.finditer(r"(?<![a-zA-Z_])\b(\d{4,12})\b", markdown or ""):
        num_str = m.group(1)
        if num_str in ("2024", "2025", "2026", "2027", "1000", "10000"):
            continue
        if num_str not in stats_numbers:
            unverifiable_numbers.append(num_str)

    # 规则 3：严禁跨平台热度绝对值比较
    cross_platform_patterns = [
        r"(在读|月票|热度|积分|盐值).*?(高于|大于|低于|落后|碾压|多出|不如).*?(在读|月票|热度|积分|盐值)",
        r"(番茄|起点|七猫|晋江|飞卢|盐言).*?(在读|月票|热度|积分|盐值).*?(高于|大于|低于|对比|比).*?(番茄|起点|七猫|晋江|飞卢|盐言)",
    ]
    cross_platform_violation = any(
        re.search(pat, markdown or "") for pat in cross_platform_patterns
    )

    # 规则 4：样本不足判断
    is_insufficient = (stats_payload.get("available") is False) or (sample_cnt < 20)

    contract_passed = (
        citation_res["all_verifiable"]
        and (not unverifiable_numbers)
        and (not cross_platform_violation)
    )

    return {
        "passed": contract_passed,
        "citation_validation": citation_res,
        "unverifiable_numbers": list(dict.fromkeys(unverifiable_numbers)),
        "numbers_traceable": len(unverifiable_numbers) == 0,
        "cross_platform_violation": cross_platform_violation,
        "insufficient": is_insufficient,
    }


def _match_key(name: str) -> str:
    return (name or "").replace(" ", "").replace("《", "").replace("》", "")


def _normalize_sections(obj: dict) -> List[Dict[str, str]]:
    raw = obj.get("sections")
    out: List[Dict[str, str]] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            key = str(item.get("key") or "").strip()
            title = str(item.get("title") or SECTION_TITLES.get(key) or "").strip()
            body = str(item.get("markdown") or "").strip()
            if key and body:
                out.append({"key": key, "title": title or SECTION_TITLES.get(key, key), "markdown": body})
    if not out:
        # 模型没按 section 给：整段文本落进 conclusion，绝不伪装成六段齐全
        text = str(obj.get("report") or obj.get("text") or "").strip()
        if text:
            out.append({"key": "conclusion", "title": "核心结论", "markdown": text})
    return out


async def _llm_timeout() -> float:
    import os

    try:
        v = float(os.getenv("RANKING_INSIGHT_LLM_TIMEOUT", "90") or "90")
    except (TypeError, ValueError):
        v = 90.0
    return max(10.0, min(v, 180.0))


def _ai_channel_ready(model: str, provider: str, feature_domain: Optional[str] = "market_radar") -> Optional[bool]:
    try:
        from app.core.llm_helper import validate_and_resolve_model

        r_provider, _m, api_key, base_url, _cid = validate_and_resolve_model(
            model_id=model, provider=provider, feature_domain=feature_domain,
        )
    except ValueError:
        return False
    except Exception:
        return None
    if r_provider in ("ollama", "llama_server"):
        return True
    return bool(api_key and base_url)


def _default_model() -> tuple:
    try:
        from app.core.llm_helper import get_default_model_from_config

        provider, model_id, _key, _url = get_default_model_from_config()
        if model_id and provider:
            return model_id, provider
    except Exception as exc:
        logger.debug("[RankingInsight] 读取默认模型配置失败（按未配置处理）: %s", exc)
    return "", ""


async def generate_board_insight(
    books: List[Dict[str, Any]],
    stats_payload: Dict[str, Any],
    *,
    platform: str,
    rank_type: str,
    gender: str,
    category: str,
    snapshot_date: str,
    model: Optional[str] = None,
    provider: Optional[str] = None,
    mode: str = "board_summary",
    force: bool = False,
) -> Dict[str, Any]:
    """生成榜单 AI 解读。支持三个模式（board_summary / trend / creation），严格执行四项 AI 契约校验。"""
    from app.services.ranking_stats_service import render_stats_block

    if mode not in _USER_TEMPLATES:
        mode = "board_summary"

    books = [b for b in (books or []) if isinstance(b, dict)]
    sample_cnt = stats_payload.get("sample_count") or len(books)
    scope = stats_payload.get("scope") or {
        "platform": platform,
        "rank_type": rank_type,
        "gender": gender,
        "category": category,
        "snapshot_date": snapshot_date,
    }
    coverage = {
        "books": sample_cnt,
        "wordCoverage": (stats_payload.get("stats") or {}).get("words", {}).get("coverage") or 0.0,
        "heatCoverage": (stats_payload.get("stats") or {}).get("heat", {}).get("coverage") or 0.0,
    }

    if not books or sample_cnt == 0:
        return {
            "success": False,
            "insight": None,
            "ai_unavailable_reason": "empty_corpus",
            "message": "当前榜单没有快照数据，请先同步榜单。",
            "scope": scope,
            "coverage": coverage,
            "insufficient": True,
        }

    # 规则 4 门禁：样本不足（<20 本）直接返回标准模板，绝不调用模型硬编假结论
    if stats_payload.get("available") is False or sample_cnt < 20:
        template_sec = [
            {
                "key": "conclusion",
                "title": "样本不足提示",
                "markdown": f"当前榜单样本量不足（仅 {sample_cnt} 本，低于基线 20 本），不生成推测性趋势结论与商业选题建议。",
            }
        ]
        mock_contract = {
            "passed": True,
            "citation_validation": {"cited_total": 0, "unverifiable": [], "all_verifiable": True},
            "unverifiable_numbers": [],
            "numbers_traceable": True,
            "cross_platform_violation": False,
            "insufficient": True,
        }
        return {
            "success": True,
            "insight": {
                "sections": template_sec,
                "scope": scope,
                "coverage": coverage,
                "citations": [],
                "insufficient": True,
                "mode": mode,
                "citation_validation": mock_contract["citation_validation"],
                "contract_validation": mock_contract,
                "generated_at": datetime.now().isoformat(timespec="seconds"),
            },
            "ai_unavailable_reason": "too_few_samples",
            "scope": scope,
            "coverage": coverage,
            "insufficient": True,
        }

    fp = _fingerprint(books)
    key = f"{_CACHE_VERSION}_{snapshot_date}_{platform}_{rank_type}_{gender}_{category}_{mode}_{fp}"
    key = key.replace("/", "_").replace("\\", "_")
    cache_path = _cache_dir() / f"{key}.json"
    if not force and cache_path.exists():
        try:
            age = datetime.now().timestamp() - cache_path.stat().st_mtime
            if age <= _CACHE_MAX_AGE:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
                if cached.get("insight", {}).get("sections"):
                    cached["cached"] = True
                    return cached
        except (json.JSONDecodeError, OSError, ValueError) as exc:
            logger.debug("[RankingInsight] 解读缓存读取失败（按无缓存处理）: %s", exc)

    stats_block = render_stats_block(stats_payload)
    book_lines = build_book_lines(books, platform)
    system = _default_system()
    user_prompt_template = _USER_TEMPLATES.get(mode, _USER_TEMPLATE)
    user = user_prompt_template.format(stats_block=stats_block, book_lines="\n".join(book_lines))

    cfg_model, cfg_provider = _default_model()
    eff_model = model or cfg_model
    eff_provider = provider or cfg_provider

    ai_unavailable_reason: Optional[str] = None
    raw_text = ""
    # 用户显式选模型时，禁止功能域映射把它顶替（否则 Token 大盘会出现“选 A 记 B”）
    domain = None if model else "market_radar"
    try:
        if _ai_channel_ready(eff_model, eff_provider, feature_domain=domain) is False:
            ai_unavailable_reason = "ai_not_configured"
        else:
            from app.core.llm_helper import call_llm

            raw_text = await asyncio.wait_for(
                call_llm(
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                    model=eff_model,
                    provider=eff_provider,
                    temperature=0.5,
                    max_tokens=3000,
                    novel_id="system_market_radar",
                    feature_domain=domain,
                    use_cache=False,
                ),
                timeout=await _llm_timeout(),
            )
    except asyncio.TimeoutError:
        logger.warning("[RankingInsight] LLM 超时")
        ai_unavailable_reason = "ai_timeout"
    except Exception as exc:
        logger.warning("[RankingInsight] LLM 失败（model=%s provider=%s）: %s", eff_model, eff_provider, exc)
        ai_unavailable_reason = "ai_error"

    insight: Optional[Dict[str, Any]] = None
    if raw_text:
        obj = _extract_json(str(raw_text))
        sections = _normalize_sections(obj or {})
        if sections:
            full_text = "\n\n".join(s["markdown"] for s in sections)
            contract = validate_insight_contract(full_text, books, stats_payload)
            extracted_citations = [
                c.get("label") for c in (obj.get("citations") or [])
                if isinstance(c, dict) and c.get("label")
            ] or re.findall(r"《[^》]+》〔[^〕]+〕", full_text)

            insight = {
                "sections": sections,
                "scope": scope,
                "coverage": coverage,
                "citations": list(dict.fromkeys(extracted_citations)),
                "insufficient": contract["insufficient"],
                "mode": mode,
                "citation_validation": contract["citation_validation"],
                "contract_validation": contract,
                "generated_at": datetime.now().isoformat(timespec="seconds"),
            }
        elif ai_unavailable_reason is None:
            ai_unavailable_reason = "ai_error"

    result = {
        "success": True,
        "insight": insight,
        "ai_unavailable_reason": ai_unavailable_reason,
        "scope": scope,
        "coverage": coverage,
        "insufficient": False if insight else True,
    }
    if insight is not None:
        try:
            cache_path.write_text(
                json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except OSError:
            logger.warning("[RankingInsight] 解读缓存写入失败（不影响返回）")
    return result
