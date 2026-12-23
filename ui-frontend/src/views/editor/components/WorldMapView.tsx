import { pinyinFilterOption, searchMatch } from '@/utils/pinyinSearch';
import React, { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Delaunay } from 'd3-delaunay';
import { Button, Checkbox, Empty, Input, Modal, Popconfirm, Select, Space, Spin, Tag, Typography } from 'antd';
import { novelApi } from '@/api/novel';
import { DS_Z } from '@/design-system/tokens/layers';
import { WORLD_MAP_STYLES, WORLD_MAP_STYLES_DARK } from '@/design-system/tokens/worldMapStyles';
import { useSettingsStore } from '@/stores/useSettingsStore';
import {
  contourPath,
  forestPoints,
  generateTerrain,
  peakPoints,
  renderTerrainDataUrl,
  traceRivers,
} from './worldMapTerrain';
import type { WorldMapStyleKey } from '@/design-system/tokens/worldMapStyles';
import type {
  WorldLocationSuggestion,
  WorldMapChange,
  WorldMapEdge,
  WorldMapLayer,
  WorldMapNode,
} from '@/api/novel';

const { Text, Paragraph } = Typography;

/**
 * 世界观地图（真地形版）：陆地形状由高度场等值线决定，不再是
 * 色块肉团。高度场 = 种子化噪声 fBm + 大陆/区域隆起 + 地点锚点
 * 隆起（山川成山脉、水域成湖泊洼地），种子由书决定、同一本书
 * 地形稳定；渲染是分层设色 + 山体阴影（hillshade）的高清栅格，
 * 海岸线/浅海线/等高线/河流/山峰森林符号/势力边界走矢量层，
 * 放大不糊。河流按 D8 汇流从高处流向海/湖；森林按海拔湿度
 * 成片；国家/势力边界是 Voronoi 分区（裁到陆地上）淡色+边界线。
 * - 层级靠「区域分区」表达：下级地点落在所属分区里，父子之间
 *   不画满屏「位于」树线；选中时虚线提示上下级、其余压暗。
 * - 道路/传送画细淡曲线；相邻默认不画（线乱），选中某地点
 *   时才显示与它有关的相邻线；道路太多时只留最重要的。
 * - 地名小字自动避让零重叠；左侧层级树可搜索、点选定位，
 *   点圆点右侧看详情（关联人物/事件/章节）；图钉可拖，
 *   松手保存到后端固定虚拟画布坐标，刷新还在（拖钉不改地形）。
 * - 风格 简洁（默认）/羊皮纸/水墨 真区别：配色、等高线强弱、
 *   海岸墨线、地名字体都不同；底色跟软件主题同步（浅色主题
 *   浅底、深色主题深底，三风格各有浅/深两套），不写死。
 *   SVG 导出真下载（带当前主题配色与地形栅格）。
 * - 数据里没有真实高程，地形是高度场生成的示意，界面明示；
 *   不编造地点。AI 补地点：明示耗模型，结果先预览勾选，
 *   确认才入库；地点少时入口在地图上方醒目提示，空态有一键补全。
 */

export const SPATIAL_PREDICATE_LABELS: Record<string, string> = {
  located_in: '位于',
  contains: '包含',
  adjacent_to: '相邻',
  route: '路线',
  portal: '传送',
};

export function spatialPredicateLabel(predicate: string): string {
  return SPATIAL_PREDICATE_LABELS[predicate] || predicate || '关联';
}

export const LOCATION_TYPES = [
  '大陆', '国家', '州郡', '城市', '村镇', '宗门', '山川',
  '水域', '秘境', '建筑', '势力据点', '妖兽巢穴', '禁地', '药草灵植', '装备宝物', '矿脉', '其他',
];

/** 地点图标种类：宗门城池势力用建筑，危险地点用骷髅兽首警告。
 * 类型没填准时按名字推断（青云宗/临渊城/万妖窟…），不编造地点。 */
export type MapIconKind =
  | 'sect' | 'city' | 'village' | 'cave' | 'pavilion' | 'fortress'
  | 'boss' | 'peak' | 'wave' | 'herb' | 'treasure' | 'ore' | 'dot';


/** 游戏地图式实心剪影图标（48 网格）：分类色主体 + 纸色镂空细节 + 金色点缀。
 * 无圆底，图钉/清单/筛选/图例共用一套；底色细节跟主题走。 */
export const MAP_ICON_ART: Record<Exclude<MapIconKind, 'dot'>, { main: string; detail: string; accent: string }> = {
  sect: { main: 'M24 4l2.2 4.4h-4.4Z M8 16Q24 7 40 16l-3.4-.6H11.4Z M13 17h22v3H13Z M15 20h4v13h-4Z M29 20h4v13h-4Z M21.5 20h5v13h-5Z M11 34h26v3.4H11Z M8.5 39h31v3H8.5Z', detail: 'M22.6 24h2.8v9h-2.8Z', accent: 'M24 10.5l1.8 2.6h-3.6Z' },
  city: { main: 'M7 42V18h5v4h5v-4h14v4h5v-4h5v24Z M5 42h38v3H5Z', detail: 'M20 42V31a4 4.5 0 0 1 8 0v11Z M10 27h4v3h-4Z M34 27h4v3h-4Z M22 24h4v3h-4Z', accent: 'M24 8v10 M24 8l9 3-9 3Z' },
  village: { main: 'M6 26L18 14l12 12-3-.8H9Z M10 25h16v17H10Z M27 32l9-8 9 8-2.4-.6H29.4Z M30 31h12v11H30Z', detail: 'M15.5 42V33h5v9Z M34 42v-6h4v6Z M13 29h4v3.5h-4Z', accent: 'M36 17v7h-3.4v-7Z' },
  cave: { main: 'M4 42L17 12l8 11 6-8 13 27Z', detail: 'M19 42V32a5 6 0 0 1 10 0v10Z', accent: 'M15 18l2.4 3L20 18.6l-2.8-4.6Z' },
  fortress: { main: 'M14 42V16h5v4h10v-4h5v26Z M11 42h26v3H11Z', detail: 'M21 42V33a3 3.6 0 0 1 6 0v9Z M17.5 25h3.4v4h-3.4Z M27.1 25h3.4v4h-3.4Z', accent: 'M24 16V5l10 3.4L24 12Z' },
  pavilion: { main: 'M24 3l2 4h-4Z M9 15Q24 7 39 15l-3-.6H12Z M14 16h20v6H14Z M10 28Q24 20 38 28l-3-.6H13Z M15 29h3.6v13H15Z M29.4 29H33v13h-3.6Z M21.8 29h4.4v13h-4.4Z M12 42h24v3H12Z', detail: 'M17 18.6h4v2.6h-4Z M27 18.6h4v2.6h-4Z', accent: '' },
  boss: { main: 'M10 8Q4 4 3 5q1.4 8 7 11 M38 8q6-4 7-3-1.4 8-7 11 M24 7a14 15 0 0 1 14 15c0 4.4-1.8 7-4 9.2V37h-4.6v4H18.6v-4H14v-5.8C11.8 29 10 26.4 10 22A14 15 0 0 1 24 7Z', detail: 'M15.5 23a3.4 4 0 1 1 6.8 0 3.4 4 0 1 1-6.8 0 M25.7 23a3.4 4 0 1 1 6.8 0 3.4 4 0 1 1-6.8 0 M24 27l-2 4h4Z M20 38h2v3h-2Z M26 38h2v3h-2Z', accent: '' },
  herb: { main: 'M24 43c-1-8-1-14 0-20l3.4.6c-.8 6-.6 12 .6 19.4Z M23 25Q9 26 5 12q14-1.4 18 13Z M25 21q14 1 18-13-14-1.4-18 13Z', detail: '', accent: 'M24 4a3.4 3.4 0 1 1 0 6.8 3.4 3.4 0 1 1 0-6.8' },
  treasure: { main: 'M8 20a16 10 0 0 1 32 0Z M8 20h32v22H8Z', detail: 'M8 25h32v3H8Z M14 14v28h3.4V14.8Z M30.6 14.8V42H34V14Z', accent: 'M21.4 23h5.2v7h-5.2Z M24 27.4a1.5 1.5 0 1 1 0 3 1.5 1.5 0 1 1 0-3' },
  ore: { main: 'M14 43L9 22l8-6 4 27Z M21 43L29 8l11 35Z M33 43l4-18 7 18Z', detail: '', accent: 'M29 8l4 12h-7Z' },
  peak: { main: 'M3 43L19 12l9 13 6-8 11 26Z', detail: 'M15.6 19.4l3.4 2.8 3.2-3.4-3.2-6.8Z M31 22l3 2.4 2.8-3L34 17Z', accent: '' },
  wave: { main: 'M4 20q6-6 12 0t12 0 12 0 4-3v6q-6 6-12 0t-12 0-12 0-4 3Z M4 33q6-6 12 0t12 0 12 0 4-3v6q-6 6-12 0t-12 0-12 0-4 3Z', detail: '', accent: 'M24 4q5 6.4 0 10.4-5-4 0-10.4Z' },
};
export const MAP_ICON_GLYPHS: Record<MapIconKind, string[]> = {
  ...(Object.fromEntries(
    (Object.keys(MAP_ICON_ART) as Array<Exclude<MapIconKind, 'dot'>>).map((k) => [k, [MAP_ICON_ART[k].main]]),
  ) as Record<Exclude<MapIconKind, 'dot'>, string[]>),
  dot: [],
};
/** 类别墨色：实心剪影分类色，危险朱砂、资源青绿、宝物赭金、矿脉黛蓝 */
export function mapIconInk(kind: MapIconKind, dark: boolean): string {
  const light: Partial<Record<MapIconKind, string>> = {
    boss: '#9c3226', herb: '#27694f', treasure: '#8a5f1f', ore: '#4d6285', peak: '#4c5f42', wave: '#2f6185',
  };
  const darkMap: Partial<Record<MapIconKind, string>> = {
    boss: '#d96a55', herb: '#5db894', treasure: '#c99b3f', ore: '#8aa6cc', peak: '#93b184', wave: '#6fa8cc',
  };
  return (dark ? darkMap : light)[kind] || (dark ? '#e6ddc6' : '#2f3548');
}
export function MapIconArt({ kind, ink, paper }: { kind: Exclude<MapIconKind, 'dot'>; ink: string; paper: string }) {
  const art = MAP_ICON_ART[kind];
  return (<>
    <path d={art.main} fill={ink} />
    {art.detail && <path d={art.detail} fill={paper} />}
    {art.accent && <path d={art.accent} fill="#c99b3f" />}
  </>);
}
export function MapGlyph({ kind, size = 18, color }: {
  kind: MapIconKind; size?: number; color?: string; strokeWidth?: number;
}) {
  const ink = color || '#2f3548';
  const paper = ink === '#e6ddc6' || ink === '#d8d2c2' ? '#333a4d' : '#f3ecd9';
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" aria-hidden>
      {kind === 'dot'
        ? <circle cx="24" cy="24" r="6.4" fill={ink} />
        : <MapIconArt kind={kind} ink={ink} paper={paper} />}
    </svg>
  );
}

export function mapIconKind(name: string, locationType?: string | null): MapIconKind {
  const t = locationType || '';
  const n = name || '';
  const byType: Record<string, MapIconKind> = {
    宗门: 'sect', 城市: 'city', 国家: 'city', 村镇: 'village', 秘境: 'cave',
    势力据点: 'fortress', 建筑: 'pavilion', 妖兽巢穴: 'boss', 禁地: 'boss',
    药草灵植: 'herb', 装备宝物: 'treasure', 矿脉: 'ore', 山川: 'peak', 水域: 'wave',
  };
  if (byType[t]) return byType[t];
  if (['妖兽巢穴', '禁地'].includes(t) || /妖兽|boss|Boss|BOSS|禁地|死地|绝地|魔窟|妖窟|兽巢|龙巢|魔巢|鬼域|血池|葬|坟|墓|炼狱/.test(n)) return 'boss';
  if (t === '宗门' || /宗|门派|教派|圣地|道场|仙宫|剑阁|丹塔|书院|学府/.test(n)) return 'sect';
  if (['城市', '国家'].includes(t) || /城|都|京|府城|皇城|王城/.test(n)) return 'city';
  if (t === '村镇' || /村|镇|寨|庄|集市/.test(n)) return 'village';
  if (t === '秘境' || /秘境|洞府|洞天|遗迹|古迹|遗址|宝库|地宫/.test(n)) return 'cave';
  if (t === '势力据点' || /据点|堡|寨垒|营地|要塞|关隘|哨/.test(n)) return 'fortress';
  if (t === '建筑' || /楼|阁|殿|塔|宫|寺|庙|观|坊|商会|拍卖/.test(n)) return 'pavilion';
  if (t === '药草灵植' || /药草|灵植|灵芝|人参|仙草|灵果|药园|灵药|草药/.test(n)) return 'herb';
  if (t === '装备宝物' || /宝物|神器|法宝|灵器|宝剑|神兵|装备|道具|藏宝|宝藏/.test(n)) return 'treasure';
  if (t === '矿脉' || /矿脉|灵石矿|灵矿|矿山|矿洞|晶矿|玉矿/.test(n)) return 'ore';
  if (t === '山川' || /山|峰|岭|崖|谷|原|漠|林|森/.test(n)) return 'peak';
  if (t === '水域' || /河|江|湖|海|潭|泉|溪|岛/.test(n)) return 'wave';
  return 'dot';
}

/** 地图层级：地面 / 天上仙界浮岛 / 地下秘境地宫 / 世界之外虚空异界 */
export type MapRealm = 'ground' | 'sky' | 'under' | 'beyond';
export const MAP_REALMS: Array<{ key: MapRealm; label: string }> = [
  { key: 'ground', label: '地面' },
  { key: 'sky', label: '天上·仙界浮岛' },
  { key: 'under', label: '地下·秘境地宫' },
  { key: 'beyond', label: '世界之外·虚空异界' },
];
export function mapRealmOf(name: string, locationType?: string | null, description?: string | null): MapRealm {
  const text = `${name || ''} ${locationType || ''} ${description || ''}`;
  if (/虚空|异界|界外|混沌|星空|域外|世界之外|诸天|星海|异域/.test(text)) return 'beyond';
  if (/仙界|天宫|天庭|浮岛|云端|九天|天上|云海|凌霄|瑶池/.test(text)) return 'sky';
  if (/地下|地宫|幽冥|黄泉|深渊|地底|冥界|阴间|地狱|溶洞/.test(text)) return 'under';
  return 'ground';
}

/** 固定虚拟画布：图钉存的就是这套坐标，增删节点/刷新都不漂移 */
export const MAP_WIDTH = 1600;
export const MAP_HEIGHT = 1000;

export interface MapRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

interface PlacedNode {
  node: WorldMapNode;
  x: number;
  y: number;
  r: number;
  depth: number;
  /** 所属顶级区域序号（决定底纹颜色）；-1 表示无区域 */
  regionIndex: number;
  /** 本节点自己的领地框（只有带下级的区域节点才有，画底纹用） */
  territory: MapRect | null;
}

export interface WorldMapLayoutOptions {
  /** 排法编号（种子）：同编号同布局；空保持默认区域排布 */
  seed?: number | string;
  /** 兼容旧调用，已无界面旋钮，忽略 */
  spacing?: number;
  /** 重新布局时强制按区域重排（忽略已存图钉位置） */
  forceAuto?: boolean;
}

/** 确定性伪随机（FNV-1a + xorshift），同 seed+id 必同值，不用 Math.random */
function seededUnit(seed: string, id: string): number {
  let h = 2166136261;
  const text = `${seed}::${id}`;
  for (let i = 0; i < text.length; i += 1) {
    h ^= text.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  h ^= h << 13;
  h ^= h >>> 17;
  h ^= h << 5;
  return (h >>> 0) / 4294967295;
}

function parentMapOf(nodes: WorldMapNode[], edges: WorldMapEdge[]): Map<string, string> {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const parentOf = new Map<string, string>();
  for (const e of edges) {
    if (!byId.has(e.source) || !byId.has(e.target) || e.source === e.target) continue;
    if (e.predicate === 'contains') parentOf.set(e.target, e.source);
    else if (e.predicate === 'located_in') parentOf.set(e.source, e.target);
  }
  // 边缺失时用后端 parentId 兜底（清单改父级后边与 parentId 同步写入）
  for (const n of nodes) {
    if (!parentOf.has(n.id) && n.parentId) {
      const pid = `entity:${n.parentId}`;
      if (byId.has(pid) && pid !== n.id) parentOf.set(n.id, pid);
    }
  }
  return parentOf;
}

function sortNodeIds(ids: string[], byId: Map<string, WorldMapNode>): string[] {
  return [...ids].sort((a, b) => {
    const na = byId.get(a)!;
    const nb = byId.get(b)!;
    return (
      nb.importance - na.importance ||
      na.name.localeCompare(nb.name, 'zh') ||
      a.localeCompare(b)
    );
  });
}

/**
 * 确定性区域布局：每个带下级的地点分到一块领地，下级在领地内再分，
 * 面积按子树地点数分——州郡是色块、城市宗门落在所属州里、建筑落在
 * 所属城市/宗门的小块里，一眼是地图分区而不是层级树。
 * 存过位置的图钉按固定画布坐标落点（原样）；排法编号只改变块内
 * 图钉的散布与分块顺序，同编号同布局。
 */
export function layoutWorldMap(
  nodes: WorldMapNode[],
  edges: WorldMapEdge[],
  options: WorldMapLayoutOptions = {},
): { placed: PlacedNode[]; width: number; height: number } {
  const seedText =
    options.seed === undefined || options.seed === '' || options.seed === 0
      ? ''
      : String(options.seed);
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const parentOf = parentMapOf(nodes, edges);
  const childrenOf = new Map<string, string[]>();
  const roots: string[] = [];
  for (const n of nodes) {
    const p = parentOf.get(n.id);
    if (p && p !== n.id) {
      const arr = childrenOf.get(p) || [];
      arr.push(n.id);
      childrenOf.set(p, arr);
    } else {
      roots.push(n.id);
    }
  }
  // 环路兜底：没被任何根覆盖到的节点当根
  const reachable = new Set<string>();
  const mark = (id: string) => {
    if (reachable.has(id)) return;
    reachable.add(id);
    for (const c of childrenOf.get(id) || []) mark(c);
  };
  roots.forEach(mark);
  for (const n of nodes) if (!reachable.has(n.id)) roots.push(n.id);

  const weightCache = new Map<string, number>();
  const weightOf = (id: string, seen: Set<string>): number => {
    if (weightCache.has(id)) return weightCache.get(id)!;
    if (seen.has(id)) return 1;
    seen.add(id);
    const kids = (childrenOf.get(id) || []).filter((k) => !seen.has(k));
    const w = 1 + kids.reduce((sum, k) => sum + weightOf(k, seen), 0);
    weightCache.set(id, w);
    return w;
  };

  const autoPos = new Map<string, { x: number; y: number; depth: number; region: number; territory: MapRect | null }>();

  // 把一块矩形按权重切给若干子块（squarified treemap）：子块尽量接近
  // 方形，州郡是成片的省、不是一根根竖条；块间留缝看界线。
  const splitRect = (rect: MapRect, ids: string[], gap: number): MapRect[] => {
    if (ids.length === 0) return [];
    if (ids.length === 1) return [rect];
    const weights = ids.map((id) => Math.max(1, weightOf(id, new Set())));
    const totalWeight = weights.reduce((a, b) => a + b, 0);
    const areas = weights.map((w) => (w / totalWeight) * rect.w * rect.h);
    const result: MapRect[] = new Array(ids.length);
    let remaining = ids.map((_, i) => i);
    let free: MapRect = { ...rect };
    const worstRatio = (row: number[], side: number) => {
      const sum = row.reduce((s, i) => s + areas[i], 0);
      if (sum <= 0 || side <= 0) return Infinity;
      return Math.max(
        ...row.map((i) => {
          const a = areas[i];
          return Math.max((side * side * a) / (sum * sum), (sum * sum) / (side * side * a));
        }),
      );
    };
    while (remaining.length > 0) {
      const side = Math.min(free.w, free.h);
      const row: number[] = [remaining[0]];
      let i = 1;
      while (
        i < remaining.length &&
        worstRatio([...row, remaining[i]], side) <= worstRatio(row, side)
      ) {
        row.push(remaining[i]);
        i += 1;
      }
      const rowArea = row.reduce((s, idx) => s + areas[idx], 0);
      const isLast = row.length === remaining.length;
      if (free.w >= free.h) {
        // 左侧竖条内上下排
        const stripW = isLast ? free.w : Math.max(64, rowArea / free.h);
        let cy = free.y;
        row.forEach((idx, j) => {
          const h = j === row.length - 1 ? free.y + free.h - cy : Math.max(56, areas[idx] / stripW);
          result[idx] = { x: free.x, y: cy, w: stripW, h };
          cy += h;
        });
        free = { x: free.x + stripW, y: free.y, w: Math.max(40, free.w - stripW), h: free.h };
      } else {
        // 顶部横条内左右排
        const stripH = isLast ? free.h : Math.max(64, rowArea / free.w);
        let cx = free.x;
        row.forEach((idx, j) => {
          const w = j === row.length - 1 ? free.x + free.w - cx : Math.max(56, areas[idx] / stripH);
          result[idx] = { x: cx, y: free.y, w, h: stripH };
          cx += w;
        });
        free = { x: free.x, y: free.y + stripH, w: free.w, h: Math.max(40, free.h - stripH) };
      }
      remaining = remaining.slice(row.length);
    }
    // 块间留缝：每块向内收半个 gap，界线之间露出底色
    return result.map((r) => ({
      x: r.x + gap / 2,
      y: r.y + gap / 2,
      w: Math.max(48, r.w - gap),
      h: Math.max(48, r.h - gap),
    }));
  };

  const orderKids = (ids: string[]): string[] => {
    const sorted = sortNodeIds(ids, byId);
    if (!seedText || sorted.length < 2) return sorted;
    // 种子决定分块左右顺序（确定性洗牌），换排法整张图真的换样子
    return [...sorted].sort(
      (a, b) => seededUnit(seedText, a) - seededUnit(seedText, b),
    );
  };

  let regionCounter = 0;
  const place = (id: string, rect: MapRect, depth: number, regionIn: number, seen: Set<string>) => {
    if (seen.has(id)) return;
    seen.add(id);
    // 一级区域（州郡等）各占一个色号；下级继承所属区域的颜色
    const region = depth === 1 ? regionCounter++ : regionIn;
    const node = byId.get(id)!;
    const kids = orderKids((childrenOf.get(id) || []).filter((k) => !seen.has(k)));
    const jitterSeed = seedText || 'default';
    if (kids.length === 0) {
      // 叶子地点：落在自己小块的中心附近，带一点确定性散布，不排成网格
      const jx = (seededUnit(jitterSeed, id) - 0.5) * Math.min(90, rect.w * 0.36);
      const jy = (seededUnit(`${jitterSeed}#y`, id) - 0.5) * Math.min(70, rect.h * 0.36);
      autoPos.set(id, {
        x: rect.x + rect.w / 2 + jx,
        y: rect.y + rect.h * 0.42 + jy,
        depth,
        region,
        territory: null,
      });
      return;
    }
    // 区域节点：图钉钉在领地顶部（像地图上的区域名），下级分下面的地
    const headerH = depth === 0 ? 64 : depth === 1 ? 54 : 44;
    const headJitter = (seededUnit(jitterSeed, id) - 0.5) * Math.min(120, rect.w * 0.2);
    autoPos.set(id, {
      x: rect.x + rect.w / 2 + headJitter,
      y: rect.y + headerH / 2 + 6,
      depth,
      region,
      territory: rect,
    });
    const pad = depth <= 1 ? 16 : 10;
    const inner: MapRect = {
      x: rect.x + pad,
      y: rect.y + headerH,
      w: Math.max(60, rect.w - pad * 2),
      h: Math.max(60, rect.h - headerH - pad),
    };
    const parts = splitRect(inner, kids, depth <= 1 ? 18 : 12);
    kids.forEach((kid, i) => {
      place(kid, parts[i], depth + 1, region, seen);
    });
    void node;
  };

  const land: MapRect = { x: 98, y: 78, w: MAP_WIDTH - 196, h: MAP_HEIGHT - 156 };
  const sortedRoots = orderKids(roots);
  const rootParts = splitRect(land, sortedRoots, 22);
  const seenAll = new Set<string>();
  sortedRoots.forEach((rootId, i) => {
    place(rootId, rootParts[i], 0, sortedRoots.length === 1 ? 0 : i, seenAll);
  });

  const placed = nodes.map((node) => {
    const auto = autoPos.get(node.id) || {
      x: MAP_WIDTH / 2,
      y: MAP_HEIGHT / 2,
      depth: 0,
      region: 0,
      territory: null,
    };
    // 有存位且没要求重排时用存位；种子/强制重排只在重新布局时改写全部图钉
    const useSaved = Boolean(node.position) && !seedText && !options.forceAuto;
    const x = useSaved ? node.position!.x : auto.x;
    const y = useSaved ? node.position!.y : auto.y;
    const baseR = auto.depth === 0 ? 9 : auto.depth === 1 ? 8 : auto.depth === 2 ? 6.5 : 5;
    return {
      node,
      // 边缘留足标签位：靠边图钉（如孤儿根）标签不被画布裁掉
      x: Math.max(72, Math.min(MAP_WIDTH - 72, x)),
      y: Math.max(52, Math.min(MAP_HEIGHT - 56, y)),
      r: Math.max(4.5, baseR + (node.importance - 3) * 0.7),
      depth: auto.depth,
      regionIndex: auto.region,
      territory: auto.territory,
    };
  });
  return { placed, width: MAP_WIDTH, height: MAP_HEIGHT };
}

export interface LocationTreeNode {
  node: WorldMapNode;
  depth: number;
  children: LocationTreeNode[];
}

/** 地点层级树：与地图同一份父级关系，环路截断、孤儿作根。 */
export function buildLocationTree(
  nodes: WorldMapNode[],
  edges: WorldMapEdge[],
): LocationTreeNode[] {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const parentOf = parentMapOf(nodes, edges);
  const childrenOf = new Map<string, string[]>();
  const roots: string[] = [];
  for (const n of nodes) {
    const parent = parentOf.get(n.id);
    if (parent && parent !== n.id) {
      const arr = childrenOf.get(parent) || [];
      arr.push(n.id);
      childrenOf.set(parent, arr);
    } else roots.push(n.id);
  }
  const seen = new Set<string>();
  const build = (id: string, depth: number): LocationTreeNode | null => {
    if (seen.has(id) || !byId.has(id)) return null;
    seen.add(id);
    const children = sortNodeIds(childrenOf.get(id) || [], byId)
      .map((cid) => build(cid, depth + 1))
      .filter((c): c is LocationTreeNode => c !== null);
    return { node: byId.get(id)!, depth, children };
  };
  const tree = sortNodeIds(roots, byId)
    .map((id) => build(id, 0))
    .filter((c): c is LocationTreeNode => c !== null);
  for (const n of nodes) {
    if (!seen.has(n.id)) {
      const extra = build(n.id, 0);
      if (extra) tree.push(extra);
    }
  }
  return tree;
}

/** 导出用 SVG 序列化：克隆当前图、去掉平移缩放（导出全图）、补 xmlns。 */
export function serializeWorldMapSvg(
  svg: SVGSVGElement,
  width: number,
  height: number,
): string {
  const clone = svg.cloneNode(true) as SVGSVGElement;
  clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
  clone.setAttribute('viewBox', `0 0 ${width} ${height}`);
  clone.setAttribute('width', String(width));
  clone.setAttribute('height', String(height));
  clone.removeAttribute('style');
  clone.removeAttribute('data-testid');
  clone.querySelectorAll('g[transform]').forEach((g) => g.removeAttribute('transform'));
  return new XMLSerializer().serializeToString(clone);
}

/* 地图风格配色在 design-system/tokens/worldMapStyles（内容色，导出需具体值） */
export { WORLD_MAP_STYLES, WORLD_MAP_STYLES_DARK } from '@/design-system/tokens/worldMapStyles';
export type { WorldMapStyleKey } from '@/design-system/tokens/worldMapStyles';

// 换新键：深色版存下的风格选择不再沿用，默认回到「简洁」
const STYLE_STORAGE_KEY = 'libai-world-map-style-v2';

/** 后端中文 detail 优先，不把英文状态码甩给用户 */
function errText(err: any, fallback: string): string {
  const detail =
    err?.response?.data?.detail || err?.response?.data?.message || err?.data?.detail;
  if (typeof detail === 'string' && detail.trim()) return detail;
  const msg = String(err?.message || '');
  return msg && !/^Request failed with status code/.test(msg) ? msg : fallback;
}

function loadStyle(): WorldMapStyleKey {
  try {
    const v = localStorage.getItem(STYLE_STORAGE_KEY);
    if (v === 'parchment' || v === 'ink' || v === 'simple') return v;
  } catch {
    /* 忽略 */
  }
  return 'simple';
}

/* ── 地名标签避让 ──
 * 每个图钉的全名签从 8 个候选方位里挑一个与已放标签/图钉重叠最少的，
 * 层级高、重要的先放。标签框宽按全角字宽估算，导出 SVG 也一致。 */
interface LabelBox {
  id: string;
  x: number;
  y: number;
  w: number;
  h: number;
  fontSize: number;
  anchor: 'start' | 'middle' | 'end';
  textX: number;
  textY: number;
}

function labelFontSize(p: PlacedNode): number {
  // 地图地名层级：大陆大字压区域、州郡中字、小地点小字跟图标，
  // 重要地点再大一号——一眼分清谁是区域谁是地点
  const base = p.depth === 0 ? 24 : p.depth === 1 ? 18.5 : p.depth === 2 ? 15.5 : 13.5;
  return base + Math.max(0, p.node.importance - 4) * 1.2;
}

function labelLetterSpacing(p: PlacedNode): number {
  return p.depth === 0 ? 7 : p.depth === 1 ? 3.5 : 0.6;
}

function computeLabels(placed: PlacedNode[]): Map<string, LabelBox> {
  const ordered = [...placed].sort(
    (a, b) => a.depth - b.depth || b.node.importance - a.node.importance,
  );
  const boxes: LabelBox[] = [];
  const result = new Map<string, LabelBox>();
  const overlapArea = (a: { x: number; y: number; w: number; h: number }, b: { x: number; y: number; w: number; h: number }) => {
    const ox = Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x));
    const oy = Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
    return ox * oy;
  };
  for (const p of ordered) {
    const fontSize = labelFontSize(p);
    const textW = [...p.node.name].reduce(
      (sum, ch) => sum + (/[\x00-\xff]/.test(ch) ? fontSize * 0.58 : fontSize),
      0,
    );
    const w = textW + 8 + labelLetterSpacing(p) * [...p.node.name].length;
    const h = fontSize + 6;
    const gap = Math.max(p.r + 14, 22);
    // 区域名（带领地）优先居中压在图钉下方；普通地点优先右侧
    const candidates: Array<{ x: number; y: number }> = p.territory
      ? [
          { x: p.x - w / 2, y: p.y + gap - 2 },
          { x: p.x + gap, y: p.y - h / 2 },
          { x: p.x - gap - w, y: p.y - h / 2 },
          { x: p.x - w / 2, y: p.y - gap - h + 2 },
        ]
      : [
          { x: p.x + gap, y: p.y - h / 2 },
          { x: p.x - gap - w, y: p.y - h / 2 },
          { x: p.x - w / 2, y: p.y + gap - 2 },
          { x: p.x - w / 2, y: p.y - gap - h + 2 },
          { x: p.x + gap, y: p.y + gap - 4 },
          { x: p.x - gap - w, y: p.y + gap - 4 },
          { x: p.x + gap, y: p.y - gap - h + 4 },
          { x: p.x - gap - w, y: p.y - gap - h + 4 },
        ];
    let best = candidates[0];
    let bestScore = Infinity;
    candidates.forEach((c, idx) => {
      const box = { x: c.x, y: c.y, w, h };
      let score = idx * 24; // 轻微偏好靠前方位
      for (const other of boxes) score += overlapArea(box, other) * 3;
      for (const q of placed) {
        if (q.node.id === p.node.id) continue;
        score += overlapArea(box, {
          x: q.x - q.r - 3,
          y: q.y - q.r - 3,
          w: (q.r + 3) * 2,
          h: (q.r + 3) * 2,
        }) * 2;
      }
      // 浮动控件区软避让：右筛选轨、左上层级条、底部图例/比例尺牌
      if (c.x + w > MAP_WIDTH - 150) score += (c.x + w - MAP_WIDTH + 150) * 7;
      if (c.y < 78 && c.x < 780) score += (78 - c.y) * 7;
      if (c.y + h > MAP_HEIGHT - 84) score += (c.y + h - MAP_HEIGHT + 84) * 7;
      // 出画布重罚
      if (c.x < 8) score += (8 - c.x) * 60;
      if (c.y < 8) score += (8 - c.y) * 60;
      if (c.x + w > MAP_WIDTH - 8) score += (c.x + w - MAP_WIDTH + 8) * 60;
      if (c.y + h > MAP_HEIGHT - 8) score += (c.y + h - MAP_HEIGHT + 8) * 60;
      if (score < bestScore) {
        bestScore = score;
        best = c;
      }
    });
    const box: LabelBox = {
      id: p.node.id,
      x: best.x,
      y: best.y,
      w,
      h,
      fontSize,
      anchor: 'middle',
      textX: best.x + w / 2,
      textY: best.y + h / 2 + fontSize * 0.36,
    };
    boxes.push(box);
    result.set(p.node.id, box);
  }
  // 松弛：贪心选位后仍有重叠的标签互相推开（沿重叠较小的轴），
  // 迭代到零重叠为止；同时避开图钉、钳在画布内。
  for (let iter = 0; iter < 90; iter += 1) {
    let moved = false;
    for (let i = 0; i < boxes.length; i += 1) {
      for (let j = i + 1; j < boxes.length; j += 1) {
        const a = boxes[i];
        const b = boxes[j];
        const ox = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
        const oy = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
        if (ox <= 0.5 || oy <= 0.5) continue;
        moved = true;
        if (ox < oy) {
          const push = (ox / 2 + 1) * (a.x + a.w / 2 <= b.x + b.w / 2 ? -1 : 1);
          a.x += push;
          b.x -= push;
        } else {
          const push = (oy / 2 + 1) * (a.y + a.h / 2 <= b.y + b.h / 2 ? -1 : 1);
          a.y += push;
          b.y -= push;
        }
      }
    }
    for (const box of boxes) {
      box.x = Math.max(6, Math.min(MAP_WIDTH - box.w - 6, box.x));
      box.y = Math.max(6, Math.min(MAP_HEIGHT - box.h - 6, box.y));
      box.textX = box.x + box.w / 2;
      box.textY = box.y + box.h / 2 + box.fontSize * 0.36;
    }
    if (!moved) break;
  }
  return result;
}

/** 开放平滑曲线（河流用） */
function smoothOpenPath(pts: Array<[number, number]>): string {
  if (pts.length < 2) return '';
  let d = `M ${pts[0][0].toFixed(1)} ${pts[0][1].toFixed(1)} `;
  for (let i = 0; i < pts.length - 1; i += 1) {
    const p0 = pts[Math.max(0, i - 1)];
    const p1 = pts[i];
    const p2 = pts[i + 1];
    const p3 = pts[Math.min(pts.length - 1, i + 2)];
    const c1x = p1[0] + (p2[0] - p0[0]) / 6;
    const c1y = p1[1] + (p2[1] - p0[1]) / 6;
    const c2x = p2[0] - (p3[0] - p1[0]) / 6;
    const c2y = p2[1] - (p3[1] - p1[1]) / 6;
    d += `C ${c1x.toFixed(1)} ${c1y.toFixed(1)}, ${c2x.toFixed(1)} ${c2y.toFixed(1)}, ${p2[0].toFixed(1)} ${p2[1].toFixed(1)} `;
  }
  return d;
}

export interface WorldMapViewProps {
  nodes: WorldMapNode[];
  edges: WorldMapEdge[];
  layers?: WorldMapLayer[];
  /** 给了 novelId 才可编辑清单/拖钉存位/AI 补地点；不给为只读 */
  novelId?: string;
  changeLog?: WorldMapChange[];
  /** 递增信号：外部「打开完整世界观地图」按钮触发全屏大图 */
  expandSignal?: number;
  /** 外部定位信号（空间提醒点「定位」）；seq 递增才重新定位 */
  focusNode?: { id: string; seq: number } | null;
  onSendToChat?: (text: string) => void;
  onJumpToChapter?: (chapterNo: number) => void;
  /** 点详情里的事件：跳到时间线页签看该事件 */
  onOpenEvent?: (eventId: number) => void;
  /** 清单增删改/AI 入库后通知外层重拉概览 */
  onChanged?: () => void;
}

interface EditDraft {
  entityId: number | null; // null = 新增
  name: string;
  locationType: string;
  parentId: number | null;
  description: string;
}

export const WorldMapView: React.FC<WorldMapViewProps> = ({
  nodes,
  edges,
  layers = [],
  novelId,
  changeLog = [],
  expandSignal = 0,
  focusNode,
  onSendToChat,
  onJumpToChapter,
  onOpenEvent,
  onChanged,
}) => {
  const editable = Boolean(novelId);
  const [layerFilter, setLayerFilter] = useState<string>('ALL');
  const [showResources, setShowResources] = useState(true);
  const [realm, setRealm] = useState<MapRealm>('ground');
  const [iconFilter, setIconFilter] = useState<string>('ALL');
  const [showRoute, setShowRoute] = useState(true);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [hoverId, setHoverId] = useState<string | null>(null);
  const [seedDraft, setSeedDraft] = useState('');
  const [styleKey, setStyleKey] = useState<WorldMapStyleKey>(loadStyle);
  const [expanded, setExpanded] = useState(false);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [view, setView] = useState({ x: 0, y: 0, k: 1 });
  const [overrides, setOverrides] = useState<Map<string, { x: number; y: number }>>(new Map());
  const [saveNote, setSaveNote] = useState('');
  const [editDraft, setEditDraft] = useState<EditDraft | null>(null);
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState('');
  const [showChanges, setShowChanges] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const [search, setSearch] = useState('');
  const [aiOpen, setAiOpen] = useState(false);
  const [aiPhase, setAiPhase] = useState<'confirm' | 'loading' | 'preview' | 'error'>('confirm');
  const [aiError, setAiError] = useState('');
  const [aiSuggestions, setAiSuggestions] = useState<WorldLocationSuggestion[]>([]);
  const [aiChecked, setAiChecked] = useState<Set<string>>(new Set());
  const treeRef = useRef<HTMLDivElement | null>(null);
  const svgRef = useRef<SVGSVGElement | null>(null);
  // 帧率（2026-12-23）：平移/拖钉/滚轮期间不走 setState 全量重渲染地形 SVG，
  // pointermove 只记坐标、rAF 直写 transform，松手/停滚才提交 state。
  const viewportRef = useRef<SVGGElement | null>(null);
  /* 帧率第二轮（2026-12-23）：平移改走外层 div 的 CSS transform（合成层，
     拖拽中零重绘地形 SVG）。旧实现直写 <g> transform 属性，浏览器每帧
     重绘整幅地形+符号+每钉 drop-shadow，沙箱拖拽 54.7fps。松手提交
     view state 后在 layout effect 里清掉 div 位移，无闪烁。 */
  const panLayerRef = useRef<HTMLDivElement | null>(null);
  const panResetPendingRef = useRef(false);
  const pinElsRef = useRef(new Map<string, SVGGElement>());
  const viewRef = useRef(view);
  useEffect(() => { viewRef.current = view; }, [view]);
  useLayoutEffect(() => {
    if (panResetPendingRef.current) {
      panResetPendingRef.current = false;
      if (panLayerRef.current) panLayerRef.current.style.transform = '';
    }
  }, [view]);
  const dragRafRef = useRef<number | null>(null);
  const wheelCommitRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const applyViewport = () => {
    const v = viewRef.current;
    viewportRef.current?.setAttribute('transform', `translate(${v.x} ${v.y}) scale(${v.k})`);
  };
  const scheduleDragPaint = (paint: () => void) => {
    if (dragRafRef.current !== null) return;
    dragRafRef.current = requestAnimationFrame(() => {
      dragRafRef.current = null;
      paint();
    });
  };
  const dragRef = useRef<{
    kind: 'pan' | 'pin';
    id?: string;
    startClientX: number;
    startClientY: number;
    startViewX: number;
    startViewY: number;
    startPinX: number;
    startPinY: number;
    lastPinX: number;
    lastPinY: number;
    moved: boolean;
  } | null>(null);

  // 底色跟软件主题同步：深色主题用深底配色，不写死浅底
  const isDark = useSettingsStore((s) => s.theme === 'dark');
  const style = (isDark ? WORLD_MAP_STYLES_DARK : WORLD_MAP_STYLES)[styleKey];
  const landMaskId = `wm-land-${useId().replace(/[^a-zA-Z0-9]/g, '')}`;

  useEffect(() => {
    if (expandSignal > 0) setExpanded(true);
  }, [expandSignal]);

  useEffect(() => {
    try {
      localStorage.setItem(STYLE_STORAGE_KEY, styleKey);
    } catch {
      /* 忽略 */
    }
  }, [styleKey]);

  // 外层重拉后，已保存位置进 nodes，本地 override 不再需要
  useEffect(() => {
    setOverrides((prev) => {
      if (prev.size === 0) return prev;
      const next = new Map(prev);
      for (const n of nodes) {
        const o = next.get(n.id);
        if (o && n.position && Math.abs(n.position.x - o.x) < 0.6 && Math.abs(n.position.y - o.y) < 0.6) {
          next.delete(n.id);
        }
      }
      return next.size === prev.size ? prev : next;
    });
  }, [nodes]);

  // 图层只在真有至少两层带节点时才显示（空图层/单图层不占地方）
  const usableLayers = useMemo(
    () =>
      layers.filter(
        (l) => nodes.some((n) => String(n.mapLayerId ?? '') === String(l.id)),
      ),
    [layers, nodes],
  );
  const showLayers = usableLayers.length >= 2;

  const realmCounts = useMemo(() => {
    const c: Record<MapRealm, number> = { ground: 0, sky: 0, under: 0, beyond: 0 };
    for (const n of nodes) c[mapRealmOf(n.name, n.locationType, n.description)] += 1;
    return c;
  }, [nodes]);
  const visibleNodes = useMemo(
    () =>
      nodes.filter(
        (n) =>
          mapRealmOf(n.name, n.locationType, n.description) === realm &&
          (!showLayers || layerFilter === 'ALL' || String(n.mapLayerId ?? '') === layerFilter),
      ),
    [nodes, layerFilter, showLayers, realm],
  );
  const visibleIds = useMemo(() => new Set(visibleNodes.map((n) => n.id)), [visibleNodes]);
  const visibleEdges = useMemo(
    () => edges.filter((e) => visibleIds.has(e.source) && visibleIds.has(e.target)),
    [edges, visibleIds],
  );
  const baseLayout = useMemo(
    () => layoutWorldMap(visibleNodes, visibleEdges),
    [visibleNodes, visibleEdges],
  );
  const { placed, width, height } = useMemo(
    () => ({
      width: baseLayout.width,
      height: baseLayout.height,
      placed: baseLayout.placed.map((p) => {
        const o = overrides.get(p.node.id);
        return o ? { ...p, x: o.x, y: o.y } : p;
      }),
    }),
    [baseLayout, overrides],
  );
  const labels = useMemo(() => computeLabels(placed), [placed]);
  const locationTree = useMemo(() => buildLocationTree(nodes, edges), [nodes, edges]);
  const placedById = useMemo(() => new Map(placed.map((p) => [p.node.id, p])), [placed]);
  const selected = selectedId ? nodes.find((n) => n.id === selectedId) : undefined;
  const nameOf = useCallback(
    (id: string) => nodes.find((n) => n.id === id)?.name || id,
    [nodes],
  );
  const parentOfMap = useMemo(() => parentMapOf(nodes, edges), [nodes, edges]);
  const childrenOfMap = useMemo(() => {
    const map = new Map<string, string[]>();
    parentOfMap.forEach((parent, child) => {
      const arr = map.get(parent) || [];
      arr.push(child);
      map.set(parent, arr);
    });
    return map;
  }, [parentOfMap]);
  // 真实空间关系（相邻/道路/传送/其他）；父子关系靠区域色块，不画线
  const routeEdges = useMemo(
    () =>
      visibleEdges.filter(
        (e) => e.predicate !== 'contains' && e.predicate !== 'located_in',
      ),
    [visibleEdges],
  );
  // 只画重要连接，免得线乱：道路/传送画，相邻默认不画（选中某地点
  // 时才显示与它有关的）；道路/传送超过 16 条只留权重与两端重要度
  // 最高的，选中地点的线永远保留。详情面板里仍列全部道路与相邻。
  const drawnEdges = useMemo(() => {
    const importanceOf = (id: string) => nodes.find((n) => n.id === id)?.importance ?? 3;
    const focus = selectedId || hoverId;
    const main = routeEdges.filter((e) => e.predicate === 'route' || e.predicate === 'portal');
    const ranked = [...main].sort(
      (a, b) =>
        b.weight - a.weight ||
        importanceOf(b.source) + importanceOf(b.target) -
          (importanceOf(a.source) + importanceOf(a.target)) ||
        a.id.localeCompare(b.id),
    );
    const kept = new Set(ranked.slice(0, 16).map((e) => e.id));
    return routeEdges.filter((e) => {
      const touchesFocus = focus && (e.source === focus || e.target === focus);
      if (touchesFocus) return true;
      if (e.predicate === 'adjacent_to') {
        return e.weight >= 2 || (importanceOf(e.source) >= 4 && importanceOf(e.target) >= 4);
      }
      return kept.has(e.id);
    });
  }, [routeEdges, nodes, selectedId, hoverId]);
  const searchHits = useMemo(() => {
    const q = search.trim();
    if (!q) return null;
    return nodes.filter(
      (n) => searchMatch([n.name, n.locationType || ''], q),
    );
  }, [nodes, search]);

  const locateNode = (id: string) => {
    setSelectedId(id);
    const target = nodes.find((n) => n.id === id);
    if (!target) return;
    if (showLayers && layerFilter !== 'ALL' && String(target.mapLayerId ?? '') !== layerFilter) {
      setLayerFilter('ALL');
    }
    const p = placedById.get(id);
    if (p) {
      setView((v) => {
        // 图钉本来就在画面里就不动地图，只高亮；不在才平移过来
        const sx = p.x * v.k + v.x;
        const sy = p.y * v.k + v.y;
        if (sx > 140 && sx < width - 140 && sy > 110 && sy < height - 110) return v;
        const k = Math.max(v.k, 1);
        return { k, x: width / 2 - p.x * k, y: height / 2 - p.y * k };
      });
    }
  };

  useEffect(() => {
    if (focusNode && focusNode.seq > 0) locateNode(focusNode.id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusNode]);

  // 地图点选同步树：选中项滚进树可视区
  useEffect(() => {
    if (!selectedId || !treeRef.current) return;
    const el = Array.from(treeRef.current.querySelectorAll('[data-tree-id]')).find(
      (node) => (node as HTMLElement).dataset.treeId === selectedId,
    );
    if (el && typeof (el as HTMLElement).scrollIntoView === 'function') {
      (el as HTMLElement).scrollIntoView({ block: 'nearest' });
    }
  }, [selectedId]);

  const exportSvg = () => {
    const svg = svgRef.current;
    if (!svg) return;
    const text = serializeWorldMapSvg(svg, width, height);
    const blob = new Blob([text], { type: 'image/svg+xml;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = 'world-map.svg';
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(url);
    setSaveNote('已导出 world-map.svg');
  };

  /* ── 拖钉/平移 ── */
  const clientScale = () => {
    const svg = svgRef.current;
    if (!svg) return 1;
    const rect = svg.getBoundingClientRect();
    return Math.min(rect.width / MAP_WIDTH, rect.height / MAP_HEIGHT) || 1;
  };

  const savePinPosition = async (node: WorldMapNode, x: number, y: number) => {
    if (!editable || !novelId || !node.entityId) {
      setSaveNote('图钉位置只在当前窗口移动（未接后端保存）');
      return;
    }
    setSaveNote(`正在保存「${node.name}」的位置…`);
    try {
      await novelApi.saveWorldMapPositions(novelId, [
        { entityId: node.entityId, x: Math.round(x), y: Math.round(y) },
      ]);
      setSaveNote(`已保存「${node.name}」的位置，刷新还在`);
    } catch (err: any) {
      setSaveNote(`保存位置失败：${errText(err, '请稍后重试')}（图钉先留在原地显示）`);
    }
  };

  const relayout = async (seed: string) => {
    // 重新布局 = 按区域重排全部图钉（忽略旧存位），排完保存
    const result = layoutWorldMap(nodes, edges, { seed, forceAuto: true });
    const next = new Map<string, { x: number; y: number }>();
    for (const p of result.placed) next.set(p.node.id, { x: p.x, y: p.y });
    setOverrides(next);
    setView({ x: 0, y: 0, k: 1 });
    if (!editable || !novelId) {
      setSaveNote(seed ? `已按排法编号 ${seed} 重新布局（未接后端保存）` : '已按区域重新排布（未接后端保存）');
      return;
    }
    setBusy(true);
    try {
      const positions = result.placed
        .filter((p) => p.node.entityId)
        .map((p) => ({ entityId: p.node.entityId!, x: Math.round(p.x), y: Math.round(p.y) }));
      await novelApi.saveWorldMapPositions(novelId, positions);
      setSaveNote(
        seed
          ? `已按排法编号 ${seed} 重新布局并保存（同编号同布局）`
          : '已按区域重新排布并保存',
      );
      onChanged?.();
    } catch (err: any) {
      setSaveNote(`重新布局保存失败：${errText(err, '请稍后重试')}`);
    } finally {
      setBusy(false);
    }
  };

  const nextSeed = () => {
    const cur = parseInt(seedDraft, 10);
    const next = Number.isFinite(cur) ? String(cur + 1) : '1';
    setSeedDraft(next);
    void relayout(next);
  };

  const openAiSuggest = () => {
    setAiPhase('confirm');
    setAiError('');
    setAiOpen(true);
  };

  /* ── 清单编辑 ── */
  const descendantIds = (entityId: number | null): Set<number> => {
    const out = new Set<number>();
    if (!entityId) return out;
    const walkTree = (items: LocationTreeNode[], inside: boolean) => {
      for (const item of items) {
        const isSelf = item.node.entityId === entityId;
        if ((inside || isSelf) && item.node.entityId) out.add(item.node.entityId);
        walkTree(item.children, inside || isSelf);
      }
    };
    walkTree(locationTree, false);
    return out;
  };

  const openCreate = (parent?: WorldMapNode) => {
    setFormError('');
    setEditDraft({
      entityId: null,
      name: '',
      locationType: '城市',
      parentId: parent?.entityId ?? null,
      description: '',
    });
  };

  const openEdit = (node: WorldMapNode) => {
    setFormError('');
    setSelectedId(node.id);
    setEditDraft({
      entityId: node.entityId,
      name: node.name,
      locationType: node.locationType || '其他',
      parentId: node.parentId ?? null,
      description: node.description || '',
    });
  };

  const submitEdit = async () => {
    if (!editDraft || !novelId) return;
    if (!editDraft.name.trim()) {
      setFormError('地点名称不能为空');
      return;
    }
    setBusy(true);
    setFormError('');
    try {
      if (editDraft.entityId === null) {
        const created = await novelApi.createWorldLocation(novelId, {
          name: editDraft.name.trim(),
          locationType: editDraft.locationType,
          parentId: editDraft.parentId,
          description: editDraft.description.trim(),
        });
        if (!created) throw new Error('新增地点没有返回结果，请刷新地图确认');
        setSelectedId(`entity:${created.entity_id}`);
        setSaveNote(`已新增地点「${created.name}」，图上已同步`);
      } else {
        await novelApi.updateWorldLocation(novelId, editDraft.entityId, {
          name: editDraft.name.trim(),
          locationType: editDraft.locationType,
          parentId: editDraft.parentId,
          description: editDraft.description.trim(),
        });
        setSaveNote(`已保存地点「${editDraft.name.trim()}」，图上已同步`);
      }
      setEditDraft(null);
      onChanged?.();
    } catch (err: any) {
      setFormError(errText(err, '保存失败，请稍后重试'));
    } finally {
      setBusy(false);
    }
  };

  const deleteSelected = async (node: WorldMapNode) => {
    if (!novelId || !node.entityId) return;
    setBusy(true);
    try {
      const res = await novelApi.deleteWorldLocation(novelId, node.entityId);
      if (!res) throw new Error('删除没有返回结果，请刷新地图确认');
      setSelectedId(null);
      setEditDraft(null);
      setSaveNote(
        `已删除地点「${res.name}」` +
          (res.children_reparented > 0
            ? `，${res.children_reparented} 个下级地点已上移一层`
            : ''),
      );
      onChanged?.();
    } catch (err: any) {
      setSaveNote(`删除失败：${errText(err, '请稍后重试')}`);
    } finally {
      setBusy(false);
    }
  };

  /* ── AI 补地点 ── */
  const runAiSuggest = async () => {
    if (!novelId) return;
    setAiPhase('loading');
    setAiError('');
    try {
      const suggestions = await novelApi.aiSuggestWorldLocations(novelId);
      setAiSuggestions(suggestions);
      setAiChecked(new Set(suggestions.map((s) => s.name)));
      setAiPhase('preview');
    } catch (err: any) {
      setAiError(errText(err, 'AI 补地点失败，请检查模型配置后重试'));
      setAiPhase('error');
    }
  };

  const confirmAiSuggestions = async () => {
    if (!novelId) return;
    const picked = aiSuggestions.filter((s) => aiChecked.has(s.name));
    if (picked.length === 0) return;
    setBusy(true);
    try {
      const res = await novelApi.batchCreateWorldLocations(
        novelId,
        picked.map((s) => ({
          name: s.name,
          locationType: s.locationType,
          parentName: s.parentName,
          description: s.description,
        })),
        'ai',
      );
      if (!res) throw new Error('入库没有返回结果，请刷新地图确认');
      setAiOpen(false);
      setSaveNote(
        `AI 补地点已入库 ${res.created.length} 个` +
          (res.failed.length > 0
            ? `，${res.failed.length} 个没入库（${res.failed.map((f) => `${f.name}：${f.error}`).join('；')}）`
            : ''),
      );
      onChanged?.();
    } catch (err: any) {
      setAiError(errText(err, '入库失败，请稍后重试'));
      setAiPhase('error');
    } finally {
      setBusy(false);
    }
  };

  // 滚轮缩放须非 passive 才能 preventDefault（不让弹窗跟着滚）
  useEffect(() => {
    const el = svgRef.current;
    if (!el) return;
    const onWheel = (ev: WheelEvent) => {
      ev.preventDefault();
      const v = viewRef.current;
      viewRef.current = {
        ...v,
        k: Math.max(0.35, Math.min(3, v.k * (ev.deltaY < 0 ? 1.12 : 1 / 1.12))),
      };
      applyViewport(); // 滚轮事件频率低，同步直写保证即时跟手
      if (wheelCommitRef.current) clearTimeout(wheelCommitRef.current);
      wheelCommitRef.current = setTimeout(() => setView(viewRef.current), 120);
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, [visibleNodes.length, expanded]);

  const chip = (key: string, label: string, active: boolean, onClick: () => void) => (
    <button
      key={key}
      type="button"
      data-testid={key}
      aria-pressed={active}
      onClick={onClick}
      className="wm-chip"
      style={{
        border: 'none',
        background: active ? 'var(--ds-pill-active-bg)' : 'transparent',
        color: active ? 'var(--ds-text-primary)' : 'var(--ds-text-secondary)',
        borderRadius: 999,
        padding: '4px 13px',
        fontSize: 12.5,
        fontWeight: active ? 600 : 400,
        cursor: 'pointer',
        lineHeight: '20px',
        flexShrink: 0,
        whiteSpace: 'nowrap',
        boxShadow: active ? '0 1px 4px rgba(0,0,0,0.14), inset 0 1px 0 rgba(255,255,255,0.5)' : 'none',
        transition: 'background 160ms, color 160ms, box-shadow 160ms',
      }}
    >
      {label}
    </button>
  );
  const chipGroup = (children: React.ReactNode) => (
    <div
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 2,
        padding: 3,
        borderRadius: 999,
        background: 'var(--ds-pill-bg)',
        flexShrink: 0,
      }}
    >
      {children}
    </div>
  );

  // 地图按 8:5 比例填满画布：宽度决定高度、高度封顶反推最大宽度，
  // 不再出现地图小居中、四周大片空白的未加载感
  const mapMaxWidth = expanded ? 'calc((100vh - 226px) * 1.6)' : 'calc(78vh * 1.6)';
  const fewPlaces = nodes.length < 6;

  /* 工具栏收敛：主行只留风格/AI补地点/缩放/全屏/更多，
   * 排法编号、重新布局、导出、变更记录等次要操作收进「更多」展开行。 */
  const toolbar = (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6, minWidth: 0 }}>
      <div
        data-testid="map-toolbar"
        style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', minWidth: 0, maxWidth: '100%' }}
      >
        {chipGroup(
          (Object.keys(WORLD_MAP_STYLES) as WorldMapStyleKey[]).map((key) =>
            chip(`map-style-${key}`, WORLD_MAP_STYLES[key].label, styleKey === key, () =>
              setStyleKey(key),
            ),
          ),
        )}
        {showLayers && (
          <>
            <Text type="secondary" style={{ fontSize: 12 }}>图层</Text>
            {chipGroup([
              chip('map-layer-ALL', `全部 (${nodes.length})`, layerFilter === 'ALL', () => {
                setLayerFilter('ALL');
                setView({ x: 0, y: 0, k: 1 });
              }),
              ...usableLayers.map((l) =>
                chip(
                  `map-layer-${l.id}`,
                  `${l.name || `图层 ${l.id}`} (${nodes.filter((n) => String(n.mapLayerId ?? '') === String(l.id)).length})`,
                  layerFilter === String(l.id),
                  () => {
                    setLayerFilter(String(l.id));
                    setSelectedId(null);
                    setView({ x: 0, y: 0, k: 1 });
                  },
                ),
              ),
            ])}
          </>
        )}
        <span style={{ flex: '1 1 8px', minWidth: 0 }} />
        {editable && !fewPlaces && (
          <Button
            size="small"
            style={{ flexShrink: 0, whiteSpace: 'nowrap', borderRadius: 999 }}
            data-testid="map-ai-suggest"
            onClick={openAiSuggest}
          >
            AI 补地点（耗模型）
          </Button>
        )}
        {!expanded && (
          <Button
            size="small"
            data-testid="map-toggle-fullscreen"
            style={{ borderRadius: 999, flexShrink: 0 }}
            onClick={() => setExpanded((v) => !v)}
          >
            全屏大图
          </Button>
        )}
        <Button
          size="small"
          style={{ flexShrink: 0, whiteSpace: 'nowrap', borderRadius: 999 }}
          data-testid="map-more-toggle"
          aria-expanded={moreOpen}
          onClick={() => setMoreOpen((v) => !v)}
        >
          更多 {moreOpen ? '▴' : '▾'}
        </Button>
      </div>
      <div
        data-testid="map-more-panel"
        style={{
          display: moreOpen ? 'flex' : 'none',
          alignItems: 'center',
          gap: 6,
          flexWrap: 'wrap',
          padding: '6px 8px',
          border: '1px solid var(--ds-border)',
          borderRadius: 12,
          background: 'var(--ds-surface)',
        }}
      >
        <label
          style={{
            fontSize: 12,
            color: 'var(--ds-text-secondary)',
            display: 'inline-flex',
            alignItems: 'center',
            gap: 4,
            flexShrink: 0,
            whiteSpace: 'nowrap',
          }}
        >
          排法编号
          <input
            data-testid="map-seed-input"
            value={seedDraft}
            onChange={(e) => setSeedDraft(e.target.value)}
            placeholder="空=区域排布"
            style={{
              width: 92,
              height: 24,
              border: '1px solid var(--ds-border)',
              borderRadius: 6,
              padding: '0 6px',
              fontSize: 12,
              background: 'transparent',
              color: 'inherit',
            }}
          />
        </label>
        <Button size="small" style={{ flexShrink: 0, whiteSpace: 'nowrap' }} data-testid="map-relayout" loading={busy} onClick={() => void relayout(seedDraft.trim())}>
          按区域重新布局
        </Button>
        <Button size="small" style={{ flexShrink: 0, whiteSpace: 'nowrap' }} data-testid="map-relayout-next" loading={busy} onClick={nextSeed}>
          换一种排法
        </Button>
        <Checkbox data-testid="map-toggle-resources" checked={showResources} onChange={(e) => setShowResources(e.target.checked)}>
          资源点（药草/宝物/矿脉）
        </Checkbox>
        <Button size="small" style={{ flexShrink: 0, whiteSpace: 'nowrap' }} data-testid="map-export-svg" onClick={exportSvg}>
          导出 SVG
        </Button>
        {changeLog.length > 0 && (
          <Button size="small" style={{ flexShrink: 0, whiteSpace: 'nowrap' }} data-testid="map-change-log-toggle" onClick={() => setShowChanges((v) => !v)}>
            变更记录 ({changeLog.length})
          </Button>
        )}
        <Text type="secondary" style={{ fontSize: 11.5 }}>
          重新布局会按区域重排全部图钉并保存；平时拖图钉松手自动保存。
        </Text>
      </div>
    </div>
  );

  const treeIcon = (node: WorldMapNode) => {
    const kind = mapIconKind(node.name, node.locationType);
    return (
      <span
        aria-hidden
        style={{
          width: 23, height: 23, flexShrink: 0,
          display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
        }}
      >
        <MapGlyph kind={kind} size={16.5} color={mapIconInk(kind, isDark)} />
      </span>
    );
  };
  const typePill = (text: string) => (
    <span
      style={{
        fontSize: 10.5, lineHeight: '17px', padding: '0 7px', borderRadius: 999,
        background: 'var(--ds-pill-bg)', color: 'var(--ds-text-secondary)', flexShrink: 0,
      }}
    >
      {text}
    </span>
  );

  const renderTree = (items: LocationTreeNode[]): React.ReactNode =>
    items.map((item) => {
      const isSel = item.node.id === selectedId;
      const isCollapsed = collapsed.has(item.node.id);
      return (
        <div key={item.node.id}>
          <div
            data-testid={`map-tree-${item.node.id}`}
            data-tree-id={item.node.id}
            data-selected={isSel ? 'true' : undefined}
            role="button"
            tabIndex={0}
            aria-selected={isSel}
            onClick={() => locateNode(item.node.id)}
            onKeyDown={(ev) => {
              if (ev.key === 'Enter' || ev.key === ' ') {
                ev.preventDefault();
                locateNode(item.node.id);
              }
            }}
            className="wm-tree-row"
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 5,
              margin: item.depth === 0 ? '5px 6px 1px' : '1px 6px',
              padding: '4px 7px',
              paddingLeft: 5 + item.depth * 13,
              borderRadius: 9,
              cursor: 'pointer',
              fontSize: 13,
              fontWeight: isSel || item.depth === 0 ? 600 : 400,
              color: isSel ? 'var(--ds-accent)' : 'var(--ds-text-primary)',
              background: isSel ? 'var(--ds-accent-soft)' : 'transparent',
              whiteSpace: 'nowrap',
              transition: 'background 140ms',
            }}
          >
            {item.children.length > 0 ? (
              <button
                type="button"
                aria-label={isCollapsed ? '展开' : '收起'}
                onClick={(ev) => {
                  ev.stopPropagation();
                  setCollapsed((prev) => {
                    const next = new Set(prev);
                    if (next.has(item.node.id)) next.delete(item.node.id);
                    else next.add(item.node.id);
                    return next;
                  });
                }}
                style={{
                  border: 'none',
                  background: 'transparent',
                  cursor: 'pointer',
                  padding: 0,
                  width: 14,
                  color: 'inherit',
                  fontSize: 10,
                  flexShrink: 0,
                }}
              >
                {isCollapsed ? '▸' : '▾'}
              </button>
            ) : (
              <span style={{ width: 14, flexShrink: 0 }} />
            )}
            {treeIcon(item.node)}
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', flex: 1 }}>
              {item.node.name}
            </span>
            {typePill(item.node.locationType || '其他')}
            {editable && (
              <button
                type="button"
                data-testid={`map-tree-edit-${item.node.id}`}
                title={`编辑「${item.node.name}」`}
                onClick={(ev) => {
                  ev.stopPropagation();
                  openEdit(item.node);
                }}
                className="wm-tree-edit"
                style={{
                  border: 'none',
                  background: 'transparent',
                  cursor: 'pointer',
                  padding: '0 2px',
                  color: 'var(--ds-text-secondary)',
                  fontSize: 12,
                  flexShrink: 0,
                  opacity: 0.4,
                  transition: 'opacity 140ms',
                }}
              >
                ✎
              </button>
            )}
          </div>
          {!isCollapsed && renderTree(item.children)}
        </div>
      );
    });

  const treePanel = (
    <div
      data-testid="map-location-tree"
      style={{
        width: expanded ? 284 : 264,
        flexShrink: 0,
        overflow: 'hidden',
        border: '1px solid var(--ds-border)',
        borderRadius: 14,
        background: 'var(--ds-surface)',
        padding: '12px 4px 8px',
        boxSizing: 'border-box',
        display: 'flex',
        flexDirection: 'column',
        boxShadow: '0 2px 14px rgba(0,0,0,0.05)',
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '0 10px 8px',
        }}
      >
        <Text strong style={{ fontSize: 13.5, letterSpacing: 0.5 }}>
          地点清单 ({nodes.length})
        </Text>
        {editable && (
          <Button size="small" data-testid="map-add-location" style={{ borderRadius: 999 }} onClick={() => openCreate()}>
            + 新增地点
          </Button>
        )}
      </div>
      <div style={{ padding: '0 10px 8px' }}>
        <Input
          size="small"
          allowClear
          data-testid="map-search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="搜索地点，点结果定位"
        />
      </div>
      <div ref={treeRef} style={{ overflowY: 'auto', overflowX: 'hidden', flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
        {nodes.length === 0 ? (
          <div style={{ padding: '4px 6px', display: 'flex', flexDirection: 'column', gap: 8 }}>
            <Text type="secondary" style={{ fontSize: 12.5 }}>
              还没有地点。先新增几个，或让 AI 按世界观补一批（先预览、确认才入库），地图上就会出现区域和图钉。
            </Text>
          </div>
        ) : searchHits ? (
          searchHits.length === 0 ? (
            <Text type="secondary" style={{ fontSize: 12.5, padding: '0 6px' }}>
              没找到叫「{search.trim()}」的地点。
            </Text>
          ) : (
            searchHits.map((n) => (
              <div
                key={n.id}
                data-testid={`map-search-hit-${n.id}`}
                role="button"
                tabIndex={0}
                onClick={() => locateNode(n.id)}
                onKeyDown={(ev) => {
                  if (ev.key === 'Enter') locateNode(n.id);
                }}
                className="wm-tree-row"
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                  margin: '1px 6px',
                  padding: '4px 7px',
                  borderRadius: 9,
                  cursor: 'pointer',
                  fontSize: 13,
                  background: n.id === selectedId ? 'var(--ds-accent-soft)' : 'transparent',
                  color: n.id === selectedId ? 'var(--ds-accent)' : 'var(--ds-text-primary)',
                  transition: 'background 140ms',
                }}
              >
                {treeIcon(n)}
                <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {n.name}
                </span>
                <Text type="secondary" style={{ fontSize: 11 }}>
                  {n.locationType || '其他'}
                  {n.parentId ? ` · 位于${nameOf(`entity:${n.parentId}`)}` : ''}
                </Text>
              </div>
            ))
          )
        ) : (
          renderTree(locationTree)
        )}
        <div
          style={{
            marginTop: 'auto', padding: '10px 12px 4px',
            borderTop: '1px solid var(--ds-separator)',
            fontSize: 11.5, lineHeight: '18px', color: 'var(--ds-text-tertiary)',
          }}
        >
          当前层「{MAP_REALMS.find((r) => r.key === realm)?.label}」{visibleNodes.length} 个地点
          <br />
          点清单定位 · 点图标看详情
        </div>
      </div>
    </div>
  );

  /* ── 地图本体 ── */
  const regionColor = (p: PlacedNode) =>
    style.regions[Math.abs(p.regionIndex) % style.regions.length];
  const territoryNodes = [...placed]
    .filter((p) => p.territory && p.depth <= 2)
    .sort((a, b) => a.depth - b.depth);
  const rootCount = placed.filter((p) => p.depth === 0).length;
  const focusId = selectedId || hoverId;
  const focusLinks: Array<{ from: PlacedNode; to: PlacedNode; kind: 'parent' | 'child' }> = [];
  if (focusId && placedById.has(focusId)) {
    const me = placedById.get(focusId)!;
    const parentId = parentOfMap.get(focusId);
    if (parentId && placedById.has(parentId)) {
      focusLinks.push({ from: me, to: placedById.get(parentId)!, kind: 'parent' });
    }
    for (const childId of childrenOfMap.get(focusId) || []) {
      if (placedById.has(childId)) {
        focusLinks.push({ from: me, to: placedById.get(childId)!, kind: 'child' });
      }
    }
  }

  // 地点图标：宗门殿宇/城池城墙/村落小屋/秘境洞府/势力堡寨用建筑，
  // 妖兽 boss 禁地用骷髅警告；简洁线条，底色描边跟主题走。
  const iconSize = (p: PlacedNode) =>
    Math.max(14.5, Math.min(24, p.r * 2.15 + p.node.importance * 1.0));
  const pinShape = (p: PlacedNode, isSel: boolean) => {
    const kind = mapIconKind(p.node.name, p.node.locationType);
    const s = iconSize(p);
    const ink = isSel ? style.selected : mapIconInk(kind, isDark);
    const paper = isDark ? 'rgba(28,32,38,0.92)' : 'rgba(252,250,243,0.94)';
    const x = p.x;
    const y = p.y;
    if (kind === 'dot') {
      const dotR = Math.max(3.8, p.r * 0.8);
      return (
        <g data-map-icon="dot">
          <circle cx={x} cy={y} r={dotR} fill={ink} stroke={paper} strokeWidth={2} />
          {p.depth <= 1 && <circle cx={x} cy={y} r={Math.max(1.6, dotR * 0.34)} fill={paper} opacity={0.9} />}
        </g>
      );
    }
    // 实心剪影图标直接画地图上：无圆底，纸色描边光晕保证地形上可读，大小适中
    const R = Math.max(42, s * 2.5);
    const g = R / 48;
    return (
      <g data-map-icon={kind}>
        <g transform={`translate(${x - 24 * g} ${y - 24 * g}) scale(${g})`}>
          {/* 帧率第二轮：原每钉 CSS drop-shadow 滤镜是重绘大头，改偏移
              剪影副本冒充投影（视觉近似，零滤镜） */}
          <path d={MAP_ICON_ART[kind].main} fill={isDark ? 'rgba(0,0,0,0.55)' : 'rgba(60,50,30,0.35)'} transform="translate(0 1.8)" />
          <path d={MAP_ICON_ART[kind].main} fill="none" stroke={paper} strokeWidth={3.2} strokeLinejoin="round" opacity={0.9} />
          <MapIconArt kind={kind} ink={ink} paper={isDark ? '#2e3a30' : '#f3ecd9'} />
        </g>
      </g>
    );
  };

  /* ── 真地形：高度场生成（种子由书决定，同一本书地形稳定）──
   * 锚点用未拖拽的基础布局：拖图钉只挪钉、不改地形。
   * 数据里没有真实高程，地形是示意，界面与图例明示。 */
  const terrainSeed =
    (realm === 'ground' ? novelId : `${novelId || ''}-${realm}`) ||
    placed.filter((q) => q.depth === 0).map((q) => q.node.id).join('|') ||
    'libai-world';
  const terrain = useMemo(
    () =>
      generateTerrain(
        terrainSeed,
        baseLayout.placed.map((q) => ({
          id: q.node.id,
          x: q.x,
          y: q.y,
          type: q.node.locationType || '其他',
          depth: q.depth,
          importance: q.node.importance,
          territory: q.territory,
        })),
        MAP_WIDTH,
        MAP_HEIGHT,
      ),
    [terrainSeed, baseLayout],
  );
  // 分层设色+山体阴影高清栅格；换风格/主题才重渲染，地形本身不变
  const terrainImage = useMemo(
    () => renderTerrainDataUrl(terrain, style.terrain),
    [terrain, style],
  );
  const coastPath = useMemo(() => contourPath(terrain, terrain.seaLevel), [terrain]);
  const shallowPaths = useMemo(
    () => [terrain.seaLevel - 0.07, terrain.seaLevel - 0.15].map((lv) => contourPath(terrain, lv)),
    [terrain],
  );
  const elevationPaths = useMemo(
    () => [0.13, 0.26, 0.39].map((d) => contourPath(terrain, terrain.seaLevel + d)),
    [terrain],
  );
  // 河流：D8 汇流从高处流向海/湖，汇流越宽线越粗
  const rivers = useMemo(() => traceRivers(terrain), [terrain]);
  // 森林/山峰符号避开图钉与地名，成片不乱
  const symbolAvoid = useMemo(() => {
    const avoid = placed.map((q) => ({ x: q.x, y: q.y, r: 36 }));
    for (const box of labels.values()) {
      avoid.push({
        x: box.x + box.w / 2,
        y: box.y + box.h / 2,
        r: Math.min(54, Math.max(30, box.w * 0.44)),
      });
    }
    return avoid;
  }, [placed, labels]);
  const forestTrees = useMemo(
    () => forestPoints(terrain, symbolAvoid),
    [terrain, symbolAvoid],
  );
  const mountainPeaks = useMemo(
    () => peakPoints(terrain, symbolAvoid.map((a) => ({ ...a, r: Math.min(a.r, 34) }))),
    [terrain, symbolAvoid],
  );
  /* 帧率第二轮：森林/山峰符号原每棵树一个 <path>（数百 DOM 节点），
     合并成单条 path 的子路径串，绘制结果不变，DOM 与样式计算大降。 */
  const forestPathD = useMemo(
    () => forestTrees.map((t) => `M ${t.x.toFixed(1)} ${(t.y - t.h).toFixed(1)} L ${(t.x + t.h * 0.34).toFixed(1)} ${(t.y - t.h * 0.3).toFixed(1)} L ${(t.x + t.h * 0.12).toFixed(1)} ${(t.y - t.h * 0.3).toFixed(1)} L ${(t.x + t.h * 0.12).toFixed(1)} ${t.y.toFixed(1)} L ${(t.x - t.h * 0.12).toFixed(1)} ${t.y.toFixed(1)} L ${(t.x - t.h * 0.12).toFixed(1)} ${(t.y - t.h * 0.3).toFixed(1)} L ${(t.x - t.h * 0.34).toFixed(1)} ${(t.y - t.h * 0.3).toFixed(1)} Z`).join(' '),
    [forestTrees],
  );
  const peaksPathD = useMemo(
    () => mountainPeaks.map((pk) => `M ${(pk.x - pk.w / 2).toFixed(1)} ${pk.y.toFixed(1)} L ${pk.x.toFixed(1)} ${(pk.y - pk.h).toFixed(1)} L ${(pk.x + pk.w / 2).toFixed(1)} ${pk.y.toFixed(1)} Z`).join(' '),
    [mountainPeaks],
  );

  // 国家/势力分区：Voronoi（d3-delaunay）以区域中心为种子，
  // 淡色+边界线，蒙版裁到陆地（湖面不染色）；势力虚线界。
  const washNodes = territoryNodes.filter(
    (q) =>
      q.depth === 1 ||
      ['国家', '宗门', '势力据点'].includes(q.node.locationType || '') ||
      (q.depth === 0 &&
        rootCount > 1 &&
        placed.filter((r) => r.depth === 0).every((r) => r.territory)),
  );
  const territoryCells = useMemo(() => {
    if (washNodes.length === 0) return [];
    const seeds = washNodes.map((q, i) => {
      const t = q.territory;
      const cx = t ? t.x + t.w / 2 : q.x;
      const cy = t ? t.y + t.h / 2 : q.y;
      // 同心种子微错开，Delaunay 不退化
      return [cx + (i % 3) * 0.7, cy + (i % 2) * 0.7] as [number, number];
    });
    if (seeds.length === 1) {
      return [{ node: washNodes[0], points: `0,0 ${MAP_WIDTH},0 ${MAP_WIDTH},${MAP_HEIGHT} 0,${MAP_HEIGHT}` }];
    }
    const voronoi = Delaunay.from(seeds).voronoi([0, 0, MAP_WIDTH, MAP_HEIGHT]);
    return washNodes
      .map((q, i) => {
        const poly = voronoi.cellPolygon(i);
        if (!poly) return null;
        return { node: q, points: poly.map((pt) => `${pt[0].toFixed(1)},${pt[1].toFixed(1)}`).join(' ') };
      })
      .filter((c): c is { node: PlacedNode; points: string } => c !== null);
    // washNodes 每次渲染是新数组，用其 id 串做依赖键
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [washNodes.map((q) => `${q.node.id}:${Math.round(q.x)},${Math.round(q.y)}`).join('|')]);

  const isIconVisible = (q: PlacedNode) => {
    const kind = mapIconKind(q.node.name, q.node.locationType);
    if (!showResources && ['herb', 'treasure', 'ore'].includes(kind)) return false;
    if (iconFilter === 'ALL') return true;
    const cat = ['sect', 'city', 'village', 'pavilion', 'fortress'].includes(kind)
      ? 'building'
      : kind === 'boss'
        ? 'danger'
        : ['herb', 'treasure', 'ore'].includes(kind)
          ? 'resource'
          : ['peak', 'wave', 'cave'].includes(kind)
            ? 'nature'
            : 'other';
    return cat === iconFilter;
  };

  // 点选聚焦：选中地点与其上下级/道路对端保持亮，其余压暗
  const focusNeighborIds = new Set<string>();
  if (selectedId) {
    focusNeighborIds.add(selectedId);
    const parentId = parentOfMap.get(selectedId);
    if (parentId) focusNeighborIds.add(parentId);
    for (const childId of childrenOfMap.get(selectedId) || []) focusNeighborIds.add(childId);
    for (const e of routeEdges) {
      if (e.source === selectedId) focusNeighborIds.add(e.target);
      if (e.target === selectedId) focusNeighborIds.add(e.source);
    }
  }
  const isDimmed = (id: string) => Boolean(selectedId) && !focusNeighborIds.has(id);


  // 拖钉直写 DOM 时，连线/路线/章节徽章同步跟随（几何口径与渲染处一致），松手提交后由 React 接管
  const paintPinLinks = (pinId: string, nx: number, ny: number, ox: number, oy: number) => {
    const svg = svgRef.current;
    if (!svg) return;
    const posOf = (id: string) => (id === pinId ? { x: nx, y: ny } : placedById.get(id));
    svg.querySelectorAll('[data-edge-source]').forEach((g) => {
      const src = g.getAttribute('data-edge-source') || '';
      const tgt = g.getAttribute('data-edge-target') || '';
      if (src !== pinId && tgt !== pinId) return;
      const a = posOf(src);
      const b = posOf(tgt);
      if (!a || !b) return;
      const edge = drawnEdges.find((e) => e.id === g.getAttribute('data-edge-id'));
      const mx = (a.x + b.x) / 2;
      const my = (a.y + b.y) / 2;
      const dx = b.x - a.x;
      const dy = b.y - a.y;
      const dist = Math.max(1, Math.hypot(dx, dy));
      const bend =
        Math.min(edge?.predicate === 'portal' ? 64 : 42, dist * 0.1) *
        (seededUnit('bend', edge?.id || '') > 0.5 ? 1 : -1);
      const cx = mx + (-dy / dist) * bend;
      const cy = my + (dx / dist) * bend;
      const d = `M ${a.x} ${a.y} Q ${cx} ${cy} ${b.x} ${b.y}`;
      g.querySelectorAll('path').forEach((path) => path.setAttribute('d', d));
      const label = g.querySelector('text');
      if (label) {
        label.setAttribute('x', String((a.x + 2 * cx + b.x) / 4));
        label.setAttribute('y', String((a.y + 2 * cy + b.y) / 4 - 4));
      }
    });
    const route = svg.querySelector('[data-map-route]');
    if (route) {
      const stops = [...placed]
        .filter((q) => (q.node.chapters?.length || 0) > 0 && isIconVisible(q))
        .sort((a, b) => Math.min(...a.node.chapters) - Math.min(...b.node.chapters));
      if (stops.some((q) => q.node.id === pinId)) {
        const routeD = smoothOpenPath(
          stops.map((q) => (q.node.id === pinId ? [nx, ny] : [q.x, q.y]) as [number, number]),
        );
        route.querySelectorAll(':scope > path').forEach((path) => path.setAttribute('d', routeD));
        route.querySelector(`[data-route-stop="${CSS.escape(pinId)}"]`)
          ?.setAttribute('transform', `translate(${ox} ${oy})`);
      }
    }
  };

  // 地图浮动控件：玻璃底色跟软件主题同步（深色主题自动深玻璃）。
  // 不用 backdrop-filter：底色已 88% 不透明、模糊几乎看不见，
  // 但平移地图时压在地形上的控件会逐帧重模糊，软件渲染下很贵。
  const glass: React.CSSProperties = {
    background: 'var(--ds-glass-bg)',
    border: '1px solid var(--ds-glass-border)',
    boxShadow: '0 6px 22px rgba(0,0,0,0.14), inset 0 1px 0 rgba(255,255,255,0.35)',
  };
  const realmIcon = (key: MapRealm) => {
    const paths: Record<MapRealm, React.ReactNode> = {
      ground: <path d="M2.5 15.5 L7.5 5 L10.5 9.5 L12 7.5 L15.5 15.5 Z" />,
      sky: <path d="M5.5 14.5 a3.4 3.4 0 1 1 .6-6.7 a4.4 4.4 0 0 1 8.4 1.2 a3 3 0 0 1 -1 5.5 Z" />,
      under: <path d="M3 15.5 L6.5 6 L9 9 L11.5 6 L15 15.5 M7.3 15.5 v-2.8 a1.7 2 0 0 1 3.4 0 v2.8" />,
      beyond: <path d="M9 2.5 L10.4 7.6 L15.5 9 L10.4 10.4 L9 15.5 L7.6 10.4 L2.5 9 L7.6 7.6 Z" />,
    };
    return (
      <svg width="15" height="15" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
        {paths[key]}
      </svg>
    );
  };
  const filterIcon = (key: string) => {
    const paths: Record<string, React.ReactNode> = {
      ALL: (<><circle cx="9" cy="9" r="6.5" /><path d="M9 2.5 V15.5 M2.5 9 H15.5 M4.5 4.5 Q9 7 13.5 4.5 M4.5 13.5 Q9 11 13.5 13.5" /></>),
      building: null, danger: null, resource: null, nature: null,
      route: (<><path d="M4 14.5 Q4 8 9 8.5 Q14 9 14 3.5" strokeDasharray="2.2 2.4" /><circle cx="4" cy="14.5" r="1.7" fill="currentColor" stroke="none" /><circle cx="14" cy="3.5" r="1.7" fill="currentColor" stroke="none" /></>),
    };
    const glyphKind: Record<string, MapIconKind> = { building: 'sect', danger: 'boss', resource: 'herb', nature: 'peak' };
    if (glyphKind[key]) return <MapGlyph kind={glyphKind[key]} size={20} />;
    return (
      <svg width="19" height="19" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.35" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
        {paths[key]}
      </svg>
    );
  };
  const railButton = (
    key: string, label: string, shortLabel: string, active: boolean, onClick: () => void,
  ) => (
    <button
      key={key}
      type="button"
      data-testid={key === 'route' ? 'map-toggle-route' : `map-icon-filter-${key}`}
      aria-pressed={active}
      aria-label={label}
      title={label}
      onClick={onClick}
      className="wm-rail-btn"
      style={{
        border: 'none', background: 'transparent', cursor: 'pointer', padding: '3px 0 2px',
        display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 2.5,
        color: active ? 'var(--ds-accent)' : 'var(--ds-text-secondary)',
        transition: 'color 150ms, transform 150ms',
      }}
    >
      <span
        style={{
          width: 35, height: 35, borderRadius: '50%',
          display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
          background: active ? 'var(--ds-btn-primary-bg)' : 'var(--ds-pill-bg)',
          color: active ? 'var(--ds-btn-primary-fg)' : 'inherit',
          boxShadow: active ? 'var(--ds-btn-primary-shadow)' : 'inset 0 1px 0 rgba(255,255,255,0.4)',
          transition: 'background 150ms, color 150ms, box-shadow 150ms',
        }}
      >
        {filterIcon(key)}
      </span>
      <span style={{ fontSize: 10, lineHeight: '13px', fontWeight: active ? 700 : 400, whiteSpace: 'nowrap' }}>
        {shortLabel}
      </span>
    </button>
  );

  const svgMap = (
    <div
      data-testid="map-canvas"
      data-realm={realm}
      data-style={styleKey}
      data-theme={isDark ? 'dark' : 'light'}
      style={{
        flex: '1 1 0',
        minWidth: 420,
        maxWidth: mapMaxWidth,
        aspectRatio: '8 / 5',
        alignSelf: 'flex-start',
        border: '1px solid var(--ds-border)',
        borderRadius: 16,
        background: style.bg,
        overflow: 'hidden',
        position: 'relative',
        boxShadow: '0 10px 34px rgba(0,0,0,0.13), 0 2px 8px rgba(0,0,0,0.08)',
      }}
    >
      {/* 世界层级：左上浮动分段条（地面/天上/地下/世界之外） */}
      <div
        data-testid="map-realm-tabs"
        style={{
          ...glass,
          position: 'absolute', top: 12, left: 12, zIndex: 3,
          display: 'flex', gap: 2, padding: 3, borderRadius: 999,
        }}
      >
        {MAP_REALMS.map((r) => {
          const active = realm === r.key;
          return (
            <button
              key={r.key}
              type="button"
              data-testid={`map-realm-${r.key}`}
              aria-pressed={active}
              onClick={() => { setRealm(r.key); setSelectedId(null); }}
              className="wm-chip"
              style={{
                border: 'none', cursor: 'pointer', borderRadius: 999,
                padding: '5px 12px', fontSize: 12.5, lineHeight: '18px',
                display: 'inline-flex', alignItems: 'center', gap: 5,
                fontWeight: active ? 700 : 400,
                background: active ? 'var(--ds-btn-primary-bg)' : 'transparent',
                color: active ? 'var(--ds-btn-primary-fg)' : 'var(--ds-text-secondary)',
                boxShadow: active ? 'var(--ds-btn-primary-shadow)' : 'none',
                transition: 'background 160ms, color 160ms, box-shadow 160ms',
                whiteSpace: 'nowrap',
              }}
            >
              {realmIcon(r.key)}
              {r.label}
              <span style={{ fontSize: 11, opacity: 0.75 }}>({realmCounts[r.key]})</span>
            </button>
          );
        })}
      </div>
      {visibleNodes.length === 0 && (
        <div
          style={{
            ...glass,
            position: 'absolute', top: 58, left: 12, zIndex: 3,
            borderRadius: 999, padding: '5px 13px', fontSize: 12,
            color: 'var(--ds-text-secondary)',
          }}
        >
          这一层还没有地点，新增时名字带仙界/地宫/虚空等会自动归到这一层
        </div>
      )}
      {/* 图标筛选轨：右侧竖排圆形图标（燕云式），含主角路线开关 */}
      <div
        data-testid="map-icon-filter"
        style={{
          ...glass,
          position: 'absolute', right: 12, top: 'calc(50% + 34px)', transform: 'translateY(-50%)', zIndex: 3,
          display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 1,
          padding: '8px 7px 7px', borderRadius: 20,
        }}
      >
        {([
          ['放大', '＋', () => setView((v) => ({ ...v, k: Math.min(3, v.k * 1.2) }))],
          ['缩小', '－', () => setView((v) => ({ ...v, k: Math.max(0.35, v.k / 1.2) }))],
          ['复位', '◎', () => setView({ x: 0, y: 0, k: 1 })],
        ] as Array<[string, string, () => void]>).map(([label, glyph, fn]) => (
          <button
            key={label}
            type="button"
            aria-label={label}
            title={label}
            onClick={fn}
            className="wm-zoom-btn"
            style={{
              border: 'none', background: 'transparent', cursor: 'pointer',
              width: 44, height: 27, fontSize: 14.5, lineHeight: '27px', padding: 0,
              color: 'var(--ds-text-primary)', borderRadius: 9,
              transition: 'background 140ms',
            }}
          >
            {glyph}
          </button>
        ))}
        <div style={{ width: 30, height: 1, background: 'var(--ds-separator)', margin: '4px 0' }} />
        {railButton('ALL', '全部图标', '全部', iconFilter === 'ALL', () => setIconFilter('ALL'))}
        {railButton('building', '宗门城池', '宗门城池', iconFilter === 'building', () => setIconFilter('building'))}
        {railButton('danger', '镇守·危险', '危险', iconFilter === 'danger', () => setIconFilter('danger'))}
        {railButton('resource', '药草宝物矿脉', '资源', iconFilter === 'resource', () => setIconFilter('resource'))}
        {railButton('nature', '山川秘境', '山川秘境', iconFilter === 'nature', () => setIconFilter('nature'))}
        <div style={{ width: 30, height: 1, background: 'var(--ds-separator)', margin: '4px 0' }} />
        {railButton('route', '主角路线（按出现章节）', '路线', showRoute, () => setShowRoute((v) => !v))}
      </div>
      {visibleNodes.length > 0 && (
        <div
          data-testid="map-exploration"
          title="有章节记录的地点算已探索"
          style={{
            ...glass,
            position: 'absolute', left: '62%', bottom: 12, transform: 'translateX(-50%)', zIndex: 3,
            display: 'flex', alignItems: 'center', gap: 8,
            borderRadius: 999, padding: '6px 14px', fontSize: 12,
            color: 'var(--ds-text-secondary)', whiteSpace: 'nowrap',
          }}
        >
          <span>探索度</span>
          <span style={{ width: 64, height: 5, borderRadius: 999, background: 'var(--ds-pill-bg)', overflow: 'hidden', display: 'inline-block' }}>
            <span
              style={{
                display: 'block', height: '100%', borderRadius: 999,
                width: `${(visibleNodes.filter((n) => (n.chapters?.length || 0) > 0).length / visibleNodes.length) * 100}%`,
                background: 'var(--ds-btn-primary-bg)', transition: 'width 300ms',
              }}
            />
          </span>
          <span>
            <b style={{ color: 'var(--ds-accent)' }}>
              {Math.round((visibleNodes.filter((n) => (n.chapters?.length || 0) > 0).length / visibleNodes.length) * 100)}%
            </b>
            {' '}{visibleNodes.filter((n) => (n.chapters?.length || 0) > 0).length}/{visibleNodes.length}
          </span>
        </div>
      )}
      <div
        ref={panLayerRef}
        style={{ position: 'absolute', inset: 0, willChange: 'transform' }}
      >
      <svg
        ref={svgRef}
        data-testid="world-map-svg"
        viewBox={`0 0 ${width} ${height}`}
        preserveAspectRatio="xMidYMid meet"
        style={{
          display: 'block',
          position: 'absolute',
          inset: 0,
          width: '100%',
          height: '100%',
          cursor: 'grab',
          touchAction: 'none',
          contain: 'strict',
        }}
        onPointerDown={(e) => {
          dragRef.current = {
            kind: 'pan',
            startClientX: e.clientX,
            startClientY: e.clientY,
            startViewX: view.x,
            startViewY: view.y,
            startPinX: 0,
            startPinY: 0,
            lastPinX: 0,
            lastPinY: 0,
            moved: false,
          };
          (e.currentTarget as SVGSVGElement).setPointerCapture?.(e.pointerId);
        }}
        onPointerMove={(e) => {
          const d = dragRef.current;
          if (!d) return;
          const scale = clientScale();
          const dx = (e.clientX - d.startClientX) / scale;
          const dy = (e.clientY - d.startClientY) / scale;
          if (Math.abs(e.clientX - d.startClientX) + Math.abs(e.clientY - d.startClientY) > 4) {
            d.moved = true;
          }
          if (!d.moved) return;
          if (d.kind === 'pan') {
            viewRef.current = { ...viewRef.current, x: d.startViewX + dx, y: d.startViewY + dy };
            const px = e.clientX - d.startClientX;
            const py = e.clientY - d.startClientY;
            scheduleDragPaint(() => {
              if (panLayerRef.current) {
                panLayerRef.current.style.transform = `translate(${px}px, ${py}px)`;
              }
            });
          } else if (d.id) {
            const nx = Math.max(46, Math.min(MAP_WIDTH - 46, d.startPinX + dx / viewRef.current.k));
            const ny = Math.max(46, Math.min(MAP_HEIGHT - 52, d.startPinY + dy / viewRef.current.k));
            d.lastPinX = nx;
            d.lastPinY = ny;
            const pinId = d.id;
            const ox = nx - d.startPinX;
            const oy = ny - d.startPinY;
            scheduleDragPaint(() => {
              pinElsRef.current.get(pinId)?.setAttribute('transform', `translate(${ox} ${oy})`);
              paintPinLinks(pinId, nx, ny, ox, oy);
            });
          }
        }}
        onPointerUp={() => {
          if (dragRafRef.current !== null) {
            cancelAnimationFrame(dragRafRef.current);
            dragRafRef.current = null;
          }
          const d = dragRef.current;
          dragRef.current = null;
          if (!d) return;
          if (d.kind === 'pan') {
            if (!d.moved) setSelectedId(null);
            else {
              const v = viewRef.current;
              panResetPendingRef.current = true;
              setView((prev) => (prev.x === v.x && prev.y === v.y && prev.k === v.k ? prev : v));
            }
          }
          if (d.kind === 'pin' && d.id) {
            const node = nodes.find((n) => n.id === d.id);
            if (!d.moved) {
              setSelectedId(d.id);
            } else if (node) {
              setSelectedId(d.id);
              // 松手才提交图钉位置（拖动中只直写了 DOM transform）
              const pinId = d.id;
              const pos = { x: d.lastPinX, y: d.lastPinY };
              pinElsRef.current.get(pinId)?.removeAttribute('transform');
              setOverrides((prev) => new Map(prev).set(pinId, pos));
              void savePinPosition(node, pos.x, pos.y);
            }
          }
        }}
      >
        <rect x={0} y={0} width={width} height={height} fill={style.bg} />
        <g ref={viewportRef} style={{ willChange: 'transform' }} transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
          {/* 真地形：分层设色+山体阴影栅格（高清，放大不糊）；
              无 canvas 时用等值线分带填充兜底 */}
          <defs>
            {/* 帧率第二轮：mask 强制离屏 alpha 合成，改 clipPath 裁陆地 */}
            <clipPath id={landMaskId} clipPathUnits="userSpaceOnUse">
              <path d={coastPath} clipRule="evenodd" />
            </clipPath>
          </defs>
          {terrainImage ? (
            <image
              data-testid="map-terrain"
              href={terrainImage}
              x={0}
              y={0}
              width={width}
              height={height}
              preserveAspectRatio="none"
            />
          ) : (
            <g data-testid="map-terrain">
              <path d={coastPath} fill={style.terrain.lowland} fillRule="evenodd" />
              <path d={elevationPaths[0]} fill={style.terrain.hill} fillOpacity={0.75} fillRule="evenodd" />
              <path d={elevationPaths[1]} fill={style.terrain.highland} fillOpacity={0.8} fillRule="evenodd" />
              <path d={elevationPaths[2]} fill={style.terrain.rock} fillOpacity={0.85} fillRule="evenodd" />
            </g>
          )}
          {realm !== 'ground' && (
            <rect data-testid="map-realm-tint" x={0} y={0} width={width} height={height}
              fill={realm === 'sky' ? '#7db8e8' : realm === 'under' ? '#2a2118' : '#5b4a8a'}
              opacity={isDark ? 0.22 : 0.14} style={{ pointerEvents: 'none' }} />
          )}
          {/* 浅海分层线：海岸外两圈等深线 */}
          <g data-testid="map-shallow" fill="none" stroke={style.terrain.shallowLine} strokeLinejoin="round">
            {shallowPaths.map((d, i) => (
              <path key={`shallow-${i}`} d={d} strokeWidth={1} opacity={0.75 - i * 0.25} />
            ))}
          </g>
          {/* 国家/势力 Voronoi 分区：淡色+边界线，裁到陆地 */}
          <g clipPath={`url(#${landMaskId})`}>
            {territoryCells.map(({ node: p, points }) => {
              const isFaction =
                p.depth >= 2 && ['宗门', '势力据点'].includes(p.node.locationType || '');
              return (
                <polygon
                  key={`territory-${p.node.id}`}
                  data-testid="map-territory"
                  data-node={p.node.id}
                  data-kind={isFaction ? 'faction' : 'region'}
                  points={points}
                  fill={regionColor(p).fill}
                  fillOpacity={isFaction ? 0.16 : 0.22}
                  stroke={regionColor(p).dot}
                  strokeWidth={isFaction ? 1.2 : 1.5}
                  strokeOpacity={0.38}
                  strokeDasharray={isFaction ? '6 4' : undefined}
                  strokeLinejoin="round"
                />
              );
            })}
          </g>
          {/* 等高线：羊皮纸最明显、简洁最淡（风格真区别） */}
          <g
            data-testid="map-contours"
            fill="none"
            stroke={style.terrain.contour}
            strokeLinejoin="round"
            opacity={style.terrain.contourOpacity}
          >
            {elevationPaths.map((d, i) => (
              <path key={`contour-${i}`} d={d} strokeWidth={0.9} />
            ))}
          </g>
          {/* 河流：汇流成河，从高处流向海/湖 */}
          <g data-testid="map-rivers" fill="none" stroke={style.river} strokeLinecap="round" strokeLinejoin="round">
            {rivers.map((river, i) => (
              <path
                key={`river-${i}`}
                data-accumulation={Math.round(river.accumulation)}
                d={smoothOpenPath(river.points)}
                strokeWidth={river.width}
                opacity={0.62}
              />
            ))}
          </g>
          {/* 山峰符号：只落在高海拔局部最高点 */}
          <g data-testid="map-mountains">
            <path d={peaksPathD} fill={style.mountainFill} stroke={style.mountain} strokeWidth={1.1} strokeLinejoin="round" opacity={0.85} />
          </g>
          {/* 森林：按海拔湿度成片的小树 */}
          <g data-testid="map-forest">
            <path d={forestPathD} fill={style.forest} opacity={0.72} />
          </g>
          {/* 海岸线：海陆分界描边（水墨最重） */}
          <path
            data-testid="map-land"
            d={coastPath}
            fill="none"
            stroke={style.terrain.coast}
            strokeWidth={styleKey === 'ink' ? 2.4 : 1.9}
            strokeLinejoin="round"
            style={{ pointerEvents: 'none' }}
          />
          {/* 选中/悬停时才提示父子归属（虚线），平时地图保持干净 */}
          {focusLinks.map((link, i) => (
            <line
              key={`focus-${i}`}
              data-testid="map-focus-link"
              x1={link.from.x}
              y1={link.from.y}
              x2={link.to.x}
              y2={link.to.y}
              stroke={style.selected}
              strokeWidth={1.2}
              strokeDasharray="3 5"
              opacity={0.6}
            />
          ))}
          {/* 重要连接：细淡曲线；只有起了名字的道路/传送才标字 */}
          {drawnEdges.map((e) => {
            const a = placedById.get(e.source);
            const b = placedById.get(e.target);
            if (!a || !b || !isIconVisible(a) || !isIconVisible(b)) return null;
            const mx = (a.x + b.x) / 2;
            const my = (a.y + b.y) / 2;
            const dx = b.x - a.x;
            const dy = b.y - a.y;
            const dist = Math.max(1, Math.hypot(dx, dy));
            const bend =
              Math.min(e.predicate === 'portal' ? 64 : 42, dist * 0.1) *
              (seededUnit('bend', e.id) > 0.5 ? 1 : -1);
            const cx = mx + (-dy / dist) * bend;
            const cy = my + (dx / dist) * bend;
            const isPortal = e.predicate === 'portal';
            const isAdjacent = e.predicate === 'adjacent_to';
            const isFocusEdge =
              Boolean(selectedId) && (e.source === selectedId || e.target === selectedId);
            const edgeOpacity = selectedId ? (isFocusEdge ? 1 : 0.12) : 0.42;
            const d = `M ${a.x} ${a.y} Q ${cx} ${cy} ${b.x} ${b.y}`;
            return (
              <g key={e.id} data-testid="map-edge" data-predicate={e.predicate} data-edge-source={e.source} data-edge-target={e.target} data-edge-id={e.id} opacity={edgeOpacity}>
                <path d={d} fill="none" stroke={style.labelHalo} strokeWidth={3.2} strokeLinecap="round" opacity={0.28} />
                <path
                  d={d}
                  fill="none"
                  stroke={isPortal ? style.portal : style.edge}
                  strokeWidth={isFocusEdge ? 1.9 : 1.35}
                  strokeDasharray={isAdjacent ? '1.5 5' : isPortal ? '5 5' : undefined}
                  strokeLinecap="round"
                />
                {e.label && (
                  <text
                    x={(a.x + 2 * cx + b.x) / 4}
                    y={(a.y + 2 * cy + b.y) / 4 - 4}
                    textAnchor="middle"
                    fontSize={11}
                    fontFamily={style.fontFamily}
                    fill={style.edgeLabel}
                    stroke={style.labelHalo}
                    strokeWidth={3}
                    paintOrder="stroke"
                    strokeLinejoin="round"
                    style={{ pointerEvents: 'none' }}
                  >
                    {e.label}
                  </text>
                )}
              </g>
            );
          })}
          {/* 主角路线轨迹：按首次出现章节排序，平滑足迹点线淡雅
              串联（直连红虚线交叉抢眼已弃），章节徽章小号压在图标旁 */}
          {showRoute && (() => {
            const stops = [...placed]
              .filter((q) => (q.node.chapters?.length || 0) > 0 && isIconVisible(q))
              .sort((a, b) => Math.min(...a.node.chapters) - Math.min(...b.node.chapters));
            if (stops.length < 2) return null;
            const routeD = smoothOpenPath(stops.map((q) => [q.x, q.y] as [number, number]));
            return (
              <g data-testid="map-route" data-map-route="1" style={{ pointerEvents: 'none' }}>
                <path d={routeD} fill="none" stroke={style.labelHalo} strokeWidth={4} strokeLinecap="round" opacity={0.22} />
                <path
                  d={routeD}
                  fill="none" stroke={style.selected} strokeWidth={2.3} strokeDasharray="0.1 9.5"
                  strokeLinecap="round" strokeLinejoin="round" opacity={0.42}
                />
                {stops.map((q) => (
                  <g key={q.node.id} data-route-stop={q.node.id}>
                    <circle cx={q.x + 17} cy={q.y - 17} r={9.5} fill={style.labelHalo} fillOpacity={0.92} stroke={style.selected} strokeOpacity={0.75} strokeWidth={1.4} />
                    <text x={q.x + 17} y={q.y - 13.5} textAnchor="middle" fontSize={10.5} fontWeight={700} fill={style.selected}>
                      {Math.min(...q.node.chapters)}
                    </text>
                  </g>
                ))}
              </g>
            );
          })()}
          {/* 圆点图钉 + 名字小字（自动避让，点选聚焦压暗其余） */}
          {[...placed]
            .sort((a, b) => b.depth - a.depth)
            .map((p) => {
              if (!isIconVisible(p)) return null;
              const isSel = p.node.id === selectedId;
              const isHover = p.node.id === hoverId;
              const label = labels.get(p.node.id);
              return (
                <g
                  key={p.node.id}
                  ref={(el) => { if (el) pinElsRef.current.set(p.node.id, el); else pinElsRef.current.delete(p.node.id); }}
                  data-testid={`map-node-${p.node.id}`}
                  data-x={Math.round(p.x)}
                  data-y={Math.round(p.y)}
                  role="button"
                  tabIndex={0}
                  aria-label={`地点 ${p.node.name}`}
                  opacity={isDimmed(p.node.id) ? 0.32 : 1}
                  style={{ cursor: editable ? 'move' : 'pointer', outline: 'none', transition: 'opacity 160ms' }}
                  onClick={() => setSelectedId(p.node.id)}
                  onMouseEnter={() => { if (!dragRef.current?.moved) setHoverId(p.node.id); }}
                  onMouseLeave={() => { if (!dragRef.current?.moved) setHoverId(null); }}
                  onPointerDown={(ev) => {
                    ev.stopPropagation();
                    dragRef.current = {
                      kind: 'pin',
                      id: p.node.id,
                      startClientX: ev.clientX,
                      startClientY: ev.clientY,
                      startViewX: view.x,
                      startViewY: view.y,
                      startPinX: p.x,
                      startPinY: p.y,
                      lastPinX: p.x,
                      lastPinY: p.y,
                      moved: false,
                    };
                    (svgRef.current as SVGSVGElement | null)?.setPointerCapture?.(ev.pointerId);
                  }}
                  onKeyDown={(ev) => {
                    if (ev.key === 'Enter' || ev.key === ' ') {
                      ev.preventDefault();
                      setSelectedId(p.node.id);
                    }
                  }}
                >
                  <title>{`${p.node.name}（${p.node.locationType || '其他'}）${editable ? '，可拖动' : ''}`}</title>
                  {(isSel || isHover) && (
                    <>
                      <circle
                        cx={p.x}
                        cy={p.y}
                        r={iconSize(p) + (isSel ? 13 : 9)}
                        fill={style.selected}
                        opacity={isSel ? 0.1 : 0.06}
                      />
                      <circle
                        data-testid={isSel ? 'map-node-halo' : undefined}
                        cx={p.x}
                        cy={p.y}
                        r={iconSize(p) + (isSel ? 9 : 6)}
                        fill="none"
                        stroke={style.selected}
                        strokeWidth={1.4}
                        strokeDasharray="3.5 4.5"
                        opacity={isSel ? 0.9 : 0.5}
                      />
                    </>
                  )}
                  {pinShape(p, isSel)}
                  {label && (
                    <text
                      x={label.textX}
                      y={label.textY}
                      textAnchor="middle"
                      fontSize={label.fontSize}
                      fontFamily={style.fontFamily}
                      fontWeight={isSel || p.depth === 0 ? 700 : p.depth === 1 ? 600 : 500}
                      letterSpacing={labelLetterSpacing(p)}
                      fill={isSel ? style.selected : style.labelColor}
                      stroke={style.labelHalo}
                      strokeOpacity={0.92}
                      strokeWidth={p.depth <= 1 ? 5.5 : 4.5}
                      paintOrder="stroke"
                      strokeLinejoin="round"
                      style={{ pointerEvents: 'none' }}
                    >
                      {p.node.name}
                    </text>
                  )}
                </g>
              );
            })}
        </g>
        {/* 成品画框：双线框 + 四角饰 + 边缘暗角（不随平移缩放，导出同款） */}
        <defs>
          <radialGradient id={`${landMaskId}-vig`} cx="50%" cy="46%" r="78%">
            <stop offset="72%" stopColor={style.bg} stopOpacity={0} />
            <stop offset="100%" stopColor={style.bg} stopOpacity={0.32} />
          </radialGradient>
        </defs>
        <rect x={0} y={0} width={width} height={height} fill={`url(#${landMaskId}-vig)`} style={{ pointerEvents: 'none' }} />
        <g data-testid="map-frame" fill="none" stroke={style.decor} style={{ pointerEvents: 'none' }}>
          <rect x={11} y={11} width={width - 22} height={height - 22} strokeWidth={1.5} opacity={0.95} />
          <rect x={18} y={18} width={width - 36} height={height - 36} strokeWidth={0.8} opacity={0.6} />
          <g stroke={style.edgeLabel} strokeWidth={2.2} strokeLinecap="round" opacity={0.85}>
            <path d="M 11 44 V 11 H 44" />
            <path d={`M ${width - 44} 11 H ${width - 11} V 44`} />
            <path d={`M ${width - 11} ${height - 44} V ${height - 11} H ${width - 44}`} />
            <path d={`M 44 ${height - 11} H 11 V ${height - 44}`} />
          </g>
        </g>
        {/* 指北针：双环刻度 + 四芒星针，北字压顶 */}
        <g data-testid="map-compass" style={{ pointerEvents: 'none' }}>
          <circle cx={width - 74} cy={84} r={35} fill={style.labelHalo} fillOpacity={0.88} stroke={style.decor} strokeWidth={1.2} />
          <circle cx={width - 74} cy={84} r={28.5} fill="none" stroke={style.decor} strokeWidth={0.8} strokeDasharray="2 4.5" opacity={0.8} />
          <path d={`M ${width - 74} 54 L ${width - 67.5} 84 L ${width - 74} 78.5 L ${width - 80.5} 84 Z`} fill={style.selected} opacity={0.92} />
          <path d={`M ${width - 74} 114 L ${width - 67.5} 84 L ${width - 74} 89.5 L ${width - 80.5} 84 Z`} fill={style.decor} />
          <path d={`M ${width - 44} 84 L ${width - 74} 78.5 L ${width - 74} 89.5 Z`} fill={style.edgeLabel} opacity={0.55} />
          <path d={`M ${width - 104} 84 L ${width - 74} 78.5 L ${width - 74} 89.5 Z`} fill={style.edgeLabel} opacity={0.55} />
          <circle cx={width - 74} cy={84} r={3.2} fill={style.labelHalo} stroke={style.edgeLabel} strokeWidth={1.1} />
          <text
            x={width - 74}
            y={40}
            textAnchor="middle"
            fontSize={15}
            fontFamily={style.fontFamily}
            fontWeight={700}
            fill={style.labelColor}
            stroke={style.labelHalo}
            strokeWidth={3.5}
            paintOrder="stroke"
            strokeLinejoin="round"
          >
            北
          </text>
        </g>
        {/* 图例牌：左下半透明牌面，图标+字成套（导出同款） */}
        <g data-testid="map-legend" fontSize={13.5} fontFamily={style.fontFamily} fill={style.labelColor} style={{ pointerEvents: 'none' }}>
          <rect x={30} y={height - 66} width={800} height={42} rx={13} fill={style.labelHalo} fillOpacity={0.88} stroke={style.decor} strokeWidth={1} />
          <g transform={`translate(42 ${height - 62}) scale(0.72)`}>
            <MapIconArt kind="sect" ink={mapIconInk('sect', isDark)} paper={isDark ? '#2e3a30' : '#f3ecd9'} />
          </g>
          <text x={78} y={height - 40}>宗门城池</text>
          <g data-testid="map-legend-boss" transform={`translate(146 ${height - 62}) scale(0.72)`}><MapIconArt kind="boss" ink={mapIconInk('boss', isDark)} paper={isDark ? '#2e3a30' : '#f3ecd9'} /></g>
          <text x={186} y={height - 40}>危险</text>
          <g data-testid="map-legend-resource" transform={`translate(228 ${height - 62}) scale(0.72)`}><MapIconArt kind="herb" ink={mapIconInk('herb', isDark)} paper={isDark ? '#2e3a30' : '#f3ecd9'} /></g>
          <text x={264} y={height - 40}>资源</text>
          <path d={`M 316 ${height - 30} L 326 ${height - 48} L 336 ${height - 30} Z`} fill={style.mountainFill} stroke={style.mountain} strokeWidth={1.2} strokeLinejoin="round" />
          <text x={342} y={height - 40}>山川</text>
          <path d={`M 392 ${height - 40} q 8 -7 16 0 q 8 7 16 0`} fill="none" stroke={style.river} strokeWidth={2} strokeLinecap="round" opacity={0.75} />
          <text x={430} y={height - 40}>河流</text>
          <path d={`M 478 ${height - 52} L 484 ${height - 41} L 481 ${height - 41} L 481 ${height - 30} L 475 ${height - 30} L 475 ${height - 41} L 472 ${height - 41} Z`} fill={style.forest} opacity={0.85} />
          <text x={490} y={height - 40}>森林</text>
          <rect x={540} y={height - 53} width={20} height={20} rx={6} fill={style.regions[0].fill} stroke={style.regions[0].stroke} strokeWidth={1.3} />
          <text x={566} y={height - 40}>区域</text>
          <rect x={612} y={height - 53} width={20} height={20} rx={6} fill={style.regions[0].fill} fillOpacity={0.4} stroke={style.regions[0].dot} strokeWidth={1.2} strokeDasharray="4.5 3.5" />
          <text x={638} y={height - 40}>势力</text>
          <path d={`M 682 ${height - 43} L 710 ${height - 43}`} stroke={style.edge} strokeWidth={1.8} strokeLinecap="round" />
          <text x={716} y={height - 40}>道路</text>
          <path d={`M 762 ${height - 43} L 790 ${height - 43}`} stroke={style.portal} strokeWidth={1.8} strokeDasharray="5 4" strokeLinecap="round" />
          <text x={796} y={height - 40}>传送</text>
        </g>
        {/* 比例尺牌：右下分段标尺 + 示意明示 */}
        <g data-testid="map-scale" fontFamily={style.fontFamily} style={{ pointerEvents: 'none' }}>
          <rect x={width - 318} y={height - 66} width={288} height={42} rx={13} fill={style.labelHalo} fillOpacity={0.88} stroke={style.decor} strokeWidth={1} />
          <g transform={`translate(${width - 298} ${height - 45})`}>
            <rect x={0} y={6} width={42} height={6} fill={style.labelColor} opacity={0.75} />
            <rect x={42} y={6} width={42} height={6} fill={style.labelHalo} stroke={style.labelColor} strokeOpacity={0.6} strokeWidth={0.9} />
            <rect x={84} y={6} width={42} height={6} fill={style.labelColor} opacity={0.75} />
            <text x={0} y={1} fontSize={10.5} fill={style.edgeLabel}>0</text>
            <text x={126} y={1} fontSize={10.5} fill={style.edgeLabel} textAnchor="end">示意</text>
          </g>
          <text x={width - 158} y={height - 40} fontSize={12.5} fill={style.edgeLabel}>
            地形示意 · 非真实高程
          </text>
        </g>
      </svg>
      </div>
      {nodes.length === 0 && (
        <div
          data-testid="map-empty-overlay"
          style={{
            position: 'absolute',
            inset: 0,
            display: 'flex',
            flexDirection: 'column',
            alignItems: 'center',
            justifyContent: 'center',
            gap: 10,
            textAlign: 'center',
            padding: 24,
          }}
        >
          <Text strong style={{ fontSize: 17 }}>
            这张地图还没有地点
          </Text>
          <Text type="secondary" style={{ fontSize: 13, maxWidth: 420 }}>
            新增几个地点，或让 AI 按现有世界观补一批——先预览勾选，确认才入库。
          </Text>
          {editable && (
            <Space>
              <Button type="primary" size="large" data-testid="map-empty-ai-overlay" onClick={openAiSuggest}>
                一键 AI 补地点
              </Button>
              <Button size="large" onClick={() => openCreate()}>
                手动新增地点
              </Button>
            </Space>
          )}
        </div>
      )}
    </div>
  );

  const parentOptions = useMemo(() => {
    const excluded = descendantIds(editDraft?.entityId ?? null);
    return [
      { value: 0, label: '（顶级，无父级）' },
      ...nodes
        .filter((n) => n.entityId && !excluded.has(n.entityId))
        .map((n) => ({
          value: n.entityId!,
          label: `${n.name}（${n.locationType || '其他'}）`,
        })),
    ];
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nodes, editDraft?.entityId, locationTree]);

  const editPanel = editDraft && (
    <div
      data-testid="map-location-form"
      style={{
        width: expanded ? 320 : 300,
        flexShrink: 0,
        overflow: 'auto',
        border: '1px solid var(--ds-border)',
        borderRadius: 14,
        background: 'var(--ds-surface)',
        padding: 12,
        boxSizing: 'border-box',
        display: 'flex',
        flexDirection: 'column',
        gap: 8,
      }}
    >
      <Text strong style={{ fontSize: 14 }}>
        {editDraft.entityId === null ? '新增地点' : `编辑地点「${editDraft.name}」`}
      </Text>
      <label style={{ fontSize: 12.5 }}>
        名称
        <Input
          data-testid="map-form-name"
          value={editDraft.name}
          onChange={(e) => setEditDraft({ ...editDraft, name: e.target.value })}
          placeholder="如：青云城"
          style={{ marginTop: 4 }}
        />
      </label>
      <label style={{ fontSize: 12.5 }}>
        类型
        <Select
          data-testid="map-form-type"
          value={editDraft.locationType}
          onChange={(v) => setEditDraft({ ...editDraft, locationType: v })}
          options={LOCATION_TYPES.map((t) => ({ value: t, label: t }))}
          styles={expanded ? { popup: { root: { zIndex: DS_Z.topmost } } } : undefined}
          style={{ width: '100%', marginTop: 4 }}
        />
      </label>
      <label style={{ fontSize: 12.5 }}>
        父级地点（决定它落在哪个区域里）
        <Select
          data-testid="map-form-parent"
          value={editDraft.parentId ?? 0}
          onChange={(v) => setEditDraft({ ...editDraft, parentId: v === 0 ? null : v })}
          options={parentOptions}
          showSearch
          filterOption={pinyinFilterOption}
          styles={expanded ? { popup: { root: { zIndex: DS_Z.topmost } } } : undefined}
          style={{ width: '100%', marginTop: 4 }}
        />
      </label>
      <label style={{ fontSize: 12.5 }}>
        描述
        <Input.TextArea
          data-testid="map-form-description"
          value={editDraft.description}
          onChange={(e) => setEditDraft({ ...editDraft, description: e.target.value })}
          placeholder="一句话说清这是什么地方、有什么用"
          rows={4}
          style={{ marginTop: 4 }}
        />
      </label>
      {formError && (
        <Text type="danger" data-testid="map-form-error" style={{ fontSize: 12.5 }}>
          {formError}
        </Text>
      )}
      <Space>
        <Button type="primary" size="small" loading={busy} data-testid="map-form-save" onClick={() => void submitEdit()}>
          保存，图上同步
        </Button>
        <Button size="small" onClick={() => setEditDraft(null)}>
          取消
        </Button>
      </Space>
      <Text type="secondary" style={{ fontSize: 11.5 }}>
        保存后地点清单、地图圆点、地理空间卡片三处一致。改父级后归属区域跟着变，
        位置不对可拖动，或在「更多」里按区域重新布局。
      </Text>
    </div>
  );

  const detailPanel = !editDraft && selected && (
    <div
      data-testid="map-node-detail"
      style={{
        width: expanded ? 320 : 300,
        flexShrink: 0,
        overflow: 'auto',
        border: '1px solid var(--ds-accent)',
        borderRadius: 14,
        boxShadow: '0 4px 18px rgba(0,0,0,0.07)',
        background: 'var(--ds-surface)',
        padding: 12,
        boxSizing: 'border-box',
        display: 'flex',
        flexDirection: 'column',
        gap: 8,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
          {treeIcon(selected)}
          <Text strong style={{ fontSize: 16 }}>
            {selected.name}
          </Text>
        </span>
        <Button size="small" type="text" aria-label="关闭详情" onClick={() => setSelectedId(null)}>
          ✕
        </Button>
      </div>
      <Space size={6} wrap>
        <Tag style={{ margin: 0 }}>{selected.locationType || '其他'}</Tag>
        {selected.parentId || parentOfMap.get(selected.id) ? (
          <Tag
            style={{ margin: 0, cursor: 'pointer' }}
            onClick={() =>
              locateNode(selected.parentId ? `entity:${selected.parentId}` : parentOfMap.get(selected.id)!)
            }
          >
            位于 {nameOf(selected.parentId ? `entity:${selected.parentId}` : parentOfMap.get(selected.id)!)}（点定位）
          </Tag>
        ) : (
          <Tag style={{ margin: 0 }}>顶级地点</Tag>
        )}
        <Tag style={{ margin: 0 }}>重要度 {selected.importance}</Tag>
        {selected.chapters.length > 0 && (
          <Tag style={{ margin: 0 }} data-testid="map-detail-first-chapter">
            首次出现 第{Math.min(...selected.chapters)}章
          </Tag>
        )}
      </Space>
      {selected.description ? (
        <Paragraph style={{ margin: 0, fontSize: 13, color: 'var(--ds-text-secondary)' }}>
          {selected.description}
        </Paragraph>
      ) : (
        <Text type="secondary" style={{ fontSize: 12.5 }}>暂无描述，点「编辑」补一句。</Text>
      )}

      {(childrenOfMap.get(selected.id) || []).length > 0 && (
        <div data-testid="map-detail-children">
          <Text strong style={{ fontSize: 12.5 }}>下级地点（点定位）</Text>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 4 }}>
            {(childrenOfMap.get(selected.id) || []).map((cid) => (
              <Tag
                key={cid}
                style={{ margin: 0, cursor: 'pointer' }}
                onClick={() => locateNode(cid)}
              >
                {nameOf(cid)}
              </Tag>
            ))}
          </div>
        </div>
      )}

      <div data-testid="map-detail-characters">
        <Text strong style={{ fontSize: 12.5 }}>关联人物</Text>
        {selected.characters.length > 0 ? (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 4 }}>
            {selected.characters.map((c) => (
              <Tag key={c.name} style={{ margin: 0 }}>
                {c.name}
                {c.relation ? ` · ${c.relation}` : ''}
              </Tag>
            ))}
          </div>
        ) : (
          <Text type="secondary" style={{ fontSize: 12.5, display: 'block', marginTop: 4 }}>
            暂无关联人物（时间线事件关联到这里后会自动出现）
          </Text>
        )}
      </div>

      <div data-testid="map-detail-events">
        <Text strong style={{ fontSize: 12.5 }}>发生事件</Text>
        {selected.events.length > 0 ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginTop: 4 }}>
            {selected.events.map((ev) => (
              <button
                key={ev.id}
                type="button"
                data-testid={`map-detail-event-${ev.id}`}
                onClick={() => onOpenEvent?.(ev.id)}
                style={{
                  textAlign: 'left',
                  border: '1px solid var(--ds-border)',
                  borderRadius: 8,
                  background: 'transparent',
                  padding: '5px 8px',
                  fontSize: 12.5,
                  cursor: onOpenEvent ? 'pointer' : 'default',
                  color: 'var(--ds-text-primary)',
                }}
              >
                {ev.title}
                {ev.chapterNo ? (
                  <Text type="secondary" style={{ fontSize: 11.5 }}>
                    {' '}· 第{ev.chapterNo}章
                  </Text>
                ) : null}
              </button>
            ))}
          </div>
        ) : (
          <Text type="secondary" style={{ fontSize: 12.5, display: 'block', marginTop: 4 }}>
            暂无事件（在时间线里把事件关联到这个地点后会出现）
          </Text>
        )}
      </div>

      <div data-testid="map-detail-chapters">
        <Text strong style={{ fontSize: 12.5 }}>出现章节</Text>
        {selected.chapters.length > 0 ? (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 4 }}>
            {selected.chapters.map((ch) => (
              <Button
                key={ch}
                size="small"
                data-testid={`map-detail-chapter-${ch}`}
                onClick={() => onJumpToChapter?.(ch)}
              >
                第{ch}章
              </Button>
            ))}
          </div>
        ) : (
          <Text type="secondary" style={{ fontSize: 12.5, display: 'block', marginTop: 4 }}>
            还没记录出现章节
          </Text>
        )}
      </div>

      {edges.filter(
        (e) =>
          (e.source === selected.id || e.target === selected.id) &&
          e.predicate !== 'contains' &&
          e.predicate !== 'located_in',
      ).length > 0 && (
        <div>
          <Text strong style={{ fontSize: 12.5 }}>道路与相邻（点定位对端）</Text>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 4 }}>
            {edges
              .filter(
                (e) =>
                  (e.source === selected.id || e.target === selected.id) &&
                  e.predicate !== 'contains' &&
                  e.predicate !== 'located_in',
              )
              .map((e) => {
                const otherId = e.source === selected.id ? e.target : e.source;
                return (
                  <Tag
                    key={e.id}
                    style={{ margin: 0, fontSize: 11.5, cursor: 'pointer' }}
                    onClick={() => locateNode(otherId)}
                  >
                    {spatialPredicateLabel(e.predicate)} {nameOf(otherId)}
                    {e.label ? `（${e.label}）` : ''}
                  </Tag>
                );
              })}
          </div>
        </div>
      )}

      <Space wrap style={{ marginTop: 'auto' }}>
        {editable && (
          <>
            <Button size="small" data-testid="map-detail-edit" onClick={() => openEdit(selected)}>
              编辑
            </Button>
            <Button size="small" data-testid="map-detail-add-child" onClick={() => openCreate(selected)}>
              在这里新增下级
            </Button>
            <Popconfirm
              zIndex={expanded ? DS_Z.topmost : undefined}
              title={`删除地点「${selected.name}」？`}
              description="下级地点不会跟着删，会上移一层；地理空间卡片同步删除。"
              okText="删除"
              cancelText="取消"
              onConfirm={() => void deleteSelected(selected)}
            >
              <Button size="small" danger data-testid="map-detail-delete">
                删除
              </Button>
            </Popconfirm>
          </>
        )}
        {onSendToChat && (
          <Button
            size="small"
            type="link"
            onClick={() => onSendToChat(`请帮我补全地点「${selected.name}」的设定：${selected.description || ''}`)}
          >
            发给 AI 补设定
          </Button>
        )}
      </Space>
    </div>
  );

  const content = (
    <div
      data-testid="world-map-view"
      data-expanded={expanded ? 'true' : undefined}
      style={{ display: 'flex', flexDirection: 'column', gap: 8 }}
    >
      <style>{`
        .wm-chip:hover { color: var(--ds-text-primary); }
        .wm-rail-btn:hover { transform: translateY(-1px); color: var(--ds-text-primary); }
        .wm-zoom-btn:hover { background: var(--ds-surface-hover); }
        .wm-tree-row:hover { background: var(--ds-surface-hover); }
        .wm-tree-row:hover .wm-tree-edit { opacity: 1; }
        .wm-chip:focus-visible, .wm-rail-btn:focus-visible, .wm-zoom-btn:focus-visible {
          outline: 2px solid var(--ds-focus-ring); outline-offset: 1px;
        }
      `}</style>
      {toolbar}
      {editable && fewPlaces && nodes.length > 0 && (
        <div
          data-testid="map-few-places-banner"
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 10,
            flexWrap: 'wrap',
            padding: '8px 12px',
            border: '1px solid var(--ds-accent)',
            borderRadius: 10,
            background: 'var(--ds-accent-soft)',
          }}
        >
          <Text style={{ fontSize: 13 }}>
            现在只有 {nodes.length} 个地点，地图还撑不起来。让 AI 按世界观补一批区域和地点，先预览、确认才入库。
          </Text>
          <Button type="primary" size="small" data-testid="map-few-ai" onClick={openAiSuggest}>
            一键 AI 补地点
          </Button>
        </div>
      )}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <Text type="secondary" style={{ fontSize: 12 }}>
          {editable
            ? '点地点看详情 · 拖图钉松手自动保存 · 拖空白平移 · 滚轮缩放 · 海岸山川河流森林是高度场生成的地形示意（非真实高程）'
            : '点地点看详情 · 拖空白平移 · 滚轮缩放 · 海岸山川河流森林是高度场生成的地形示意（非真实高程）'}
        </Text>
        {saveNote && (
          <span
            data-testid="map-save-note"
            style={{
              fontSize: 12, color: 'var(--ds-accent)', background: 'var(--ds-accent-soft)',
              borderRadius: 999, padding: '2px 10px', lineHeight: '18px',
            }}
          >
            {saveNote}
          </span>
        )}
      </div>
      {showChanges && changeLog.length > 0 && (
        <div
          data-testid="map-change-log"
          style={{
            border: '1px solid var(--ds-border)',
            borderRadius: 10,
            padding: '8px 12px',
            maxHeight: 180,
            overflow: 'auto',
            display: 'flex',
            flexDirection: 'column',
            gap: 4,
          }}
        >
          <Text strong style={{ fontSize: 12.5 }}>最近变更</Text>
          {changeLog.map((c) => (
            <Text key={c.id} style={{ fontSize: 12.5 }}>
              {c.summary}
              <Text type="secondary" style={{ fontSize: 11.5 }}>
                {' '}· {c.createdAt}
              </Text>
            </Text>
          ))}
        </div>
      )}
      {nodes.length === 0 && !editable ? (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description="暂无地点——在地理空间建地点或抽取设定确认后，都会进这张地图"
        />
      ) : (
        <div style={{ display: 'flex', gap: 10, alignItems: 'stretch', justifyContent: 'center', overflowX: 'auto' }}>
          {treePanel}
          {svgMap}
          {editPanel}
          {detailPanel}
        </div>
      )}
      {visibleNodes.length === 0 && nodes.length > 0 && (
        <Text type="secondary" style={{ fontSize: 12 }}>该图层下暂无地点节点。</Text>
      )}
    </div>
  );

  const aiModal = (
    <Modal
      open={aiOpen}
      title="AI 补地点"
      onCancel={() => setAiOpen(false)}
      footer={null}
      width={560}
      zIndex={expanded ? DS_Z.topmost : undefined}
      destroyOnHidden
    >
      {aiPhase === 'confirm' && (
        <div data-testid="map-ai-confirm" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <Text style={{ fontSize: 13.5 }}>
            会调用你已配置的模型 <b>1 次</b>（耗模型额度），根据现有地点清单和世界观设定补缺失地点。
          </Text>
          <Text type="secondary" style={{ fontSize: 12.5 }}>
            只用地点清单与世界观设定，不读章节正文。结果先给你预览勾选，确认后才入库，不会直接改你的地图。
          </Text>
          <Space>
            <Button type="primary" data-testid="map-ai-run" onClick={() => void runAiSuggest()}>
              开始补地点
            </Button>
            <Button onClick={() => setAiOpen(false)}>取消</Button>
          </Space>
        </div>
      )}
      {aiPhase === 'loading' && (
        <div style={{ textAlign: 'center', padding: '28px 0' }}>
          <Spin />
          <Text type="secondary" style={{ display: 'block', marginTop: 10, fontSize: 12.5 }}>
            模型正在看地点清单补地点…
          </Text>
        </div>
      )}
      {aiPhase === 'error' && (
        <div data-testid="map-ai-error" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <Text type="danger" style={{ fontSize: 13.5 }}>{aiError}</Text>
          <Space>
            <Button type="primary" onClick={() => void runAiSuggest()}>重试</Button>
            <Button onClick={() => setAiOpen(false)}>关闭</Button>
          </Space>
        </div>
      )}
      {aiPhase === 'preview' && (
        <div data-testid="map-ai-preview" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <Text style={{ fontSize: 13 }}>
            AI 建议补 {aiSuggestions.length} 个地点，勾选要入库的（没勾的不会入库）：
          </Text>
          <div style={{ maxHeight: 380, overflow: 'auto', display: 'flex', flexDirection: 'column', gap: 6 }}>
            {aiSuggestions.map((s) => (
              <label
                key={s.name}
                data-testid={`map-ai-item-${s.name}`}
                style={{
                  display: 'flex',
                  gap: 8,
                  alignItems: 'flex-start',
                  border: '1px solid var(--ds-border)',
                  borderRadius: 8,
                  padding: '8px 10px',
                  cursor: 'pointer',
                }}
              >
                <Checkbox
                  checked={aiChecked.has(s.name)}
                  onChange={(e) =>
                    setAiChecked((prev) => {
                      const next = new Set(prev);
                      if (e.target.checked) next.add(s.name);
                      else next.delete(s.name);
                      return next;
                    })
                  }
                />
                <span style={{ fontSize: 13 }}>
                  <b>{s.name}</b>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    {' '}（{s.locationType}
                    {s.parentName ? `，位于${s.parentName}` : '，顶级'}）
                  </Text>
                  {s.description && <span style={{ display: 'block', fontSize: 12.5 }}>{s.description}</span>}
                  {s.reason && (
                    <Text type="secondary" style={{ display: 'block', fontSize: 12 }}>
                      为什么补：{s.reason}
                    </Text>
                  )}
                </span>
              </label>
            ))}
          </div>
          <Space>
            <Button
              type="primary"
              loading={busy}
              disabled={aiChecked.size === 0}
              data-testid="map-ai-confirm-create"
              onClick={() => void confirmAiSuggestions()}
            >
              确认入库（{aiChecked.size} 个）
            </Button>
            <Button onClick={() => setAiOpen(false)}>先不入库</Button>
          </Space>
        </div>
      )}
    </Modal>
  );

  if (!expanded) {
    return (
      <>
        {content}
        {aiModal}
      </>
    );
  }
  return (
    <>
      <div
        data-testid="map-fullscreen"
        style={{
          position: 'fixed',
          inset: 0,
          zIndex: DS_Z.topmostBackdrop,
          background: 'var(--ds-surface)',
          // 顶部留足桌面窗口按钮高度，右侧也避开窗口控制区，不裁切不重叠
          padding: '56px 18px 14px',
          overflow: 'auto',
          boxSizing: 'border-box',
        }}
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            marginBottom: 8,
            paddingRight: 148,
          }}
        >
          <Text strong style={{ fontSize: 16 }}>
            世界观地图 · 完整大图（{nodes.length} 个地点）
          </Text>
          <Button data-testid="map-fullscreen-close" style={{ flexShrink: 0, whiteSpace: 'nowrap' }} onClick={() => setExpanded(false)}>
            退出全屏
          </Button>
        </div>
        {content}
      </div>
      {aiModal}
    </>
  );
};

export default WorldMapView;
