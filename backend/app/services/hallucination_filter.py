"""hallucination_filter — 幻觉实体过滤 (v4.1 #25 ADAPT 移植).

来源: AI-Reader-V2 backend/src/services/hallucination_filter.py
缝合决策: 【ADAPT】(P2) — 保留"全文子串 grounding 检查 (无 LLM)"核心算法,
数据源适配为梨最好食 chapters 表 (chapter_number 列)。

根因 (issue #30): 小型本地 LLM (如 qwen3:8b) 会泄漏预训练知识 —
把其他知名小说的角色 (如《凡人修仙传》人物) 写进当前小说的抽取结果。
这些名字从未在当前小说原文中出现, 因此对原文做 grounding 检查即可
可靠拦截, 无需额外 LLM 调用。

设计要点:
- MIN_VERIFIABLE_LEN=2: 短于 2 字的名称无法可靠验证 (子串误命中过多), 始终保留。
- 全文检查 (非仅分析范围): 真实角色若只在后续章节出现, 不会被误杀。
- 语料缓存 + 结果缓存: 避免重复拼接全文。
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

from app.core.database import get_standalone_db

logger = logging.getLogger(__name__)

# novel_id -> (chapter_count, corpus)
_corpus_cache: dict[str, tuple[int, str]] = {}
_MAX_CORPUS_CACHE = 3

# (novel_id, chapter_count, names_frozenset_hash) -> ungrounded set
_result_cache: dict[tuple[str, int, int], set[str]] = {}
_MAX_RESULT_CACHE = 64

# Names shorter than this cannot be verified reliably (too many spurious
# substring hits), so they are always kept.
MIN_VERIFIABLE_LEN = 2


async def _get_corpus(novel_id: str) -> tuple[int, str]:
    """拼接小说全部章节文本 (含标题), 带缓存。适配梨最好食 chapters 表。"""
    db = await get_standalone_db()
    try:
        cursor = await db.execute(
            "SELECT COUNT(*) AS n FROM chapters WHERE novel_id = ?", (novel_id,)
        )
        row = await cursor.fetchone()
        count: int = row[0] if row else 0

        cached = _corpus_cache.get(novel_id)
        if cached and cached[0] == count:
            return cached

        cursor = await db.execute(
            "SELECT title, content FROM chapters WHERE novel_id = ? ORDER BY chapter_number",
            (novel_id,),
        )
        rows = await cursor.fetchall()
        corpus = "\n".join(f"{r[0] or ''}\n{r[1] or ''}" for r in rows)

        if len(_corpus_cache) >= _MAX_CORPUS_CACHE:
            _corpus_cache.pop(next(iter(_corpus_cache)))
        _corpus_cache[novel_id] = (count, corpus)
        return (count, corpus)
    finally:
        await db.close()


def find_ungrounded_names(
    corpus: str, names_aliases: dict[str, set[str]]
) -> set[str]:
    """返回在语料中零文本证据的 canonical 名称。

    当 canonical 名称或其任一别名 (长度 >= MIN_VERIFIABLE_LEN) 在语料中
    字面出现时, 该名称视为 grounded。所有候选都短于 MIN_VERIFIABLE_LEN
    的名称保留 (不可验证)。
    """
    ungrounded: set[str] = set()
    for canonical, aliases in names_aliases.items():
        candidates = {canonical, *aliases}
        verifiable = [n for n in candidates if len(n) >= MIN_VERIFIABLE_LEN]
        if not verifiable:
            continue
        if not any(n in corpus for n in verifiable):
            ungrounded.add(canonical)
    return ungrounded


async def get_ungrounded_persons(
    novel_id: str,
    person_names: Iterable[str],
    alias_map: dict[str, str],
) -> set[str]:
    """找出从未在小说文本中字面出现的人物实体。

    Grounding 针对全书 (而非分析范围) 检查, 因此只在后续章节出现的
    真实角色不会被过滤掉。
    """
    names = set(person_names)
    if not names:
        return set()

    count, corpus = await _get_corpus(novel_id)
    if not corpus:
        return set()

    cache_key = (novel_id, count, hash(frozenset(names)))
    cached = _result_cache.get(cache_key)
    if cached is not None:
        return set(cached)

    names_aliases: dict[str, set[str]] = {name: set() for name in names}
    for alias, canonical in alias_map.items():
        if canonical in names_aliases:
            names_aliases[canonical].add(alias)

    ungrounded = find_ungrounded_names(corpus, names_aliases)
    if ungrounded:
        logger.info(
            "novel %s: filtered %d ungrounded person entities (issue #30): %s",
            novel_id,
            len(ungrounded),
            sorted(ungrounded),
        )

    if len(_result_cache) >= _MAX_RESULT_CACHE:
        _result_cache.pop(next(iter(_result_cache)))
    _result_cache[cache_key] = set(ungrounded)
    return ungrounded


def invalidate_cache(novel_id: str) -> None:
    """丢弃某小说的语料/结果缓存 (如重新导入后)。"""
    _corpus_cache.pop(novel_id, None)
    for key in [k for k in _result_cache if k[0] == novel_id]:
        _result_cache.pop(key, None)
