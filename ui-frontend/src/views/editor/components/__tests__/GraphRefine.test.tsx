/** @vitest-environment jsdom */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { WorldMapView, layoutWorldMap, buildLocationTree, serializeWorldMapSvg, WORLD_MAP_STYLES } from '../WorldMapView';
import { TimelineLinearView, parseLinkedAssets, turningStorageKey } from '../TimelineLinearView';
import { groupWorldAspects, buildWorldAspectMarkdown, classifyWorldAspect } from '../../worldAspects';
import type { WorldMapEdge, WorldMapNode } from '@/api/novel';

const NODE_EXTRA = {
  locationType: '城市', parentId: null, chapters: [] as number[],
  characters: [] as Array<{ name: string; relation: string }>,
  events: [] as Array<{ id: number; title: string; chapterNo: number | null }>,
};
const NODES: WorldMapNode[] = ([
  { id: 'entity:1', entityId: 1, name: '九州大陆', entityType: 'location', description: '主大陆', summary: '', importance: 5, mapLayerId: 1, position: null },
  { id: 'entity:2', entityId: 2, name: '青云宗', entityType: 'location', description: '剑修宗门', summary: '', importance: 4, mapLayerId: 1, position: null },
  { id: 'entity:3', entityId: 3, name: '鬼门关', entityType: 'location', description: '边关', summary: '', importance: 3, mapLayerId: 2, position: null },
  { id: 'entity:4', entityId: 4, name: '秘境入口', entityType: 'location', description: '', summary: '', importance: 2, mapLayerId: 2, position: { x: 900, y: 120 } },
]).map((n) => ({ ...NODE_EXTRA, ...n }));
const EDGES: WorldMapEdge[] = [
  { id: 'rel:1', source: 'entity:1', target: 'entity:2', predicate: 'contains', label: '', weight: 1, description: '' },
  { id: 'rel:2', source: 'entity:3', target: 'entity:1', predicate: 'located_in', label: '', weight: 1, description: '' },
];
const LAYERS = [
  { id: 1, name: '人间界', description: '', backgroundImageUrl: '', width: null, height: null, mapStyle: 'grid' },
  { id: 2, name: '边境层', description: '', backgroundImageUrl: '', width: null, height: null, mapStyle: 'grid' },
];

describe('地图：层级树与图钉联动', () => {
  it('树按 contains/located_in 建层级', () => {
    const tree = buildLocationTree(NODES, EDGES);
    expect(tree).toHaveLength(2); // 九州大陆 + 孤儿秘境入口
    const root = tree.find((t) => t.node.id === 'entity:1')!;
    expect(root.children.map((c) => c.node.id).sort()).toEqual(['entity:2', 'entity:3']);
  });

  it('树点击高亮定位地图节点（跨图层自动切回全部）', () => {
    render(<WorldMapView nodes={NODES} edges={EDGES} layers={LAYERS} />);
    fireEvent.click(screen.getByTestId('map-layer-1'));
    expect(screen.queryByTestId('map-node-entity:3')).toBeNull();
    fireEvent.click(screen.getByTestId('map-tree-entity:3'));
    expect(screen.getByTestId('map-node-entity:3')).toBeDefined();
    expect(screen.getByTestId('map-node-halo')).toBeDefined();
    expect(screen.getByTestId('map-tree-entity:3').dataset.selected).toBe('true');
    expect(screen.getByTestId('map-node-detail').textContent).toContain('鬼门关');
  });

  it('地图点选同步树选中态', () => {
    render(<WorldMapView nodes={NODES} edges={EDGES} layers={LAYERS} />);
    fireEvent.click(screen.getByTestId('map-node-entity:2'));
    expect(screen.getByTestId('map-tree-entity:2').dataset.selected).toBe('true');
    expect(screen.getByTestId('map-tree-entity:1').dataset.selected).toBeUndefined();
  });
});

describe('地图：排法编号可复现布局（工程滑杆已删）', () => {
  it('同编号同布局、不同编号位置不同，存位节点重新布局也跟着排', () => {
    const a = layoutWorldMap(NODES, EDGES, { seed: 'abc' });
    const b = layoutWorldMap(NODES, EDGES, { seed: 'abc' });
    const c = layoutWorldMap(NODES, EDGES, { seed: 'xyz' });
    expect(a).toEqual(b);
    const pos = (r: typeof a, id: string) => r.placed.find((p) => p.node.id === id)!;
    expect(pos(a, 'entity:2').x).not.toBeCloseTo(pos(c, 'entity:2').x, 5);
    // 无编号时存位原样落点（固定画布坐标，不归一化漂移）
    expect(pos(layoutWorldMap(NODES, EDGES), 'entity:4')).toMatchObject({ x: 900, y: 120 });
  });

  it('空编号保持层级原位；界面只有排法编号、没有间距滑杆', () => {
    const base = layoutWorldMap(NODES, EDGES);
    expect(layoutWorldMap(NODES, EDGES, { seed: '' })).toEqual(base);
    render(<WorldMapView nodes={NODES} edges={EDGES} layers={LAYERS} />);
    expect(screen.getByTestId('map-seed-input')).toBeDefined();
    expect(screen.queryByTestId('map-spacing-input')).toBeNull();
    fireEvent.change(screen.getByTestId('map-seed-input'), { target: { value: '3' } });
    fireEvent.click(screen.getByTestId('map-relayout'));
    expect(screen.getByTestId('map-node-entity:1')).toBeDefined();
    expect(screen.getByTestId('map-save-note').textContent).toContain('排法编号 3');
  });
});

describe('地图：SVG 导出', () => {
  it('序列化去平移、换具体颜色、补 xmlns 与底色', () => {
    render(<WorldMapView nodes={NODES} edges={EDGES} layers={LAYERS} />);
    const svg = screen.getByTestId('world-map-svg') as unknown as SVGSVGElement;
    const text = serializeWorldMapSvg(svg, 800, 400);
    expect(text).toContain('xmlns="http://www.w3.org/2000/svg"');
    expect(text).not.toContain('var(--');
    expect(text).toContain(WORLD_MAP_STYLES.simple.bg); // 默认简洁浅底色进导出文件
    expect(text).not.toContain('transform=');
    expect(text).toContain('九州大陆');
  });

  it('导出按钮触发下载 world-map.svg', () => {
    const createObjectURL = vi.fn(() => 'blob:mock');
    const revokeObjectURL = vi.fn();
    Object.assign(URL, { createObjectURL, revokeObjectURL });
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    render(<WorldMapView nodes={NODES} edges={EDGES} layers={LAYERS} />);
    fireEvent.click(screen.getByTestId('map-export-svg'));
    expect(createObjectURL).toHaveBeenCalled();
    expect(clickSpy).toHaveBeenCalled();
    clickSpy.mockRestore();
  });
});

const EVENTS = [
  { id: 1, title: '朝堂争端', era: '主线', timeLabel: '元年', description: '党争', linkedEntities: ['角色:林渊', '地点:青云宗', '章节:第1章', '玉佩'], sortOrder: 1 },
  { id: 2, title: '边关开战', era: '主线', timeLabel: '三年', description: '大战', linkedEntities: [], sortOrder: 2, isTurningPoint: true },
  { id: 3, title: '少年拜师', era: '回忆线', timeLabel: '十年前', description: '入门', linkedEntities: [], sortOrder: 3 },
  { id: 4, title: '宗门大比', era: '主线', timeLabel: '四年', description: '大比', linkedEntities: [], sortOrder: 4 },
];

describe('时间线：交错/泳道/转折/关联资产', () => {
  beforeEach(() => localStorage.clear());

  it('同泳道事件卡上下交错，分支泳道保留', () => {
    render(<TimelineLinearView events={EVENTS} />);
    expect(screen.getByTestId('timeline-node-1').dataset.side).toBe('up');
    expect(screen.getByTestId('timeline-node-2').dataset.side).toBe('down');
    expect(screen.getByTestId('timeline-node-4').dataset.side).toBe('up');
    expect(screen.getByTestId('timeline-lane-回忆线')).toBeDefined();
    const top1 = parseFloat((screen.getByTestId('timeline-node-1') as HTMLElement).style.top);
    const top2 = parseFloat((screen.getByTestId('timeline-node-2') as HTMLElement).style.top);
    expect(top1).toBeLessThan(top2);
  });

  it('后端已标转折显示 ★，详情可取消并回调持久化', async () => {
    const onToggle = vi.fn(async () => {});
    render(<TimelineLinearView events={EVENTS} onToggleTurningPoint={onToggle} />);
    expect(screen.getByTestId('timeline-node-2').dataset.turning).toBe('true');
    expect(screen.getByTestId('timeline-node-2').textContent).toContain('关键转折');
    fireEvent.click(screen.getByTestId('timeline-node-2'));
    fireEvent.click(screen.getByTestId('timeline-toggle-turning'));
    await waitFor(() => expect(onToggle).toHaveBeenCalledWith(expect.objectContaining({ id: 2 }), false));
    await waitFor(() => expect(screen.getByTestId('timeline-node-2').dataset.turning).toBeUndefined());
  });

  it('无后端回调时按 novel 落 localStorage 并可恢复', async () => {
    const { unmount } = render(<TimelineLinearView events={EVENTS} novelId="n9" />);
    fireEvent.click(screen.getByTestId('timeline-node-1'));
    fireEvent.click(screen.getByTestId('timeline-toggle-turning'));
    await waitFor(() =>
      expect(JSON.parse(localStorage.getItem(turningStorageKey('n9')) || '[]')).toContain(1),
    );
    unmount();
    render(<TimelineLinearView events={EVENTS} novelId="n9" />);
    expect(screen.getByTestId('timeline-node-1').dataset.turning).toBe('true');
  });

  it('后端保存失败回滚标记', async () => {
    const onToggle = vi.fn(async () => { throw new Error('保存失败'); });
    render(<TimelineLinearView events={EVENTS} onToggleTurningPoint={onToggle} />);
    fireEvent.click(screen.getByTestId('timeline-node-1'));
    fireEvent.click(screen.getByTestId('timeline-toggle-turning'));
    await waitFor(() => expect(onToggle).toHaveBeenCalled());
    await waitFor(() => expect(screen.getByTestId('timeline-node-1').dataset.turning).toBeUndefined());
  });

  it('关联资产按角色/地点/章节/其他分组，空关联明示', () => {
    expect(parseLinkedAssets(EVENTS[0])).toEqual({
      characters: ['林渊'], locations: ['青云宗'], chapterNos: [1], others: ['玉佩'],
    });
    render(<TimelineLinearView events={EVENTS} />);
    fireEvent.click(screen.getByTestId('timeline-node-1'));
    const assets = screen.getByTestId('timeline-linked-assets');
    for (const label of ['角色', '地点', '章节', '其他', '林渊', '青云宗', '第1章', '玉佩']) {
      expect(assets.textContent).toContain(label);
    }
    fireEvent.click(screen.getByTestId('timeline-node-3'));
    expect(screen.getByTestId('timeline-linked-assets').textContent).toContain('暂无关联');
  });
});

describe('世界设定九方面映射与汇编', () => {
  const ITEMS = [
    { id: '1', title: '九州大陆', content: '主大陆', category: '地理据点' },
    { id: '2', title: '青云宗', content: '剑修', category: '宗门势力' },
    { id: '3', title: '筑基九层', content: '境界', category: '修炼体系' },
    { id: '4', title: '斩仙剑', content: '神兵', category: '神兵至宝', panelKind: 'item' },
    { id: '5', title: '随手记', content: '杂项', category: '其他' },
  ];

  it('现有分类映射到九方面，未对上明示未归类', () => {
    expect(classifyWorldAspect(ITEMS[0])).toBe('geography');
    expect(classifyWorldAspect(ITEMS[1])).toBe('factions');
    expect(classifyWorldAspect(ITEMS[2])).toBe('power');
    expect(classifyWorldAspect(ITEMS[4])).toBeNull();
    const { buckets, unclassified } = groupWorldAspects(ITEMS);
    expect(buckets).toHaveLength(9);
    expect(buckets.find((b) => b.aspect.key === 'power')!.items).toHaveLength(2);
    expect(unclassified.map((i) => i.title)).toEqual(['随手记']);
  });

  it('汇编 Markdown 九方面齐全、空缺明示、未归类单列', () => {
    const md = buildWorldAspectMarkdown(ITEMS);
    expect(md).toContain('世界设定九方面汇编（已覆盖 3/9 方面');
    for (const label of ['地理', '历史', '势力', '力量体系', '种族生物', '文化习俗', '经济技术', '宗教信仰', '规则禁忌']) {
      expect(md).toContain(label);
    }
    expect(md).toContain('空缺：暂无历史设定');
    expect(md).toContain('未归类（1 条');
    expect(md).toContain('九州大陆');
  });
});
