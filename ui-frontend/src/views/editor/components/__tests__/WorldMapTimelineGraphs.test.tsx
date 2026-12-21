/** @vitest-environment jsdom */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { WorldMapView, layoutWorldMap } from '../WorldMapView';
import { TimelineLinearView } from '../TimelineLinearView';
import type { WorldMapEdge, WorldMapNode } from '@/api/novel';

const NODE_EXTRA = {
  locationType: '城市', parentId: null, chapters: [] as number[],
  characters: [] as Array<{ name: string; relation: string }>,
  events: [] as Array<{ id: number; title: string; chapterNo: number | null }>,
};
const NODES: WorldMapNode[] = ([
  { id: 'entity:1', entityId: 1, name: '九州大陆', entityType: 'location', description: '主大陆', summary: '主大陆', importance: 5, mapLayerId: 1, position: null },
  { id: 'entity:2', entityId: 2, name: '青云宗', entityType: 'location', description: '剑修宗门', summary: '剑修宗门', importance: 4, mapLayerId: 1, position: null },
  { id: 'entity:3', entityId: 3, name: '鬼门关', entityType: 'location', description: '边关要塞', summary: '边关要塞', importance: 3, mapLayerId: 2, position: null },
  { id: 'entity:4', entityId: 4, name: '秘境入口', entityType: 'location', description: '', summary: '', importance: 2, mapLayerId: 2, position: { x: 900, y: 120 } },
]).map((n) => ({ ...NODE_EXTRA, ...n }));
const EDGES: WorldMapEdge[] = [
  { id: 'rel:1', source: 'entity:1', target: 'entity:2', predicate: 'contains', label: '', weight: 1, description: '' },
  { id: 'rel:2', source: 'entity:3', target: 'entity:1', predicate: 'located_in', label: '', weight: 1, description: '' },
  { id: 'rel:3', source: 'entity:2', target: 'entity:3', predicate: 'route', label: '官道', weight: 1, description: '' },
  { id: 'rel:4', source: 'entity:3', target: 'entity:4', predicate: 'portal', label: '', weight: 1, description: '' },
  { id: 'rel:5', source: 'entity:2', target: 'entity:4', predicate: 'adjacent_to', label: '', weight: 1, description: '' },
];
const LAYERS = [
  { id: 1, name: '人间界', description: '', backgroundImageUrl: '', width: null, height: null, mapStyle: 'grid' },
  { id: 2, name: '边境层', description: '', backgroundImageUrl: '', width: null, height: null, mapStyle: 'grid' },
];

describe('WorldMapView（世界观地图）', () => {
  it('层级布局确定性：父在上、子在下，同输入同输出', () => {
    const a = layoutWorldMap(NODES, EDGES);
    const b = layoutWorldMap(NODES, EDGES);
    expect(a).toEqual(b);
    const y = (id: string) => a.placed.find((p) => p.node.id === id)!.y;
    expect(y('entity:1')).toBeLessThan(y('entity:2'));
    expect(y('entity:1')).toBeLessThan(y('entity:3'));
  });

  it('只画重要连接（道路/传送），相邻选中才显示，点节点出详情', () => {
    render(<WorldMapView nodes={NODES} edges={EDGES} layers={LAYERS} />);
    expect(screen.getByTestId('world-map-svg')).toBeDefined();
    // 包含/位于靠区域色块不画线；相邻默认不画（线乱），只剩道路+传送
    expect(screen.getAllByTestId('map-edge')).toHaveLength(2);
    // 起了名字的道路才标字，通用「路线/传送」不标
    expect(screen.getByText('官道')).toBeDefined();
    expect(screen.getAllByText('传送')).toHaveLength(1); // 只有图例里一个，边上不标
    fireEvent.click(screen.getByTestId('map-node-entity:2'));
    // 选中后与它有关的相邻线出现
    expect(screen.getAllByTestId('map-edge')).toHaveLength(3);
    const detail = screen.getByTestId('map-node-detail');
    expect(detail.textContent).toContain('青云宗');
    expect(detail.textContent).toContain('剑修宗门');
    expect(detail.textContent).toContain('位于 九州大陆');
    // 详情里仍列全部道路与相邻
    expect(detail.textContent).toContain('相邻 秘境入口');
  });

  it('图层筛选只留该层节点与两端都在的边', () => {
    render(<WorldMapView nodes={NODES} edges={EDGES} layers={LAYERS} />);
    fireEvent.click(screen.getByTestId('map-layer-2'));
    expect(screen.queryByTestId('map-node-entity:1')).toBeNull();
    expect(screen.getByTestId('map-node-entity:3')).toBeDefined();
    // 边境层内只剩 鬼门关→秘境入口 传送一条
    expect(screen.getAllByTestId('map-edge')).toHaveLength(1);
  });

  it('无节点明示空态', () => {
    render(<WorldMapView nodes={[]} edges={[]} />);
    expect(screen.getByText(/暂无地点/)).toBeDefined();
  });
});

describe('TimelineLinearView（时间线横轴图）', () => {
  const EVENTS = [
    { id: 2, title: '边关开战', era: '主线', timeLabel: '天元历三年', description: '大战爆发', linkedEntities: ['章节:第3章'], sortOrder: 2 },
    { id: 1, title: '朝堂争端', era: '主线', timeLabel: '天元历元年', description: '党争', linkedEntities: ['章节:第1章'], sortOrder: 1 },
    { id: 3, title: '少年拜师', era: '回忆线', timeLabel: '十年前', description: '入门', linkedEntities: [], sortOrder: 3 },
  ];

  it('era 分泳道、按 sortOrder 横排、明示箭头非因果', () => {
    render(<TimelineLinearView events={EVENTS} />);
    expect(screen.getByTestId('timeline-lane-主线')).toBeDefined();
    expect(screen.getByTestId('timeline-lane-回忆线')).toBeDefined();
    expect(screen.getByText(/只表示先后、不是因果/)).toBeDefined();
    // 主线两事件相邻一条顺序箭头，回忆线单事件无箭头
    expect(screen.getAllByTestId('timeline-order-arrow')).toHaveLength(1);
    const x1 = parseFloat((screen.getByTestId('timeline-node-1') as HTMLElement).style.left);
    const x2 = parseFloat((screen.getByTestId('timeline-node-2') as HTMLElement).style.left);
    expect(x1).toBeLessThan(x2);
  });

  it('点节点出详情并可跳章', () => {
    const onJump = vi.fn();
    render(<TimelineLinearView events={EVENTS} onJumpToChapter={onJump} />);
    fireEvent.click(screen.getByTestId('timeline-node-2'));
    const detail = screen.getByTestId('timeline-node-detail');
    expect(detail.textContent).toContain('大战爆发');
    fireEvent.click(screen.getByText('跳到第3章'));
    expect(onJump).toHaveBeenCalledWith(3);
  });
});
