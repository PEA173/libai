"""topology_metrics — 地点层级拓扑质量指标 (v4.1 #25 ADAPT 移植).

来源: AI-Reader-V2 backend/src/utils/topology_metrics.py
缝合决策: 【ADAPT】(P2) — 纯函数原样移植 (compute_topology_metrics /
compute_hierarchy_health)。原实现依赖 world_structure_agent._get_suffix_rank
(梨最好食不存在), 改为内联本地 _get_suffix_rank (基于地点名后缀分级)。

用途:
- compute_topology_metrics: 预测层级 vs 金标数据集 → 5 项质量指标
  (parent_precision / parent_recall / chain_accuracy / root_count / orphan_rate)。
- compute_hierarchy_health: 无需金标, 监控整体层级健康度
  (avg_depth / max_depth / max_children / tier_inversions / noise_roots ...)。
"""

from __future__ import annotations


# ── 本地地点后缀分级 (替代 AI-Reader world_structure_agent._get_suffix_rank) ──
# 返回后缀对应的层级 rank, 数值越大层级越高 (世界 > 大陆 > 国/域 > 州/府 > 城/镇/村)。
_LOCATION_TIER_RANKS: list[tuple[tuple[str, ...], int]] = [
    (("世界", "宇宙", "位面", "维度"), 6),
    (("大陆", "洲", "星域", "星系"), 5),
    (("国", "王朝", "帝国", "域", "界", "境", "天"), 4),
    (("州", "郡", "府", "省", "区"), 3),
    (("城", "镇", "村", "县", "港", "关", "寨", "营"), 2),
    (("山", "河", "江", "湖", "海", "岛", "林", "原", "谷", "洞", "峰", "渊", "塔", "殿", "宫", "寺", "庙", "楼", "阁", "亭", "苑", "院", "堂", "房", "室", "门", "派", "宗", "教", "盟", "帮", "会"), 1),
]


def _get_suffix_rank(name: str) -> int | None:
    """根据地点名末字/末两字返回层级 rank, 无法识别返回 None。"""
    if not name:
        return None
    for suffixes, rank in _LOCATION_TIER_RANKS:
        for suf in suffixes:
            if name.endswith(suf):
                return rank
    return None


def compute_topology_metrics(
    predicted: dict[str, str],
    golden_locations: list[dict],
) -> dict[str, float | int]:
    """计算拓扑质量指标。

    Args:
        predicted: 系统产出的 {child: parent} 映射。
        golden_locations: 金标地点列表, 每项含 name / correct_parent / tier。
            correct_parent 为 null 的项是金标中的根。

    Returns:
        含 parent_precision / parent_recall / chain_accuracy /
        root_count / orphan_rate 的字典。
    """
    # 构建金标 {child: parent} 映射 (跳过 parent 为 None 的根)
    golden_parents: dict[str, str] = {}
    golden_roots: set[str] = set()
    for loc in golden_locations:
        name = loc.get("name", "")
        parent = loc.get("correct_parent")
        if not name or loc.get("tier") == "DELETE":
            continue
        if parent:
            golden_parents[name] = parent
        else:
            golden_roots.add(name)

    # --- Parent Precision ---
    precision_correct = 0
    precision_total = 0
    for child, pred_parent in predicted.items():
        if child in golden_parents:
            precision_total += 1
            if golden_parents[child] == pred_parent:
                precision_correct += 1

    parent_precision = (
        precision_correct / precision_total if precision_total > 0 else 0.0
    )

    # --- Parent Recall ---
    recall_correct = 0
    recall_total = len(golden_parents)
    for child, gold_parent in golden_parents.items():
        if predicted.get(child) == gold_parent:
            recall_correct += 1

    parent_recall = recall_correct / recall_total if recall_total > 0 else 0.0

    # --- Chain Accuracy ---
    chain_accuracy = _compute_chain_accuracy(predicted, golden_locations)

    # --- Root Count ---
    all_children = set(predicted.keys())
    all_locations = all_children | set(predicted.values())
    roots = all_locations - all_children
    root_count = len(roots)

    # --- Orphan Rate ---
    golden_names = {loc["name"] for loc in golden_locations if loc.get("name")}
    golden_non_roots = golden_names - golden_roots
    orphans = 0
    for name in golden_non_roots:
        if name not in predicted:
            orphans += 1
    orphan_rate = orphans / len(golden_names) if golden_names else 0.0

    return {
        "parent_precision": round(parent_precision, 4),
        "parent_recall": round(parent_recall, 4),
        "chain_accuracy": round(chain_accuracy, 4),
        "root_count": root_count,
        "orphan_rate": round(orphan_rate, 4),
    }


def _compute_chain_accuracy(
    predicted: dict[str, str],
    golden_locations: list[dict],
) -> float:
    """计算链准确率: 所有链的最长正确前缀比均值。

    链是金标中从叶子到根的路径。对每条链, 从叶子向上走,
    统计连续匹配 predicted 层级的父链接数。
    """
    golden_parents: dict[str, str] = {}
    all_children: set[str] = set()
    for loc in golden_locations:
        name = loc.get("name", "")
        parent = loc.get("correct_parent")
        if not name:
            continue
        if parent:
            golden_parents[name] = parent
            all_children.add(name)

    # 叶子: 从未作为其他地点的父级的地点
    parents_set = set(golden_parents.values())
    leaves = all_children - (parents_set & all_children)
    if not leaves:
        leaves = all_children

    if not leaves:
        return 1.0  # 无链可评估

    total_ratio = 0.0
    chain_count = 0

    for leaf in leaves:
        # 构建金标链: leaf → parent → grandparent → ... → root
        chain: list[str] = [leaf]
        node = leaf
        visited: set[str] = {leaf}
        while node in golden_parents:
            parent = golden_parents[node]
            if parent in visited:
                break  # 环保护
            chain.append(parent)
            visited.add(parent)
            node = parent

        if len(chain) < 2:
            continue

        # 从叶子向上统计最长正确前缀
        correct = 0
        for i in range(len(chain) - 1):
            child = chain[i]
            expected_parent = chain[i + 1]
            actual_parent = predicted.get(child)
            if actual_parent == expected_parent:
                correct += 1
            else:
                break  # 首个不匹配即断链

        chain_links = len(chain) - 1
        total_ratio += correct / chain_links if chain_links > 0 else 1.0
        chain_count += 1

    return total_ratio / chain_count if chain_count > 0 else 1.0


def compute_hierarchy_health(
    location_parents: dict[str, str],
    location_tiers: dict[str, str] | None = None,
) -> dict[str, float | int | str]:
    """计算完整层级健康度指标 (无需金标)。

    返回指标:
    - avg_depth: 叶子到根的平均链深
    - max_depth: 最深链
    - max_children: 任一父级的最大子级数
    - max_children_location: 子级最多的地点
    - tier_inversions: 子级 tier < 父级 tier 的父子对数
    - noise_roots: 非 world/continent 层级却作为根的地点数
    - orphan_count: 有 tier 但既非子也非父的地点数
    - total_parents: 父子关系总数
    """
    if not location_parents:
        return {"avg_depth": 0, "max_depth": 0, "max_children": 0,
                "max_children_location": "", "tier_inversions": 0,
                "noise_roots": 0, "total_parents": 0}

    children_set = set(location_parents.keys())
    parents_set = set(location_parents.values())
    all_locs = children_set | parents_set
    roots = parents_set - children_set

    # 子级映射
    children_map: dict[str, list[str]] = {}
    for child, parent in location_parents.items():
        children_map.setdefault(parent, []).append(child)

    # 深度计算
    def _get_depth(loc: str) -> int:
        d = 0
        current = loc
        seen = {loc}
        while current in location_parents:
            current = location_parents[current]
            if current in seen:
                break
            seen.add(current)
            d += 1
        return d

    depths = [_get_depth(c) for c in children_set]
    avg_depth = sum(depths) / len(depths) if depths else 0
    max_depth = max(depths) if depths else 0

    # 最大子级数
    max_children = 0
    max_children_loc = ""
    for parent, kids in children_map.items():
        if len(kids) > max_children:
            max_children = len(kids)
            max_children_loc = parent

    # Tier 倒置 (基于本地后缀分级)
    tier_inversions = 0
    for child, parent in location_parents.items():
        cr = _get_suffix_rank(child)
        pr = _get_suffix_rank(parent)
        if cr is not None and pr is not None and cr < pr:
            tier_inversions += 1

    # 噪音根 (非 world/continent/region 层级却作为根)
    noise_roots = 0
    _OK_ROOT_TIERS = {"world", "continent", "region"}
    for r in roots:
        tier = (location_tiers or {}).get(r, "")
        if tier and tier not in _OK_ROOT_TIERS:
            noise_roots += 1

    return {
        "avg_depth": round(avg_depth, 2),
        "max_depth": max_depth,
        "max_children": max_children,
        "max_children_location": max_children_loc,
        "tier_inversions": tier_inversions,
        "noise_roots": noise_roots,
        "root_count": len(roots),
        "roots": sorted(roots),
        "total_parents": len(location_parents),
        "total_locations": len(all_locs),
    }
