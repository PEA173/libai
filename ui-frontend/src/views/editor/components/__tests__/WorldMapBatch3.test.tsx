/** @vitest-environment jsdom */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { WorldMapView, WORLD_MAP_STYLES, mapIconKind, mapRealmOf } from '../WorldMapView';
import type { WorldMapEdge, WorldMapNode } from '@/api/novel';

const apiMocks = vi.hoisted(() => ({
  createWorldLocation: vi.fn(async () => ({ entity_id: 99, name: '新地点' })),
  updateWorldLocation: vi.fn(async () => ({ entity_id: 2, name: '青云州' })),
  deleteWorldLocation: vi.fn(async () => ({ entity_id: 2, name: '青云城', children_reparented: 1 })),
  saveWorldMapPositions: vi.fn(async () => ({ saved: 1 })),
  aiSuggestWorldLocations: vi.fn(async () => [
    { name: '黑风岭', locationType: '山川', parentName: '九州大陆', description: '匪患之地', reason: '冲突发生地' },
    { name: '听雨楼', locationType: '建筑', parentName: '青云城', description: '情报据点', reason: '人物活动场所' },
  ]),
  batchCreateWorldLocations: vi.fn(async () => ({
    created: [{ entity_id: 100, name: '黑风岭' }],
    failed: [],
  })),
}));

vi.mock('@/api/novel', () => ({ novelApi: apiMocks }));

function node(partial: Partial<WorldMapNode> & { entityId: number; name: string }): WorldMapNode {
  return {
    id: `entity:${partial.entityId}`,
    entityType: 'location',
    description: '',
    summary: '',
    importance: 3,
    mapLayerId: null,
    position: null,
    locationType: '城市',
    parentId: null,
    chapters: [],
    characters: [],
    events: [],
    ...partial,
  };
}

// 15 地点三级层级：大陆 > 州/宗门 > 城/建筑…
const NODES: WorldMapNode[] = [
  node({ entityId: 1, name: '九州大陆', locationType: '大陆', importance: 5 }),
  node({ entityId: 2, name: '青云州', locationType: '州郡', parentId: 1 }),
  node({ entityId: 3, name: '沧澜州', locationType: '州郡', parentId: 1 }),
  node({ entityId: 4, name: '青云宗', locationType: '宗门', parentId: 2 }),
  node({
    entityId: 5, name: '青云城', locationType: '城市', parentId: 2,
    description: '剑修之城', chapters: [1, 5],
    characters: [{ name: '林渊', relation: '常驻' }, { name: '苏晚', relation: '在此发生事件' }],
    events: [{ id: 7, title: '青云城夜战', chapterNo: 5 }],
  }),
  node({ entityId: 6, name: '剑阁', locationType: '建筑', parentId: 4 }),
  node({ entityId: 7, name: '藏经楼', locationType: '建筑', parentId: 4 }),
  node({ entityId: 8, name: '沧澜港', locationType: '城市', parentId: 3 }),
  node({ entityId: 9, name: '黑风岭', locationType: '山川', parentId: 2 }),
  node({ entityId: 10, name: '鬼门关', locationType: '城市', parentId: 3 }),
  node({ entityId: 11, name: '秘境入口', locationType: '秘境', parentId: 9 }),
  node({ entityId: 12, name: '听雨楼', locationType: '建筑', parentId: 5 }),
  node({ entityId: 13, name: '码头', locationType: '建筑', parentId: 8 }),
  node({ entityId: 14, name: '沧澜江', locationType: '水域', parentId: 3 }),
  node({ entityId: 15, name: '演武场', locationType: '建筑', parentId: 4 }),
];
const EDGES: WorldMapEdge[] = NODES.filter((n) => n.parentId).map((n, i) => ({
  id: `rel:${i + 1}`,
  source: `entity:${n.parentId}`,
  target: n.id,
  predicate: 'contains',
  label: '',
  weight: 1,
  description: '',
}));

describe('批3 地图：大图/清单/详情', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
  });

  it('15 地点三级树全列，点树定位出详情（人物/事件/章节可跳）', () => {
    const onJump = vi.fn();
    const onOpenEvent = vi.fn();
    render(
      <WorldMapView
        nodes={NODES}
        edges={EDGES}
        novelId="n1"
        onJumpToChapter={onJump}
        onOpenEvent={onOpenEvent}
      />,
    );
    expect(screen.getByText('地点清单 (15)')).toBeDefined();
    for (const n of NODES) {
      expect(screen.getByTestId(`map-tree-${n.id}`)).toBeDefined();
      expect(screen.getByTestId(`map-node-${n.id}`)).toBeDefined();
    }
    fireEvent.click(screen.getByTestId('map-tree-entity:5'));
    const detail = screen.getByTestId('map-node-detail');
    expect(detail.textContent).toContain('青云城');
    expect(detail.textContent).toContain('林渊');
    expect(detail.textContent).toContain('苏晚');
    expect(detail.textContent).toContain('青云城夜战');
    fireEvent.click(screen.getByTestId('map-detail-event-7'));
    expect(onOpenEvent).toHaveBeenCalledWith(7);
    fireEvent.click(screen.getByTestId('map-detail-chapter-5'));
    expect(onJump).toHaveBeenCalledWith(5);
    // 详情下不重复列全部地点卡片
    expect(detail.textContent).not.toContain('沧澜港');
  });

  it('全屏大图开关与外部信号都能进大图', () => {
    const { rerender } = render(<WorldMapView nodes={NODES} edges={EDGES} novelId="n1" />);
    fireEvent.click(screen.getByTestId('map-toggle-fullscreen'));
    expect(screen.getByTestId('map-fullscreen')).toBeDefined();
    expect(screen.getByText(/完整大图（15 个地点）/)).toBeDefined();
    // 单一出口：全屏内只有「退出全屏」，无「关闭大图」重复出口，工具栏不再有全屏切换
    expect(screen.getAllByText('退出全屏')).toHaveLength(1);
    expect(screen.queryByText('关闭大图')).toBeNull();
    expect(screen.queryByTestId('map-toggle-fullscreen')).toBeNull();
    fireEvent.click(screen.getByTestId('map-fullscreen-close'));
    expect(screen.queryByTestId('map-fullscreen')).toBeNull();
    rerender(<WorldMapView nodes={NODES} edges={EDGES} novelId="n1" expandSignal={1} />);
    expect(screen.getByTestId('map-fullscreen')).toBeDefined();
  });

  it('风格切换只换画法：默认简洁，三套都是浅底，图钉都在', () => {
    render(<WorldMapView nodes={NODES} edges={EDGES} novelId="n1" />);
    const canvas = () => screen.getByTestId('map-canvas');
    // 默认简洁（深色版存下的选择不沿用，存储键已换 v2）
    expect(canvas().dataset.style).toBe('simple');
    expect(screen.getByTestId('world-map-svg').innerHTML).toContain(WORLD_MAP_STYLES.simple.bg);
    fireEvent.click(screen.getByTestId('map-style-parchment'));
    expect(canvas().dataset.style).toBe('parchment');
    expect(screen.getByTestId('world-map-svg').innerHTML).toContain(WORLD_MAP_STYLES.parchment.bg);
    fireEvent.click(screen.getByTestId('map-style-ink'));
    expect(canvas().dataset.style).toBe('ink');
    expect(screen.getByTestId('world-map-svg').innerHTML).toContain(WORLD_MAP_STYLES.ink.bg);
    expect(screen.getByTestId('map-node-entity:15')).toBeDefined();
    expect(localStorage.getItem('libai-world-map-style-v2')).toBe('ink');
    // 三套底色都必须是浅色（防深空版回潮）：RGB 均值 > 200
    for (const key of ['simple', 'parchment', 'ink'] as const) {
      const hex = WORLD_MAP_STYLES[key].bg.replace('#', '');
      const rgb = [0, 2, 4].map((i) => parseInt(hex.slice(i, i + 2), 16));
      expect(rgb.reduce((a, b) => a + b, 0) / 3).toBeGreaterThan(200);
    }
    // 真地形层都在：高度场分层设色、海岸线、浅海线、等高线，无辉光
    expect(screen.getByTestId('map-terrain')).toBeDefined();
    expect(screen.getByTestId('map-land')).toBeDefined();
    expect(screen.getByTestId('map-shallow')).toBeDefined();
    expect(screen.getByTestId('map-contours')).toBeDefined();
    expect(screen.getByTestId('world-map-svg').innerHTML).not.toContain('drop-shadow');
    // 底色跟软件主题同步（默认浅色），地形示意明示
    expect(canvas().dataset.theme).toBe('light');
    expect(screen.getByText(/高度场生成的地形示意/)).toBeDefined();
    // 五要素都在：山川小山形、河流蓝线、森林小树、区域/势力分区，图例标清
    expect(screen.getByTestId('map-mountains').querySelectorAll('path').length).toBeGreaterThan(0);
    expect(screen.getByTestId('map-rivers').querySelectorAll('path').length).toBeGreaterThan(0);
    expect(screen.getByTestId('map-forest').querySelectorAll('path').length).toBeGreaterThan(0);
    expect(screen.getAllByTestId('map-territory').length).toBeGreaterThan(0);
    const legend = screen.getByTestId('map-legend').textContent || '';
    for (const word of ['宗门城池', '山川', '河流', '森林', '区域', '势力', '道路', '危险', '资源']) {
      expect(legend).toContain(word);
    }
  });

  it('空图层不显示图层筛选', () => {
    render(
      <WorldMapView
        nodes={NODES}
        edges={EDGES}
        novelId="n1"
        layers={[{ id: 1, name: '空图层', description: '', backgroundImageUrl: '', width: null, height: null, mapStyle: 'grid' }]}
      />,
    );
    expect(screen.queryByTestId('map-layer-ALL')).toBeNull();
    expect(screen.queryByText('空图层 (0)')).toBeNull();
  });
});

describe('批3 地图：拖钉存位与清单编辑', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
  });

  it('拖图钉松手保存位置，坐标跟着变', async () => {
    render(<WorldMapView nodes={NODES} edges={EDGES} novelId="n1" />);
    const pin = screen.getByTestId('map-node-entity:5');
    const svg = screen.getByTestId('world-map-svg');
    const beforeX = Number(pin.dataset.x);
    fireEvent.pointerDown(pin, { clientX: 100, clientY: 100, pointerId: 1 });
    fireEvent.pointerMove(svg, { clientX: 220, clientY: 160, pointerId: 1 });
    fireEvent.pointerUp(svg, { clientX: 220, clientY: 160, pointerId: 1 });
    await waitFor(() => expect(apiMocks.saveWorldMapPositions).toHaveBeenCalled());
    const [novelId, positions] = apiMocks.saveWorldMapPositions.mock.calls[0] as any[];
    expect(novelId).toBe('n1');
    expect(positions[0].entityId).toBe(5);
    expect(positions[0].x).toBeGreaterThan(beforeX);
    await waitFor(() =>
      expect(screen.getByTestId('map-save-note').textContent).toContain('已保存'),
    );
  });

  it('清单新增地点：填表保存走后端并通知重拉', async () => {
    const onChanged = vi.fn();
    render(<WorldMapView nodes={NODES} edges={EDGES} novelId="n1" onChanged={onChanged} />);
    fireEvent.click(screen.getByTestId('map-add-location'));
    fireEvent.change(screen.getByTestId('map-form-name'), { target: { value: '新地点' } });
    fireEvent.change(screen.getByTestId('map-form-description'), {
      target: { value: '测试地点' },
    });
    fireEvent.click(screen.getByTestId('map-form-save'));
    await waitFor(() => expect(apiMocks.createWorldLocation).toHaveBeenCalled());
    expect((apiMocks.createWorldLocation.mock.calls[0] as any[])[1]).toMatchObject({
      name: '新地点',
      description: '测试地点',
    });
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
  });

  it('清单编辑改名走后端更新', async () => {
    render(<WorldMapView nodes={NODES} edges={EDGES} novelId="n1" />);
    fireEvent.click(screen.getByTestId('map-tree-edit-entity:5'));
    fireEvent.change(screen.getByTestId('map-form-name'), { target: { value: '青云州城' } });
    fireEvent.click(screen.getByTestId('map-form-save'));
    await waitFor(() => expect(apiMocks.updateWorldLocation).toHaveBeenCalled());
    expect((apiMocks.updateWorldLocation.mock.calls[0] as any[])[1]).toBe(5);
    expect((apiMocks.updateWorldLocation.mock.calls[0] as any[])[2]).toMatchObject({ name: '青云州城' });
  });

  it('重新布局按编号保存全部图钉', async () => {
    render(<WorldMapView nodes={NODES} edges={EDGES} novelId="n1" />);
    fireEvent.change(screen.getByTestId('map-seed-input'), { target: { value: '7' } });
    fireEvent.click(screen.getByTestId('map-relayout'));
    await waitFor(() => expect(apiMocks.saveWorldMapPositions).toHaveBeenCalled());
    const positions = (apiMocks.saveWorldMapPositions.mock.calls[0] as any[])[1];
    expect(positions).toHaveLength(15);
  });
});

describe('批3 地图：AI 补地点预览确认', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.clear();
  });

  it('先明示耗模型，预览勾选后才入库', async () => {
    const onChanged = vi.fn();
    render(<WorldMapView nodes={NODES} edges={EDGES} novelId="n1" onChanged={onChanged} />);
    fireEvent.click(screen.getByTestId('map-ai-suggest'));
    expect(screen.getByTestId('map-ai-confirm').textContent).toContain('耗模型');
    expect(screen.getByTestId('map-ai-confirm').textContent).toContain('不读章节正文');
    expect(apiMocks.aiSuggestWorldLocations).not.toHaveBeenCalled();
    fireEvent.click(screen.getByTestId('map-ai-run'));
    await waitFor(() => expect(screen.getByTestId('map-ai-preview')).toBeDefined());
    expect(screen.getByTestId('map-ai-item-黑风岭')).toBeDefined();
    // 取消勾选听雨楼，只入库黑风岭
    const item = screen.getByTestId('map-ai-item-听雨楼');
    fireEvent.click(item.querySelector('input[type="checkbox"]')!);
    fireEvent.click(screen.getByTestId('map-ai-confirm-create'));
    await waitFor(() => expect(apiMocks.batchCreateWorldLocations).toHaveBeenCalled());
    const items = (apiMocks.batchCreateWorldLocations.mock.calls[0] as any[])[1];
    expect(items).toHaveLength(1);
    expect(items[0]).toMatchObject({ name: '黑风岭', parentName: '九州大陆' });
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
  });
});

describe('地图图标：建筑/危险/资源', () => {
  it('按类型与名字推断图标', () => {
    expect(mapIconKind('青云宗', '宗门')).toBe('sect');
    expect(mapIconKind('临渊城', '城市')).toBe('city');
    expect(mapIconKind('小渔村', '村镇')).toBe('village');
    expect(mapIconKind('万妖窟', '其他')).toBe('boss');
    expect(mapIconKind('上古禁地', '禁地')).toBe('boss');
    expect(mapIconKind('千年灵芝', '药草灵植')).toBe('herb');
    expect(mapIconKind('镇派宝剑', '装备宝物')).toBe('treasure');
    expect(mapIconKind('灵石矿脉', '矿脉')).toBe('ore');
  });
  it('图上画建筑与骷髅图标，图例标清', () => {
    const nodes = [
      node({ entityId: 1, name: '九州大陆', locationType: '大陆' }),
      node({ entityId: 2, name: '青云宗', locationType: '宗门', parentId: 1 }),
      node({ entityId: 3, name: '万妖窟', locationType: '妖兽巢穴', parentId: 1 }),
      node({ entityId: 4, name: '千年灵芝', locationType: '药草灵植', parentId: 1 }),
    ];
    const { container } = render(<WorldMapView nodes={nodes} edges={[]} novelId="n1" />);
    expect(container.querySelector('[data-map-icon="sect"]')).toBeTruthy();
    expect(container.querySelector('[data-map-icon="boss"]')).toBeTruthy();
    expect(container.querySelector('[data-map-icon="herb"]')).toBeTruthy();
    expect(screen.getByTestId('map-legend').textContent).toContain('宗门城池');
    expect(screen.getByTestId('map-legend').textContent).toContain('危险');
    expect(screen.getByTestId('map-legend').textContent).toContain('资源');
  });
});

describe('地图层级：天上地下世界之外', () => {
  it('按名字归层并可切换', () => {
    expect(mapRealmOf('青云城', '城市')).toBe('ground');
    expect(mapRealmOf('凌霄天宫', '建筑')).toBe('sky');
    expect(mapRealmOf('幽冥地宫', '秘境')).toBe('under');
    expect(mapRealmOf('虚空异界', '其他')).toBe('beyond');
    const nodes = [
      node({ entityId: 1, name: '青云城', locationType: '城市' }),
      node({ entityId: 2, name: '凌霄天宫', locationType: '建筑' }),
      node({ entityId: 3, name: '幽冥地宫', locationType: '秘境' }),
      node({ entityId: 4, name: '虚空异界', locationType: '其他' }),
    ];
    render(<WorldMapView nodes={nodes} edges={[]} novelId="n1" />);
    expect(screen.getByTestId('map-realm-sky').textContent).toContain('天上');
    fireEvent.click(screen.getByTestId('map-realm-sky'));
    expect(screen.getByTestId('map-canvas').dataset.realm).toBe('sky');
    expect(screen.getByTestId('map-node-entity:2')).toBeDefined();
    fireEvent.click(screen.getByTestId('map-realm-beyond'));
    expect(screen.getByTestId('map-node-entity:4')).toBeDefined();
  });
});
