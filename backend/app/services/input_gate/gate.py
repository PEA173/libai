from __future__ import annotations
import re
from typing import List, Optional, Tuple
from .models import InputUnderstandingResult, CorrectionCandidate, IntentCandidate, IntentType
from .domain_dict import (
    DOMAIN_TERMS, DOMAIN_PHRASES, HOMOPHONE_GROUPS, GLYPH_CONFUSABLES,
    PINYIN_TABLE, is_domain_term, same_pinyin
)

# 阈值（硬规则）
AUTO_THRESHOLD = 0.90
MULTI_THRESHOLD = 0.70


def _find_correction_candidates(raw: str) -> List[CorrectionCandidate]:
    candidates: List[CorrectionCandidate] = []
    # 预先标记已正确的领域词区间，避免跨词错误纠错（如“频榜”->“热榜”）
    occupied: List[Tuple[int,int]] = []
    for term in DOMAIN_TERMS:
        start = 0
        while True:
            idx = raw.find(term, start)
            if idx == -1:
                break
            occupied.append((idx, idx+len(term)))
            start = idx + len(term)

    def _overlaps_occupied(i: int, l: int) -> bool:
        # 窗口 [i,i+l) 是否与任意已占区间重叠但不完全重合
        for s, e in occupied:
            if i < e and i+l > s:  # 重叠
                if not (i == s and i+l == e):
                    return True
        return False

    # 1. 显式错字表（高置信）
    for wrong, correct in GLYPH_CONFUSABLES.items():
        if wrong in raw:
            # 检查 correct 是否为领域词
            is_domain = any(correct in term or term in correct for term in DOMAIN_TERMS)
            conf = 0.98 if is_domain else 0.85
            candidates.append(CorrectionCandidate(
                raw=raw,
                corrected=raw.replace(wrong, correct),
                from_token=wrong,
                to_token=correct,
                confidence=conf,
                reason=f"高频错字表 + 领域词 ({correct})" if is_domain else "高频错字表"
            ))
    # 2. 领域词谐音扫描：对每个领域词，检查 query 中是否有同音近似
    for term in DOMAIN_TERMS:
        if term in raw:
            continue
        # 仅对 2-4 字词做扫描
        if len(term) < 2 or len(term) > 4:
            continue
        # 滑动窗口
        for i in range(len(raw) - len(term) + 1):
            window = raw[i:i+len(term)]
            if window == term:
                continue
            # 跳过窗口本身就是领域词的（避免 女频->男频 误纠）
            if window in DOMAIN_TERMS:
                continue
            # 跳过跨已占领域词的重叠窗口（避免 频榜->热榜 误纠）
            if _overlaps_occupied(i, len(term)):
                continue
            # 单字替换且同音
            if len(window) == len(term):
                # 检查是否所有差异字同音
                diff_chars = [(a,b) for a,b in zip(window, term) if a!=b]
                if len(diff_chars)==1 and same_pinyin(diff_chars[0][0], diff_chars[0][1]):
                    # 领域词加成
                    corrected = raw[:i] + term + raw[i+len(term):]
                    candidates.append(CorrectionCandidate(
                        raw=raw,
                        corrected=corrected,
                        from_token=window,
                        to_token=term,
                        confidence=0.96,
                        reason=f"领域词 + 拼音一致 ({window}->{term} {PINYIN_TABLE.get(window[0],'')})"
                    ))
                # 2026-10-03（用户授权解冻修复）：删除原「字形相近」0.75 分支。
                # 它只查编辑距离=1，不做任何字形验证——对两字窗口等于 50% 改写，
                # 任何与领域词差一字的真实词汇（如 原名→排名）都会被当成纠错候选，
                # 再经「H1 意图显著优于 H2」启发式被自动采纳，污染 canonical 文本
                # （实证：鲁迅的原名→鲁迅的排名 → 误入 S3 深度研究）。
                # 真错字覆盖仍由显式 GLYPH_CONFUSABLES（0.85/0.98）与拼音一致（0.96）承担。
    # 去重：同一 from->to 保留最高置信
    best: dict = {}
    for c in candidates:
        key = (c.from_token, c.to_token)
        if key not in best or c.confidence > best[key].confidence:
            best[key] = c
    return list(best.values())

def _extract_entities(text: str) -> dict:
    entities = {}
    # 平台
    for plat in ["起点", "番茄", "七猫", "纵横", "晋江"]:
        if plat in text:
            entities["platform"] = plat
            break
    # 频道
    if "男频" in text:
        entities["channel"] = "男频"
    elif "女频" in text:
        entities["channel"] = "女频"
    # 分类
    for cat in ["都市高武", "都市", "高武", "玄幻", "仙侠"]:
        if cat in text:
            entities["category"] = cat
            break
    # 状态
    if any(k in text for k in ["连载中", "连载", "更新至", "连载至"]):
        entities["status"] = "ACTIVE"
    elif any(k in text for k in ["完结", "已完结"]):
        entities["status"] = "COMPLETED"
    # 数量 Top N (含中文数字)
    if "前十" in text or "前10" in text or "Top10" in text or "TOP10" in text:
        entities["limit"] = 10
    elif "前五" in text or "前5" in text or "Top5" in text or "TOP5" in text:
        entities["limit"] = 5
    else:
        m = re.search(r'前\s*(\d+)|Top\s*(\d+)|榜单前\s*(\d+)', text)
        if m:
            for g in m.groups():
                if g:
                    entities["limit"] = int(g)
                    break
        m2 = re.search(r'(\d+)\s*本', text)
        if m2 and "limit" not in entities:
            entities["limit"] = int(m2.group(1))
    return entities

def _infer_intent(text: str) -> Tuple[IntentType, dict, float]:
    """基于实体推断意图类型与置信度"""
    entities = _extract_entities(text)
    # ranking 意图：含 榜单/排名/前N/Top
    if any(k in text for k in ["榜单", "排名", "排行榜", "前5", "前十", "Top"]):
        conf = 0.95 if entities.get("platform") and entities.get("limit") else 0.85
        return IntentType.RANKING, entities, conf
    # search/filter
    if any(k in text for k in ["找", "搜索", "查询", "推荐"]):
        if "榜单" in text:
            return IntentType.RANKING, entities, 0.90
        return IntentType.SEARCH, entities, 0.80
    return IntentType.UNKNOWN, entities, 0.5

def _verify_intent_coherence(raw: str, canonical: str, intent: IntentType, entities: dict) -> Tuple[bool, str]:
    """回验：意图能否解释整句话"""
    # 检查关键实体是否在 canonical 中得到解释
    missing = []
    for key in ["platform", "category", "limit"]:
        if key in entities and str(entities[key]) not in canonical and str(entities[key]) not in raw:
            missing.append(key)
    #  ranking 需至少有平台/频道/分类 之一，且榜单相关
    if intent == IntentType.RANKING:
        has_platform = "platform" in entities or "channel" in entities or "category" in entities
        if not has_platform:
            return False, "缺少平台/频道/分类"
        # limit 可选，无需强制
    if missing:
        return False, f"未解释实体: {missing}"
    return True, "PASS"

def understand(text: str, context: str = "") -> InputUnderstandingResult:
    """
    主入口：输入理解闸门
    分层：原文保留 → 错字候选 → 上下文重排 → 意图验证 → 候选集 → 阈值决策
    """
    raw = (text or "").strip()
    if not raw:
        return InputUnderstandingResult(raw_text=raw, normalized_text=raw, confidence=0.0, reason="空输入")

    # ① 原文保留（已做）
    # ② 错字/谐音候选生成
    cands = _find_correction_candidates(raw)
    # 按置信排序
    cands.sort(key=lambda x: x.confidence, reverse=True)

    # ③ 上下文语义重排：结合领域词典与当前查询上下文
    # 若 context 包含相同领域词，提升对应候选
    if context:
        for c in cands:
            if c.to_token in context:
                c.confidence = min(0.99, c.confidence + 0.05)
                c.reason += " + 上下文共现"

    # 生成归一化候选文本
    normalized = raw
    selected_correction = None
    if cands:
        # 多错字合并：按置信降序依次应用高置信纠错（≥0.90）
        h1_text_multi = raw
        applied_multi: List[CorrectionCandidate] = []
        for cand in sorted(cands, key=lambda x: x.confidence, reverse=True):
            if cand.confidence >= AUTO_THRESHOLD and cand.from_token in h1_text_multi:
                h1_text_multi = h1_text_multi.replace(cand.from_token, cand.to_token, 1)
                applied_multi.append(cand)
        # 若有多项高置信，合并为 H1；否则取最佳单项
        if applied_multi:
            # 合并后的 H1
            h1_text = h1_text_multi
            best = applied_multi[0]
            # 保留多项纠错信息到 candidates 已有，此处 selected_correction 取首项
        else:
            best = cands[0]
            h1_text = best.corrected
        # ④ 意图一致性验证：对 top2 候选分别验证意图
        # 构造 H1=纠错后, H2=原文
        h2_text = raw
        h1_intent, h1_ent, h1_conf = _infer_intent(h1_text)
        h2_intent, h2_ent, h2_conf = _infer_intent(h2_text)
        # 若 H1 能形成完整 ranking 意图而 H2 不能，则提升 H1
        h1_ok, _ = _verify_intent_coherence(raw, h1_text, h1_intent, h1_ent)
        h2_ok, _ = _verify_intent_coherence(raw, h2_text, h2_intent, h2_ent)
        # 领域语义：H1 含领域短语则优先
        h1_has_phrase = any(p in h1_text for p in DOMAIN_PHRASES)
        h2_has_phrase = any(p in h2_text for p in DOMAIN_PHRASES)
        if h1_ok and not h2_ok:
            best.confidence = min(0.99, best.confidence + 0.05)
        if h1_has_phrase and not h2_has_phrase:
            best.confidence = min(0.99, best.confidence + 0.03)
        # ⑤ 意图候选集
        intent_cands = []
        if h1_ok:
            intent_cands.append(IntentCandidate(type=h1_intent, platform=h1_ent.get("platform"), category=h1_ent.get("category"), limit=h1_ent.get("limit"), raw_query=raw, canonical_query=h1_text, confidence=best.confidence, entities=h1_ent))
        if h2_ok:
            intent_cands.append(IntentCandidate(type=h2_intent, platform=h2_ent.get("platform"), category=h2_ent.get("category"), limit=h2_ent.get("limit"), raw_query=raw, canonical_query=h2_text, confidence=0.4, entities=h2_ent))
        # 去重
        # ⑥ 阈值决策
        # 单一高置信候选
        if best.confidence >= AUTO_THRESHOLD and h1_ok:
            normalized = h1_text
            selected_correction = best
            selected_intent = intent_cands[0] if intent_cands else IntentCandidate(type=h1_intent, platform=h1_ent.get("platform"), limit=h1_ent.get("limit"), raw_query=raw, canonical_query=h1_text, confidence=best.confidence, entities=h1_ent)
            confidence = best.confidence
            ambiguity = False
            reason = f"高置信纠错 {best.from_token}->{best.to_token} + 意图回验 PASS"
            return InputUnderstandingResult(
                raw_text=raw,
                normalized_text=normalized,
                correction_candidates=cands,
                selected_correction=selected_correction,
                detected_entities=h1_ent,
                intent_candidates=intent_cands,
                selected_intent=selected_intent,
                confidence=confidence,
                ambiguity=ambiguity,
                reason=reason,
                needs_clarification=False,
            )
        elif best.confidence >= MULTI_THRESHOLD:
            # 中置信：结合上下文判定，若 H1 明显优于 H2 则自动，否则保留多候选
            if h1_ok and not h2_ok:
                normalized = h1_text
                selected_correction = best
                selected_intent = intent_cands[0] if intent_cands else None
                return InputUnderstandingResult(
                    raw_text=raw,
                    normalized_text=normalized,
                    correction_candidates=cands,
                    selected_correction=selected_correction,
                    detected_entities=h1_ent,
                    intent_candidates=intent_cands,
                    selected_intent=selected_intent,
                    confidence=best.confidence,
                    ambiguity=False,
                    reason="中置信但 H1 意图显著优于 H2",
                    needs_clarification=False,
                )
            else:
                # 保留多候选，需后续判定
                pass
        # 低置信或冲突 → 保留原文，标记需澄清
        # 检查是否存在语义冲突：如 男频 vs 女频 均为合法领域词
        has_ambiguity = False
        clarification_q = None
        # 4类错误中第4类：错字改变意思
        if ("男频" in raw and "女频" in h1_text) or ("女频" in raw and "男频" in h1_text):
            has_ambiguity = True
            clarification_q = "检测到‘男频/女频’语义冲突，请确认您要查询哪个频道的榜单？"
        # 多候选且意图不一致
        if len(cands) >= 2 and h1_intent != h2_intent:
            has_ambiguity = True
        if has_ambiguity or best.confidence < MULTI_THRESHOLD:
            return InputUnderstandingResult(
                raw_text=raw,
                normalized_text=raw,  # 低置信不自动覆盖用户原话
                correction_candidates=cands,
                selected_correction=None,
                detected_entities=_extract_entities(raw),
                intent_candidates=intent_cands if 'intent_cands' in locals() else [],
                selected_intent=None,
                confidence=best.confidence if cands else 0.4,
                ambiguity=True,
                reason="低置信或语义冲突，不自动覆盖",
                needs_clarification=True,
                clarification_question=clarification_q or "您的输入存在多种理解，请确认具体意图？",
            )
        # 默认：中置信但未冲突，选 H1
        normalized = h1_text
        selected_correction = best
        h1_ent = _extract_entities(h1_text)
        return InputUnderstandingResult(
            raw_text=raw,
            normalized_text=normalized,
            correction_candidates=cands,
            selected_correction=selected_correction,
            detected_entities=h1_ent,
            intent_candidates=[IntentCandidate(type=h1_intent, platform=h1_ent.get("platform"), limit=h1_ent.get("limit"), raw_query=raw, canonical_query=h1_text, confidence=best.confidence, entities=h1_ent)],
            selected_intent=IntentCandidate(type=h1_intent, platform=h1_ent.get("platform"), limit=h1_ent.get("limit"), raw_query=raw, canonical_query=h1_text, confidence=best.confidence, entities=h1_ent),
            confidence=best.confidence,
            ambiguity=False,
            reason="中置信结合上下文判定 H1",
            needs_clarification=False,
        )
    else:
        # 无纠错候选，直接意图识别
        intent_type, entities, conf = _infer_intent(raw)
        ok, why = _verify_intent_coherence(raw, raw, intent_type, entities)
        return InputUnderstandingResult(
            raw_text=raw,
            normalized_text=raw,
            correction_candidates=[],
            detected_entities=entities,
            intent_candidates=[IntentCandidate(type=intent_type, platform=entities.get("platform"), limit=entities.get("limit"), raw_query=raw, canonical_query=raw, confidence=conf, entities=entities)],
            selected_intent=IntentCandidate(type=intent_type, platform=entities.get("platform"), limit=entities.get("limit"), raw_query=raw, canonical_query=raw, confidence=conf, entities=entities) if ok else None,
            confidence=conf,
            ambiguity=False,
            reason=why,
            needs_clarification=not ok,
            clarification_question=None if ok else "无法确定完整意图，请补充平台/数量等信息",
        )
