"""
Claim Extractor - 从答案文本中提取可验证声明
"""
from __future__ import annotations
import re
import hashlib
from typing import List, Optional

from .models import Claim


def _hash(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:12]


def extract_claims(answer: str, risk_tier: str = "R1") -> List[Claim]:
    """
    从答案文本中提取可验证的事实声明。
    捕获：书名、作者、平台、分类、状态、字数、价格、排名、数字、日期、比较结论。
    """
    claims: List[Claim] = []
    if not answer or not answer.strip():
        return claims

    paragraphs = re.split(r'\n\s*\n', answer)

    for para_idx, para in enumerate(paragraphs):
        sentences = re.split(r'[。！？；;]', para)
        for sent_idx, sent in enumerate(sentences):
            sent = sent.strip()
            if len(sent) < 4:
                continue

            # 书名+作者模式 - 仅在明确标记（作者/by/著）后才提取作者名
            book_m = re.search(r'《([^》]+)》\s*(?:作者|by|著|写)[：:]\s*([^\s，。；\d]{2,8})', sent)
            if book_m:
                title = book_m.group(1).strip()
                author = book_m.group(2).strip()
                claims.append(Claim(
                    id=f"c{para_idx}_{sent_idx}_b",
                    text=sent[:120],
                    risk_tier=risk_tier,
                    category="entity",
                    entity=title,
                    source_span=sent,
                ))
                claims.append(Claim(
                    id=f"c{para_idx}_{sent_idx}_a",
                    text=f"{title} 作者 {author}",
                    risk_tier=risk_tier,
                    category="fact",
                    entity=author,
                    source_span=sent,
                ))
                continue
            # 仅书名（无作者标记）
            book_only_m = re.search(r'《([^》]+)》', sent)
            if book_only_m:
                claims.append(Claim(
                    id=f"c{para_idx}_{sent_idx}_b",
                    text=sent[:120],
                    risk_tier=risk_tier,
                    category="entity",
                    entity=book_only_m.group(1).strip(),
                    source_span=sent,
                ))

            # 数字+单位模式（字数、价格、排名）- 宽松匹配，允许前缀词
            num_m = re.search(r'(?:约|大约|共|达|超过|低于)?\s*(\d+(?:\.\d+)?)\s*(万?字|元|名|级|版|章|部|本)', sent)
            if num_m:
                entity_text = sent[:num_m.start()].strip()
                entity_text = re.sub(r'^[《》\s，。；：:]+', '', entity_text)
                entity_text = re.sub(r'[《》\s，。；：:]+$', '', entity_text)
                entity = entity_text[:20] if entity_text else num_m.group(0)[:20]
                claims.append(Claim(
                    id=f"c{para_idx}_{sent_idx}_n",
                    text=sent[:120],
                    risk_tier="R3" if risk_tier in ("R3", "R4") else risk_tier,
                    category="fact",
                    entity=entity,
                    numeric_value=float(num_m.group(1)),
                    source_span=sent,
                ))

            # 状态模式
            status_m = re.search(r'(连载|完结|未完成|已完结|连载中)', sent)
            if status_m:
                claims.append(Claim(
                    id=f"c{para_idx}_{sent_idx}_s",
                    text=sent[:120],
                    risk_tier=risk_tier,
                    category="fact",
                    entity=status_m.group(1),
                    source_span=sent,
                ))
                continue

            # 分类/标签模式
            cat_m = re.search(r'(?:分类|类型|类别)[：:]\s*([^\s，。；\n]{2,15})', sent)
            if cat_m:
                claims.append(Claim(
                    id=f"c{para_idx}_{sent_idx}_c",
                    text=sent[:120],
                    risk_tier=risk_tier,
                    category="fact",
                    entity=cat_m.group(1).strip(),
                    source_span=sent,
                ))
                continue

            # 简单句子作为一般事实声明
            if len(sent) > 10 and not any(kw in sent for kw in ["建议", "可以", "应该", "可能", "或许"]):
                if not re.match(r'^[""\'\「『]', sent):
                    claims.append(Claim(
                        id=f"c{para_idx}_{sent_idx}_f",
                        text=sent[:120],
                        risk_tier=risk_tier,
                        category="fact",
                        source_span=sent,
                    ))

    return claims


def compute_claim_set_hash(claims: List[Claim]) -> str:
    """生成 claims 集合的哈希，用于振荡检测"""
    texts = sorted(c.text for c in claims)
    combined = "|".join(texts)
    return hashlib.sha256(combined.encode("utf-8")).hexdigest()[:16]


def compute_answer_hash(answer: str) -> str:
    return hashlib.sha256(answer.encode("utf-8")).hexdigest()[:16]
