/**
 * CharacterGraph3D.tsx -> 2D 人物关系图（简洁版）
 *
 * 干净 2D（无 3D）：圆头像首字淡色底 + 名字，浅色浅底、深色深底跟随软件主题，不做深空星云发光。
 * 线治乱：只画中心边（默认全画，图例点选增减类别），邻居之间的线永不画。
 * 王者式同心圆：中心大圆=当前中心人物，内圈=与中心有关系的人，外圈灰白小圆=其余人物；
 * 只画中心到邻居的线（关系词胶囊在线中点），点人换中心，点线/底部双选看两人故事链，章节滑杆按首次出现截断；
 * 搜索定位=换中心。点人档案、拖拽缩放、花名册、重置布局保留。
 * 兼容新格式 {nodes, links} 与旧格式 {entities, relationships}。
 */

import { pinyinFilterOption } from '@/utils/pinyinSearch';
import React, { useEffect, useState, useMemo, useCallback, useRef } from 'react';
import { Button, Select, Tooltip, Tag, Typography, Space, Card, Spin, Table, Input, Modal, Checkbox, Progress, Dropdown, Slider, message } from 'antd';
import {
  AimOutlined,
  SyncOutlined,
  SearchOutlined,
  FullscreenOutlined,
  FullscreenExitOutlined,
  CloseOutlined,
  UserOutlined,
  EditOutlined,
  NodeIndexOutlined,
  UndoOutlined,
  PlusOutlined,
  DeleteOutlined,
  RobotOutlined,
  EllipsisOutlined,
  EyeOutlined,
  EyeInvisibleOutlined,
  CheckOutlined,
} from '@ant-design/icons';
import { characterGraph3DApi, type CharacterGraph3DData } from '@/api/creative';
import { novelApi } from '@/api/novel';
import { fetchModelQueue, formatQueueAhead } from '@/api/modelQueue';
import { zhErr } from '@/api/client';
import { dsStatic } from '@/design-system/tokens/static';
import { DS_Z } from '@/design-system/tokens/layers';
import CharacterGraph3DSphere from './components/CharacterGraph3DSphere';

const { Text, Paragraph } = Typography;

export interface CharacterGraph3DProps {
  /** 外部传入图谱数据，未传则根据 novelId 自动加载 */
  data?: CharacterGraph3DData;
  novelId?: string | number;
  theme?: any;
  isDark?: boolean;
  /** 点击角色节点回调 */
  onSelectNode?: (node: any) => void;
  /** 以此角色成文/创作联动 */
  onWriteWithCharacter?: (characterName: string) => void;
  /** 外部定位信号（批5 完整度「无关系人物」去修）：按人物名定位，seq 递增重触发 */
  focusCharacter?: { name: string; seq: number } | null;
}

// 关系分类上色：敌对红 / 盟友蓝 / 亲属绿 / 其他灰，其余类别用同系淡色退后；图例即筛选
export const RELATION_CATEGORIES: Array<{ key: string; label: string; color: string }> = [
  { key: 'family', label: '亲情', color: dsStatic['success-500'] },
  { key: 'intimate', label: '爱情', color: dsStatic['warning-500'] },
  { key: 'mentor', label: '师徒', color: dsStatic['brand-500'] },
  { key: 'hostile', label: '敌对', color: dsStatic['error-500'] },
  { key: 'ally', label: '同盟', color: dsStatic['info-500'] },
  { key: 'hierarchical', label: '上下级', color: dsStatic['neutral-400'] },
  { key: 'social', label: '友情', color: dsStatic['success-bright'] },
  { key: 'other', label: '其他', color: dsStatic['neutral-300'] },
];

/** 重要关系：默认只画这三类，其余（师徒/上下级/友情/爱情/其他）默认不画，
 *  悬停/点选某人时才显示他的全部关系，图例可增减类别 */
export const IMPORTANT_RELATION_CATEGORIES = ['hostile', 'ally', 'family'] as const;
export function isImportantRelation(link: any): boolean {
  return (IMPORTANT_RELATION_CATEGORIES as readonly string[]).includes(link?.category);
}
const RELATION_CATEGORY_COLORS: Record<string, string> = Object.fromEntries(
  RELATION_CATEGORIES.map((c) => [c.key, c.color]),
);
export const RELATION_TYPE_OPTIONS = [
  '父亲', '母亲', '兄妹', '夫妻', '恋人', '道侣', '师父', '徒弟',
  '宿敌', '仇人', '盟友', '同盟', '上司', '下属', '主仆', '朋友', '同门', '关联',
];
export type GraphDensity = 'auto' | 'core' | 'layer1' | 'layer2' | 'all';


/** 「马修（第二次提及）」→「马修」：抽取重复提及不是两个人 */
export function canonicalCharacterName(name: string): string {
  return String(name || '').replace(/[（(]\s*第?[一二三四五六七八九十\d]*次提及\s*[）)]\s*$/, '').trim();
}

/** 待命名占位（孵化模板残留）不是真人物，不算核心、不进概览 */
export function isPlaceholderCharacter(name: string): boolean {
  return /待命名|未命名(主角|对手|配角|反派|角色)?$|^（待|^(主角|反派|配角)$/.test(String(name || '').trim());
}

/** 节点去重合并：同名（含重复提及后缀）并成一个，关系改指合并后节点，
 *  自环与重复关系去掉。返回合并掉的个数供界面明示。 */
export function dedupeGraph(nodes: any[], links: any[]) {
  const byName = new Map<string, any>();
  const remap = new Map<string, string>();
  let merged = 0;
  for (const n of nodes) {
    const name = canonicalCharacterName(n.name) || n.name;
    const keep = byName.get(name);
    if (keep) {
      merged += 1;
      remap.set(n.id, keep.id);
      if (!keep.description && n.description) keep.description = n.description;
      continue;
    }
    const node = { ...n, name };
    byName.set(name, node);
    remap.set(n.id, node.id);
  }
  const seen = new Set<string>();
  const outLinks: any[] = [];
  for (const l of links) {
    const source = remap.get(l.source) || l.source;
    const target = remap.get(l.target) || l.target;
    if (source === target) continue;
    const key = [source, target].sort().join('|') + '|' + (l.relation || '');
    if (seen.has(key)) continue;
    seen.add(key);
    outLinks.push({ ...l, source, target });
  }
  return { nodes: [...byName.values()], links: outLinks, merged };
}

/** 核心人物：主角/反派必入 + 按关系度数取前 N（人数越多取得越多，但封顶防挤） */
export function coreNodeIds(nodes: any[], links: any[]): Set<string> {
  const degree = new Map<string, number>();
  for (const l of links) {
    degree.set(l.source, (degree.get(l.source) || 0) + 1);
    degree.set(l.target, (degree.get(l.target) || 0) + 1);
  }
  // 核心只留真枢纽（主角/反派 + 度数前几名），封顶 7 人：一跳展开才不会把全书都拉进来
  const cap = Math.min(7, nodes.length);
  const sorted = [...nodes].sort(
    (a, b) => (degree.get(b.id) || 0) - (degree.get(a.id) || 0),
  );
  const core = new Set<string>();
  for (const n of nodes) {
    if (!isPlaceholderCharacter(n.name) && (n.role === '主角' || n.role === '反派' || n.is_main || n.is_protagonist)) core.add(n.id);
  }
  for (const n of sorted) {
    if (core.size >= cap) break;
    if (isPlaceholderCharacter(n.name)) continue;
    core.add(n.id);
  }
  return core;
}

/** 自适应密度：人少（<=12）全看，人多默认只画核心人物，展开分批 */
export function effectiveDensity(density: GraphDensity, total: number): Exclude<GraphDensity, 'auto'> {
  if (density !== 'auto') return density;
  return total <= 12 ? 'all' : 'core';
}

/** 默认画的核心人物：主角/反派 + 他们的重要关系一跳，不够 8 人时按
 *  核心配角 > 重要关系度数 > 总度数补齐到约 10 人，封顶 12 人 */
export function coreGraphNodeIds(nodes: any[], links: any[]): Set<string> {
  const real = nodes.filter((n) => !isPlaceholderCharacter(n.name));
  if (real.length <= 12) return new Set(real.map((n) => n.id));
  const degree = new Map<string, number>();
  const importantDegree = new Map<string, number>();
  for (const l of links) {
    degree.set(l.source, (degree.get(l.source) || 0) + 1);
    degree.set(l.target, (degree.get(l.target) || 0) + 1);
    if (isImportantRelation(l)) {
      importantDegree.set(l.source, (importantDegree.get(l.source) || 0) + 1);
      importantDegree.set(l.target, (importantDegree.get(l.target) || 0) + 1);
    }
  }
  const { hero, opponent } = findCorePair(real, links);
  const core = new Set<string>();
  for (const anchor of [hero, opponent]) if (anchor) core.add(anchor.id);
  for (const l of links) {
    if (!isImportantRelation(l)) continue;
    if (hero && (l.source === hero.id || l.target === hero.id)) {
      core.add(l.source); core.add(l.target);
    }
    if (opponent && (l.source === opponent.id || l.target === opponent.id)) {
      core.add(l.source); core.add(l.target);
    }
  }
  const target = Math.min(12, Math.max(10, core.size));
  const fill = real
    .filter((n) => !core.has(n.id))
    .sort((a, b) =>
      Number(b.role === '核心配角') - Number(a.role === '核心配角') ||
      (importantDegree.get(b.id) || 0) - (importantDegree.get(a.id) || 0) ||
      (degree.get(b.id) || 0) - (degree.get(a.id) || 0) ||
      String(a.name).localeCompare(String(b.name), 'zh'));
  for (const n of fill) {
    if (core.size >= target) break;
    core.add(n.id);
  }
  return new Set([...core].slice(0, 12));
}

/** 按密度算可见节点：core=核心人物，layer1/2=核心（或选中人物）向外展开 1/2 层 */
export function visibleNodeIdsForDensity(
  nodes: any[], links: any[], density: GraphDensity, focusId?: string | null,
): Set<string> {
  const eff = effectiveDensity(density, nodes.length);
  if (eff === 'all') return new Set(nodes.map((n) => n.id));
  if (eff === 'core' && !focusId) return coreGraphNodeIds(nodes, links);
  const layers = eff === 'core' ? 0 : eff === 'layer1' ? 1 : 2;
  const visible = new Set<string>(
    focusId && nodes.some((n) => n.id === focusId) ? [focusId] : coreGraphNodeIds(nodes, links),
  );
  let frontier = new Set(visible);
  for (let i = 0; i < layers; i += 1) {
    const next = new Set<string>();
    for (const l of links) {
      if (frontier.has(l.source) && !visible.has(l.target)) next.add(l.target);
      if (frontier.has(l.target) && !visible.has(l.source)) next.add(l.source);
    }
    next.forEach((id) => visible.add(id));
    frontier = next;
  }
  return visible;
}

/** 概览：核心人物（度数前三）+ 主要对立（敌对关系）+ 总数 */
export function graphOverview(nodes: any[], links: any[]) {
  const degree = new Map<string, number>();
  for (const l of links) {
    degree.set(l.source, (degree.get(l.source) || 0) + 1);
    degree.set(l.target, (degree.get(l.target) || 0) + 1);
  }
  const nameOf = (id: string) => nodes.find((n) => n.id === id)?.name || id;
  const core = [...nodes]
    .filter((n) => !isPlaceholderCharacter(n.name) && (degree.get(n.id) || 0) > 0)
    .sort((a, b) => (degree.get(b.id) || 0) - (degree.get(a.id) || 0))
    .slice(0, 3)
    .map((n) => ({ id: n.id, name: n.name, degree: degree.get(n.id) || 0 }));
  const hostile = links
    .filter((l) => l.category === 'hostile')
    .slice(0, 3)
    .map((l) => ({ source: l.source, target: l.target, sourceName: nameOf(l.source), targetName: nameOf(l.target), relation: l.relation }));
  return {
    totalNodes: nodes.filter((n) => !isPlaceholderCharacter(n.name)).length,
    placeholderCount: nodes.filter((n) => isPlaceholderCharacter(n.name)).length,
    totalLinks: links.length, core, hostile,
  };
}


/** 核心对立双方：主角（无主角取度数最高者）与主要对手（反派优先，其次与主角敌对的高度数者） */
export function findCorePair(nodes: any[], links: any[]): { hero: any | null; opponent: any | null } {
  const real = nodes.filter((n) => !isPlaceholderCharacter(n.name));
  if (real.length === 0) return { hero: null, opponent: null };
  const degree = new Map<string, number>();
  for (const l of links) {
    degree.set(l.source, (degree.get(l.source) || 0) + 1);
    degree.set(l.target, (degree.get(l.target) || 0) + 1);
  }
  const byDegree = (a: any, b: any) => (degree.get(b.id) || 0) - (degree.get(a.id) || 0);
  const isTemplateName = (n: any) => ['主角', '反派', '配角'].includes(n.name);
  const hero =
    real
      .filter((n) => n.role === '主角' || n.is_main || n.is_protagonist)
      .sort((a, b) => Number(isTemplateName(a)) - Number(isTemplateName(b)) || byDegree(a, b))[0] ||
    [...real].sort(byDegree)[0];
  const hostileToHero = new Set<string>();
  for (const l of links) {
    if (l.category !== 'hostile') continue;
    if (l.source === hero.id) hostileToHero.add(l.target);
    if (l.target === hero.id) hostileToHero.add(l.source);
  }
  const villains = real.filter((n) => n.id !== hero.id && n.role === '反派' && !isTemplateName(n));
  const opponent =
    villains.filter((n) => hostileToHero.has(n.id)).sort(byDegree)[0] ||
    villains.sort(byDegree)[0] ||
    real.filter((n) => hostileToHero.has(n.id)).sort(byDegree)[0] ||
    null;
  return { hero, opponent };
}

export interface LeafCluster {
  hubId: string;
  memberIds: string[];
}

/** 外围折叠：一群只连着同一个枢纽的叶子人物（如 20 个外门弟子）折成一个计数徽标，点开才展开。
 *  只折 >=4 人的组；核心人物与主角/反派永不折。 */
export function leafClusters(nodes: any[], links: any[]): LeafCluster[] {
  const degree = new Map<string, number>();
  const soleNeighbor = new Map<string, string>();
  for (const l of links) {
    degree.set(l.source, (degree.get(l.source) || 0) + 1);
    degree.set(l.target, (degree.get(l.target) || 0) + 1);
    soleNeighbor.set(l.source, l.target);
    soleNeighbor.set(l.target, l.source);
  }
  const core = coreNodeIds(nodes, links);
  const groups = new Map<string, string[]>();
  for (const n of nodes) {
    if (isPlaceholderCharacter(n.name) || core.has(n.id)) continue;
    if ((degree.get(n.id) || 0) !== 1) continue;
    const hub = soleNeighbor.get(n.id);
    if (!hub) continue;
    const list = groups.get(hub) || [];
    list.push(n.id);
    groups.set(hub, list);
  }
  return [...groups.entries()]
    .filter(([, members]) => members.length >= 4)
    .map(([hubId, memberIds]) => ({ hubId, memberIds }));
}


/**
 * 阵营分列布局（保留导出兼容；界面已改王者式同心圆 layoutEgoPositions，不再用此布局）。
 * 主角左、反派右、各自阵营靠向自己一方，中立居中，列内按邻居纵坐标重心重排减交叉。
 */
export function layoutCampPositions(
  nodes: any[],
  links: any[],
  scoring?: { nodes: any[]; links: any[] },
): Map<string, Point2D> {
  const positions = new Map<string, Point2D>();
  const real = nodes.filter((n) => !isPlaceholderCharacter(n.name));
  if (real.length === 0) return positions;
  const degree = new Map<string, number>();
  const adj = new Map<string, Array<{ other: string; w: number }>>();
  for (const n of real) adj.set(n.id, []);
  for (const l of links) {
    if (!adj.has(l.source) || !adj.has(l.target)) continue;
    degree.set(l.source, (degree.get(l.source) || 0) + 1);
    degree.set(l.target, (degree.get(l.target) || 0) + 1);
    // 重要关系权重高：列内排序优先让敌对/同盟/亲情线不交叉
    const w = isImportantRelation(l) ? 3 : 1;
    adj.get(l.source)!.push({ other: l.target, w });
    adj.get(l.target)!.push({ other: l.source, w });
  }
  const weight = (n: any) => (n._weight ?? degree.get(n.id) ?? 0);
  const sortByWeight = (a: any, b: any) =>
    weight(b) - weight(a) || String(a.name).localeCompare(String(b.name), 'zh');

  // 0 关系：整齐网格，别让孤点挤一团
  if (links.length === 0 || [...degree.values()].every((d) => d === 0)) {
    const cols = real.length === 1 ? 1 : Math.max(1, Math.ceil(Math.sqrt(real.length * 1.5)));
    const rows = Math.ceil(real.length / cols);
    const colGap = cols === 1 ? 0 : Math.min(180, 680 / (cols - 1));
    const rowGap = rows === 1 ? 0 : Math.min(150, 440 / (rows - 1));
    [...real].sort(sortByWeight).forEach((n, i) => {
      const col = i % cols;
      const row = Math.floor(i / cols);
      positions.set(n.id, {
        x: 450 + (col - (cols - 1) / 2) * colGap,
        y: 320 + (row - (rows - 1) / 2) * rowGap,
      });
    });
    return positions;
  }

  const { hero, opponent } = findCorePair(real, links);
  if (!hero) return positions;

  // 列（lane）排版：x 均匀铺开，列内 y 居中均布；再用邻居重心重排列内顺序减交叉。
  // 一组超过 5 人先整组排序、再按顺序切成多列，避免一列拉得太高、两边空着。
  const placeLanes = (groups: any[][]) => {
    const assignY = (lane: any[]) => {
      const m = lane.length;
      const spacing = m <= 1 ? 0 : Math.min(98, 496 / (m - 1));
      const top = 320 - (spacing * (m - 1)) / 2;
      lane.forEach((n, i) => {
        const cur = positions.get(n.id);
        positions.set(n.id, { x: cur?.x ?? 450, y: m === 1 ? 320 : top + i * spacing });
      });
    };
    const layout = (lanes: any[][]) => {
      const cols = lanes.filter((lane) => lane.length > 0);
      cols.forEach((lane, i) => {
        const x = cols.length === 1 ? 450 : 118 + (i * 664) / (cols.length - 1);
        lane.forEach((n) => positions.set(n.id, { x, y: positions.get(n.id)?.y ?? 320 }));
        assignY(lane);
      });
      for (let sweep = 0; sweep < 8; sweep += 1) {
        const order = sweep % 2 === 0 ? cols : [...cols].reverse();
        for (const lane of order) {
          if (lane.length <= 1) continue;
          const bary = (n: any) => {
            let sum = 0;
            let wSum = 0;
            for (const e of adj.get(n.id) || []) {
              const y = positions.get(e.other)?.y;
              if (typeof y === 'number') { sum += y * e.w; wSum += e.w; }
            }
            return wSum ? sum / wSum : positions.get(n.id)?.y ?? 320;
          };
          lane.sort((a, b) => bary(a) - bary(b) || sortByWeight(a, b));
          assignY(lane);
        }
      }
      return cols;
    };
    const sortedGroups = groups
      .filter((g) => g.length > 0)
      .map((g) => [...g].sort(sortByWeight));
    layout(sortedGroups);
    const lanes: any[][] = [];
    for (const group of sortedGroups) {
      if (group.length <= 5) { lanes.push(group); continue; }
      const laneCount = Math.ceil(group.length / 5);
      const per = Math.ceil(group.length / laneCount);
      for (let i = 0; i < group.length; i += per) lanes.push(group.slice(i, i + per));
    }
    layout(lanes);
    return positions;
  };

  if (!opponent) {
    // 没有反派：按离主角的层数分列（主角左，越远越右），到不了的放最后一列
    const dist = new Map<string, number>([[hero.id, 0]]);
    let frontier = [hero.id];
    while (frontier.length) {
      const next: string[] = [];
      for (const id of frontier) {
        for (const e of adj.get(id) || []) {
          if (!dist.has(e.other)) { dist.set(e.other, (dist.get(id) || 0) + 1); next.push(e.other); }
        }
      }
      frontier = next;
    }
    const maxDist = Math.max(1, ...[...dist.values()]);
    const byDepth = new Map<number, any[]>();
    for (const n of real) {
      const d = dist.get(n.id) ?? maxDist + 1;
      const list = byDepth.get(d) || [];
      list.push(n);
      byDepth.set(d, list);
    }
    const lanes: any[][] = [];
    [...byDepth.keys()].sort((a, b) => a - b).forEach((d) => {
      lanes.push(byDepth.get(d)!);
    });
    return placeLanes(lanes);
  }

  // 阵营归属打分：同势力/敌对谁是强信号，再沿关系传播——
  // 只跟反派有一条朋友线、家人弟子都在主角这边的人不会被一条线拽去反派侧。
  const scoreNodes = scoring
    ? scoring.nodes.filter((n) => !isPlaceholderCharacter(n.name))
    : real;
  const scoreAdj = new Map<string, Array<{ other: string; category: string }>>();
  for (const n of scoreNodes) scoreAdj.set(n.id, []);
  for (const l of scoring ? scoring.links : links) {
    if (!scoreAdj.has(l.source) || !scoreAdj.has(l.target)) continue;
    scoreAdj.get(l.source)!.push({ other: l.target, category: l.category });
    scoreAdj.get(l.target)!.push({ other: l.source, category: l.category });
  }
  const hostileTo = (id: string) =>
    new Set((scoreAdj.get(id) || []).filter((e) => e.category === 'hostile').map((e) => e.other));
  const hostileHero = hostileTo(hero.id);
  const hostileOpp = hostileTo(opponent.id);
  const seedScore = new Map<string, number>();
  for (const n of scoreNodes) {
    let score = 0;
    if (n.faction && hero.faction && n.faction === hero.faction && n.faction !== opponent.faction) score += 4;
    if (n.faction && opponent.faction && n.faction === opponent.faction && n.faction !== hero.faction) score -= 4;
    if (hostileHero.has(n.id)) score -= 6;
    if (hostileOpp.has(n.id)) score += 6;
    seedScore.set(n.id, score);
  }
  seedScore.set(hero.id, 10);
  seedScore.set(opponent.id, -10);
  let campScore = new Map(seedScore);
  for (let round = 0; round < 3; round += 1) {
    const next = new Map<string, number>();
    for (const n of scoreNodes) {
      if (n.id === hero.id) { next.set(n.id, 10); continue; }
      if (n.id === opponent.id) { next.set(n.id, -10); continue; }
      const edges = scoreAdj.get(n.id) || [];
      const catWeight = (c: string) =>
        c === 'family' || c === 'intimate' ? 2
        : c === 'mentor' || c === 'ally' ? 1.3
        : c === 'hostile' ? 1.5
        : c === 'hierarchical' ? 0.8
        : 0.6;
      const wSum = edges.reduce((sum, e) => sum + catWeight(e.category), 0);
      const propagated = wSum
        ? edges.reduce(
            (sum, e) =>
              sum + catWeight(e.category) * (e.category === 'hostile' ? -1 : 1) * (campScore.get(e.other) || 0),
            0,
          ) / wSum
        : 0;
      next.set(n.id, (seedScore.get(n.id) || 0) + propagated * 0.55);
    }
    campScore = next;
  }

  const heroCamp: any[] = [];
  const oppCamp: any[] = [];
  const mid: any[] = [];
  for (const n of real) {
    if (n.id === hero.id || n.id === opponent.id) continue;
    const score = n._cluster
      ? campScore.get(n._cluster.hubId) || 0
      : campScore.get(n.id) || 0;
    if (score > 0.6) heroCamp.push(n);
    else if (score < -0.6) oppCamp.push(n);
    else mid.push(n);
  }
  return placeLanes([[hero], heroCamp, mid, oppCamp, [opponent]]);
}

/** 王者式同心圆半径（椭圆，适配 900×640）：内圈随邻居数放大，外圈贴边 */
export function egoRingRadii(innerCount: number, outerCount: number) {
  const innerR = innerCount <= 6 ? 178 : innerCount <= 10 ? 200 : innerCount <= 16 ? 218 : 234;
  return {
    inner: { rx: innerR * 1.3, ry: innerR * 0.94 },
    outer: { rx: outerCount > 30 ? 398 : 404, ry: 268 },
  };
}

const EGO_CATEGORY_ORDER: Record<string, number> = {
  hostile: 0, family: 1, ally: 2, intimate: 3, mentor: 4, hierarchical: 5, social: 6, other: 7,
};

/** 中心人物的邻居 id（与中心有任意关系的人），按关系重要度+度数排序，确定性 */
export function egoNeighborIds(centerId: string, nodes: any[], links: any[]): string[] {
  const nodeIds = new Set(nodes.map((n) => n.id));
  const best = new Map<string, number>();
  const degree = new Map<string, number>();
  for (const l of links) {
    degree.set(l.source, (degree.get(l.source) || 0) + 1);
    degree.set(l.target, (degree.get(l.target) || 0) + 1);
    const other = l.source === centerId ? l.target : l.target === centerId ? l.source : null;
    if (!other || other === centerId || !nodeIds.has(other)) continue;
    const rank = EGO_CATEGORY_ORDER[l.category] ?? 7;
    if (!best.has(other) || rank < best.get(other)!) best.set(other, rank);
  }
  const nameOf = new Map(nodes.map((n) => [n.id, String(n.name)]));
  return [...best.keys()].sort((a, b) =>
    (best.get(a)! - best.get(b)!) ||
    ((degree.get(b) || 0) - (degree.get(a) || 0)) ||
    String(nameOf.get(a)).localeCompare(String(nameOf.get(b)), 'zh'));
}

/**
 * 王者式同心圆布局（确定性）：中心 (450,320) 大圆，邻居内圈椭圆均布，
 * 其余人物外圈椭圆均布（与内圈错半步角，不挡中心线）。人多时内/外圈各分双层错开防重叠。
 */
export function layoutEgoPositions(centerId: string, nodes: any[], links: any[]): Map<string, Point2D> {
  const positions = new Map<string, Point2D>();
  const real = nodes.filter((n) => !isPlaceholderCharacter(n.name));
  if (real.length === 0) return positions;
  const center = real.find((n) => n.id === centerId) || real[0];
  positions.set(center.id, { x: 450, y: 320 });
  const innerIds = egoNeighborIds(center.id, real, links);
  const innerSet = new Set(innerIds);
  const degree = new Map<string, number>();
  for (const l of links) {
    degree.set(l.source, (degree.get(l.source) || 0) + 1);
    degree.set(l.target, (degree.get(l.target) || 0) + 1);
  }
  const outer = real
    .filter((n) => n.id !== center.id && !innerSet.has(n.id))
    .sort((a, b) =>
      String(a.faction || '').localeCompare(String(b.faction || ''), 'zh') ||
      ((degree.get(b.id) || 0) - (degree.get(a.id) || 0)) ||
      String(a.name).localeCompare(String(b.name), 'zh'));
  const radii = egoRingRadii(innerIds.length, outer.length);
  const placeRing = (ids: string[], rx: number, ry: number, startAngle: number, twoLayers: boolean) => {
    ids.forEach((id, i) => {
      const angle = startAngle + (i / Math.max(1, ids.length)) * Math.PI * 2;
      const layer = twoLayers ? (i % 2 === 0 ? 0.84 : 1.06) : 1;
      positions.set(id, {
        x: 450 + Math.cos(angle) * rx * layer,
        y: 320 + Math.sin(angle) * ry * layer,
      });
    });
  };
  placeRing(innerIds, radii.inner.rx, radii.inner.ry, -Math.PI / 2, innerIds.length > 18);
  const outerStep = outer.length ? Math.PI / outer.length : 0;
  placeRing(outer.map((n) => n.id), radii.outer.rx, radii.outer.ry, -Math.PI / 2 + outerStep, outer.length > 30);
  return positions;
}

/** 章节号归一：数字 / {chapter_number|no|chapter} / "第3章" 都认，认不出返回 null */
export function chapterNoOf(value: any): number | null {
  if (typeof value === 'number' && Number.isFinite(value) && value > 0) return Math.floor(value);
  if (value && typeof value === 'object') {
    return chapterNoOf(value.chapter_number ?? value.no ?? value.chapter ?? value.chapter_no);
  }
  const m = /\d+/.exec(String(value ?? ''));
  return m ? Number(m[0]) : null;
}

/** 人物首次出现章（显式字段优先）：first_chapter / chapters[] 最小值；没有返回 null（不编造） */
export function explicitFirstChapter(node: any): number | null {
  const direct = chapterNoOf(node?.first_chapter ?? node?.firstChapter ?? node?.first_seen_chapter);
  if (direct) return direct;
  const list = node?.chapters ?? node?.appearance_chapters;
  if (Array.isArray(list) && list.length) {
    const nums = list.map(chapterNoOf).filter((v): v is number => v !== null);
    if (nums.length) return Math.min(...nums);
  }
  return null;
}

/** 抽取预览合并：多章结果同名合并、关系同对同类型去重，已在库的标 exists */
export function mergeExtractPreview(
  batches: Array<{ characters: any[]; relationships: any[] }>,
  existingNames: Set<string>,
  existingRelations: Set<string>,
) {
  const chars = new Map<string, any>();
  const rels = new Map<string, any>();
  for (const batch of batches) {
    for (const c of batch.characters || []) {
      const name = String(c.name || '').trim();
      if (!name || chars.has(name)) continue;
      chars.set(name, { ...c, name, exists: existingNames.has(name), checked: true });
    }
    for (const r of batch.relationships || []) {
      const key = [r.source, r.target].sort().join('|') + '|' + (r.relation_type || r.relation || '');
      if (rels.has(key)) continue;
      rels.set(key, { ...r, exists: existingRelations.has(key), checked: !existingRelations.has(key) });
    }
  }
  return { characters: [...chars.values()], relationships: [...rels.values()] };
}

function stripHtmlText(raw: string): string {
  return String(raw || '').replace(/<[^>]+>/g, '').replace(/&nbsp;/g, ' ').trim();
}

const FACTION_PALETTE = [
  dsStatic['success-500'],
  dsStatic['warning-500'],
  dsStatic['brand-500'],
  dsStatic['info-500'],
  dsStatic['success-bright'],
  dsStatic['warning-bright'],
  dsStatic['legacy-blue-6'],
  dsStatic['neutral-400'],
];

/** 两个令牌色按比例混合（头像渐变/光晕/画布底色都从令牌派生，不新增硬编码颜色） */
export function mixTokenColor(a: string, b: string, t: number): string {
  const parse = (hex: string) => {
    const m = /^#([0-9a-f]{6})$/i.exec(hex.trim());
    if (!m) return null;
    const v = parseInt(m[1], 16);
    return [(v >> 16) & 255, (v >> 8) & 255, v & 255];
  };
  const ca = parse(a);
  const cb = parse(b);
  if (!ca || !cb) return a;
  const k = Math.max(0, Math.min(1, t));
  const out = ca.map((v, i) => Math.round(v + (cb[i] - v) * k));
  return `#${out.map((v) => v.toString(16).padStart(2, '0')).join('')}`;
}

/** 名字哈希 → 稳定小扰动（同势力节点深浅略有差别、布局种子不随机跳） */
export function nameHash(name: string): number {
  let h = 0;
  const str = String(name || '');
  for (let i = 0; i < str.length; i += 1) h = (h * 31 + str.charCodeAt(i)) >>> 0;
  return h;
}

interface Point2D {
  x: number;
  y: number;
}

/** SVG viewBox 尺寸（与下方 <svg viewBox> 保持一致） */
export const CHARACTER_GRAPH_VIEWBOX = { width: 900, height: 640 } as const;

/** 节点拖拽判定阈值（client 像素）：小于此位移按点击选中处理，不产生 override */
export const NODE_DRAG_THRESHOLD_PX = 4;

/**
 * client 像素位移 → 图坐标位移。
 * svg 以 preserveAspectRatio="xMidYMid meet"（默认）把 900×640 viewBox 等比塞进元素盒，
 * 实际显示比例 sf = min(rectW/900, rectH/640)（含 letterbox 留白，位移换算与留白偏移无关）；
 * 图坐标再被内层 g 的 scale(transform.scale) 放大，故 graphDelta = clientDelta / (sf × scale)。
 * rect 无效（jsdom 未布局等）时 sf 回退 1。
 */
export function graphDeltaFromClientDelta(
  dx: number,
  dy: number,
  rect: { width: number; height: number } | null | undefined,
  scale: number,
): Point2D {
  const sf =
    rect && rect.width > 0 && rect.height > 0
      ? Math.min(rect.width / CHARACTER_GRAPH_VIEWBOX.width, rect.height / CHARACTER_GRAPH_VIEWBOX.height)
      : 1;
  const denom = sf * (scale > 0 ? scale : 1);
  return { x: dx / denom, y: dy / denom };
}

/** 拖拽落点钳制在画布安全区内（略宽于力导向布局的 [50,850]×[50,590]，防节点被拖丢） */
export function clampGraphPosition(pos: Point2D): Point2D {
  return {
    x: Math.max(30, Math.min(870, pos.x)),
    y: Math.max(30, Math.min(600, pos.y)),
  };
}

/**
 * 节点半径按关系度数（邻居数）缩放，枢纽人物自然更大。
 * sqrt 压缩避免高度数节点爆图：度数 0→13、1→17.5、4→22、9+→26 封顶；主角保底 20。
 */
export function nodeRadiusForDegree(degree: number, isMain = false): number {
  const r = 13 + Math.min(13, Math.sqrt(Math.max(0, degree)) * 4.5);
  return isMain ? Math.max(20, r) : r;
}

/**
 * 把节点居中到视口偏左位置（右侧详情卡占 280px，居中点左移避让）的变换。
 * viewBox 坐标 = translate + scale × 图坐标，令其等于目标点 (360, 320) 反解 translate；
 * scale 钳到 [1, 1.6]，保证定位后看得清又不至于贴脸。
 */
export function centerTransformForNode(
  pos: Point2D,
  currentScale: number,
): { scale: number; x: number; y: number } {
  const scale = Math.max(1, Math.min(1.6, currentScale || 1));
  return { scale, x: 360 - scale * pos.x, y: 320 - scale * pos.y };
}

export const CharacterGraph3D: React.FC<CharacterGraph3DProps> = ({
  data: propData,
  novelId,
  isDark: isDarkProp,
  onSelectNode,
  onWriteWithCharacter,
  focusCharacter,
}) => {
  const containerRef = useRef<HTMLDivElement>(null);
  const [loading, setLoading] = useState(false);
  const [rawGraphData, setRawGraphData] = useState<CharacterGraph3DData | null>(propData || null);
  const [activeFaction, setActiveFaction] = useState<string>('all');
  // 图例类别开关：王者式默认中心关系全画（只画中心边本就不乱），点图例增减类别
  const [visibleCategories, setVisibleCategories] = useState<Set<string>>(
    () => new Set<string>(RELATION_CATEGORIES.map((c) => c.key)),
  );
  const toggleCategory = useCallback((key: string) => {
    setVisibleCategories((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key); else next.add(key);
      return next;
    });
  }, []);
  const [searchValue, setSearchValue] = useState<string | undefined>(undefined);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  // 搜索/跳转定位的目标（带时间戳重触发脉冲高亮环）
  const [locatedNode, setLocatedNode] = useState<{ id: string; at: number } | null>(null);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [viewMode, setViewMode] = useState<'graph' | 'table'>('graph');
  // 主题同步：优先 isDark prop；没传时监听 <html data-theme> 兜底（浅色浅底、深色深底）
  const [domDark, setDomDark] = useState<boolean>(() =>
    typeof document !== 'undefined' &&
    (document.documentElement.getAttribute('data-theme') === 'dark' ||
      document.documentElement.classList.contains('dark')));
  useEffect(() => {
    if (typeof document === 'undefined' || typeof MutationObserver === 'undefined') return;
    const root = document.documentElement;
    const sync = () => setDomDark(
      root.getAttribute('data-theme') === 'dark' || root.classList.contains('dark'));
    sync();
    const obs = new MutationObserver(sync);
    obs.observe(root, { attributes: true, attributeFilter: ['data-theme', 'class'] });
    return () => obs.disconnect();
  }, []);
  const isDark = isDarkProp ?? domDark;
  const pal = isDark
    ? {
        bgTop: dsStatic['neutral-900'], bgBottom: dsStatic['neutral-850'],
        border: dsStatic['neutral-800'], textStrong: dsStatic['neutral-50'],
        text: dsStatic['neutral-200'], muted: dsStatic['neutral-300'],
        faint: dsStatic['neutral-600'], icon: dsStatic['neutral-300'],
        chipBg: dsStatic['neutral-800'], chipActiveBg: dsStatic['neutral-600'],
        dotOff: dsStatic['neutral-600'], bannerBg: dsStatic['neutral-850'],
        detailBg: dsStatic['neutral-850'], nodeBase: dsStatic['neutral-850'],
        clusterFill: dsStatic['neutral-800'], clusterStroke: dsStatic['neutral-600'],
        name: dsStatic['neutral-100'], labelStroke: dsStatic['neutral-900'],
        linkNeutral: dsStatic['neutral-600'],
      }
    : {
        bgTop: dsStatic['neutral-0'], bgBottom: dsStatic['neutral-50'],
        border: dsStatic['neutral-200'], textStrong: dsStatic['neutral-700'],
        text: dsStatic['neutral-700'], muted: dsStatic['neutral-400'],
        faint: dsStatic['neutral-300'], icon: dsStatic['neutral-500'],
        chipBg: dsStatic['neutral-150'], chipActiveBg: dsStatic['neutral-0'],
        dotOff: dsStatic['neutral-200'], bannerBg: dsStatic['neutral-0'],
        detailBg: dsStatic['neutral-0'], nodeBase: dsStatic['neutral-0'],
        clusterFill: dsStatic['neutral-100'], clusterStroke: dsStatic['neutral-300'],
        name: dsStatic['neutral-700'], labelStroke: dsStatic['neutral-0'],
        linkNeutral: dsStatic['neutral-300'],
      };
  // 王者式同心圆：当前中心人物（null=默认主角）/ 两人故事链 / 章节截断
  const [centerNodeId, setCenterNodeId] = useState<string | null>(null);
  const [renderDim, setRenderDim] = useState<'2d' | '3d'>('2d');
  const [sphereFocusReq, setSphereFocusReq] = useState<{ nodeId: string; seq: number } | null>(null);
  const [storyPair, setStoryPair] = useState<{ a: string; b: string } | null>(null);
  const [storyPickA, setStoryPickA] = useState<string | undefined>(undefined);
  const [storyPickB, setStoryPickB] = useState<string | undefined>(undefined);
  const [chapterCutoff, setChapterCutoff] = useState<number | null>(null);
  const [chapterMeta, setChapterMeta] = useState<Array<{ id: string; no: number; title: string }>>([]);
  // 按正文推断的出场章节（人物 id -> 章号[]），懒扫描：拖滑杆/看故事时才扫，不拖慢打开图谱
  const [appearance, setAppearance] = useState<Map<string, number[]>>(new Map());
  const [scanState, setScanState] = useState<'idle' | 'loading' | 'done' | 'error'>('idle');
  const scanRef = useRef<string>('');
  // 窄面板（右栏约 400px）工具栏收紧：藏计数、缩搜索/密度、AI 按钮缩字，不许切掉右边
  const [containerWidth, setContainerWidth] = useState(900);
  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver((entries) => {
      const w = entries[0]?.contentRect.width;
      if (w) setContainerWidth(w);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, [isFullscreen]);
  const compact = containerWidth < 640;
  const [hoverNodeId, setHoverNodeId] = useState<string | null>(null);
  const [hideLinks, setHideLinks] = useState(false);
  const [busy, setBusy] = useState(false);
  const [editingNode, setEditingNode] = useState(false);
  const [editForm, setEditForm] = useState({ name: '', description: '', faction: '', role: '配角' });
  const [addPersonOpen, setAddPersonOpen] = useState(false);
  const [addPersonForm, setAddPersonForm] = useState({ name: '', description: '', faction: '', role: '配角' });
  const [addRelationOpen, setAddRelationOpen] = useState(false);
  const [addRelationForm, setAddRelationForm] = useState({ source: '', target: '', relation_type: '朋友' });
  const [extractOpen, setExtractOpen] = useState(false);
  const [extractChapters, setExtractChapters] = useState<Array<{ id: string; no: number; title: string }>>([]);
  const [extractState, setExtractState] = useState<{ done: number; total: number; elapsed: number; queueNote: string } | null>(null);
  const [extractPreview, setExtractPreview] = useState<{ characters: any[]; relationships: any[] } | null>(null);
  const extractCancelRef = useRef(false);
  const extractAbortRef = useRef<AbortController | null>(null);

  // SVG 缩放与平移变换（x/y 为 viewBox 单位，见 graphDeltaFromClientDelta 换算）
  const [transform, setTransform] = useState<{ scale: number; x: number; y: number }>({
    scale: 1,
    x: 0,
    y: 0,
  });
  const svgRef = useRef<SVGSVGElement>(null);
  // 帧率（2026-12-23）：平移/拖节点期间不走 setState 全量重渲染，
  // mousemove 只记坐标、rAF 直写 SVG transform，松手才提交 state。
  const viewportRef = useRef<SVGGElement>(null);
  const nodeElsRef = useRef(new Map<string, SVGGElement>());
  const linkElsRef = useRef(new Map<number, SVGGElement>());
  const transformRef = useRef(transform);
  useEffect(() => { transformRef.current = transform; }, [transform]);
  const dragRafRef = useRef<number | null>(null);
  const wheelCommitRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const isPanningRef = useRef(false);
  const panStartRef = useRef<{ clientX: number; clientY: number; x: number; y: number }>({
    clientX: 0,
    clientY: 0,
    x: 0,
    y: 0,
  });

  // 节点手动拖拽 override 位置（图坐标）；力导向布局只算基线，override 覆盖之，连线随有效位置走
  const [positionOverrides, setPositionOverrides] = useState<Record<string, Point2D>>({});
  const [draggingNodeId, setDraggingNodeId] = useState<string | null>(null);
  const nodeDragRef = useRef<{
    id: string;
    startClientX: number;
    startClientY: number;
    startPos: Point2D;
    lastPos: Point2D;
    moved: boolean;
  } | null>(null);
  // 拖拽结束后的那次 click 必须吞掉，否则拖完顺手把选中态切换掉
  const suppressNodeClickRef = useRef<string | null>(null);

  // 换一本书（novelId 变）时旧 override 按 id 撞名会串到新图，清掉
  useEffect(() => {
    // 已空时返回原引用让 React bail out，避免挂载即多渲染一遍（500 节点时代价明显）
    setPositionOverrides((prev) => (Object.keys(prev).length === 0 ? prev : {}));
  }, [novelId]);

  // 1. 数据加载与同步
  const loadData = useCallback(async () => {
    if (propData) {
      setRawGraphData(propData);
      return;
    }
    if (!novelId) return;

    setLoading(true);
    try {
      const res = await characterGraph3DApi.getGraph(novelId);
      if (res && (res as any).code === 0 && (res as any).data) {
        setRawGraphData((res as any).data);
      } else if (res && typeof res === 'object') {
        setRawGraphData(res as any);
      }
    } catch {
      // 容错降级
    } finally {
      setLoading(false);
    }
  }, [novelId, propData]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  // 章节清单（滑杆上限/故事链章名）；只有清单不读正文，正文扫描按需触发
  useEffect(() => {
    setChapterMeta([]);
    setChapterCutoff(null);
    setAppearance(new Map());
    setScanState('idle');
    scanRef.current = '';
    if (!novelId) return;
    let cancelled = false;
    Promise.resolve(novelApi.listChapters(String(novelId))).then((res: any) => {
      if (cancelled) return;
      const list: any[] = Array.isArray(res?.data?.chapters) ? res.data.chapters
        : Array.isArray(res?.data) ? res.data : Array.isArray(res) ? res : [];
      setChapterMeta(list.map((c: any, i: number) => ({
        id: String(c.id), no: Number(c.chapter_number || c.chapterNo || i + 1), title: c.title || '',
      })).sort((a, b) => a.no - b.no));
    }).catch(() => undefined);
    return () => { cancelled = true; };
  }, [novelId]);

  // 2. 规则 E 深度规范化：兼容 {nodes, links} 与旧格式 {entities, relationships}
  const { normalizedNodes, normalizedLinks, mergedDuplicates, factionsList, neighborMap, nodeMap } = useMemo(() => {
    const raw: any = rawGraphData || {};
    const nodes: any[] = [];
    const links: any[] = [];
    const factions = new Set<string>();
    const neighbors = new Map<string, Set<string>>();
    const map = new Map<string, any>();

    // 格式一：新格式 { nodes, links }
    if (Array.isArray(raw.nodes) && raw.nodes.length > 0) {
      for (const n of raw.nodes) {
        const id = String(n.id || n.name);
        const faction = n.faction || n.org || '主角团/关联';
        factions.add(faction);
        const nodeObj = {
          ...n,
          id,
          name: n.name || id,
          faction,
          role: n.role || (n.is_main ? '主角' : '配角'),
          description: n.description || n.summary || '',
        };
        nodes.push(nodeObj);
        map.set(id, nodeObj);
        neighbors.set(id, new Set());
      }
      for (const l of raw.links || []) {
        const src = typeof l.source === 'object' ? String(l.source.id || l.source.name) : String(l.source);
        const tgt = typeof l.target === 'object' ? String(l.target.id || l.target.name) : String(l.target);
        if (src && tgt && src !== tgt) {
          links.push({
            ...l,
            source: src,
            target: tgt,
            category: l.category || 'other',
            relation: l.relation || l.label || '关联',
          });
          neighbors.get(src)?.add(tgt);
          neighbors.get(tgt)?.add(src);
        }
      }
    }
    // 格式二：旧格式 { entities, relationships }（规则 E 严格兼容）
    else if (Array.isArray(raw.entities) && raw.entities.length > 0) {
      for (const e of raw.entities) {
        const id = String(e.name || e.id);
        const faction = e.faction || e.org || '主要角色';
        factions.add(faction);
        const nodeObj = {
          ...e,
          id,
          name: e.name || id,
          faction,
          role: e.role || (e.is_protagonist ? '主角' : '配角'),
          description: e.description || e.personality || '',
        };
        nodes.push(nodeObj);
        map.set(id, nodeObj);
        neighbors.set(id, new Set());
      }
      for (const r of raw.relationships || []) {
        const src = typeof r.source === 'object' ? String(r.source.id || r.source.name) : String(r.source);
        const tgt = typeof r.target === 'object' ? String(r.target.id || r.target.name) : String(r.target);
        if (src && tgt && src !== tgt) {
          links.push({
            ...r,
            source: src,
            target: tgt,
            category: r.type || 'other',
            relation: r.relation || r.name || '认识',
          });
          neighbors.get(src)?.add(tgt);
          neighbors.get(tgt)?.add(src);
        }
      }
    }

    const deduped = dedupeGraph(nodes, links);
    const dedupedNeighbors = new Map<string, Set<string>>();
    const dedupedMap = new Map<string, any>();
    for (const n of deduped.nodes) {
      dedupedMap.set(n.id, n);
      dedupedNeighbors.set(n.id, new Set());
    }
    for (const l of deduped.links) {
      dedupedNeighbors.get(l.source)?.add(l.target);
      dedupedNeighbors.get(l.target)?.add(l.source);
    }
    return {
      normalizedNodes: deduped.nodes,
      normalizedLinks: deduped.links,
      mergedDuplicates: deduped.merged,
      factionsList: Array.from(factions),
      neighborMap: dedupedNeighbors,
      nodeMap: dedupedMap,
    };
  }, [rawGraphData]);

  // 势力色阶映射：主角一方固定沉稳蓝、对手一方固定克制红，其余势力依次取淡色板
  const factionColorMap = useMemo(() => {
    const map: Record<string, string> = {};
    const pair = findCorePair(normalizedNodes, normalizedLinks);
    let idx = 0;
    factionsList.forEach((f) => {
      if (pair.hero?.faction && f === pair.hero.faction) map[f] = dsStatic['info-500'];
      else if (pair.opponent?.faction && f === pair.opponent.faction) map[f] = dsStatic['error-500'];
      else map[f] = FACTION_PALETTE[idx++ % FACTION_PALETTE.length];
    });
    return map;
  }, [factionsList, normalizedNodes, normalizedLinks]);

  // 首次出现章：显式字段 > 正文扫描推断 > 关系共同章节最小值；都没有=null（不编造、不截断）
  const firstChapterOf = useCallback((node: any): number | null => {
    const explicit = explicitFirstChapter(node);
    if (explicit) return explicit;
    const scanned = appearance.get(node.id);
    if (scanned && scanned.length) return Math.min(...scanned);
    let best: number | null = null;
    for (const l of normalizedLinks) {
      if (l.source !== node.id && l.target !== node.id) continue;
      if (Array.isArray(l.chapters)) {
        for (const c of l.chapters) {
          const no = chapterNoOf(c);
          if (no && (best === null || no < best)) best = no;
        }
      }
    }
    return best;
  }, [appearance, normalizedLinks]);

  // 过滤：势力筛选 + 章节截断（只显示该章之前已出现的人；无章节记录的人不截断，口径在滑杆旁明示）
  const filteredNodes = useMemo(() => {
    return normalizedNodes.filter((node) => {
      if (isPlaceholderCharacter(node.name)) return false;
      if (activeFaction !== 'all' && node.faction !== activeFaction) return false;
      if (chapterCutoff !== null) {
        const first = firstChapterOf(node);
        if (first !== null && first > chapterCutoff) return false;
      }
      return true;
    });
  }, [normalizedNodes, activeFaction, chapterCutoff, firstChapterOf]);
  const overview = useMemo(
    () => graphOverview(normalizedNodes, normalizedLinks),
    [normalizedNodes, normalizedLinks],
  );
  const categoryCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const l of normalizedLinks) counts[l.category] = (counts[l.category] || 0) + 1;
    return counts;
  }, [normalizedLinks]);

  const filteredNodeIds = useMemo(() => new Set(filteredNodes.map((n) => n.id)), [filteredNodes]);

  const filteredLinks = useMemo(
    () => normalizedLinks.filter(
      (l) => filteredNodeIds.has(l.source) && filteredNodeIds.has(l.target),
    ),
    [normalizedLinks, filteredNodeIds],
  );

  // 核心对立双方（概览一句话 + 阵营布局共用）
  const corePair = useMemo(
    () => findCorePair(normalizedNodes, normalizedLinks),
    [normalizedNodes, normalizedLinks],
  );
  // 同心圆中心：用户点选/搜索的中心优先；被筛选/截断挡住时回退主角，再回退图上第一人
  const centerId = useMemo(() => {
    const ids = new Set(filteredNodes.map((n) => n.id));
    if (centerNodeId && ids.has(centerNodeId)) return centerNodeId;
    if (corePair.hero && ids.has(corePair.hero.id)) return corePair.hero.id;
    return filteredNodes[0]?.id || null;
  }, [centerNodeId, filteredNodes, corePair]);
  const centerNode = centerId ? nodeMap.get(centerId) || null : null;

  const graphNodes = filteredNodes;
  const graphNodeIds = useMemo(() => new Set(graphNodes.map((n) => n.id)), [graphNodes]);
  // 图上关系（同对同类合并一条）：邻居判定/详情用；画线只画中心边（见 drawnLinks）
  const graphLinks = useMemo(() => {
    const merged = new Map<string, any>();
    for (const l of filteredLinks) {
      if (!graphNodeIds.has(l.source) || !graphNodeIds.has(l.target)) continue;
      if (chapterCutoff !== null && Array.isArray(l.chapters) && l.chapters.length) {
        const nums = l.chapters.map(chapterNoOf).filter((v: any) => v !== null);
        if (nums.length && Math.min(...nums) > chapterCutoff) continue;
      }
      const key = [l.source, l.target].sort().join('|') + '|' + l.category;
      if (!merged.has(key)) merged.set(key, { ...l });
    }
    return [...merged.values()];
  }, [filteredLinks, graphNodeIds, chapterCutoff]);

  const innerIds = useMemo(
    () => (centerId ? egoNeighborIds(centerId, graphNodes, graphLinks) : []),
    [centerId, graphNodes, graphLinks],
  );
  const innerIdSet = useMemo(() => new Set(innerIds), [innerIds]);
  const outerCount = Math.max(0, graphNodes.length - 1 - innerIds.length);

  // 只画中心边：类别开关打开的中心关系；悬停中心显他的全部，悬停邻居显他与中心那条
  const drawnLinks = useMemo(
    () => graphLinks.filter((l) => {
      if (!centerId || (l.source !== centerId && l.target !== centerId)) return false;
      if (visibleCategories.has(l.category)) return true;
      if (hoverNodeId === centerId) return true;
      if (hoverNodeId && (l.source === hoverNodeId || l.target === hoverNodeId)) return true;
      return false;
    }),
    [graphLinks, centerId, visibleCategories, hoverNodeId],
  );

  // 同心圆布局：中心大圆、邻居内圈、其余外圈灰白（layoutEgoPositions）
  const nodePositions = useMemo(
    () => (centerId ? layoutEgoPositions(centerId, graphNodes, graphLinks) : new Map<string, Point2D>()),
    [centerId, graphNodes, graphLinks],
  );

  // 有效位置 = 布局基线 + 手动拖拽 override（连线与节点都读它，拖动时连线自然跟随）
  const effectivePositions = useMemo(() => {
    if (Object.keys(positionOverrides).length === 0) return nodePositions;
    const merged = new Map(nodePositions);
    for (const [id, pos] of Object.entries(positionOverrides)) {
      if (merged.has(id)) merged.set(id, pos);
    }
    return merged;
  }, [nodePositions, positionOverrides]);

  const hasPositionOverrides = Object.keys(positionOverrides).length > 0;

  // 按正文推断出场章节（懒扫描）：逐章读正文找人物名/别名，结果供滑杆截断与故事链共同章节
  const ensureChapterScan = useCallback(async () => {
    if (!novelId || chapterMeta.length === 0) return;
    const key = `${novelId}:${chapterMeta.length}:${normalizedNodes.length}`;
    if (scanRef.current === key) return;
    scanRef.current = key;
    setScanState('loading');
    try {
      const targets = normalizedNodes
        .filter((n) => !isPlaceholderCharacter(n.name))
        .map((n) => ({
          id: n.id,
          names: [n.name, ...((n.aliases || []) as string[])].filter((x) => x && String(x).length >= 2),
        }));
      const found = new Map<string, number[]>(targets.map((t) => [t.id, []]));
      let cursor = 0;
      const worker = async () => {
        while (cursor < chapterMeta.length) {
          const ch = chapterMeta[cursor];
          cursor += 1;
          let content = '';
          try {
            const resp: any = await novelApi.getChapter(String(novelId), ch.id);
            content = stripHtmlText(String((resp?.data ?? resp ?? {}).content || ''));
          } catch { content = ''; }
          if (!content) continue;
          for (const t of targets) {
            if (t.names.some((name) => content.includes(String(name)))) found.get(t.id)!.push(ch.no);
          }
        }
      };
      await Promise.all(Array.from({ length: Math.min(6, chapterMeta.length) }, worker));
      for (const list of found.values()) list.sort((a, b) => a - b);
      setAppearance(found);
      setScanState('done');
    } catch {
      scanRef.current = '';
      setScanState('error');
    }
  }, [novelId, chapterMeta, normalizedNodes]);

  // 章节清单晚到时补扫（先点线/拖滑杆、清单后回来的竞态）
  useEffect(() => {
    if (chapterMeta.length > 0 && (storyPair || chapterCutoff !== null)) void ensureChapterScan();
  }, [chapterMeta, storyPair, chapterCutoff, ensureChapterScan]);

  // 换中心：点人/搜索/花名册定位都走这里（中心大圆重新布局 + 出详情 + 脉冲）
  const locateNodeById = useCallback(
    (id: string) => {
      if (!nodeMap.has(id)) return;
      setActiveFaction('all');
      setChapterCutoff(null);
      setCenterNodeId(id);
      setSelectedNodeId(id);
      setLocatedNode({ id, at: Date.now() });
      setSphereFocusReq((prev) => ({ nodeId: id, seq: (prev?.seq || 0) + 1 }));
      setPositionOverrides({});
      setTransform({ scale: 1, x: 0, y: 0 });
    },
    [nodeMap],
  );

  // 批5 外部定位（完整度去修）：图谱数据还没回来时先记下，回来再定位；
  // 同一 seq 只定位一次，用户之后手动点别的节点不被拽回。
  const consumedFocusSeqRef = useRef(0);
  useEffect(() => {
    if (!focusCharacter || focusCharacter.seq <= consumedFocusSeqRef.current) return;
    if (!rawGraphData) return;
    consumedFocusSeqRef.current = focusCharacter.seq;
    setViewMode('graph');
    locateNodeById(focusCharacter.name);
  }, [focusCharacter, rawGraphData, locateNodeById]);

  // 当前选中节点与关联邻居
  const activeNode = useMemo(() => {
    if (!selectedNodeId) return null;
    return nodeMap.get(selectedNodeId) || null;
  }, [selectedNodeId, nodeMap]);

  const activeNeighbors = useMemo(() => {
    if (!selectedNodeId) return new Set<string>();
    return neighborMap.get(selectedNodeId) || new Set<string>();
  }, [selectedNodeId, neighborMap]);

  // 处理平移与缩放（帧率：直写 DOM transform 合成层，state 松手/停滚才提交，
  // 避免每个 mousemove/wheel 全量重渲染整图 SVG）
  const applyViewport = () => {
    const t = transformRef.current;
    viewportRef.current?.setAttribute('transform', `translate(${t.x}, ${t.y}) scale(${t.scale})`);
  };
  const scheduleDragPaint = (paint: () => void) => {
    if (dragRafRef.current !== null) return;
    dragRafRef.current = requestAnimationFrame(() => {
      dragRafRef.current = null;
      paint();
    });
  };
  const handleWheel = (e: React.WheelEvent) => {
    e.preventDefault();
    const zoomFactor = e.deltaY < 0 ? 1.1 : 0.9;
    const prev = transformRef.current;
    transformRef.current = {
      ...prev,
      scale: Math.max(0.4, Math.min(2.5, prev.scale * zoomFactor)),
    };
    applyViewport(); // 滚轮事件频率低，同步直写保证即时跟手
    if (wheelCommitRef.current) clearTimeout(wheelCommitRef.current);
    wheelCommitRef.current = setTimeout(() => setTransform(transformRef.current), 120);
  };

  // 画布平移：只在空白处按下时启动（节点按下会 stopPropagation，不会走到这里）
  const handleMouseDown = (e: React.MouseEvent) => {
    if (e.button !== 0) return;
    isPanningRef.current = true;
    panStartRef.current = {
      clientX: e.clientX,
      clientY: e.clientY,
      x: transformRef.current.x,
      y: transformRef.current.y,
    };
  };

  // 节点拖拽起点：截断冒泡防画布平移同时启动；先记起点，越过阈值才算拖（见 handleMouseMove）
  const handleNodeMouseDown = (e: React.MouseEvent, node: any) => {
    if (e.button !== 0) return;
    e.stopPropagation();
    // 不 preventDefault（画布已 userSelect:none），保住后续 click 给点击选中
    const pos = effectivePositions.get(node.id);
    if (!pos) return;
    nodeDragRef.current = {
      id: node.id,
      startClientX: e.clientX,
      startClientY: e.clientY,
      startPos: { ...pos },
      lastPos: { ...pos },
      moved: false,
    };
    // 不在此 setDraggingNodeId：那会让节点重排到 DOM 末尾（remove+insert），
    // 按下/抬起之间目标节点被搬动会让浏览器取消 click，点击选中失效（实测）。
    // 真正越过拖拽阈值时才置位（见 handleMouseMove），那时 click 本来就要吞。
  };

  // 拖节点时直写节点与相连中心边的 DOM（几何口径与渲染处一致：直线/多边微弯+胶囊错开）
  const paintDraggedNode = (dragId: string, next: Point2D) => {
    nodeElsRef.current.get(dragId)?.setAttribute('transform', `translate(${next.x}, ${next.y})`);
    const radius = (node: any) => {
      if (!node) return 20;
      if (node.id === centerId) return 34;
      if (innerIdSet.has(node.id)) {
        const degree = neighborMap.get(node.id)?.size || 0;
        return Math.min(23, 19.5 + Math.sqrt(degree) * 0.9);
      }
      return 12.5;
    };
    drawnLinks.forEach((link, idx) => {
      if (link.source !== dragId && link.target !== dragId) return;
      const g = linkElsRef.current.get(idx);
      const p1 = link.source === dragId ? next : effectivePositions.get(link.source);
      const p2 = link.target === dragId ? next : effectivePositions.get(link.target);
      if (!g || !p1 || !p2) return;
      const dx = p2.x - p1.x;
      const dy = p2.y - p1.y;
      const len = Math.max(1, Math.hypot(dx, dy));
      const pairKey = [link.source, link.target].sort().join('|');
      const multi = drawnLinks.filter((l) => [l.source, l.target].sort().join('|') === pairKey).length > 1;
      const side = nameHash(`${link.source}|${link.target}|${link.relation || ''}`) % 2 === 0 ? 1 : -1;
      const bend = multi ? Math.max(10, Math.min(24, len * 0.08)) * side : 0;
      const cx = (p1.x + p2.x) / 2 - (dy / len) * bend;
      const cy = (p1.y + p2.y) / 2 + (dx / len) * bend;
      const at = (t: number) => ({
        x: (1 - t) * (1 - t) * p1.x + 2 * (1 - t) * t * cx + t * t * p2.x,
        y: (1 - t) * (1 - t) * p1.y + 2 * (1 - t) * t * cy + t * t * p2.y,
      });
      const r1 = radius(nodeMap.get(link.source)) + 1;
      const r2 = radius(nodeMap.get(link.target)) + 1;
      const a = at(Math.min(0.42, r1 / len));
      const b = at(Math.max(0.58, 1 - r2 / len));
      const d = `M ${a.x} ${a.y} Q ${cx} ${cy} ${b.x} ${b.y}`;
      g.querySelectorAll('path').forEach((path) => path.setAttribute('d', d));
      const samePairIdx = drawnLinks
        .slice(0, idx)
        .filter((l) => [l.source, l.target].sort().join('|') === pairKey)
        .length;
      const capT = samePairIdx > 0 ? 0.5 + (samePairIdx % 2 === 0 ? -1 : 1) * 0.14 * Math.ceil(samePairIdx / 2)
        : idx % 2 === 0 ? 0.46 : 0.56;
      const cap = at(Math.max(0.3, Math.min(0.7, capT)));
      g.querySelector('[data-graph-capsule]')?.setAttribute('transform', `translate(${cap.x}, ${cap.y})`);
    });
  };

  const handleMouseMove = (e: React.MouseEvent) => {
    const drag = nodeDragRef.current;
    if (drag) {
      const dx = e.clientX - drag.startClientX;
      const dy = e.clientY - drag.startClientY;
      if (!drag.moved && Math.hypot(dx, dy) < NODE_DRAG_THRESHOLD_PX) return;
      if (!drag.moved) setDraggingNodeId(drag.id);
      drag.moved = true;
      const delta = graphDeltaFromClientDelta(
        dx,
        dy,
        svgRef.current?.getBoundingClientRect(),
        transformRef.current.scale,
      );
      drag.lastPos = clampGraphPosition({
        x: drag.startPos.x + delta.x,
        y: drag.startPos.y + delta.y,
      });
      const { id, lastPos } = drag;
      scheduleDragPaint(() => paintDraggedNode(id, lastPos));
      return;
    }
    if (!isPanningRef.current) return;
    // 平移量是 viewBox 单位：client 位移先除 letterbox 显示比例（scale=1 档换算），内容才跟手 1:1
    const delta = graphDeltaFromClientDelta(
      e.clientX - panStartRef.current.clientX,
      e.clientY - panStartRef.current.clientY,
      svgRef.current?.getBoundingClientRect(),
      1,
    );
    transformRef.current = {
      ...transformRef.current,
      x: panStartRef.current.x + delta.x,
      y: panStartRef.current.y + delta.y,
    };
    scheduleDragPaint(applyViewport);
  };

  const endDragAndPan = () => {
    if (dragRafRef.current !== null) {
      cancelAnimationFrame(dragRafRef.current);
      dragRafRef.current = null;
    }
    const drag = nodeDragRef.current;
    if (drag?.moved) {
      // 松手才提交位置（拖动中只直写了 DOM），连线随有效位置自然跟随
      const { id, lastPos } = drag;
      setPositionOverrides((prev) => ({ ...prev, [id]: lastPos }));
      // 吞掉拖拽后紧跟的那次 click；若 click 落在别处没被吞，下一 tick 自动解除
      suppressNodeClickRef.current = drag.id;
      setTimeout(() => {
        if (suppressNodeClickRef.current === id) suppressNodeClickRef.current = null;
      }, 0);
    }
    if (isPanningRef.current) {
      // 平移松手提交；与 state 相同则不触发重渲染
      const t = transformRef.current;
      setTransform((prev) => (prev.x === t.x && prev.y === t.y && prev.scale === t.scale ? prev : t));
    }
    nodeDragRef.current = null;
    setDraggingNodeId(null);
    isPanningRef.current = false;
  };

  const resetView = () => {
    setTransform({ scale: 1, x: 0, y: 0 });
    setSelectedNodeId(null);
  };

  // 重置布局：只清手动 override 回力导向基线，不动视角与选中
  const resetLayout = () => {
    setPositionOverrides({});
  };

  const handleNodeClick = (node: any) => {
    if (suppressNodeClickRef.current === node.id) {
      suppressNodeClickRef.current = null;
      return;
    }
    if (node.id === centerId) {
      // 点中心本身：只开关详情，不换中心
      setSelectedNodeId(node.id === selectedNodeId ? null : node.id);
    } else {
      // 点内圈/外圈人物：他变中心重新布局，并出详情
      setCenterNodeId(node.id);
      setSelectedNodeId(node.id);
      setPositionOverrides({});
      setTransform({ scale: 1, x: 0, y: 0 });
    }
    if (onSelectNode) onSelectNode(node);
  };

  // 点线/胶囊/底部双选：看两人故事链（关系 + 共同出场章节，能接数据就接，没有明示空态）
  const openStory = useCallback((a: string, b: string) => {
    if (!a || !b || a === b) return;
    setStoryPair({ a, b });
    setStoryPickA(a);
    setStoryPickB(b);
    void ensureChapterScan();
  }, [ensureChapterScan]);

  // ---- 批4 改错动作（真源落库，刷新还在；后端未重启时明示失败不假成功） ----
  const runGraphAction = async (fn: () => Promise<any>, okMsg: string) => {
    if (!novelId) { message.warning('先打开一本书再改图谱'); return false; }
    setBusy(true);
    try {
      const res: any = await fn();
      const data = res?.data ?? res;
      message.success(typeof okMsg === 'function' ? (okMsg as any)(data) : okMsg);
      await loadData();
      return true;
    } catch (err: any) {
      message.error(zhErr(err) || '操作失败（后端未重启时新接口不可用）');
      return false;
    } finally {
      setBusy(false);
    }
  };

  const startEditNode = (node: any) => {
    setEditForm({
      name: node.name || '',
      description: node.description || '',
      faction: node.faction === '未分势力' ? '' : node.faction || '',
      role: ['主角', '反派', '核心配角', '配角'].includes(node.role) ? node.role : '配角',
    });
    setEditingNode(true);
  };

  const saveEditNode = async (node: any) => {
    const ok = await runGraphAction(
      () => characterGraph3DApi.updateCharacter(novelId!, node.character_id, editForm),
      '已保存，刷新图谱还在',
    );
    if (ok) {
      setEditingNode(false);
      if (editForm.name.trim() && editForm.name.trim() !== node.name) {
        setSelectedNodeId(editForm.name.trim());
      }
    }
  };

  const confirmDeleteNode = (node: any) => {
    Modal.confirm({
      title: `删除人物「${node.name}」？`,
      content: '只删人物库里的条目和他的关系，正文和章节一个字都不会动。删错了可以重新加回来。',
      okText: '删除人物',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        const ok = await runGraphAction(
          () => characterGraph3DApi.deleteCharacter(novelId!, node.character_id),
          `已删除「${node.name}」（正文未动）`,
        );
        if (ok) setSelectedNodeId(null);
      },
    });
  };

  const removeReaderNode = async (node: any) => {
    const ok = await runGraphAction(
      () => characterGraph3DApi.hideReaderItem(novelId!, { kind: 'person', name: node.name }),
      `已从图谱移除「${node.name}」，不会再自动冒出来`,
    );
    if (ok) setSelectedNodeId(null);
  };

  const importReaderNode = async (node: any) => {
    await runGraphAction(
      () => characterGraph3DApi.createCharacter(novelId!, {
        name: node.name,
        description: '',
        faction: node.faction === '未分势力' ? '' : node.faction || '',
        role: '配角',
      }),
      `「${node.name}」已入库，现在可以改名改简介了`,
    );
  };

  const changeRelationType = async (link: any, relationType: string) => {
    if (!relationType.trim() || relationType.trim() === link.relation) return;
    if (link.relation_id) {
      await runGraphAction(
        () => characterGraph3DApi.updateRelation(novelId!, link.relation_id, { relation_type: relationType.trim() }),
        '关系类型已改',
      );
    } else {
      // 推演关系改类型 = 入库成真关系 + 抑制旧推演关系
      await runGraphAction(async () => {
        await characterGraph3DApi.createRelation(novelId!, {
          source: link.source, target: link.target, relation_type: relationType.trim(),
        });
        return characterGraph3DApi.hideReaderItem(novelId!, {
          kind: 'relation', source: link.source, target: link.target, relation_type: link.relation,
        });
      }, '关系类型已改（已入库）');
    }
  };

  const deleteLink = async (link: any) => {
    if (link.relation_id) {
      await runGraphAction(
        () => characterGraph3DApi.deleteRelation(novelId!, link.relation_id),
        '这条关系已删',
      );
    } else {
      await runGraphAction(
        () => characterGraph3DApi.hideReaderItem(novelId!, {
          kind: 'relation', source: link.source, target: link.target, relation_type: link.relation,
        }),
        '这条推演关系已移除，不会再冒出来',
      );
    }
  };

  // ---- 批4 AI 抽取：逐章分批/进度/取消/预览确认（点开始前正文不送模型） ----
  const openExtract = async () => {
    if (!novelId) { message.warning('先打开一本书再抽取'); return; }
    setExtractPreview(null);
    setExtractOpen(true);
    try {
      const res: any = await novelApi.listChapters(String(novelId));
      const list: any[] = Array.isArray(res?.data) ? res.data : Array.isArray(res) ? res : res?.data?.chapters || [];
      setExtractChapters(list.map((c: any, i: number) => ({
        id: String(c.id), no: Number(c.chapter_number || c.chapterNo || i + 1), title: c.title || '',
      })));
    } catch {
      setExtractChapters([]);
    }
  };

  const runExtract = async () => {
    if (extractChapters.length === 0) { message.warning('还没有章节，先写正文再抽取'); return; }
    extractCancelRef.current = false;
    const started = Date.now();
    const batches: Array<{ characters: any[]; relationships: any[] }> = [];
    let failed = 0;
    setExtractPreview(null);
    setExtractState({ done: 0, total: extractChapters.length, elapsed: 0, queueNote: '' });
    const tick = window.setInterval(() => {
      setExtractState((prev) => prev ? { ...prev, elapsed: Math.floor((Date.now() - started) / 1000) } : prev);
    }, 1000);
    const pollQueue = () => {
      void fetchModelQueue().then((items) => {
        const note = formatQueueAhead(items, '人物图谱抽取');
        setExtractState((prev) => prev ? { ...prev, queueNote: note } : prev);
      }).catch(() => undefined);
    };
    pollQueue();
    const queueTimer = window.setInterval(pollQueue, 3000);
    const existingNames = new Set(normalizedNodes.map((n) => n.name));
    const existingRelations = new Set(normalizedLinks.map(
      (l) => [l.source, l.target].sort().join('|') + '|' + l.relation));
    try {
      for (let i = 0; i < extractChapters.length; i += 1) {
        if (extractCancelRef.current) break;
        const ch = extractChapters[i];
        let content = '';
        try {
          const resp: any = await novelApi.getChapter(String(novelId), ch.id);
          content = stripHtmlText(String((resp?.data ?? resp ?? {}).content || ''));
        } catch { content = ''; }
        if (content.length >= 30) {
          const abort = new AbortController();
          extractAbortRef.current = abort;
          const timer = window.setTimeout(() => abort.abort(), 120_000);
          try {
            const res = await characterGraph3DApi.extractChapter({
              novel_id: String(novelId),
              chapter_no: ch.no,
              chapter_title: ch.title,
              chapter_content: content,
              known_characters: [...existingNames, ...batches.flatMap((b) => b.characters.map((c: any) => c.name))],
            }, abort.signal);
            batches.push(res);
          } catch {
            if (!extractCancelRef.current) failed += 1;
          } finally {
            window.clearTimeout(timer);
            extractAbortRef.current = null;
          }
        }
        setExtractState((prev) => prev ? { ...prev, done: i + 1 } : prev);
        if (batches.length > 0) {
          setExtractPreview(mergeExtractPreview(batches, existingNames, existingRelations));
        }
      }
    } finally {
      window.clearInterval(tick);
      window.clearInterval(queueTimer);
      setExtractState(null);
    }
    if (batches.length === 0) {
      message.info(extractCancelRef.current ? '已取消抽取' : `没抽到人物关系${failed ? `（${failed} 章失败）` : ''}，可稍后重试`);
      return;
    }
    setExtractPreview(mergeExtractPreview(batches, existingNames, existingRelations));
    message.success('抽取完成，先预览勾选，确认后才入库');
  };

  const confirmExtractImport = async () => {
    if (!extractPreview) return;
    const chars = extractPreview.characters.filter((c) => c.checked);
    const rels = extractPreview.relationships.filter((r) => r.checked);
    if (chars.length === 0 && rels.length === 0) { message.warning('先勾选要入库的人物或关系'); return; }
    const ok = await runGraphAction(
      () => characterGraph3DApi.importExtracted(novelId!, chars, rels),
      '已入库（同名已自动合并，不会重复建）',
    );
    if (ok) { setExtractOpen(false); setExtractPreview(null); }
  };

  // 两人故事链数据：全部关系 + 共同出场章节（关系自带章节 ∪ 正文扫描交集）+ 各自首次出现
  const storyData = useMemo(() => {
    if (!storyPair) return null;
    const a = nodeMap.get(storyPair.a);
    const b = nodeMap.get(storyPair.b);
    if (!a || !b) return null;
    const relations = normalizedLinks.filter(
      (l) => (l.source === a.id && l.target === b.id) || (l.source === b.id && l.target === a.id),
    );
    const common = new Set<number>();
    for (const l of relations) {
      if (Array.isArray(l.chapters)) {
        for (const c of l.chapters) { const no = chapterNoOf(c); if (no) common.add(no); }
      }
    }
    const aCh = new Set(appearance.get(a.id) || []);
    for (const no of appearance.get(b.id) || []) if (aCh.has(no)) common.add(no);
    const titleOf = new Map(chapterMeta.map((c) => [c.no, c.title]));
    return {
      a, b, relations,
      commonChapters: [...common].sort((x, y) => x - y)
        .map((no) => ({ no, title: titleOf.get(no) || '' })),
      firstA: firstChapterOf(a),
      firstB: firstChapterOf(b),
    };
  }, [storyPair, nodeMap, normalizedLinks, appearance, chapterMeta, firstChapterOf]);

  // 拖拽中的节点渲染到最上层，避免被相邻节点/连线压住
  const renderNodes = draggingNodeId
    ? [...graphNodes].sort(
        (a, b) => Number(a.id === draggingNodeId) - Number(b.id === draggingNodeId),
      )
    : graphNodes;

  // 节点半径按圈层：中心大圆 34、内圈邻居约 21、外圈灰白小圆 12.5
  const radiusOf = useCallback(
    (node: any) => {
      if (node.id === centerId) return 34;
      if (innerIdSet.has(node.id)) {
        const degree = neighborMap.get(node.id)?.size || 0;
        return Math.min(23, 19.5 + Math.sqrt(degree) * 0.9);
      }
      return 12.5;
    },
    [centerId, innerIdSet, neighborMap],
  );
  const ringRadii = egoRingRadii(innerIds.length, outerCount);

  // 2D 边重数统计：单边画干净直线，仅同一对人物存在多条关系时才做对称微弯错开
  const linkPairCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const l of drawnLinks) {
      const k = [l.source, l.target].sort().join('|');
      counts.set(k, (counts.get(k) || 0) + 1);
    }
    return counts;
  }, [drawnLinks]);

  // 贝塞尔控制点：2D 单边默认直线（bend=0），仅双向/多条重边才轻微错开，不再满屏乱弯
  const curveOf = useCallback((link: any, p1: Point2D, p2: Point2D) => {
    const dx = p2.x - p1.x;
    const dy = p2.y - p1.y;
    const len = Math.max(1, Math.hypot(dx, dy));
    const ux = dx / len;
    const uy = dy / len;
    const pairKey = [link.source, link.target].sort().join('|');
    const multi = (linkPairCounts.get(pairKey) || 1) > 1;
    const side = nameHash(`${link.source}|${link.target}|${link.relation || ''}`) % 2 === 0 ? 1 : -1;
    const bend = multi ? Math.max(10, Math.min(24, len * 0.08)) * side : 0;
    const cx = (p1.x + p2.x) / 2 - uy * bend;
    const cy = (p1.y + p2.y) / 2 + ux * bend;
    const at = (t: number) => ({
      x: (1 - t) * (1 - t) * p1.x + 2 * (1 - t) * t * cx + t * t * p2.x,
      y: (1 - t) * (1 - t) * p1.y + 2 * (1 - t) * t * cy + t * t * p2.y,
    });
    return { cx, cy, ux, uy, len, side, at };
  }, [linkPairCounts]);

  return (
    <div
      ref={containerRef}
      data-graph-theme={isDark ? 'dark' : 'light'}
      style={{
        // 全屏真全屏（此前只拉高、仍挤在右栏窄列里，图谱看不清）
        position: isFullscreen ? 'fixed' : 'relative',
        inset: isFullscreen ? 0 : undefined,
        zIndex: isFullscreen ? DS_Z.drawer : undefined,
        width: '100%',
        height: isFullscreen ? '100vh' : '100%',
        minHeight: isFullscreen ? undefined : 560,
        background: `linear-gradient(180deg, ${pal.bgTop} 0%, ${pal.bgBottom} 100%)`,
        color: pal.text,
        borderRadius: isFullscreen ? 0 : '8px',
        overflow: 'hidden',
        border: `1px solid ${pal.border}`,
        display: 'flex',
        flexDirection: 'column',
      }}
    >
      {/* 顶部控制栏：一行收敛，次要功能进「更多」菜单 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          flexWrap: 'nowrap',
          gap: 6,
          minWidth: 0,
          padding: isFullscreen ? '48px 14px 4px' : '10px 14px 2px',
          backgroundColor: 'transparent',
          zIndex: DS_Z.sticky,
        }}
      >
        <NodeIndexOutlined style={{ color: dsStatic['brand-500'], fontSize: 14, flexShrink: 0 }} />
        {!compact && (
          <Text strong style={{ fontSize: 13, color: pal.textStrong, whiteSpace: 'nowrap', letterSpacing: '0.04em' }}>
            人物图谱
          </Text>
        )}
        {!compact && (
          <Text style={{ fontSize: 12, whiteSpace: 'nowrap', color: pal.muted }}>
            {overview.totalNodes} 人 · {overview.totalLinks} 关系
          </Text>
        )}

        {/* 搜索定位：搜到的人换成中心 */}
        <Select
          showSearch
          filterOption={pinyinFilterOption}
          size="small"
          placeholder="搜索人物换中心…"
          style={{ width: compact ? 88 : 168, minWidth: 72, flexShrink: 1, marginLeft: 'auto' }}
          value={searchValue}
          data-testid="graph-search"
          onChange={(val) => {
            setSearchValue(val || undefined);
            if (!val) return;
            const target = normalizedNodes.find((n) => n.name === val);
            if (target) {
              setViewMode('graph');
              locateNodeById(target.id);
            }
          }}
          allowClear
          options={normalizedNodes
            .filter((n) => !isPlaceholderCharacter(n.name))
            .map((n) => ({ label: `${n.name}（${n.faction}）`, value: n.name }))}
          suffixIcon={<SearchOutlined />}
        />

        {!compact && (
          <span
            style={{
              display: 'inline-flex', flexShrink: 0, borderRadius: 999, padding: 2,
              background: pal.chipBg,
            }}
          >
            {([['graph', '图谱'], ['table', '花名册']] as const).map(([mode, label]) => (
              <Button
                key={mode}
                size="small"
                type="text"
                data-testid={`graph-view-${mode}`}
                onClick={() => setViewMode(mode)}
                style={{
                  borderRadius: 999, height: 22, padding: '0 10px', fontSize: 12,
                  color: viewMode === mode ? pal.textStrong : pal.muted,
                  background: viewMode === mode ? pal.chipActiveBg : 'transparent',
                  fontWeight: viewMode === mode ? 600 : 400,
                }}
              >
                {label}
              </Button>
            ))}
          </span>
        )}
        {!compact && viewMode === 'graph' && (
          <span
            style={{
              display: 'inline-flex', flexShrink: 0, borderRadius: 999, padding: 2,
              background: pal.chipBg,
            }}
          >
            {([['2d', '2D'], ['3d', '3D 球形']] as const).map(([dim, label]) => (
              <Button
                key={dim}
                size="small"
                type="text"
                data-testid={`graph-dim-${dim}`}
                onClick={() => setRenderDim(dim)}
                style={{
                  borderRadius: 999, height: 22, padding: '0 9px', fontSize: 12,
                  color: renderDim === dim ? pal.textStrong : pal.muted,
                  background: renderDim === dim ? pal.chipActiveBg : 'transparent',
                  fontWeight: renderDim === dim ? 600 : 400,
                }}
              >
                {label}
              </Button>
            ))}
          </span>
        )}
        <Button
          size="small"
          type={overview.totalLinks === 0 ? 'primary' : 'text'}
          icon={<RobotOutlined />}
          data-testid="graph-extract-open"
          style={{ flexShrink: 0, ...(overview.totalLinks === 0 ? {} : { color: pal.icon }) }}
          onClick={() => void openExtract()}
        >
          {compact ? 'AI抽' : 'AI 从正文抽'}
        </Button>
        {!compact && (
        <Tooltip title={hideLinks ? '显示连线' : '隐藏连线'}>
          <Button
            size="small"
            type={hideLinks ? 'primary' : 'text'}
            icon={hideLinks ? <EyeInvisibleOutlined /> : <EyeOutlined />}
            data-testid="graph-hide-links"
            aria-label="隐藏连线"
            style={{ flexShrink: 0, color: pal.icon }}
            onClick={() => setHideLinks(!hideLinks)}
          />
        </Tooltip>
        )}
        <Tooltip title={hasPositionOverrides ? '重置布局（清除手动拖拽）' : '拖动人物后可重置布局'}>
          <Button
            size="small"
            type="text"
            icon={<UndoOutlined />}
            aria-label="重置布局"
            disabled={!hasPositionOverrides}
            style={{ flexShrink: 0, color: pal.icon }}
            onClick={resetLayout}
          >
            {compact ? '' : '重置布局'}
          </Button>
        </Tooltip>
        <Tooltip title={isFullscreen ? '退出全屏' : '全屏浏览'}>
          <Button
            size="small"
            type="text"
            icon={isFullscreen ? <FullscreenExitOutlined /> : <FullscreenOutlined />}
            aria-label="全屏浏览"
            style={{ flexShrink: 0, color: pal.icon }}
            onClick={() => setIsFullscreen(!isFullscreen)}
          />
        </Tooltip>
        <Dropdown
          trigger={['click']}
          menu={{
            onClick: ({ key }) => {
              if (key === 'add-person') setAddPersonOpen(true);
              else if (key === 'add-relation') setAddRelationOpen(true);
              else if (key === 'view-graph') setViewMode('graph');
              else if (key === 'view-table') setViewMode('table');
              else if (key === 'toggle-links') setHideLinks(!hideLinks);
              else if (key === 'reset-layout') resetLayout();
              else if (key === 'reset-view') resetView();
              else if (key === 'refresh') void loadData();
              else if (key.startsWith('faction:')) setActiveFaction(key.slice('faction:'.length));
            },
            items: [
              { key: 'add-person', icon: <PlusOutlined />, label: <span data-testid="graph-add-person">加人物</span> },
              { key: 'add-relation', icon: <PlusOutlined />, label: <span data-testid="graph-add-relation">加关系</span> },
              { type: 'divider' },
              {
                key: 'faction-menu',
                label: `势力筛选（${activeFaction === 'all' ? '全部势力' : activeFaction}）`,
                children: [
                  {
                    key: 'faction:all',
                    label: <span>{activeFaction === 'all' ? <CheckOutlined /> : null} 全部势力</span>,
                  },
                  ...factionsList.map((f) => ({
                    key: `faction:${f}`,
                    label: <span>{activeFaction === f ? <CheckOutlined /> : null} {f}</span>,
                  })),
                ],
              },
              { type: 'divider' },
              {
                key: 'toggle-links', icon: hideLinks ? <EyeOutlined /> : <EyeInvisibleOutlined />,
                label: hideLinks ? '显示连线' : '隐藏连线',
              },
              {
                key: 'reset-layout', icon: <UndoOutlined />, disabled: !hasPositionOverrides,
                label: '重置布局（清除手动拖拽）',
              },
              { key: 'reset-view', icon: <AimOutlined />, label: '重置视角' },
              { key: 'refresh', icon: <SyncOutlined />, label: '刷新数据' },
            ],
          }}
        >
          <Button size="small" type="text" icon={<EllipsisOutlined />} data-testid="graph-more" style={{ flexShrink: 0, color: pal.icon }}>
            {compact ? '' : '更多'}
          </Button>
        </Dropdown>
      </div>

      {/* 概览一句话 + 关系分类图例：一行横滚不换行（点图例只看某类，再点恢复） */}
      <div
        data-testid="graph-overview"
        style={{
          display: 'flex', flexWrap: 'nowrap', gap: 14, alignItems: 'center',
          padding: '2px 14px 6px', fontSize: 12, whiteSpace: 'nowrap', overflowX: 'auto',
          color: pal.muted,
        }}
      >
        <span style={{ flexShrink: 0 }}>共 {overview.totalNodes} 人 · {overview.totalLinks} 条关系</span>
        <span data-testid="graph-drawn-count" style={{ flexShrink: 0 }}>
          中心 {centerNode?.name || '—'} · 内圈 {innerIds.length} 人 · 外圈 {outerCount} 人 · {hideLinks ? 0 : drawnLinks.length} 条中心线
        </span>
        {chapterCutoff !== null && (
          <span data-testid="graph-chapter-note" style={{ flexShrink: 0 }}>
            已截断到第 {chapterCutoff} 章（按首次出现推断，无记录不截断）
          </span>
        )}
        {corePair.hero && overview.totalLinks > 0 && (
          <span style={{ flexShrink: 0, display: 'inline-flex', alignItems: 'center', gap: 5 }}>
            核心人物
            <span
              style={{ cursor: 'pointer', fontWeight: 600, color: pal.textStrong, display: 'inline-flex', alignItems: 'center', gap: 4 }}
              onClick={() => { setViewMode('graph'); locateNodeById(corePair.hero.id); }}
            >
              <span style={{ width: 6, height: 6, borderRadius: '50%', background: dsStatic['brand-500'], display: 'inline-block' }} />
              {corePair.hero.name}{corePair.hero.role ? `（${corePair.hero.role}）` : ''}
            </span>
            {corePair.opponent && (
              <>
                <span style={{ color: pal.faint }}>×</span>
                <span
                  style={{ cursor: 'pointer', fontWeight: 600, color: pal.textStrong, display: 'inline-flex', alignItems: 'center', gap: 4 }}
                  onClick={() => { setViewMode('graph'); locateNodeById(corePair.opponent.id); }}
                >
                  <span style={{ width: 6, height: 6, borderRadius: '50%', background: dsStatic['error-500'], display: 'inline-block' }} />
                  {corePair.opponent.name}{corePair.opponent.role ? `（${corePair.opponent.role}）` : ''}
                </span>
              </>
            )}
          </span>
        )}
        {overview.hostile.filter(
          (h) => !(corePair.hero && corePair.opponent &&
            ((h.source === corePair.hero.id && h.target === corePair.opponent.id) ||
              (h.source === corePair.opponent.id && h.target === corePair.hero.id))),
        ).length > 0 && (
          <span style={{ flexShrink: 0, display: 'inline-flex', alignItems: 'center', gap: 8 }}>
            主要对立
            {overview.hostile
              .filter(
                (h) => !(corePair.hero && corePair.opponent &&
                  ((h.source === corePair.hero.id && h.target === corePair.opponent.id) ||
                    (h.source === corePair.opponent.id && h.target === corePair.hero.id))),
              )
              .slice(0, 2)
              .map((h, idx) => (
                <span
                  key={idx}
                  style={{ cursor: 'pointer', color: dsStatic['error-500'] }}
                  onClick={() => { setViewMode('graph'); locateNodeById(h.source); }}
                >
                  {h.sourceName} × {h.targetName}
                </span>
              ))}
          </span>
        )}
        {mergedDuplicates > 0 && <span style={{ flexShrink: 0 }}>重复提及已合并 {mergedDuplicates} 条</span>}
        {overview.placeholderCount > 0 && (
          <span style={{ flexShrink: 0 }}>待命名占位 {overview.placeholderCount} 个不算人物</span>
        )}
        <span
          style={{ display: 'inline-flex', gap: 13, flexShrink: 0, marginLeft: 'auto', alignItems: 'center' }}
          data-testid="graph-legend"
        >
          {RELATION_CATEGORIES.filter((c) => (categoryCounts[c.key] || 0) > 0).map((c) => {
            const on = visibleCategories.has(c.key);
            return (
            <span
              key={c.key}
              data-testid={`graph-legend-${c.key}`}
              data-on={on ? 'true' : 'false'}
              title={on ? `隐藏${c.label}关系` : `显示${c.label}关系`}
              style={{
                cursor: 'pointer',
                display: 'inline-flex', alignItems: 'center', gap: 5,
                color: on ? pal.textStrong : pal.muted,
                fontWeight: on ? 600 : 400,
                borderBottom: on ? `1.5px solid ${c.color}` : '1.5px solid transparent',
                paddingBottom: 1,
                opacity: on ? 1 : 0.55,
              }}
              onClick={() => toggleCategory(c.key)}
            >
              <span style={{ width: 6, height: 6, borderRadius: '50%', background: on ? c.color : pal.dotOff, display: 'inline-block' }} />
              {c.label} {categoryCounts[c.key]}
            </span>
            );
          })}
        </span>
      </div>

      {/* 主视图区 */}
      <div style={{ flex: 1, position: 'relative', overflow: 'hidden' }}>
        {loading && (
          <div
            style={{
              position: 'absolute',
              top: '50%',
              left: '50%',
              transform: 'translate(-50%, -50%)',
              zIndex: DS_Z.control,
              textAlign: 'center',
            }}
          >
            <Spin size="large" />
            <div style={{ marginTop: 10, color: 'var(--ds-text-secondary)', fontSize: 13 }}>
              解析人物关系网...
            </div>
          </div>
        )}

        {(overview.totalNodes === 0 ||
          (overview.totalLinks === 0 &&
            normalizedNodes.filter((n) => !isPlaceholderCharacter(n.name))
              .every((n) => ['主角', '反派', '配角'].includes(n.name)))) && !loading ? (
          /* 空态：一键 AI 补全是主按钮，不让作者对着空图发呆 */
          <div
            data-testid="graph-empty"
            style={{
              height: '100%', display: 'flex', flexDirection: 'column',
              alignItems: 'center', justifyContent: 'center', gap: 12, padding: 24, textAlign: 'center',
            }}
          >
            <RobotOutlined style={{ fontSize: 44, color: dsStatic['brand-500'] }} />
            <Text strong style={{ fontSize: 16, color: pal.textStrong }}>还没有人物图谱</Text>
            <Text style={{ maxWidth: 420, color: pal.muted }}>
              点下面按钮，AI 会逐章读正文，把人物和关系抽出来（先预览勾选，确认后才入库）。
              也可以先手动加几个人。
            </Text>
            <Button
              type="primary" size="large" icon={<RobotOutlined />}
              data-testid="graph-empty-extract"
              onClick={() => void openExtract()}
            >
              一键 AI 从正文补全人物关系
            </Button>
            <Space>
              <Button size="small" icon={<PlusOutlined />} onClick={() => setAddPersonOpen(true)}>
                手动加人物
              </Button>
              <Button size="small" icon={<PlusOutlined />} onClick={() => setAddRelationOpen(true)}>
                手动加关系
              </Button>
            </Space>
          </div>
        ) : filteredNodes.length === 0 && !loading ? (
          <div
            style={{
              height: '100%', display: 'flex', flexDirection: 'column',
              alignItems: 'center', justifyContent: 'center', gap: 12, padding: 24, textAlign: 'center',
            }}
          >
            <Text style={{ color: pal.muted }}>当前筛选下没有人物（势力：{activeFaction}）</Text>
            <Button size="small" onClick={() => setActiveFaction('all')}>看全部势力</Button>
          </div>
        ) : viewMode === 'graph' && renderDim === '3d' ? (
          <div
            data-testid="character-graph-canvas"
            style={{ width: '100%', height: '100%', position: 'relative' }}
          >
            <CharacterGraph3DSphere
              nodes={filteredNodes}
              links={filteredLinks.filter(
                (l) => visibleCategories.has(l.category) || Boolean(selectedNodeId && (l.source === selectedNodeId || l.target === selectedNodeId)),
              )}
              isDark={isDark}
              hideLinks={hideLinks}
              selectedNodeId={selectedNodeId}
              hoverNodeId={hoverNodeId}
              focusRequest={sphereFocusReq}
              onSelectNode={(id, node) => {
                setSelectedNodeId(id);
                setEditingNode(false);
                if (id && node && onSelectNode) onSelectNode(node);
              }}
              onHoverNode={(id) => setHoverNodeId(id)}
            />
          </div>
        ) : viewMode === 'graph' ? (
          <div
            data-testid="character-graph-canvas"
            onWheel={handleWheel}
            onMouseDown={handleMouseDown}
            onMouseMove={handleMouseMove}
            onMouseUp={endDragAndPan}
            onMouseLeave={endDragAndPan}
            onClick={(e) => {
              const moved = Math.hypot(
                e.clientX - panStartRef.current.clientX,
                e.clientY - panStartRef.current.clientY,
              );
              if (moved > NODE_DRAG_THRESHOLD_PX) return;
              if (!(e.target as Element).closest?.('[data-node-id]')) {
                setSelectedNodeId(null);
                setEditingNode(false);
              }
            }}
            style={{
              width: '100%',
              height: '100%',
              position: 'relative',
              cursor: draggingNodeId || isPanningRef.current ? 'grabbing' : 'grab',
              userSelect: 'none',
            }}
          >
            {/* 有人无关系：醒目横幅 + 一键 AI 补全（接现有抽取流程） */}
            {overview.totalLinks === 0 && overview.totalNodes > 0 && (
              <div
                data-testid="graph-no-relations"
                style={{
                  position: 'absolute', top: 12, left: '50%', transform: 'translateX(-50%)',
                  zIndex: DS_Z.control, display: 'flex', alignItems: 'center', gap: 10,
                  padding: '8px 14px', borderRadius: 10, whiteSpace: 'nowrap',
                  backgroundColor: pal.bannerBg,
                  color: pal.text,
                  border: `1px solid ${pal.border}`,
                  boxShadow: `0 2px 10px ${dsStatic['alpha-black-9']}`, fontSize: 13,
                }}
              >
                <span>只有人物、还没有关系，图上全是孤点。</span>
                <Button
                  type="primary" size="small" icon={<RobotOutlined />}
                  data-testid="graph-no-relations-extract"
                  onClick={() => void openExtract()}
                >
                  一键 AI 抽关系
                </Button>
                <Button size="small" onClick={() => setAddRelationOpen(true)}>手动加关系</Button>
              </div>
            )}
            <svg
              ref={svgRef}
              width="100%"
              height="100%"
              viewBox={`0 0 ${CHARACTER_GRAPH_VIEWBOX.width} ${CHARACTER_GRAPH_VIEWBOX.height}`}
              style={{ overflow: 'visible' }}
            >
              <g ref={viewportRef} style={{ willChange: 'transform' }} transform={`translate(${transform.x}, ${transform.y}) scale(${transform.scale})`}>
                {/* 0. 同心圆轨道：内圈邻居 / 外圈其余，极淡虚线不抢节点 */}
                <g pointerEvents="none">
                  {innerIds.length > 0 && (
                    <ellipse
                      data-testid="graph-ring-inner"
                      cx={450} cy={320} rx={ringRadii.inner.rx} ry={ringRadii.inner.ry}
                      fill="none" stroke={pal.faint} strokeOpacity={0.45}
                      strokeWidth={1} strokeDasharray="3 6"
                    />
                  )}
                  {outerCount > 0 && (
                    <ellipse
                      data-testid="graph-ring-outer"
                      cx={450} cy={320} rx={ringRadii.outer.rx} ry={ringRadii.outer.ry}
                      fill="none" stroke={pal.faint} strokeOpacity={0.32}
                      strokeWidth={1} strokeDasharray="3 6"
                    />
                  )}
                </g>
                {/* 1. 只画中心边：细直线 + 关系词胶囊在线中点；点线看两人故事链 */}
                {!hideLinks && drawnLinks.map((link, idx) => {
                  const p1 = effectivePositions.get(link.source);
                  const p2 = effectivePositions.get(link.target);
                  if (!p1 || !p2 || !centerId) return null;
                  const otherId = link.source === centerId ? link.target : link.source;
                  const isHoverLink = hoverNodeId === otherId || hoverNodeId === centerId;
                  const isHostile = link.category === 'hostile';
                  const rawStroke = RELATION_CATEGORY_COLORS[link.category] || pal.linkNeutral;
                  const strokeColor = isDark
                    ? mixTokenColor(rawStroke, dsStatic['neutral-0'], 0.32)
                    : rawStroke;
                  const curve = curveOf(link, p1, p2);
                  const n1 = nodeMap.get(link.source);
                  const n2 = nodeMap.get(link.target);
                  const r1 = (n1 ? radiusOf(n1) : 20) + 1;
                  const r2 = (n2 ? radiusOf(n2) : 20) + 1;
                  const a = curve.at(Math.min(0.42, r1 / curve.len));
                  const b = curve.at(Math.max(0.58, 1 - r2 / curve.len));
                  // 胶囊在连线中点附近，多条边/相邻边沿线错开防重叠
                  const samePairIdx = drawnLinks
                    .slice(0, idx)
                    .filter((l) => [l.source, l.target].sort().join('|') === [link.source, link.target].sort().join('|'))
                    .length;
                  const capT = samePairIdx > 0 ? 0.5 + (samePairIdx % 2 === 0 ? -1 : 1) * 0.14 * Math.ceil(samePairIdx / 2)
                    : idx % 2 === 0 ? 0.46 : 0.56;
                  const cap = curve.at(Math.max(0.3, Math.min(0.7, capT)));
                  const capW = String(link.relation).split('').reduce(
                    (acc: number, ch: string) => acc + (/[\x00-\xff]/.test(ch) ? 6 : 10.5), 0,
                  ) + 16;
                  const opacity = hoverNodeId && hoverNodeId !== centerId
                    ? (isHoverLink ? 0.95 : 0.14)
                    : isHostile ? 0.68 : isImportantRelation(link) ? 0.55 : 0.42;
                  return (
                    <g key={`link-${idx}`} ref={(el) => { if (el) linkElsRef.current.set(idx, el); else linkElsRef.current.delete(idx); }} style={{ transition: 'opacity 0.18s' }} opacity={opacity}>
                      <path
                        data-testid="graph-link"
                        d={`M ${a.x} ${a.y} Q ${curve.cx} ${curve.cy} ${b.x} ${b.y}`}
                        fill="none"
                        stroke={strokeColor}
                        strokeWidth={isHoverLink ? 1.8 : isHostile ? 1.3 : 1.1}
                        strokeLinecap="round"
                        pointerEvents="none"
                      />
                      {/* 宽命中区：点线看故事链 */}
                      <path
                        data-testid={`graph-link-hit-${otherId}`}
                        d={`M ${a.x} ${a.y} Q ${curve.cx} ${curve.cy} ${b.x} ${b.y}`}
                        fill="none"
                        stroke="transparent"
                        strokeWidth={16}
                        style={{ cursor: 'pointer' }}
                        onClick={(e) => { e.stopPropagation(); openStory(centerId, otherId); }}
                      >
                        <title>{`${centerNode?.name || ''} 与 ${nodeMap.get(otherId)?.name || otherId}：${link.relation}（点击看两人故事）`}</title>
                      </path>
                      <g
                        data-graph-capsule="1"
                        data-testid={`graph-relation-capsule-${otherId}`}
                        transform={`translate(${cap.x}, ${cap.y})`}
                        style={{ cursor: 'pointer' }}
                        onClick={(e) => { e.stopPropagation(); openStory(centerId, otherId); }}
                      >
                        <rect
                          x={-capW / 2} y={-9.5} width={capW} height={19} rx={9.5}
                          fill={pal.bannerBg}
                          stroke={strokeColor} strokeOpacity={0.75} strokeWidth={1}
                        />
                        <text
                          x={0} y={3.5}
                          fontSize="10.5"
                          fontWeight={isHostile || isHoverLink ? 600 : 500}
                          fill={mixTokenColor(strokeColor, isDark ? dsStatic['neutral-0'] : dsStatic['neutral-900'], 0.18)}
                          textAnchor="middle"
                          pointerEvents="none"
                        >
                          {link.relation}
                        </text>
                      </g>
                    </g>
                  );
                })}

                {/* 2. 人物节点：中心大圆 / 内圈邻居 / 外圈灰白小圆；点人换中心 */}
                {renderNodes.map((node) => {
                  const pos = effectivePositions.get(node.id);
                  if (!pos) return null;
                  const ring = node.id === centerId ? 'center' : innerIdSet.has(node.id) ? 'inner' : 'outer';
                  const isCenter = ring === 'center';
                  const isOuter = ring === 'outer';
                  const isSelected = selectedNodeId === node.id;
                  const isHovered = hoverNodeId === node.id;
                  const isDimmed = Boolean(hoverNodeId) && hoverNodeId !== centerId &&
                    hoverNodeId !== node.id && !isCenter;
                  const factionColor = factionColorMap[node.faction] || dsStatic['neutral-300'];
                  const degree = neighborMap.get(node.id)?.size || 0;
                  const radius = radiusOf(node) + (isHovered && !isCenter ? 2 : 0);
                  const showName = !isOuter || outerCount <= 34 || isHovered || isSelected;
                  return (
                    <g
                      key={`node-${node.id}`}
                      ref={(el) => { if (el) nodeElsRef.current.set(node.id, el); else nodeElsRef.current.delete(node.id); }}
                      data-testid={`character-node-${node.id}`}
                      data-node-id={node.id}
                      data-ring={ring}
                      transform={`translate(${pos.x}, ${pos.y})`}
                      opacity={isDimmed ? 0.35 : 1}
                      style={{
                        cursor: draggingNodeId === node.id ? 'grabbing' : 'pointer',
                        transition: 'opacity 0.18s',
                      }}
                      onMouseDown={(e) => handleNodeMouseDown(e, node)}
                      onMouseEnter={() => { if (!isPanningRef.current && !nodeDragRef.current?.moved) setHoverNodeId(node.id); }}
                      onMouseLeave={() => { if (!isPanningRef.current && !nodeDragRef.current?.moved) setHoverNodeId((prev) => (prev === node.id ? null : prev)); }}
                      onClick={() => handleNodeClick(node)}
                    >
                      <title>
                        {`${node.name}${node.faction ? ` · ${node.faction}` : ''} · ${degree} 条关系${isCenter ? '（中心）' : '（点击换中心）'}`}
                      </title>
                      {locatedNode && locatedNode.id === node.id && (
                        <circle
                          key={`locate-pulse-${locatedNode.at}`}
                          data-testid={`locate-pulse-${node.id}`}
                          r={radius + 5}
                          fill="none"
                          stroke={factionColor}
                          strokeWidth={1.5}
                          pointerEvents="none"
                        >
                          <animate attributeName="r" from={radius + 4} to={radius + 30} dur="0.9s" repeatCount="3" />
                          <animate attributeName="opacity" from={0.85} to={0} dur="0.9s" repeatCount="3" fill="freeze" />
                        </circle>
                      )}
                      {isSelected && !isCenter && (
                        <circle
                          r={radius + 5}
                          fill="none"
                          stroke={dsStatic['brand-500']}
                          strokeOpacity={0.9}
                          strokeWidth={1.6}
                          pointerEvents="none"
                        />
                      )}
                      <circle
                        data-testid={`character-disc-${node.id}`}
                        data-degree={degree}
                        r={radius}
                        fill={isOuter && !isHovered
                          ? (isDark ? dsStatic['neutral-800'] : dsStatic['neutral-50'])
                          : mixTokenColor(factionColor, pal.nodeBase, isCenter ? (isDark ? 0.55 : 0.68) : (isDark ? 0.7 : 0.84))}
                        stroke={isOuter && !isHovered
                          ? (isDark ? dsStatic['neutral-600'] : dsStatic['neutral-300'])
                          : (isDark ? mixTokenColor(factionColor, dsStatic['neutral-0'], 0.22) : factionColor)}
                        strokeOpacity={isOuter ? 0.9 : 0.85}
                        strokeWidth={isCenter ? 2.4 : ring === 'inner' ? 1.6 : 1.1}
                      />
                      <text
                        x={0}
                        y={1}
                        fontSize={isCenter ? 21 : ring === 'inner' ? 13.5 : 10.5}
                        fontWeight={600}
                        fill={isOuter && !isHovered
                          ? pal.muted
                          : mixTokenColor(factionColor, isDark ? dsStatic['neutral-0'] : dsStatic['neutral-900'], isDark ? 0.28 : 0.3)}
                        textAnchor="middle"
                        dominantBaseline="middle"
                        pointerEvents="none"
                      >
                        {String(node.name).charAt(0)}
                      </text>
                      {showName && (
                        <text
                          x={0}
                          y={radius + (isCenter ? 20 : 16)}
                          fontSize={isCenter ? 15 : ring === 'inner' ? 12 : 10.5}
                          fontWeight={isCenter ? 700 : ring === 'inner' ? 600 : 500}
                          fill={isOuter && !isHovered ? pal.muted : pal.name}
                          stroke={pal.labelStroke}
                          strokeWidth={3}
                          strokeOpacity={0.92}
                          paintOrder="stroke"
                          textAnchor="middle"
                          pointerEvents="none"
                        >
                          {node.name}
                        </text>
                      )}
                      {isCenter && (node.role || node.faction) && (
                        <text
                          x={0}
                          y={radius + 37}
                          fontSize="10.5"
                          fill={pal.muted}
                          stroke={pal.labelStroke}
                          strokeWidth={3}
                          strokeOpacity={0.92}
                          paintOrder="stroke"
                          textAnchor="middle"
                          pointerEvents="none"
                        >
                          {node.role}{node.faction ? ` · ${node.faction}` : ''}
                        </text>
                      )}
                    </g>
                  );
                })}
              </g>
            </svg>
          </div>
        ) : (
          /* 花名册表格视图 */
          <div style={{ height: '100%', overflowY: 'auto', padding: '16px' }}>
            <Table
              size="small"
              rowKey="id"
              dataSource={normalizedNodes.filter(
                (n) => !isPlaceholderCharacter(n.name) &&
                  (activeFaction === 'all' || n.faction === activeFaction),
              )}
              pagination={{ pageSize: 12 }}
              columns={[
                {
                  title: '角色姓名',
                  dataIndex: 'name',
                  key: 'name',
                  render: (text, r) => (
                    <Space orientation="horizontal">
                      <UserOutlined style={{ color: factionColorMap[r.faction] }} />
                      <Text strong>{text}</Text>
                      {r.role && <Tag color="blue">{r.role}</Tag>}
                    </Space>
                  ),
                },
                {
                  title: '所属势力',
                  dataIndex: 'faction',
                  key: 'faction',
                  render: (f) => <Tag color={factionColorMap[f] ? 'default' : 'cyan'}>{f}</Tag>,
                },
                {
                  title: '设定简介',
                  dataIndex: 'description',
                  key: 'description',
                  ellipsis: true,
                  render: (d) => d || <Text type="secondary">暂无描述</Text>,
                },
                {
                  title: '关联人数',
                  key: 'relation_count',
                  render: (_, r) => <Tag>{neighborMap.get(r.id)?.size || 0} 人</Tag>,
                },
                {
                  title: '操作',
                  key: 'action',
                  render: (_, r) => (
                    <Space size="small">
                      <Button
                        size="small"
                        type="link"
                        onClick={() => {
                          setViewMode('graph');
                          locateNodeById(r.id);
                        }}
                      >
                        图谱
                      </Button>
                      <Button
                        size="small"
                        type="link"
                        icon={<AimOutlined />}
                        onClick={() => {
                          window.dispatchEvent(
                            new CustomEvent('editor:search-entity', { detail: { keyword: r.name } })
                          );
                          if (onSelectNode) onSelectNode({ ...r, jumpToText: true });
                        }}
                      >
                        正文定位
                      </Button>
                      {onWriteWithCharacter && (
                        <Button
                          size="small"
                          type="link"
                          icon={<EditOutlined />}
                          onClick={() => onWriteWithCharacter(r.name)}
                        >
                          成文
                        </Button>
                      )}
                    </Space>
                  ),
                },
              ]}
            />
          </div>
        )}

        {viewMode === 'graph' && renderDim === '2d' && graphNodes.length > 0 && overview.totalLinks > 0 && (
          <div
            style={{
              position: 'absolute',
              left: 12,
              bottom: 10,
              fontSize: 11,
              color: pal.muted,
              opacity: 0.9,
              pointerEvents: 'none',
              zIndex: DS_Z.control,
            }}
          >
            点人换中心 · 点线看两人故事 · 只画中心关系，点图例增减类别 · 拖动挪位置 · 滚轮缩放
          </div>
        )}

        {/* 左侧两人故事链浮卡（点线/胶囊/底部双选打开） */}
        {storyData && (
          <Card
            size="small"
            data-testid="graph-story-panel"
            title={
              <Space>
                <span>{storyData.a.name}</span>
                <span style={{ color: pal.faint }}>×</span>
                <span>{storyData.b.name}</span>
                <Tag color="blue">两人故事</Tag>
              </Space>
            }
            extra={
              <Button
                type="text"
                size="small"
                icon={<CloseOutlined />}
                aria-label="关闭两人故事"
                onClick={() => setStoryPair(null)}
              />
            }
            style={{
              position: 'absolute',
              top: 16,
              left: 16,
              width: 320,
              maxHeight: '80%',
              overflowY: 'auto',
              backgroundColor: pal.detailBg,
              color: pal.text,
              borderColor: pal.border,
              zIndex: DS_Z.control + 1,
              borderRadius: '8px',
            }}
          >
            <div data-testid="graph-story-relations">
              <Text strong style={{ fontSize: 12 }}>关系（{storyData.relations.length} 条）</Text>
              {storyData.relations.length === 0 ? (
                <div style={{ marginTop: 6 }}>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    两人之间还没有直接关系记录，下面只看共同出场。
                  </Text>
                </div>
              ) : (
                <div style={{ marginTop: 6, display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {storyData.relations.map((l, i) => {
                    const cat = RELATION_CATEGORIES.find((c) => c.key === l.category);
                    return (
                      <div key={i} style={{ fontSize: 12 }}>
                        <Tag style={{ marginInlineEnd: 6 }}>{l.relation}</Tag>
                        {cat && <span style={{ color: cat.color }}>{cat.label}</span>}
                        {l.description ? <span style={{ color: pal.muted }}> · {l.description}</span> : null}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
            <div style={{ marginTop: 12 }} data-testid="graph-story-chapters">
              <Text strong style={{ fontSize: 12 }}>
                共同出场章节（{storyData.commonChapters.length} 章）
              </Text>
              {scanState === 'loading' ? (
                <div style={{ marginTop: 6 }}>
                  <Text type="secondary" style={{ fontSize: 12 }}>正在按正文推断出场章节…</Text>
                </div>
              ) : storyData.commonChapters.length === 0 ? (
                <div style={{ marginTop: 6 }}>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    {novelId && chapterMeta.length > 0
                      ? '正文里暂未找到两人共同出现的章节（按名字/别名匹配推断）。'
                      : '暂无章节数据，无法给出共同出场章节（不编造）。'}
                  </Text>
                </div>
              ) : (
                <div style={{ marginTop: 6, display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                  {storyData.commonChapters.slice(0, 24).map((c) => (
                    <Tag key={c.no} style={{ marginInlineEnd: 0 }}>
                      第{c.no}章{c.title ? ` ${c.title.replace(/^第\d+章\s*/, '')}` : ''}
                    </Tag>
                  ))}
                  {storyData.commonChapters.length > 24 && (
                    <Tag>+{storyData.commonChapters.length - 24} 章</Tag>
                  )}
                </div>
              )}
            </div>
            <div style={{ marginTop: 12, fontSize: 12, color: pal.muted }}>
              首次出现：{storyData.a.name} {storyData.firstA ? `第${storyData.firstA}章` : '无记录'}
              {' · '}{storyData.b.name} {storyData.firstB ? `第${storyData.firstB}章` : '无记录'}
              <div style={{ marginTop: 4 }}>
                口径：显式章节字段优先，其次按正文名字/别名首次出现推断；无记录不编造。
              </div>
            </div>
            <Space style={{ marginTop: 12 }}>
              <Button size="small" onClick={() => locateNodeById(storyData.a.id)}>
                以{storyData.a.name}为中心
              </Button>
              <Button size="small" onClick={() => locateNodeById(storyData.b.id)}>
                以{storyData.b.name}为中心
              </Button>
            </Space>
          </Card>
        )}

        {/* 右侧角色设定详情浮卡 */}
        {activeNode && (
          <Card
            size="small"
            title={
              <Space>
                <UserOutlined style={{ color: factionColorMap[activeNode.faction] }} />
                <span>{activeNode.name}</span>
                <Tag color="purple">{activeNode.faction}</Tag>
                {activeNode.role && <Tag color="blue">{activeNode.role}</Tag>}
              </Space>
            }
            extra={
              <Button
                type="text"
                size="small"
                icon={<CloseOutlined />}
                onClick={() => { setSelectedNodeId(null); setEditingNode(false); }}
              />
            }
            style={{
              position: 'absolute',
              top: 16,
              right: 16,
              width: 320,
              maxHeight: '80%',
              overflowY: 'auto',
              backgroundColor: pal.detailBg,
              color: pal.text,
              borderColor: pal.border,
              zIndex: DS_Z.control,
              borderRadius: '8px',
            }}
          >
            <Paragraph ellipsis={{ rows: 3, expandable: true, symbol: '更多' }}>
              <Text type="secondary">{activeNode.description || '暂无详细背景描述'}</Text>
            </Paragraph>

            {/* 数据层已提供的附加档案（有才显示，不编造）：别名/出场/境界/持有物品/伤势 */}
            {((activeNode.aliases?.length > 0) ||
              activeNode.chapter_count ||
              activeNode.realm ||
              (activeNode.inventory?.length > 0) ||
              activeNode.health_status) && (
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', marginTop: '4px' }}>
                {activeNode.aliases?.length > 0 && (
                  <Tag>别名：{activeNode.aliases.join('、')}</Tag>
                )}
                {activeNode.chapter_count ? <Tag>出场 {activeNode.chapter_count} 章</Tag> : null}
                {activeNode.realm && <Tag color="gold">境界：{activeNode.realm}</Tag>}
                {activeNode.inventory?.length > 0 && (
                  <Tag color="cyan">持有：{activeNode.inventory.join('、')}</Tag>
                )}
                {activeNode.health_status && <Tag color="red">{activeNode.health_status}</Tag>}
              </div>
            )}

            {Array.isArray(activeNode.chapters) && activeNode.chapters.length > 0 && (
              <div style={{ marginTop: 10 }} data-testid="graph-node-chapters">
                <Text strong style={{ fontSize: 12 }}>出场章节：</Text>
                <div style={{ marginTop: 4, display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                  {activeNode.chapters.slice(0, 12).map((ch: any, i: number) => (
                    <Tag key={i} style={{ marginInlineEnd: 0 }}>
                      {typeof ch === 'object' ? (ch.title || `第${ch.chapter_number || ch.no || i + 1}章`) : String(ch)}
                    </Tag>
                  ))}
                  {activeNode.chapters.length > 12 && <Tag>+{activeNode.chapters.length - 12} 章</Tag>}
                </div>
              </div>
            )}

            <div style={{ marginTop: '10px' }} data-testid="graph-node-relations">
              <Text strong style={{ fontSize: '12px' }}>
                一度关联网络 ({normalizedLinks.filter((l) => l.source === activeNode.id || l.target === activeNode.id).length} 条关系):
              </Text>
              <div style={{ marginTop: '6px', display: 'flex', flexDirection: 'column', gap: '6px' }}>
                {normalizedLinks
                  .filter((l) => l.source === activeNode.id || l.target === activeNode.id)
                  .sort((a, b) => Number(b.category === 'hostile') - Number(a.category === 'hostile'))
                  .map((link, idx) => {
                    const otherId = link.source === activeNode.id ? link.target : link.source;
                    const other = nodeMap.get(otherId);
                    const cat = RELATION_CATEGORIES.find((c) => c.key === link.category);
                    return (
                      <div key={`${otherId}-${link.relation}-${idx}`}
                        style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                        <Tag style={{ cursor: 'pointer', marginInlineEnd: 0 }}
                          onClick={() => locateNodeById(otherId)}>
                          {other ? other.name : otherId}
                        </Tag>
                        <Select
                          size="small"
                          style={{ width: 92 }}
                          value={link.relation}
                          showSearch
                          filterOption={pinyinFilterOption}
                          options={RELATION_TYPE_OPTIONS.map((t) => ({ label: t, value: t }))}
                          onChange={(v) => void changeRelationType(link, v)}
                          data-testid={`graph-relation-type-${otherId}`}
                        />
                        {cat && <span style={{ color: cat.color, fontSize: 11 }}>{cat.label}</span>}
                        <Button type="text" size="small" danger icon={<DeleteOutlined />}
                          aria-label={`删除与${other ? other.name : otherId}的关系`}
                          onClick={() => void deleteLink(link)} />
                      </div>
                    );
                  })}
                {activeNeighbors.size === 0 && (
                  <Text type="secondary" style={{ fontSize: 12 }}>暂无关系，用上方「加关系」给他连上</Text>
                )}
              </div>
            </div>

            {/* 改错区：库内人物可改名/简介/势力/定位/删除；推演人物先入库或移除 */}
            {activeNode.source === 'reader' || !activeNode.character_id ? (
              <div style={{ marginTop: 12 }} data-testid="graph-reader-actions">
                <Text type="secondary" style={{ fontSize: 12 }}>
                  这是推演从正文识别的人物，还没进人物库。入库后就能改名、改简介。
                </Text>
                <Space style={{ marginTop: 8 }}>
                  <Button size="small" type="primary" loading={busy} data-testid="graph-import-reader"
                    onClick={() => void importReaderNode(activeNode)}>
                    入库到人物库
                  </Button>
                  <Button size="small" danger loading={busy} data-testid="graph-remove-reader"
                    onClick={() => void removeReaderNode(activeNode)}>
                    从图谱移除
                  </Button>
                </Space>
              </div>
            ) : editingNode ? (
              <div style={{ marginTop: 12, display: 'flex', flexDirection: 'column', gap: 8 }}
                data-testid="graph-edit-form">
                <Input size="small" value={editForm.name} placeholder="名字"
                  data-testid="graph-edit-name"
                  onChange={(e) => setEditForm({ ...editForm, name: e.target.value })} />
                <Input.TextArea size="small" rows={3} value={editForm.description} placeholder="简介"
                  data-testid="graph-edit-description"
                  onChange={(e) => setEditForm({ ...editForm, description: e.target.value })} />
                <Space>
                  <Input size="small" value={editForm.faction} placeholder="势力（可空）" style={{ width: 140 }}
                    onChange={(e) => setEditForm({ ...editForm, faction: e.target.value })} />
                  <Select size="small" value={editForm.role} style={{ width: 110 }}
                    onChange={(v) => setEditForm({ ...editForm, role: v })}
                    options={['主角', '反派', '核心配角', '配角'].map((r) => ({ label: r, value: r }))} />
                </Space>
                <Space>
                  <Button size="small" type="primary" loading={busy} data-testid="graph-edit-save"
                    onClick={() => void saveEditNode(activeNode)}>
                    保存
                  </Button>
                  <Button size="small" onClick={() => setEditingNode(false)}>取消</Button>
                </Space>
              </div>
            ) : (
              <Space style={{ marginTop: 12 }}>
                <Button size="small" icon={<EditOutlined />} data-testid="graph-edit-open"
                  onClick={() => startEditNode(activeNode)}>
                  改名/改简介
                </Button>
                <Button size="small" danger icon={<DeleteOutlined />} data-testid="graph-delete-person"
                  onClick={() => confirmDeleteNode(activeNode)}>
                  删除人物
                </Button>
              </Space>
            )}

            <Space direction="vertical" style={{ width: '100%', marginTop: '14px' }} size={8}>
              <Button
                size="small"
                block
                icon={<AimOutlined />}
                onClick={() => {
                  window.dispatchEvent(
                    new CustomEvent('editor:search-entity', { detail: { keyword: activeNode.name } })
                  );
                  if (onSelectNode) onSelectNode({ ...activeNode, jumpToText: true });
                }}
              >
                在正文中高亮定位
              </Button>
              {onWriteWithCharacter && (
                <Button
                  type="primary"
                  size="small"
                  block
                  icon={<EditOutlined />}
                  onClick={() => onWriteWithCharacter(activeNode.name)}
                >
                  以此角色创作联动
                </Button>
              )}
            </Space>
          </Card>
        )}
      </div>

      {/* 底部栏：章节滑杆截断 + 双选看两人故事 */}
      {viewMode === 'graph' && overview.totalNodes > 0 && (
        <div
          data-testid="graph-bottom-bar"
          style={{
            display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'nowrap',
            padding: '6px 14px 10px', fontSize: 12, color: pal.muted,
            borderTop: `1px solid ${pal.border}`, minWidth: 0, overflowX: 'auto',
          }}
        >
          <span style={{ flexShrink: 0, whiteSpace: 'nowrap' }}>
            章节 {chapterCutoff === null ? '全部' : `≤第${chapterCutoff}章`}
          </span>
          <span data-testid="graph-chapter-slider" style={{ flexShrink: 0, display: 'inline-flex' }}>
          <Slider
            min={1}
            max={Math.max(1, chapterMeta.length)}
            value={chapterCutoff ?? Math.max(1, chapterMeta.length)}
            disabled={chapterMeta.length <= 1}
            style={{ width: compact ? 110 : 190, flexShrink: 0, margin: 0 }}
            tooltip={{ formatter: (v) => (v && v >= chapterMeta.length ? '全部章节' : `只看第${v}章之前`) }}
            onChange={(v) => {
              const next = v >= chapterMeta.length ? null : v;
              setChapterCutoff(next);
              if (next !== null) void ensureChapterScan();
            }}
          />
          </span>
          <span style={{ flexShrink: 0, whiteSpace: 'nowrap' }}>
            {chapterMeta.length <= 1
              ? '暂无多章数据，滑杆不可用'
              : scanState === 'loading'
                ? '正在按正文推断首次出现…'
                : '按首次出现推断截断，无记录不截断'}
          </span>
          <span style={{ flexShrink: 0, marginLeft: 'auto', whiteSpace: 'nowrap' }}>两人故事</span>
          <Select
            showSearch filterOption={pinyinFilterOption} size="small" placeholder="选一人"
            data-testid="graph-story-pick-a"
            style={{ width: compact ? 92 : 130, flexShrink: 0 }}
            value={storyPickA}
            onChange={(v) => setStoryPickA(v)}
            options={normalizedNodes.filter((n) => !isPlaceholderCharacter(n.name))
              .map((n) => ({ label: n.name, value: n.id }))}
          />
          <span style={{ flexShrink: 0, color: pal.faint }}>×</span>
          <Select
            showSearch filterOption={pinyinFilterOption} size="small" placeholder="再选一人"
            data-testid="graph-story-pick-b"
            style={{ width: compact ? 92 : 130, flexShrink: 0 }}
            value={storyPickB}
            onChange={(v) => setStoryPickB(v)}
            options={normalizedNodes.filter((n) => !isPlaceholderCharacter(n.name))
              .map((n) => ({ label: n.name, value: n.id }))}
          />
          <Button
            size="small" type="primary" style={{ flexShrink: 0 }}
            data-testid="graph-story-open"
            disabled={!storyPickA || !storyPickB || storyPickA === storyPickB}
            onClick={() => storyPickA && storyPickB && openStory(storyPickA, storyPickB)}
          >
            看两人故事
          </Button>
        </div>
      )}

      {/* 加人 */}
      <Modal title="加人物" open={addPersonOpen} onCancel={() => setAddPersonOpen(false)}
        okText="加进人物库" cancelText="取消" confirmLoading={busy}
        onOk={async () => {
          if (!addPersonForm.name.trim()) { message.warning('先填名字'); return; }
          const ok = await runGraphAction(
            () => characterGraph3DApi.createCharacter(novelId!, addPersonForm),
            `「${addPersonForm.name.trim()}」已加进人物库`,
          );
          if (ok) { setAddPersonOpen(false); setAddPersonForm({ name: '', description: '', faction: '', role: '配角' }); }
        }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <Input placeholder="名字" value={addPersonForm.name} data-testid="graph-add-person-name"
            onChange={(e) => setAddPersonForm({ ...addPersonForm, name: e.target.value })} />
          <Input.TextArea placeholder="简介（可空）" rows={3} value={addPersonForm.description}
            onChange={(e) => setAddPersonForm({ ...addPersonForm, description: e.target.value })} />
          <Space>
            <Input placeholder="势力（可空）" value={addPersonForm.faction} style={{ width: 180 }}
              onChange={(e) => setAddPersonForm({ ...addPersonForm, faction: e.target.value })} />
            <Select value={addPersonForm.role} style={{ width: 120 }}
              onChange={(v) => setAddPersonForm({ ...addPersonForm, role: v })}
              options={['主角', '反派', '核心配角', '配角'].map((r) => ({ label: r, value: r }))} />
          </Space>
        </div>
      </Modal>

      {/* 加关系 */}
      <Modal title="加关系" open={addRelationOpen} onCancel={() => setAddRelationOpen(false)}
        okText="加上这条关系" cancelText="取消" confirmLoading={busy}
        onOk={async () => {
          if (!addRelationForm.source || !addRelationForm.target) { message.warning('关系两端的人物都要选'); return; }
          const ok = await runGraphAction(
            () => characterGraph3DApi.createRelation(novelId!, addRelationForm),
            '关系已加上',
          );
          if (ok) setAddRelationOpen(false);
        }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <Select showSearch filterOption={pinyinFilterOption} placeholder="人物一" value={addRelationForm.source || undefined}
            data-testid="graph-add-relation-source"
            onChange={(v) => setAddRelationForm({ ...addRelationForm, source: v })}
            options={normalizedNodes.map((n) => ({ label: n.name, value: n.name }))} />
          <Select showSearch filterOption={pinyinFilterOption} placeholder="关系类型" value={addRelationForm.relation_type}
            onChange={(v) => setAddRelationForm({ ...addRelationForm, relation_type: v })}
            options={RELATION_TYPE_OPTIONS.map((t) => ({ label: t, value: t }))} />
          <Select showSearch filterOption={pinyinFilterOption} placeholder="人物二" value={addRelationForm.target || undefined}
            data-testid="graph-add-relation-target"
            onChange={(v) => setAddRelationForm({ ...addRelationForm, target: v })}
            options={normalizedNodes.map((n) => ({ label: n.name, value: n.name }))} />
          <Text type="secondary" style={{ fontSize: 12 }}>
            推演识别、还没入库的人物也能选，选了会自动入库。
          </Text>
        </div>
      </Modal>

      {/* AI 从正文抽人物关系：明示耗模型/正文送模型/预览确认 */}
      <Modal title="AI 从正文抽人物关系" open={extractOpen} width={640}
        onCancel={() => { if (!extractState) setExtractOpen(false); }}
        footer={null}>
        <div data-testid="graph-extract-panel" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <Text type="secondary">
            将逐章把正文送给模型抽人物和关系（共 {extractChapters.length} 章，分批跑，会耗模型额度）。
            只有点「开始抽取」后正文才会送出；结果先预览勾选，确认后才入库，同名自动合并不会重复建。
          </Text>
          {extractState ? (
            <div data-testid="graph-extract-progress">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                <span>正在抽取：已跑 {extractState.done}/{extractState.total} 章 · 已等 {extractState.elapsed} 秒
                  {extractState.queueNote ? ` · ${extractState.queueNote}` : ''}</span>
                <Button size="small" danger data-testid="graph-extract-cancel"
                  onClick={() => { extractCancelRef.current = true; extractAbortRef.current?.abort(); }}>
                  取消
                </Button>
              </div>
              <Progress percent={extractState.total ? Math.round((extractState.done / extractState.total) * 100) : 0} />
            </div>
          ) : (
            <Button type="primary" icon={<RobotOutlined />} data-testid="graph-extract-start"
              disabled={extractChapters.length === 0}
              onClick={() => void runExtract()}>
              开始抽取（{extractChapters.length} 章）
            </Button>
          )}
          {extractPreview && (
            <div data-testid="graph-extract-preview" style={{ maxHeight: 380, overflowY: 'auto' }}>
              <Text strong>预览：{extractPreview.characters.length} 个人物 · {extractPreview.relationships.length} 条关系（勾选的才入库）</Text>
              <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 4 }}>
                {extractPreview.characters.map((c, i) => (
                  <Checkbox key={`c-${c.name}`} checked={c.checked}
                    onChange={(e) => setExtractPreview({
                      ...extractPreview,
                      characters: extractPreview.characters.map((x, j) => j === i ? { ...x, checked: e.target.checked } : x),
                    })}>
                    {c.name}{c.faction ? `（${c.faction}）` : ''}{c.exists ? ' · 已在库，将合并' : ' · 新人物'}
                    {c.description ? ` — ${c.description}` : ''}
                  </Checkbox>
                ))}
                {extractPreview.relationships.map((r, i) => {
                  const cat = RELATION_CATEGORIES.find((x) => x.key === r.category);
                  return (
                    <Checkbox key={`r-${i}`} checked={r.checked}
                      onChange={(e) => setExtractPreview({
                        ...extractPreview,
                        relationships: extractPreview.relationships.map((x, j) => j === i ? { ...x, checked: e.target.checked } : x),
                      })}>
                      {r.source} —{r.relation_type}→ {r.target}
                      {cat ? <span style={{ color: cat.color }}>（{cat.label}）</span> : null}
                      {r.exists ? ' · 已有这条关系' : ''}
                    </Checkbox>
                  );
                })}
              </div>
              <Button type="primary" style={{ marginTop: 12 }} loading={busy}
                disabled={Boolean(extractState)} data-testid="graph-extract-confirm"
                onClick={() => void confirmExtractImport()}>
                确认入库勾选项
              </Button>
            </div>
          )}
        </div>
      </Modal>
    </div>
  );
};

export default CharacterGraph3D;
