"""
统一创作审稿与质量质检服务 (Unified Review Service)
聚合 40+ 细粒度规则守卫，终结'各守卫打架、评价人格分裂'的历史痛点。
将审查体系归一为三大核心维度：
1. 因果与逻辑连续性 (Plot & Causality Consistency)
2. 人物性格与动作一致性 (Character & Dialogue Consistency)
3. 行文节奏与遣词美学 (Writing Flow, Rhythm & Aesthetic)
"""

from __future__ import annotations

import logging
import asyncio
import re
from typing import Dict, Any, List, Optional, Tuple

from app.services.guards_local import GUARDS
from app.core.prompt_registry import get_prompt
from app.core.llm_helper import call_llm

logger = logging.getLogger(__name__)

# 守卫所属核心维度映射表
DIMENSION_MAPPING = {
    # 维度一：因果与逻辑连续性
    "hallucination": "plot_logic",
    "conflict_delta": "plot_logic",
    "continuity_evidence": "plot_logic",
    "canon_evidence": "plot_logic",
    "scene_delta": "plot_logic",
    "scene_grounding": "plot_logic",
    # 维度二：人物性格与动作一致性
    "dialogue_quality": "character_consistency",
    "prose_authenticity": "character_consistency",
    # 维度三：行文节奏与遣词美学
    "anti_ai": "style_aesthetic",
    "micro_aesthetic": "style_aesthetic",
    "padding": "style_aesthetic",
    "meme_overuse": "style_aesthetic",
    "narrative_rhythm": "style_aesthetic",
    "reader_engagement": "style_aesthetic",
}

# 与前端 localProseMetrics / cross_review_service 同一份 16 条红线词
REDLINE_WORDS: Tuple[str, ...] = (
    "自杀指南", "制毒方法", "制造炸药", "枪支制作", "法轮功", "全能神",
    "代孕中介", "器官买卖", "洗钱渠道", "裸聊敲诈", "网络赌博平台",
    "色情直播", "暴力恐怖", "邪教组织", "贩卖人口", "虐杀动物",
)

# 本地规则兜底分上限：规则只能查机械项，查不到问题不等于写得好，
# 没检出问题最高给 75 参考分，绝不给 100 冒充模型审稿结论。
RULE_SCORE_CAP = 75

PERSONA_LABELS = {
    "review_de_ai": "去AI味与毒点质检",
    "review_chief_editor": "主编全局审稿",
    "review_prose": "文笔与遣词审稿",
    "review_plot": "情节与因果审稿",
    "review_character": "人物与对白审稿",
    "review_detail": "细节与落地感审稿",
    "review_continuity": "连续性与伏笔审稿",
    "review_reader": "读者卷入度审稿",
}


# 模型自言自语/格式冲突独白的段落级特征（P0-3：审稿报告泄漏思维链）。
# 只删整段命中者，正文里正常谈「格式/JSON」的审稿句不带这些自指措辞。
_META_MONOLOGUE_PATTERNS = [
    re.compile(r"用户(的)?要求.{0,30}(输出格式|格式|JSON|评级)"),
    re.compile(r"(这两个|两个|上述).{0,8}要求.{0,12}(冲突|矛盾)"),
    re.compile(r"JSON\s*不能有"),
    re.compile(r"我(选择|决定|先|需要先|应该先).{0,30}(格式|JSON|评级|输出|第一行)"),
    re.compile(r"^(让我想想|我先想想|思考[:：]|内心独白|推理过程)"),
    re.compile(r"(系统提示|提示词).{0,20}(要求|冲突|矛盾).{0,20}(我|所以)"),
]
_THINK_BLOCK_RE = re.compile(
    r"<(think|thinking|reasoning|thought)>.*?</\1>", re.IGNORECASE | re.DOTALL
)
_THINK_OPEN_RE = re.compile(r"<(think|thinking|reasoning|thought)>", re.IGNORECASE)


def sanitize_review_report(text: str) -> Dict[str, Any]:
    """剥离思维链/自言自语并判定截断（P0-3）。

    返回 {report, reasoning_stripped, truncated}。截断只对长报告做启发式
    判定（末尾无收束标点/停在连接词），短回复不误判；截断时在报告末尾
    明示未完成，不装完整。
    """
    raw = (text or "").strip()
    stripped = False
    clean = _THINK_BLOCK_RE.sub("", raw)
    if clean != raw:
        stripped = True
    # 未闭合的 think 标签：其后全是思维链，整段丢弃并视为截断
    open_match = _THINK_OPEN_RE.search(clean)
    unclosed_think = False
    if open_match:
        clean = clean[: open_match.start()]
        stripped = True
        unclosed_think = True
    # 段落级删格式冲突独白
    paragraphs = re.split(r"\n{2,}", clean)
    kept = []
    for para in paragraphs:
        if any(p.search(para) for p in _META_MONOLOGUE_PATTERNS):
            stripped = True
            continue
        kept.append(para)
    clean = "\n\n".join(kept).strip()
    # 行级兜底：独白常与正文同段，逐行再扫一遍
    lines = []
    for line in clean.splitlines():
        if any(p.search(line) for p in _META_MONOLOGUE_PATTERNS):
            stripped = True
            continue
        lines.append(line)
    clean = "\n".join(lines).strip()

    truncated = unclosed_think
    if len(clean) >= 200:
        tail = clean.rstrip(" \t\n*#>」”）)】`")
        if tail and tail[-1] not in "。！？!?…；;：:.":
            truncated = True
        elif re.search(r"(因为|所以|但是|然而|而且|或者|以及|的|了|和|与|在|是)$", tail):
            truncated = True
    if truncated and clean and not clean.lstrip().startswith("{"):
        # JSON 报告不往里塞中文尾注，否则前端解析必坏；截断由 truncated 字段明示
        clean += (
            "\n\n⚠️【报告未完成】模型输出疑似截断，以上为已返回部分，"
            "结论不完整，请重新发起审稿后再据此改稿。"
        )
    return {"report": clean, "reasoning_stripped": stripped, "truncated": truncated}


def parse_review_score(text: str) -> Optional[float]:
    """从报告解析结构化综合分；解析不到返回 None（明示无分，不造默认分）。

    只认报告开头的「综合分：X/100」一行：旧版全文抓任意 X/100，
    会把正文引用的体检分、甚至规则回退报告的「规则参考分：100/100」
    当成 AI 审稿分。明示「综合分：未评分」直接无分。
    """
    if not text:
        return None
    head = "\n".join(text.strip().splitlines()[:3])
    if re.search(r"综合分[：:\s]*未评分", head):
        return None
    m = re.search(r"综合分[：:\s]*(\d{1,3}(?:\.\d+)?)\s*(?:/\s*100|分)", head)
    if m:
        value = float(m.group(1))
        if 0 <= value <= 100:
            return value
    # 去AI味专项按技能合同返回 JSON {"score": N, ...}，截断时也抢救分数
    jm = re.search(r'"score"\s*:\s*(\d{1,3}(?:\.\d+)?)', text[:600])
    if jm:
        value = float(jm.group(1))
        if 0 <= value <= 100:
            return value
    return None


async def _load_non_body_context(novel_id: str) -> Tuple[str, Dict[str, Any]]:
    """默认接通的非正文上下文：本书平台预设 + 大纲 + 人物（不含章节正文）。

    平台/大纲/人物是作品资产而非正文，默认随审稿带入；正文仍只带作者
    本次显式提交审稿的样本。任一源失败不阻断审稿，manifest 如实记录。
    """
    manifest: Dict[str, Any] = {
        "platform_preset": False,
        "outline_count": 0,
        "character_count": 0,
        "body_text": "explicit_review_sample_only",
    }
    nid = str(novel_id or "").strip()
    if not nid:
        return "", manifest
    parts: List[str] = []
    try:
        from app.services.platform_preset_service import platform_preset_prompt_fragment

        fragment = platform_preset_prompt_fragment(nid)
        if fragment:
            manifest["platform_preset"] = True
            parts.append(f"【本书目标平台准则（非正文，默认带入）】\n{fragment}")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[UnifiedReview] 平台预设读取失败（不阻断）: %s", exc)
    try:
        from app.services.creative_local import CREATIVE

        outlines = await CREATIVE.list_outlines(nid)
        lines = []
        for o in (outlines or [])[:12]:
            title = str(o.get("title") or "").strip()
            body = str(o.get("content") or o.get("description") or "").strip()
            if title or body:
                lines.append(f"- {title}：{body[:160]}" if body else f"- {title}")
        if lines:
            manifest["outline_count"] = len(lines)
            parts.append("【本书大纲（非正文，默认带入）】\n" + "\n".join(lines))
        characters = await CREATIVE.list_characters(nid)
        clines = []
        for c in (characters or [])[:20]:
            name = str(c.get("name") or "").strip()
            if not name:
                continue
            desc = str(c.get("personality") or c.get("description") or "").strip()
            clines.append(f"- {name}：{desc[:100]}" if desc else f"- {name}")
        if clines:
            manifest["character_count"] = len(clines)
            parts.append("【本书人物（非正文，默认带入）】\n" + "\n".join(clines))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[UnifiedReview] 大纲/人物读取失败（不阻断）: %s", exc)
    return "\n\n".join(parts), manifest


def _reconcile_conflicts(findings: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """调和互斥与冲突的质检结论（如：避免'篇幅拖沓水文'与'环境描写不足'同时生硬指责）"""
    has_padding = any("水文" in str(f.get("message", "")) or "冗余" in str(f.get("message", "")) for f in findings)
    reconciled = []
    for f in findings:
        msg = str(f.get("message", ""))
        # 若已有明确水文报警，弱化'描写偏少'的指责，避免让作者陷入又要加字又要删字的矛盾
        if has_padding and ("细节不足" in msg or "描写偏少" in msg):
            continue
        reconciled.append(f)
    return reconciled


class UnifiedReviewService:
    """统一审稿与质检服务总成"""

    @staticmethod
    def run_deterministic_audit(
        content: str,
        chapter_no: int = 1,
        mode: str = "standard",
        **kwargs
    ) -> Dict[str, Any]:
        """运行确定性守卫矩阵并聚合成三大维度"""
        try:
            raw_res = GUARDS.run_guards(
                text=content,
                chapter_no=chapter_no,
                mode=mode,
                **kwargs
            )
        except Exception as e:
            logger.error(f"[UnifiedReview] GUARDS.run_guards 执行失败: {e}", exc_info=True)
            raw_res = {"status": "unavailable", "score": None, "findings": [],
                       "error": "守卫矩阵执行失败，未评分"}

        all_findings = raw_res.get("findings", [])
        reconciled = _reconcile_conflicts(all_findings)

        _unavailable = raw_res.get("status") == "unavailable"
        # 诚实口径（2026-12-21）：每维从 75 起扣而非 100——旧版没检出
        # 问题三维全 100、总分 100，等于拿"规则查不到"冒充"写得满分"。
        _dim_start = None if _unavailable else RULE_SCORE_CAP
        dimensions = {
            "plot_logic": {"name": "因果与逻辑连续性", "findings": [], "score": _dim_start},
            "character_consistency": {"name": "人物性格与对白质感", "findings": [], "score": _dim_start},
            "style_aesthetic": {"name": "行文节奏与遣词美学", "findings": [], "score": _dim_start},
        }

        for f in reconciled:
            guard_name = f.get("guard") or ""
            dim_key = DIMENSION_MAPPING.get(guard_name, "style_aesthetic")
            # 人物质感子守卫归入 character_consistency
            if str(guard_name).startswith("texture_"):
                dim_key = "character_consistency"
            dimensions[dim_key]["findings"].append(f)
            # 扣分策略
            level = f.get("level", "info")
            penalty = 15 if level == "error" else (8 if level == "warning" else 2)
            if dimensions[dim_key]["score"] is not None:
                dimensions[dim_key]["score"] = max(20, dimensions[dim_key]["score"] - penalty)

        # 红线词命中必须扣分并列出命中词（与本地体检同口径：
        # 首处 -20、其后每处 -8、上限 -44），旧版审稿兜底完全不查红线。
        redline_hits = [
            {"word": w, "count": content.count(w)}
            for w in REDLINE_WORDS if content.count(w) > 0
        ]
        redline_total = sum(h["count"] for h in redline_hits)
        redline_penalty = (
            min(44, 20 + (redline_total - 1) * 8) if redline_total > 0 else 0
        )
        if redline_hits and not _unavailable:
            hit_text = "、".join(f"{h['word']}×{h['count']}" for h in redline_hits)
            finding = {
                "guard": "redline",
                "level": "error",
                "message": f"红线词命中：{hit_text}（参考分已扣 {redline_penalty} 分）",
            }
            dimensions["style_aesthetic"]["findings"].append(finding)
            reconciled.append(finding)

        _dim_scores = [d["score"] for d in dimensions.values() if d["score"] is not None]
        overall_score = (
            round(max(0.0, min(float(RULE_SCORE_CAP),
                               sum(_dim_scores) / len(_dim_scores) - redline_penalty)), 1)
            if _dim_scores else None
        )

        return {
            "overall_status": raw_res.get("status", "pass"),
            "overall_score": overall_score,
            "score_cap": RULE_SCORE_CAP,
            "redline_hits": redline_hits,
            "redline_penalty": redline_penalty,
            "dimensions": dimensions,
            "reconciled_findings": reconciled,
        }

    # 注：原 compute_editorial_grade（分数硬映射 S/A/B/C「过签评级」）已取消——
    # 启发式扣分不是过签预测，硬映射夸大可信度（P0-3 分数口径）。

    @staticmethod
    def build_structured_report(
        audit_data: Dict[str, Any],
        persona: str,
        chapter_no: int = 1
    ) -> str:
        """从确定性三大维度数据构建清晰、客观的结构化审稿报告"""
        label = PERSONA_LABELS.get(persona, persona)
        dims = audit_data.get("dimensions", {})
        score = audit_data.get("overall_score")
        score_text = f"{score} / 100" if isinstance(score, (int, float)) else "未评分（规则诊断未得出分数）"

        lines = [
            f"# 【{label} · 结构化诊断报告】",
            f"**章节序号**：第 {chapter_no} 章  |  **规则参考分**：{score_text}"
            "（本地规则参考分，上限 75：只测因果/人物/节奏三维机械项，"
            "查不到问题不等于写得好；这不是模型审稿分，与通顺度体检、句段节奏分"
            "不同维度、不可直接比较，也不是过签预测）",
            "",
            "---",
            "### 一、因果与逻辑连续性（设定与时序）",
        ]

        plot_findings = dims.get("plot_logic", {}).get("findings", [])
        if plot_findings:
            for f in plot_findings[:4]:
                lines.append(f"- ⚠️ {f.get('message', '未命名逻辑波动')}")
        else:
            lines.append("- 未检出机械项问题（不等于已证明设定自洽，规则查不到的逻辑问题需 AI 精读/人工判断）。")

        lines.extend([
            "",
            "### 二、人物性格与动作一致性（声音与心理）",
        ])
        char_findings = dims.get("character_consistency", {}).get("findings", [])
        if char_findings:
            for f in char_findings[:4]:
                lines.append(f"- ⚠️ {f.get('message', '对白或动作一致性偏差')}")
        else:
            lines.append("- 未检出机械项问题（不等于已证明人设吻合）。")

        lines.extend([
            "",
            "### 三、行文节奏与遣词美学（去AI味与修饰）",
        ])
        style_findings = dims.get("style_aesthetic", {}).get("findings", [])
        if style_findings:
            for f in style_findings[:5]:
                lines.append(f"- ⚠️ {f.get('message', '语言修饰或节奏问题')}")
        else:
            lines.append("- 未检出机械项问题（不等于已证明行文自然）。")

        lines.extend([
            "",
            "---",
            "### 💡 精准修改建议：",
        ])
        if isinstance(score, (int, float)) and score >= 70:
            lines.append("1. 规则项未检出明显硬伤（参考分上限 75，不代表质量达标）；钩子/爽点/追读等规则测不了的维度仍需人工或 AI 精读判断，不要只凭参考分放行。")
        else:
            lines.append("1. 重点针对上述警示项中的具体段落进行针对性微调，避免同时大改破坏原故事张力。")
            lines.append("2. 保持对白精悍，让人物行动先于内心剖白，强化读者的现场沉浸感。")

        return "\n".join(lines)

    @classmethod
    async def review_chapter(
        cls,
        content: str,
        persona: str = "review_chief_editor",
        chapter_no: int = 1,
        novel_id: str = "",
        use_ai: bool = True,
        strategy: Optional[Dict[str, Any]] = None,
        **kwargs
    ) -> Dict[str, Any]:
        """统一审稿入口：优先融合 AI 智能，超时或无模型时无缝切换三维确定性诊断"""
        if not content.strip():
            return {
                "persona": persona,
                "report": "正文内容为空，请先录入章节正文后再发起审稿。",
                "fallback": True,
                "overall_score": None,
                "score_status": "unparsed",
                "truncated": False,
                "reasoning_stripped": False,
            }

        # 1. 毫秒级提取客观三维事实证据
        audit_data = cls.run_deterministic_audit(content, chapter_no=chapter_no, **kwargs)

        if not use_ai:
            report = cls.build_structured_report(audit_data, persona, chapter_no)
            overall = audit_data.get("overall_score")
            return {
                "persona": persona,
                "report": report,
                "fallback": True,
                "overall_score": overall,
                "score_status": "rule_heuristic" if overall is not None else "unparsed",
                "score_note": (
                    "本地规则参考分（上限 75，不是模型审稿分），与通顺度体检/句段节奏分不同维度，不可直接比较，非过签预测"
                    if overall is not None
                    else "未评分：规则诊断未得出分数，不以默认分冒充"
                ),
                "truncated": False,
                "reasoning_stripped": False,
                "dimensions": audit_data.get("dimensions", {}),
                "findings": audit_data.get("reconciled_findings", []),
            }

        # 2. 结合 Prompt Registry 发起高质量 AI 审稿
        prompt = get_prompt(persona, "")
        if not prompt:
            prompt = f"你是资深网文小说审稿专家（{PERSONA_LABELS.get(persona, persona)}）。"

        # 提炼前项客观事实作为 AI 的锚定依据，防止模型胡编或盲目夸赞
        objective_clues = []
        for dim_key, dim_val in audit_data.get("dimensions", {}).items():
            for f in dim_val.get("findings", [])[:3]:
                msg = f.get("message")
                if msg:
                    objective_clues.append(f"[{dim_val.get('name')}] {msg}")

        clues_text = ("\n".join(objective_clues)) if objective_clues else "未发现机械硬伤，重点审读人物心理与叙事张力"

        system_prompt = (
            f"{prompt.strip()}\n\n"
            f"【客观质检矩阵探测到的可疑切片（供你研判参考）】：\n{clues_text}\n\n"
            "【输出指令】：\n"
            + (
                "严格按技能合同只返回合法 JSON（score/status/summary/findings），findings 最多 8 条、每条 message/evidence/suggestion 各不超过 120 字，不要在 JSON 外加任何文字。\n"
                if persona == "review_de_ai"
                else "第一行给出综合分：`【综合分：X/100】`（附一句总评）；证据不足以打分时写`【综合分：未评分】`，不要编分数、不要给 S/A/B/C 过签评级。\n"
            )
            + "只输出审稿报告本身：禁止输出思维链、推理过程、格式讨论或自言自语（不要出现 <think> 标签，不要讨论输出格式要求）。\n"
            "随后围绕「因果连续性」「人物对白质感」「行文节奏美学」三大维度输出审稿报告，\n"
            "并在文末给出「3 条最直接可执行的改法」。\n"
            "务必引用原文短句作为证据，言辞专业、客观、直击痛点。不要改写整章，不要输出闲聊。\n"
            "审读判据：区分事实性问题与读感问题；猜测不冒充事实；原文证据不足时不编造解释；"
            "没有具体依据不凑问题；检查项只作提醒，不按项数凑缺陷。"
        )

        # 批次 H：审稿也必须按作者在编辑器里配置的创作策略来判，不能只按通用偏好。
        # 锁定内容不得建议改写；创作边界只提示风险，不要求越界修改；de_ai 目标按去AI味标准判定。
        try:
            from app.core.generation_strategy import (
                normalize_generation_strategy,
                strategy_prompt_blocks,
            )

            normalized = normalize_generation_strategy(strategy)
            blocks = strategy_prompt_blocks(normalized)
            if blocks:
                system_prompt += (
                    "\n\n【作者创作策略（本作品，审稿必须以此为准）】\n"
                    + "\n".join(blocks)
                    + "\n\n【审稿标尺】\n"
                    "1. 作者锁定内容不得建议改写或删除，只能围绕它给衔接/呈现建议；\n"
                    "2. 创作边界内的问题只提示风险与代价，不得要求作者越界修改；\n"
                    "3. 若策略目标包含 de_ai（去AI味），按去AI味标准判定并给出可执行改法；\n"
                    "4. 不要用通用网文偏好覆盖作者明确声明的创作意图。"
                )
        except Exception as exc:  # 策略注入失败不阻断审稿
            logger.warning(f"[UnifiedReview] 创作策略注入失败（不阻断审稿）: {exc}")

        # 非正文上下文默认接通：本书平台预设/大纲/人物随审稿带入（按作品落库的资产）；
        # 正文只带作者本次显式提交的样本，不自动抓其他章节正文。
        non_body_context, context_manifest = await _load_non_body_context(novel_id)
        if non_body_context:
            system_prompt += "\n\n" + non_body_context

        user_content = f"第 {chapter_no} 章正文样本：\n{content[:12000]}"

        try:
            # 严格遵守规则 D：推理留足 120 秒，避免 35 秒假超时
            from app.core.model_queue import tracked as _mq_tracked

            with _mq_tracked("审稿"):
                ai_report = await asyncio.wait_for(
                    call_llm(
                        messages=[
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_content},
                        ],
                        temperature=0.4,
                        # 推理模型思考先吃预算，2200 会把 JSON 报告截断成破格式
                        max_tokens=3500 if persona == "review_de_ai" else 2800,
                    ),
                    timeout=120.0,
                )
            cleaned = sanitize_review_report(ai_report or "")
            report = cleaned["report"]
            fallback = False
            if not report or (cleaned["reasoning_stripped"] and len(report) < 20):
                # 剥离思维链后几乎无正文：不把空壳当报告，明示并回退规则诊断
                report = (
                    "⚠️【AI 报告不可用】模型返回内容经剥离思维链后无有效审稿正文，"
                    "以下为本地规则诊断（非模型精读）：\n\n"
                    + cls.build_structured_report(audit_data, persona, chapter_no)
                )
                fallback = True
            if fallback:
                # AI 报告不可用、回退规则诊断：AI 未评分，规则分单独标口径，
                # 不许把规则参考分解析成「AI 审稿综合分」。
                score = audit_data.get("overall_score")
                score_status = "rule_heuristic" if score is not None else "unparsed"
                score_note = (
                    "AI 审稿未评分（模型报告不可用）；所示为本地规则参考分（上限 75，不是模型审稿分），"
                    "与通顺度体检/句段节奏分不同维度，不可直接比较，非过签预测"
                    if score is not None
                    else "AI 审稿未评分（模型报告不可用），规则诊断亦未得出分数"
                )
            else:
                score = parse_review_score(report)
                score_status = "parsed" if score is not None else "unparsed"
                score_note = (
                    "AI 审稿综合分（模型判断，与本地通顺度体检/句段节奏启发式分不同维度，不可直接比较，非过签预测）"
                    if score is not None
                    else "未评分：报告未给出可解析的综合分，不以默认分冒充"
                )
            return {
                "persona": persona,
                "report": report,
                "fallback": fallback,
                "overall_score": score,
                "score_status": score_status,
                "score_note": score_note,
                "truncated": cleaned["truncated"],
                "reasoning_stripped": cleaned["reasoning_stripped"],
                "context_manifest": context_manifest,
                "dimensions": audit_data.get("dimensions"),
                "findings": audit_data.get("reconciled_findings", []),
            }
        except Exception as e:
            logger.warning(f"[UnifiedReview] AI 审稿超时或离线 ({e})，切换为三维结构化硬核诊断")
            fallback_report = cls.build_structured_report(audit_data, persona, chapter_no)
            return {
                "persona": persona,
                "report": fallback_report,
                "fallback": True,
                "overall_score": audit_data.get("overall_score"),
                "score_status": "rule_heuristic" if audit_data.get("overall_score") is not None else "unparsed",
                "score_note": (
                    "AI 审稿未评分（模型超时或不可用）；所示为本地规则参考分（上限 75，不是模型审稿分），"
                    "与通顺度体检/句段节奏分不同维度，不可直接比较，非过签预测"
                    if audit_data.get("overall_score") is not None
                    else "AI 审稿未评分（模型超时或不可用），规则诊断亦未得出分数"
                ),
                "truncated": False,
                "reasoning_stripped": False,
                "dimensions": audit_data.get("dimensions"),
                "findings": audit_data.get("reconciled_findings", []),
            }
