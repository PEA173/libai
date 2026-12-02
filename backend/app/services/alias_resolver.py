"""alias_resolver — Union-Find 别名解析器 (v4.1 #17 ADAPT 移植).

来源: AI-Reader-V2 backend/src/services/alias_resolver.py
缝合决策: 【ADAPT】(P1) — 保留 Union-Find 核心算法 (安全层级 / 相似名冲突 /
别名归属消歧 / 证据合并 / 知识先验), 数据源适配为梨最好食实体结构
(name/aliases/frequency/entity_type), 而非 AI-Reader-V2 数据库表。

用途: SER 实体抽取后, 将同一角色的不同别名 (孙悟空/悟空/齐天大圣) 合并为
canonical 名称, 避免人物图谱出现重复节点。

设计要点:
- 泛称/上下文称谓 (大哥, 妈妈, 老人) 绝不可作为 Union-Find key — 不同章节
  可能指不同实体, 会造成假桥接合并无关角色组。见 name_authority.alias_safety_level。
- canonical 选择委托 name_authority.pick_canonical (单一来源)。
- 名著别名先验委托 person_knowledge_prior.get_person_priors (西游/红楼/水浒/三国)。
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from app.services import name_authority
from app.services.person_knowledge_prior import get_person_priors

logger = logging.getLogger(__name__)


# ── 输入数据源 ─────────────────────────────────────
@dataclass
class AliasSource:
    """一个实体的别名信息来源 (适配梨最好食 world_entities / SER 输出)。"""

    name: str
    aliases: list[str] = field(default_factory=list)
    frequency: int = 0
    entity_type: str = "character"


# ── Union-Find ────────────────────────────────────


class _UnionFind:
    """Simple Union-Find to merge alias groups."""

    def __init__(self) -> None:
        self.parent: dict[str, str] = {}
        self._size: dict[str, int] = {}  # root -> group size

    def find(self, x: str) -> str:
        if x not in self.parent:
            self.parent[x] = x
            self._size[x] = 1
        while self.parent[x] != x:
            self.parent[x] = self.parent[self.parent[x]]
            x = self.parent[x]
        return x

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            # Union by size — attach smaller to larger
            if self._size.get(ra, 1) < self._size.get(rb, 1):
                self.parent[ra] = rb
                self._size[rb] = self._size.get(rb, 1) + self._size.get(ra, 1)
            else:
                self.parent[rb] = ra
                self._size[ra] = self._size.get(ra, 1) + self._size.get(rb, 1)

    def group_size(self, x: str) -> int:
        """Return the size of the group containing x."""
        if x not in self.parent:
            return 0
        return self._size.get(self.find(x), 1)

    def groups(self) -> dict[str, list[str]]:
        """Return root -> list of members."""
        result: dict[str, list[str]] = defaultdict(list)
        for x in self.parent:
            result[self.find(x)].append(x)
        return result


# ── 核心函数 ──────────────────────────────────────


def build_alias_map(
    entities: list[AliasSource],
    novel_title: str = "",
    dict_primary_names: Optional[set[str]] = None,
) -> dict[str, str]:
    """构建 alias -> canonical_name 映射。

    Args:
        entities: 实体别名来源列表 (name/aliases/frequency/entity_type)。
        novel_title: 小说标题 (用于名著知识先验匹配, 如 "西游记 精校本")。
        dict_primary_names: 已知独立实体名集合 (可选)。这些实体不应被互相合并。

    Returns:
        {alias: canonical, ...}。canonical 名称不映射到自身。
    """
    if not entities:
        return {}

    uf = _UnionFind()
    freq: dict[str, int] = defaultdict(int)

    # 已知独立实体名 — 不应互相合并
    dict_primary_names = set(dict_primary_names or [])
    for ent in entities:
        if ent.name:
            dict_primary_names.add(ent.name)

    _MAX_GROUP_SIZE = 20  # absolute cap — no character should have 20+ aliases
    # Track deferred merge evidence for large-group and primary-entity conflicts.
    _primary_pair_evidence: dict[tuple[str, str], int] = defaultdict(int)
    _MIN_CHAPTER_EVIDENCE = 3
    # Map alias → dict_primary_name it belongs to (for short-alias disambiguation)
    _alias_to_dict_primary: dict[str, str] = {}

    def _similar_name_conflict(a: str, b: str) -> bool:
        """Detect structurally similar but distinct names (e.g., 阮小二 vs 阮小七).

        Returns True if the names share a prefix but differ in the last character,
        suggesting they are different characters with parallel naming patterns.
        Also detects prefix-suffix relationships (阮小 vs 阮小二).
        """
        la, lb = len(a), len(b)
        # Same length, same prefix, different last char
        if la == lb and la >= 2 and a[:-1] == b[:-1] and a[-1] != b[-1]:
            return True
        # Prefix relationship: shorter is strict prefix of longer
        short, long = (a, b) if la < lb else (b, a)
        if len(short) >= 2 and long.startswith(short) and len(long) - len(short) == 1:
            return True
        return False

    def _safe_union(name: str, alias: str, source: str) -> None:
        """Union name and alias with multi-layer conflict detection.

        Blocks merges when:
        0. Names are structurally similar but distinct (阮小二 vs 阮小七)
        1. Both are known primary entities in entity_dictionary
        2. EITHER group is already well-established (size >= 5)
        3. Combined group would exceed _MAX_GROUP_SIZE
        """
        # Layer 0: similar-name conflict
        if _similar_name_conflict(name, alias):
            logger.debug(
                "Similar-name conflict (%s): '%s' vs '%s', block merge",
                source, name, alias,
            )
            return

        # Layer 1: both are known primary entities → block in fact stage only.
        if source != "dict" and name in dict_primary_names and alias in dict_primary_names:
            logger.debug(
                "Both primary entities (%s): '%s' ↔ '%s', skip union",
                source, name, alias,
            )
            return

        # Layer 0.5: Alias disambiguation — block merges when both sides
        # trace to different known primary entities.
        if source != "dict":
            name_primary = _alias_to_dict_primary.get(name)
            alias_primary = _alias_to_dict_primary.get(alias)
            if name_primary and alias_primary and name_primary != alias_primary:
                shorter, longer = (
                    (name, alias) if len(name) < len(alias) else (alias, name)
                )
                is_surname_suffix = (
                    len(shorter) >= 2
                    and len(longer) - len(shorter) == 1
                    and longer.endswith(shorter)
                )
                if is_surname_suffix:
                    logger.info(
                        "Substring exception (%s): '%s' ⊂ '%s', allow merge",
                        source, shorter, longer,
                    )
                else:
                    logger.debug(
                        "Alias ownership conflict (%s): '%s' (→%s) vs '%s' (→%s), block",
                        source, name, name_primary, alias, alias_primary,
                    )
                    return

        if alias not in uf.parent:
            uf.union(name, alias)
            return
        alias_root = uf.find(alias)
        name_root = uf.find(name)
        if alias_root == name_root:
            return  # already in same group

        alias_size = uf.group_size(alias)
        name_size = uf.group_size(name)

        # Layer 2: either group already well-established → block (fact stage only).
        if source != "dict" and (alias_size >= 5 or name_size >= 5):
            pair = (min(name, alias), max(name, alias))
            _primary_pair_evidence[pair] += 1
            logger.debug(
                "Group conflict (%s): '%s' (group=%d) vs '%s' (group=%d), "
                "deferred to evidence check",
                source, alias, alias_size, name, name_size,
            )
            return

        # Layer 3: combined size exceeds cap → block
        if alias_size + name_size > _MAX_GROUP_SIZE:
            logger.debug(
                "Group cap exceeded (%s): '%s' (%d) + '%s' (%d) > %d",
                source, name, name_size, alias, alias_size, _MAX_GROUP_SIZE,
            )
            return

        uf.union(name, alias)

    # ── Ingest entities (dict stage) ──
    # First pass: collect all primary entity names for conflict detection.
    # Entity dictionary entries (from pre-scan) override the generic blocklist:
    # if the pre-scan LLM identified "三叔" as a specific person entity, it should
    # be treated as a named character, not a generic kinship term.
    _UNKNOWN_RESCUE_MIN_FREQ = 30
    for ent in entities:
        entity_type = ent.entity_type or "unknown"
        frequency = ent.frequency or 0
        if entity_type == "unknown" and frequency < _UNKNOWN_RESCUE_MIN_FREQ:
            continue
        name = ent.name
        if not name:
            continue
        level = name_authority.alias_safety_level(name)
        if entity_type == "unknown":
            continue  # first pass: skip unknown, handled in second pass rescue
        if level >= 2:
            dict_primary_names.add(name)
        elif level == 0 and entity_type == "person" and frequency >= 10:
            # Pre-scan identified this as a high-frequency person entity — override
            # the generic blocklist. E.g., "三叔" in 凡人修仙传 is a specific character.
            dict_primary_names.add(name)
            logger.info(
                "Dict override for blocked name '%s' (freq=%d, type=%s)",
                name, frequency, entity_type,
            )

    # Second pass: build Union-Find groups
    for ent in entities:
        entity_type = ent.entity_type or "unknown"
        frequency = ent.frequency or 0
        if entity_type == "unknown" and frequency < _UNKNOWN_RESCUE_MIN_FREQ:
            continue

        name = ent.name
        if not name:
            continue
        aliases = ent.aliases or []

        # If name is a generic/contextual term: don't register it as a UF node,
        # but rescue its safe aliases by union-ing them together.
        if name not in dict_primary_names:
            safe_aliases = [
                a for a in aliases
                if a and a != name and name_authority.alias_safety_level(a) >= 2
            ]
            if len(safe_aliases) >= 2:
                first = safe_aliases[0]
                freq.setdefault(first, 0)
                uf.find(first)
                for other in safe_aliases[1:]:
                    freq.setdefault(other, 0)
                    _safe_union(first, other, "dict")
                logger.debug(
                    "Rescued %d aliases from blocked name '%s': %s",
                    len(safe_aliases), name, safe_aliases,
                )
            continue

        freq[name] = max(freq.get(name, 0), frequency)
        uf.find(name)  # ensure registered
        _alias_to_dict_primary[name] = name  # primary maps to itself

        for raw_alias in aliases:
            alias = raw_alias or ""
            if alias and alias != name:
                level = name_authority.alias_safety_level(alias)
                if level < 2:
                    logger.debug(
                        "Alias blocked (L%d) from dict: %s → %s", level, name, alias
                    )
                    continue
                freq[alias] = max(freq.get(alias, 0), 0)
                _alias_to_dict_primary.setdefault(alias, name)
                _safe_union(name, alias, "dict")

    # ── Knowledge prior merge ──
    # Authoritative alias groups for well-known classical novels. Bypasses all
    # Union-Find safety layers because these groups are curated by hand.
    priors = get_person_priors(novel_title)
    if priors:
        prior_merges = 0
        for group in priors:
            if len(group) < 2:
                continue
            anchor = group[0]
            freq.setdefault(anchor, 0)
            uf.find(anchor)  # force-register anchor
            dict_primary_names.add(anchor)
            _alias_to_dict_primary.setdefault(anchor, anchor)
            for other in group[1:]:
                freq.setdefault(other, 0)
                uf.find(other)
                if uf.find(anchor) != uf.find(other):
                    uf.union(anchor, other)
                    prior_merges += 1
                _alias_to_dict_primary[other] = anchor
        logger.info(
            "Knowledge prior (%s): merged %d alias pairs across %d groups",
            novel_title, prior_merges, len(priors),
        )

    # Second pass: merge deferred pairs with strong chapter evidence.
    for (a, b), count in sorted(
        _primary_pair_evidence.items(), key=lambda x: -x[1]
    ):
        if count >= _MIN_CHAPTER_EVIDENCE:
            a_root = uf.find(a) if a in uf.parent else a
            b_root = uf.find(b) if b in uf.parent else b
            if a_root == b_root:
                continue  # already merged
            combined = uf.group_size(a) + uf.group_size(b)
            if combined > 50:  # generous cap for evidence-backed merges
                logger.debug(
                    "Evidence merge skipped (combined=%d > 50): '%s' ↔ '%s'",
                    combined, a, b,
                )
                continue
            logger.info(
                "Evidence merge (evidence=%d chapters): '%s' ↔ '%s'",
                count, a, b,
            )
            freq.setdefault(a, 0)
            freq.setdefault(b, 0)
            uf.find(a)  # ensure registered
            uf.find(b)
            uf.union(a, b)

    return _groups_to_map(uf, freq, dict_primary_names)


def _groups_to_map(
    uf: _UnionFind,
    freq: dict[str, int],
    dict_primary_names: Optional[set[str]] = None,
) -> dict[str, str]:
    """Convert Union-Find groups into alias -> canonical mapping."""
    alias_map: dict[str, str] = {}

    for _root, members in uf.groups().items():
        if len(members) <= 1:
            continue
        canonical = name_authority.pick_canonical(members, freq, dict_primary_names)
        for member in members:
            if member != canonical:
                alias_map[member] = canonical

    return alias_map
