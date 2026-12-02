"""
ConstraintSolver — 空间约束布局求解器（v4.1 #37 P1 缝合）

来源: AI-Reader-V2 backend/src/services/map_layout_service.py（ConstraintSolver / 差分进化 / 能量函数）
决策: 【融合】（v4.1 #37）— AI-Reader-V2 的 DE 求解 + 能量函数（方向/距离/包含/相邻）
      可移植到后端;梨最好食 WorldviewMapView 当前只用黄金角螺旋,
      替换/增补为约束求解以利用 located_in/contains/adjacent_to 谓词。

简化策略（v4.1 ADAPT, 不直接复制 AI-Reader-V2 的 scipy DE 全量实现）:
- 依赖:仅 numpy（梨已有 numpy==1.26.3）,不引入 scipy。
- 求解器:梯度下降 + 多起点重启（取代 scipy differential_evolution）,
          能量函数与 AI-Reader-V2 同源（四类约束 + 边界 + 重叠罚）。
- 输入:locations（name 唯一键）+ constraints（source/target/relation_type）。
- 输出:positions dict {name: (x, y)},前端直接消费作为 React Flow 初始位置。
- 不替代手动拖拽:user pinned 位置仍由前端覆盖。

与梨最好食现有 world_engine.save_positions 的关系:
- save_positions 仍负责"持久化"用户最终位置;本求解器只产出"建议布局"。
- get_map_layout 是新增前端入口,WorldviewMapView 的"应用 AI 布局"按钮调用后,
  把建议坐标写入 ReactFlow 节点 position（不强制,用户仍可继续拖拽）。
"""

from __future__ import annotations

import logging
import math
import random
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)

# 能量函数权重（AI-Reader-V2 map_layout_service 能量项同名,值取中等默认）
_W_CONTAIN = 1.0     # contains: children 应在 parent 内
_W_LOCATED = 0.8     # located_in: child 在 parent 附近
_W_ADJACENT = 0.5    # adjacent_to: 两点距离相近
_W_ROUTE = 0.3       # route: 路径两端保持中等距离
_W_PORTAL = 0.2      # portal: 弱约束,允许远离
_W_OVERLAP = 2.0     # 节点重叠硬罚
_W_BOUND = 0.5       # 越界软罚
_W_SPREAD = 0.1      # 最小间距软罚

# 求解参数
_CANVAS_W = 1000.0
_CANVAS_H = 800.0
_MARGIN = 60.0
_NODE_RADIUS = 40.0      # 默认节点半径（重叠罚用）
_LEARNING_RATE = 0.05
_ITERATIONS = 400
_RESTARTS = 4            # 多起点重启次数
_SEED = 42


def _constraint_weight(relation_type: str) -> float:
    """关系类型 → 能量权重。"""
    rt = (relation_type or "").lower()
    if rt == "contains":
        return _W_CONTAIN
    if rt == "located_in":
        return _W_LOCATED
    if rt == "adjacent_to":
        return _W_ADJACENT
    if rt == "route":
        return _W_ROUTE
    if rt == "portal":
        return _W_PORTAL
    return 0.0


def _energy_and_grad(
    pos: np.ndarray,
    constraints: List[Dict[str, Any]],
    idx_of: Dict[str, int],
    n: int,
) -> Tuple[float, np.ndarray]:
    """计算能量与对位置的梯度（简化版,无 scipy）。

    pos: (n, 2) ndarray, 节点坐标。
    constraints: [{source, target, relation_type, ...}]
    idx_of: name → 行号映射。
    返回 (energy, grad)。
    """
    grad = np.zeros_like(pos)
    energy = 0.0

    # 1. 约束能量
    for c in constraints:
        a = idx_of.get(c.get("source"))
        b = idx_of.get(c.get("target"))
        rt = c.get("relation_type") or c.get("predicate") or ""
        w = _constraint_weight(rt)
        if a is None or b is None or w == 0.0:
            continue
        pa, pb = pos[a], pos[b]
        diff = pa - pb  # a 相对 b
        dist = float(np.linalg.norm(diff))
        if dist < 1e-6:
            dist = 1e-6
            diff = np.array([1e-6, 0.0])
        unit = diff / dist

        if rt == "contains":
            # 希望子节点 b 在父节点 a 附近（距离 < _NODE_RADIUS*2）
            target_d = _NODE_RADIUS * 2.0
            e = w * max(0.0, dist - target_d) ** 2
            dEd_d = 2.0 * w * max(0.0, dist - target_d)
            grad[a] += dEd_d * unit
            grad[b] -= dEd_d * unit
        elif rt == "located_in":
            target_d = _NODE_RADIUS * 3.0
            e = w * max(0.0, dist - target_d) ** 2
            dEd_d = 2.0 * w * max(0.0, dist - target_d)
            grad[a] += dEd_d * unit
            grad[b] -= dEd_d * unit
        elif rt == "adjacent_to":
            target_d = _NODE_RADIUS * 2.5
            e = w * (dist - target_d) ** 2
            dEd_d = 2.0 * w * (dist - target_d)
            grad[a] += dEd_d * unit
            grad[b] -= dEd_d * unit
        elif rt == "route":
            target_d = _NODE_RADIUS * 4.0
            e = w * (dist - target_d) ** 2
            dEd_d = 2.0 * w * (dist - target_d)
            grad[a] += dEd_d * unit
            grad[b] -= dEd_d * unit
        elif rt == "portal":
            # portal 允许远距离,仅当距离极端远才微弱约束
            target_d = _CANVAS_W * 0.6
            e = w * max(0.0, dist - target_d) ** 2
            dEd_d = 2.0 * w * max(0.0, dist - target_d)
            grad[a] += dEd_d * unit
            grad[b] -= dEd_d * unit
        energy += e

    # 2. 节点重叠罚（O(N^2),n 通常 < 200 可接受）
    for i in range(n):
        for j in range(i + 1, n):
            diff = pos[i] - pos[j]
            dist = float(np.linalg.norm(diff))
            if dist < 1e-6:
                dist = 1e-6
                diff = np.array([1e-6, 0.0])
            min_d = _NODE_RADIUS * 2.0
            if dist < min_d:
                overlap = min_d - dist
                energy += _W_OVERLAP * overlap ** 2
                dEd_d = -2.0 * _W_OVERLAP * overlap
                unit = diff / dist
                grad[i] -= dEd_d * unit    # 推开 i
                grad[j] += dEd_d * unit     # 推开 j

    # 3. 画布边界罚
    for i in range(n):
        x, y = pos[i]
        if x < _MARGIN:
            energy += _W_BOUND * (_MARGIN - x) ** 2
            grad[i, 0] += 2.0 * _W_BOUND * (x - _MARGIN)
        if x > _CANVAS_W - _MARGIN:
            energy += _W_BOUND * (x - (_CANVAS_W - _MARGIN)) ** 2
            grad[i, 0] += 2.0 * _W_BOUND * (x - (_CANVAS_W - _MARGIN))
        if y < _MARGIN:
            energy += _W_BOUND * (_MARGIN - y) ** 2
            grad[i, 1] += 2.0 * _W_BOUND * (y - _MARGIN)
        if y > _CANVAS_H - _MARGIN:
            energy += _W_BOUND * (y - (_CANVAS_H - _MARGIN)) ** 2
            grad[i, 1] += 2.0 * _W_BOUND * (y - (_CANVAS_H - _MARGIN))

    # 4. 最小间距软罚（鼓励整体 spread,避免堆挤中心）
    if _W_SPREAD > 0:
        spread_target = _NODE_RADIUS * 3.0
        for i in range(n):
            for j in range(i + 1, n):
                diff = pos[i] - pos[j]
                dist = float(np.linalg.norm(diff))
                if dist < 1e-6:
                    continue
                if dist < spread_target:
                    gap = spread_target - dist
                    energy += _W_SPREAD * gap ** 2
                    unit = diff / dist
                    grad[i] += 2.0 * _W_SPREAD * gap * unit
                    grad[j] -= 2.0 * _W_SPREAD * gap * unit

    return energy, grad


def solve_layout(
    locations: List[Dict[str, Any]],
    constraints: List[Dict[str, Any]],
    pinned: Optional[Dict[str, Tuple[float, float]]] = None,
    iterations: int = _ITERATIONS,
    restarts: int = _RESTARTS,
    learning_rate: float = _LEARNING_RATE,
    seed: int = _SEED,
) -> Dict[str, Tuple[float, float]]:
    """求解空间约束布局。

    Args:
        locations: [{"name": "长安城", "type": "city", ...}, ...]（name 唯一）
        constraints: [{"source": "长安城", "target": "大唐", "relation_type": "located_in"}, ...]
        pinned: {"长安城": (x, y)} 固定坐标的节点（用户已拖拽过的）
        iterations: 梯度下降步数
        restarts: 多起点重启次数,取能量最低的解
        learning_rate: 学习率
        seed: 随机种子

    Returns:
        {"长安城": (x, y), ...} 全部 location 的坐标。
        pinned 节点保持固定;其余取能量最低的解。
    """
    rng = random.Random(seed)
    np_rng = np.random.default_rng(seed)

    if not locations:
        return {}

    names = [loc["name"] for loc in locations if loc.get("name")]
    # 去重（保险,同名应已合并）
    seen = set()
    uniq_names: List[str] = []
    for nm in names:
        if nm not in seen:
            seen.add(nm)
            uniq_names.append(nm)
    idx_of = {nm: i for i, nm in enumerate(uniq_names)}
    n = len(uniq_names)
    if n == 0:
        return {}

    pinned = pinned or {}
    best_energy = float("inf")
    best_pos: Optional[np.ndarray] = None

    for restart in range(max(1, restarts)):
        # 初始化:黄金角螺旋作为第 0 行种子（与梨现有默认布局同源,让重启
        # 至少有一种合理分布）+ 随机模式扫描其他起点
        pos = np.zeros((n, 2), dtype=float)
        if restart == 0:
            # 黄金角种子
            golden = math.pi * (3.0 - math.sqrt(5.0))
            cx, cy = _CANVAS_W / 2.0, _CANVAS_H / 2.0
            rr = max(120.0, math.sqrt(n) * 60.0)
            for i in range(n):
                ang = i * golden
                r = rr * math.sqrt((i + 0.5) / n)
                pos[i] = [cx + r * math.cos(ang), cy + r * math.sin(ang)]
        else:
            # 随机起点,集中在画布中部偏内
            pos[:, 0] = np_rng.uniform(_MARGIN, _CANVAS_W - _MARGIN, n)
            pos[:, 1] = np_rng.uniform(_MARGIN, _CANVAS_H - _MARGIN, n)

        # 应用 pinned
        for nm, (x, y) in pinned.items():
            i = idx_of.get(nm)
            if i is not None:
                pos[i] = [float(x), float(y)]

        # 梯度下降
        lr = learning_rate
        for _it in range(max(1, iterations)):
            e, g = _energy_and_grad(pos, constraints, idx_of, n)
            # pinned 节点梯度置零（保持固定）
            for nm in pinned:
                i = idx_of.get(nm)
                if i is not None:
                    g[i] = 0.0
            # 自适应学习率:梯度范数过大时缩小,避免爆炸
            gnorm = float(np.linalg.norm(g))
            if gnorm > 1e3:
                g = g / (gnorm / 1e3)
                gnorm = 1e3
            pos -= lr * g
            # 简单衰减（模拟退火风格）: 每 100 步减半
            if (_it + 1) % 100 == 0:
                lr *= 0.5
        # 最终能量
        final_e, _ = _energy_and_grad(pos, constraints, idx_of, n)
        if final_e < best_energy:
            best_energy = final_e
            best_pos = pos.copy()
        logger.debug(
            f"[constraint_solver] restart={restart} energy={final_e:.4f} best={best_energy:.4f}"
        )

    if best_pos is None:
        # 兜底:黄金角
        best_pos = np.zeros((n, 2), dtype=float)
        golden = math.pi * (3.0 - math.sqrt(5.0))
        cx, cy = _CANVAS_W / 2.0, _CANVAS_H / 2.0
        rr = max(120.0, math.sqrt(n) * 60.0)
        for i in range(n):
            ang = i * golden
            r = rr * math.sqrt((i + 0.5) / n)
            best_pos[i] = [cx + r * math.cos(ang), cy + r * math.sin(ang)]

    logger.info(f"[constraint_solver] solved n={n} energy={best_energy:.4f}")
    return {uniq_names[i]: (float(best_pos[i, 0]), float(best_pos[i, 1])) for i in range(n)}
