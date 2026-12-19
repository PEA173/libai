"""
AI 选题探索 API（作品孵化中心「分类与标签」联动模块）

- GET  /api/creative/thesis/market-heat  市场特征关联库（ranking_books 榜单统计）
- POST /api/creative/thesis/explain      AI 解释随机组合（为什么推荐/市场关联度/新颖度/冲突风险）
- POST /api/creative/thesis/diagnose     书名 / 简介商业诊断 + 书名—简介联动诊断（评级 + 检查项 + 优化候选）

设计要点：
- 市场特征关联库：从 crawler.db ranking_books 聚合各频道/分类的样本量与高频标签，
  前端「关联随机组合」引擎将其注入节点权重，实现「排行榜 → 选题」联动；
- AI 解释 / 商业诊断：走统一 LLM 网关（app.core.llm_helper.call_llm），LLM 不可用时降级为
  规则模板，保证功能始终可用（商业诊断具体评分算法暂不冻结，由 LLM 输出评级 + 检查项）；
- 同质功能合流：前缀 /api/creative/*（创作域），不另立独立前缀。
"""
import asyncio
import json
import logging
import time
from typing import Dict, List, Optional

from fastapi import APIRouter
from pydantic import BaseModel

from app.core.database import get_standalone_db
from app.services.commercial_benchmark import (
    MIN_SAMPLE,
    intro_defects,
    load_profile,
    rewrite_instructions,
    score_intro,
    score_title,
)
from app.core.prompt_registry import get_prompt

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/creative/thesis", tags=["AI选题探索"])

# 结构分位 → 评级（两级线：P25 兜底=合格，P50 中等=优秀）
_LINE_RATING = {"recommend": "优秀", "floor": "合格", "below": "不合格"}

# 市场特征关联库缓存（按 channel|category 分桶，60s TTL，避免跨频道/跨分类污染）
_MARKET_HEAT_CACHE: Dict[str, Dict[str, object]] = {}
_MARKET_HEAT_TTL = 60.0

_CATEGORY_SYNONYM_KEYWORDS: Dict[str, List[str]] = {
    "科幻末世": ["科幻末世", "科幻", "末世", "废土", "星际"],
    "都市高武": ["都市高武", "高武", "都市", "都市异能"],
    "都市脑洞": ["都市脑洞", "都市", "脑洞", "系统"],
    "都市日常": ["都市日常", "都市", "生活", "日常"],
    "传统玄幻": ["传统玄幻", "东方玄幻", "玄幻", "奇幻"],
    "玄幻脑洞": ["玄幻脑洞", "玄幻", "东方玄幻", "奇幻"],
    "东方仙侠": ["东方仙侠", "仙侠", "修真", "修仙"],
    "悬疑脑洞": ["悬疑脑洞", "悬疑灵异", "悬疑", "灵异", "推理"],
    "悬疑灵异": ["悬疑灵异", "悬疑脑洞", "悬疑", "灵异", "惊悚"],
    "历史古代": ["历史古代", "历史", "架空历史", "历史脑洞"],
    "历史脑洞": ["历史脑洞", "历史古代", "历史", "架空历史"],
    "游戏体育": ["游戏体育", "游戏", "网游", "体育", "竞技"],
    "西方奇幻": ["西方奇幻", "奇幻", "西幻", "魔法"],
    "古风世情": ["古风世情", "古代言情", "古言", "宫斗宅斗"],
    "古言脑洞": ["古言脑洞", "古代言情", "古言", "古风世情"],
    "宫斗宅斗": ["宫斗宅斗", "宫闱宅斗", "古代言情", "古言"],
    "现言脑洞": ["现言脑洞", "现代言情", "现言"],
    "青春甜宠": ["青春甜宠", "现代言情", "甜宠", "校园"],
    "豪门总裁": ["豪门总裁", "现代言情", "豪门", "总裁"],
}


class ThesisExplainRequest(BaseModel):
    """AI 解释请求：组合内容 + 引擎已计算的指标"""

    channel: str = ""
    category: str = ""
    genres: List[str] = []
    tags: List[str] = []
    # 篇幅：short 时标题上限 25、导语上限 300（此前一律按长篇 15/500 截断候选）
    story_length: str = "long"
    market_affinity: int = 50
    novelty: int = 50
    conflict_risk: str = "低"
    related_score: int = 50
    sample_count: int = 0
    mode: str = "关联随机"


def _build_market_heat(channel: str = "", category: str = "") -> Dict[str, object]:
    """从 ranking_books 按频道+分类精准聚合市场特征关联库（杜绝跨频道/跨分类标签混入）"""
    import asyncio

    norm_ch = str(channel or "").strip().lower()
    if norm_ch in ("男频", "男"):
        norm_ch = "male"
    elif norm_ch in ("女频", "女"):
        norm_ch = "female"
    elif norm_ch in ("短篇", "短故事"):
        norm_ch = "short"
    norm_cat = str(category or "").strip()

    async def _agg():
        db = await get_standalone_db("crawler")
        try:
            # 分类热度：按 频道+分类 统计样本量与平均热度
            category_rows = await db.execute_fetchall(
                """
                SELECT gender, category, COUNT(*) AS book_count, AVG(heat) AS avg_heat
                FROM ranking_books
                GROUP BY gender, category
                """
            )
            heat_by_category: Dict[str, Dict[str, Dict[str, float]]] = {}
            for row in category_rows or []:
                gender = row["gender"] or "male"
                heat_by_category.setdefault(gender, {})[row["category"]] = {
                    "book_count": row["book_count"] or 0,
                    "avg_heat": round(row["avg_heat"] or 0, 1),
                }

            # 按当前频道 + 分类精准查询对应榜单书目（绝不把女频/玄幻/历史标签混进男频科幻末世）
            tag_rows = []
            if norm_ch and norm_cat:
                kws = _CATEGORY_SYNONYM_KEYWORDS.get(norm_cat, [norm_cat])
                like_clauses = " OR ".join(["category LIKE ?" for _ in kws])
                params = [norm_ch] + [f"%{kw}%" for kw in kws]
                tag_rows = list(
                    await db.execute_fetchall(
                        f"SELECT tags FROM ranking_books WHERE gender = ? AND ({like_clauses})",
                        tuple(params),
                    )
                    or []
                )
            if len(tag_rows) < 10 and norm_ch:
                # 分类样本极少时仅退回到同频道，绝不跨频道污染
                tag_rows = list(
                    await db.execute_fetchall(
                        "SELECT tags FROM ranking_books WHERE gender = ?",
                        (norm_ch,),
                    )
                    or []
                )
            if not tag_rows and not norm_ch:
                tag_rows = list(await db.execute_fetchall("SELECT tags FROM ranking_books") or [])

            counter: Dict[str, int] = {}
            for row in tag_rows:
                raw = row["tags"] or "[]"
                try:
                    tags = json.loads(raw)
                except (json.JSONDecodeError, TypeError):
                    continue
                if isinstance(tags, list):
                    for t in tags:
                        if isinstance(t, str) and t.strip():
                            counter[t.strip()] = counter.get(t.strip(), 0) + 1
            hot_tags = sorted(counter.items(), key=lambda kv: kv[1], reverse=True)[:100]
            max_count = hot_tags[0][1] if hot_tags else 0
            total_books = sum(
                v["book_count"]
                for g in heat_by_category.values()
                for v in g.values()
            )
            matched_count = len(tag_rows) if (norm_ch or norm_cat) else total_books
            return {
                "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "books_count": total_books,
                "sample_count": matched_count,
                "heat_by_category": heat_by_category,
                "hot_tags": [
                    {"name": name, "count": cnt, "heat": round(cnt / max_count * 100, 1) if max_count else 0}
                    for name, cnt in hot_tags
                ],
            }
        except Exception as e:  # 榜单库缺失/空表时降级为空结构
            logger.warning(f"[市场特征关联库] 统计失败，降级为空数据: {e}")
            return {
                "updated_at": "",
                "books_count": 0,
                "sample_count": 0,
                "heat_by_category": {},
                "hot_tags": [],
            }
        finally:
            await db.close()

    return asyncio.run(_agg())


@router.get("/market-heat")
async def get_market_heat(channel: str = "", category: str = ""):
    """市场特征关联库：按频道/分类精准聚合样本量 + 高频标签热度（排行榜 → 选题联动）"""
    now = time.time()
    cache_key = f"{channel.strip()}|{category.strip()}"
    entry = _MARKET_HEAT_CACHE.get(cache_key)
    if entry and entry.get("data") is not None and now - float(entry.get("ts") or 0.0) < _MARKET_HEAT_TTL:
        data = entry["data"]
    else:
        data = await asyncio.to_thread(_build_market_heat, channel, category)
        _MARKET_HEAT_CACHE[cache_key] = {"ts": now, "data": data}
    return {"code": 0, "message": "success", "data": data}


async def _explain_with_llm(req: ThesisExplainRequest) -> Optional[str]:
    """LLM 生成组合解释；失败返回 None（调用方降级模板）"""
    from app.core.llm_helper import call_llm

    system = (
        get_prompt("thesis_system", "你是资深网文选题策划专家，擅长从「市场热度 × 套路搭配 × 冲突风险」评估题材组合。\n"
        "用简体中文回答，输出严格的 JSON 对象（不要 markdown 代码块），字段如下：\n"
        '{"why": "为什么推荐这个组合（分条说明，结合流派/标签搭配逻辑，每条一行，2-4条）",'
        '"market": "市场关联度评估（1-2句，结合参考样本量说明该分类的市场容量）",'
        '"novelty": "组合新颖度评估（1-2句，指出哪些元素近年热门、哪些有新鲜感）",'
        '"conflict": "冲突风险提示（若有冲突组合给出规避建议，无冲突则说明搭配自洽）"}'
)    )
    user = (
        f"频道：{req.channel or '未指定'}；分类：{req.category or '未指定'}\n"
        f"核心流派：{'、'.join(req.genres) or '未指定'}\n"
        f"关键标签：{'、'.join(req.tags) or '未指定'}\n"
        f"组合指标：市场关联度 {req.market_affinity}/100，新颖度 {req.novelty}/100，"
        f"内部关联度 {req.related_score}/100，冲突风险 {req.conflict_risk}，"
        f"参考样本 {req.sample_count} 本；生成模式：{req.mode}\n"
        "请基于以上信息输出评估 JSON。"
    )
    response = await call_llm(
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        temperature=0.7,
        max_tokens=1200,
        feature_domain="market_radar",
    )
    text = response.strip()
    # 容忍 markdown 代码块包裹
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    parsed = json.loads(text[start : end + 1])
    if not isinstance(parsed, dict):
        return None
    return json.dumps(parsed, ensure_ascii=False)


def _explain_fallback(req: ThesisExplainRequest) -> str:
    """LLM 不可用时的规则模板解释（保证功能可用）"""
    why_lines = []
    if req.genres:
        why_lines.append(f"· 核心流派「{'、'.join(req.genres)}」覆盖了{req.category or '该频道'}的主流爽点与成熟套路，读者认知成本低")
    if req.tags:
        why_lines.append(f"· 标签「{'、'.join(req.tags)}」与流派搭配自然，便于榜单推荐位与读者搜索命中")
    why_lines.append(
        f"· 组合内部关联度 {req.related_score}/100，冲突风险{req.conflict_risk}，整体搭配{'自洽' if req.conflict_risk == '低' else '需注意规避'}"
    )
    market = (
        f"市场关联度 {req.market_affinity}/100；参考样本 {req.sample_count} 本，"
        f"该分类市场容量{'充足' if req.sample_count >= 30 else '有限'}"
    )
    novelty = (
        f"组合新颖度 {req.novelty}/100；"
        + ("包含近年热门元素，稳中求新" if req.novelty >= 60 else "属于经典稳妥搭配，适合快速起量")
    )
    conflict = (
        "未检测到明显冲突元素，可放心组合"
        if req.conflict_risk == "低"
        else f"检测到冲突风险（{req.conflict_risk}）：建议弱化冲突元素的戏份比例，或选择其一作为主线"
    )
    return json.dumps(
        {
            "why": "\n".join(why_lines),
            "market": market,
            "novelty": novelty,
            "conflict": conflict,
        },
        ensure_ascii=False,
    )


@router.post("/explain")
async def explain_thesis(req: ThesisExplainRequest):
    """AI 解释随机组合：为什么推荐 / 市场关联度 / 组合新颖度 / 冲突风险 / 参考样本数"""
    if not req.genres and not req.tags:
        return {
            "code": 0,
            "message": "success",
            "data": {
                "explanation": "组合为空，请先生成或选择流派与标签。",
                "degraded": False,
            },
        }
    explanation = None
    degraded = False
    try:
        explanation = await _explain_with_llm(req)
    except Exception as e:
        logger.warning(f"[AI选题解释] LLM 调用失败，降级模板: {e}")
        degraded = True
    if explanation is None:
        explanation = _explain_fallback(req)
        degraded = True
    return {
        "code": 0,
        "message": "success",
        "data": {
            "explanation": explanation,
            "market_affinity": req.market_affinity,
            "novelty": req.novelty,
            "conflict_risk": req.conflict_risk,
            "related_score": req.related_score,
            "sample_count": req.sample_count,
            "degraded": degraded,
        },
    }


# ---------------------------------------------------------------------------
# 书名 / 简介商业诊断 + 书名—简介联动诊断（方案七~十一）
# ---------------------------------------------------------------------------

class ThesisDiagnoseRequest(BaseModel):
    """商业诊断请求：scope = title（书名）/ intro（简介）/ linkage（书名—简介联动）"""

    scope: str = "title"
    title: str = ""
    intro: str = ""
    channel: str = ""
    category: str = ""
    genres: List[str] = []
    tags: List[str] = []


def _benchmark_diagnose(req: ThesisDiagnoseRequest) -> Dict[str, object]:
    """商业诊断的规则路径：判定线来自该分类番茄榜在榜样本的实测分布。

    替代原关键词审美表——那张表把榜上前十书名判成 1.8/6 通过、把
    「灵气复苏：送外卖顺便修仙」判成 3/6 通过（方向是反的），
    且把「简介含 ……/？」当成正面信号，主动奖励 AI 文案腔。
    """
    p = load_profile(req.category) if req.category else None
    if p is None:
        # 无基准 = 不给评级。绝不因"没数据"就默认放行（假绿禁止）
        return {
            "rating": "无基准",
            "checks": [{
                "name": "基准可用",
                "status": "warn",
                "detail": f"分类「{req.category or '未指定'}」在榜样本不足（需 ≥{MIN_SAMPLE} 本），"
                          f"没有实测分布可依据；先到「AI 扫榜」同步该分类榜单后重试。",
            }],
            "candidates": [],
            "advice": "本分类暂无榜单基准，评级留空——避免拿默认值冒充通过。",
            "benchmark": None,
        }

    if req.scope == "title":
        scores = [("书名", score_title(p, req.title), p.title_rates)]
    elif req.scope == "intro":
        scores = [("简介", score_intro(p, req.title, req.intro), p.intro_rates)]
    else:
        scores = [
            ("书名", score_title(p, req.title), p.title_rates),
            ("简介", score_intro(p, req.title, req.intro), p.intro_rates),
        ]

    checks: List[Dict[str, str]] = []
    directives: List[str] = []
    for label, s, rates in scores:
        for key, ok in s.hits.items():
            rate = rates.get(key, 0.0)
            # 榜上一半以上都有的形状，缺了就是硬伤；少数派写法缺失只提醒
            status = "pass" if ok else ("fail" if rate >= 0.5 else "warn")
            checks.append({
                "name": f"{label}·{key}" if len(scores) > 1 else key,
                "status": status,
                "detail": s.hits_detail[key],
            })
        directives += [f"{label}：{d}" for d in rewrite_instructions(s)]

    worst = min(s.line for _, s, _ in scores)
    rating = _LINE_RATING.get(worst, "不合格") if worst != "unavailable" else "无基准"
    body = scores[0][1]
    # 病句单独一档：它不是"形状不像本分类"，算进 rating 会把整条 P 分位线推歪，
    # 但不写出来就是藏缺陷——已存内容走这条路能零成本看见，不必再烧一次生成。
    defect_lines = (
        intro_defects(req.intro, category=req.category or "")
        if req.scope in ("intro", "linkage") else []
    )
    for d in defect_lines:
        checks.append({
            "name": "简介·病句（不计入结构分）",
            "status": "warn",
            "detail": d,
        })
    meta = {
        "category": p.category,
        "sample_n": p.sample_n,
        "synced_at": p.synced_at,
        "score": body.score,
        "max_score": body.max_score,
        "line": body.line,
        "percentile": body.percentile,
        "floor_line": p.title_p25 if req.scope == "title" else p.intro_p25,
        "median_line": p.title_p50 if req.scope == "title" else p.intro_p50,
    }
    advice = (
        f"按 {p.category} 在榜 {p.sample_n} 本实测分布：结构分 {body.score}/{body.max_score}，"
        f"位于第 {body.percentile} 百分位（兜底线 P25、中位线 P50）。"
    )
    if directives:
        advice += "要补足：" + "；".join(directives[:6])
    if defect_lines:
        advice += "另有 %d 处病句（不影响上面的结构分，但别当没看见）：%s" % (
            len(defect_lines), "；".join(defect_lines)[:300])
    return {
        "rating": rating,
        "checks": checks,
        "candidates": [],
        "advice": advice,
        "benchmark": meta,
    }


def _diagnose_fallback(req: ThesisDiagnoseRequest) -> Dict[str, object]:
    """LLM 不可用时的规则诊断（保证入口始终可用，且判定线来自真实榜单）"""
    return _benchmark_diagnose(req)


async def _diagnose_with_llm(req: ThesisDiagnoseRequest) -> Optional[str]:
    """LLM 商业诊断；失败返回 None（调用方降级模板）"""
    from app.core.llm_helper import call_llm

    if req.scope == "title":
        system = (
            get_prompt("thesis_system_2", "你是资深网文编辑与商业化策划专家。请对书名做商业化诊断。\n"
            "用简体中文输出严格 JSON（不要 markdown 代码块）：\n"
            '{"rating": "不合格|合格|优秀",'
            '"checks": [{"name": "检查项名", "status": "pass|warn|fail", "detail": "一句说明"}],'
            '"candidates": ["优化候选1", "优化候选2", "优化候选3"],'
            '"advice": "综合建议（1-2句）"}\n'
            "要求：检查项覆盖 核心卖点清晰/点击欲/噱头/理解成本/同类竞争力/差异化；"
            "优化候选必须全部 ≤15 字（书名号除外）；候选要与原书名风格一致。"
)        )
        user = (
            f"频道：{req.channel or '未指定'}；分类：{req.category or '未指定'}\n"
            f"核心流派：{'、'.join(req.genres) or '未指定'}；关键标签：{'、'.join(req.tags) or '未指定'}\n"
            f"书名：{req.title or '（未填写）'}\n请输出诊断 JSON。"
        )
        max_tokens = 1000
    elif req.scope == "intro":
        system = (
            get_prompt("thesis_system_3", "你是资深网文编辑。请对作品简介做商业化诊断。\n"
            "用简体中文输出严格 JSON（不要 markdown 代码块）：\n"
            '{"rating": "不合格|合格|优秀",'
            '"checks": [{"name": "检查项名", "status": "pass|warn|fail", "detail": "一句说明"}],'
            '"candidates": ["优化候选1", "优化候选2", "优化候选3"],'
            '"advice": "综合建议（1-2句）"}\n'
            "要求：检查项覆盖 书名扩充度/核心卖点呈现/情绪缺口/情绪满足/读者期待/简介无力/自嗨/劝退/剧透过度/故事核心一致性；"
            "尤其检查是否用适量剧透式表达完成「情绪缺口→情绪满足→更大期待」循环；"
            "优化候选必须全部 ≤500 字。"
)        )
        user = (
            f"书名：{req.title or '（未填写）'}；分类：{req.category or '未指定'}\n"
            f"核心流派：{'、'.join(req.genres) or '未指定'}；关键标签：{'、'.join(req.tags) or '未指定'}\n"
            f"作品简介：\n{req.intro or '（未填写）'}\n请输出诊断 JSON。"
        )
        max_tokens = 1600
    else:
        system = (
            get_prompt("thesis_system_4", "你是资深网文编辑。请对「书名—简介一致性」做联动诊断。\n"
            "用简体中文输出严格 JSON（不要 markdown 代码块）：\n"
            '{"rating": "不合格|合格|优秀",'
            '"checks": [{"name": "检查项名", "status": "pass|warn|fail", "detail": "一句说明"}],'
            '"candidates": [],'
            '"advice": "综合建议（1-2句）"}\n'
            "要求：检查链 = 书名承诺 → 简介是否兑现 → 简介制造的期待 → 期待是否符合实际故事；"
            "指出书名与简介互相矛盾或承诺落空之处。"
)        )
        user = (
            f"书名：{req.title or '（未填写）'}\n作品简介：\n{req.intro or '（未填写）'}\n"
            f"分类：{req.category or '未指定'}\n请输出联动诊断 JSON。"
        )
        max_tokens = 1000

    response = await call_llm(
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        temperature=0.5,
        max_tokens=max_tokens,
        feature_domain="market_radar",
    )
    text = response.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    parsed = json.loads(text[start : end + 1])
    if not isinstance(parsed, dict):
        return None
    return json.dumps(parsed, ensure_ascii=False)


@router.post("/diagnose")
async def diagnose_thesis(req: ThesisDiagnoseRequest):
    """书名 / 简介商业诊断 + 书名—简介联动诊断（评级 + 检查项 + 优化候选）

    评级只由可复算的榜单结构判定给（LLM 不参与评级）：模型输出会随
    限流降级、思考流污染而漂，让它定级就会出现"同一本书两次诊断两个评级"，
    以及走查里那种"0 判据却判未通过"。模型只负责改法建议与优化候选。
    """
    if req.scope not in ("title", "intro", "linkage"):
        req.scope = "title"
    degraded = False
    raw = None
    try:
        raw = await _diagnose_with_llm(req)
    except Exception as e:
        logger.warning(f"[商业诊断] LLM 调用失败，仅用榜单结构判定: {e}")
        degraded = True
    bench = _diagnose_fallback(req)
    has_bench = bench.get("benchmark") is not None
    if raw is None:
        degraded = True
        result = dict(bench)
    else:
        try:
            parsed = json.loads(raw)
            ai_checks = parsed.get("checks") if isinstance(parsed.get("checks"), list) else []
            result = {
                "rating": bench["rating"] if has_bench else str(parsed.get("rating", bench["rating"])),
                "checks": list(bench["checks"]) + [
                    {**c, "source": "ai"} for c in ai_checks if isinstance(c, dict)
                ][:4],
                "candidates": parsed.get("candidates")
                if isinstance(parsed.get("candidates"), list)
                else bench["candidates"],
                "advice": bench["advice"] if has_bench else str(parsed.get("advice", bench["advice"])),
            }
            ai_advice = str(parsed.get("advice", "")).strip()
            if has_bench and ai_advice:
                result["advice"] += f"｜AI 补充：{ai_advice[:160]}"
        except (json.JSONDecodeError, TypeError):
            degraded = True
            result = dict(bench)
    result["benchmark"] = bench.get("benchmark")
    # 候选长度兜底校验：长篇书名 ≤15/简介 ≤500；短篇标题 ≤25/导语 ≤300
    _short = req.story_length == "short"
    limit = (25 if _short else 15) if req.scope == "title" else (300 if _short else 500)
    if isinstance(result.get("candidates"), list):
        kept: List[str] = []
        for c in result["candidates"]:
            if not isinstance(c, str):
                continue
            clean = c.replace("《", "").replace("》", "")
            if len(clean) <= limit:
                kept.append(c)
        result["candidates"] = kept[:3]
    return {
        "code": 0,
        "message": "success",
        "data": {**result, "scope": req.scope, "degraded": degraded},
    }
