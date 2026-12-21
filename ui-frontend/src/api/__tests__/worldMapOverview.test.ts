/** @vitest-environment jsdom */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import client from '../client';
import { novelApi } from '../novel';

vi.mock('../client', () => ({
  default: { get: vi.fn() },
  unwrapData: (resp: any) => resp?.data ?? resp,
}));

const mockedGet = vi.mocked(client.get);

describe('getWorldMapOverview 透传（entity:N id / summary / links / layers）', () => {
  beforeEach(() => vi.clearAllMocks());

  it('id 原样保留不转 0，description 取 summary，links 兼容为 edges', async () => {
    mockedGet.mockResolvedValue({
      data: {
        nodes: [
          {
            id: 'entity:5',
            entity_id: 5,
            name: '青云宗',
            type: 'location',
            summary: '剑修宗门',
            importance: 4,
            map_layer_id: 2,
            position: { x: 120, y: 80, z: null, pinned: true },
            location_type: '宗门',
            parent_id: 1,
            chapters: [1, 3],
            characters: [{ name: '林渊', relation: '常驻' }],
            events: [{ id: 9, title: '宗门大比', chapter_no: 3 }],
          },
          {
            id: 'entity:6',
            entity_id: 6,
            name: '鬼门关',
            type: 'location',
            summary: '',
            description: '边关要塞',
            importance: null,
            map_layer_id: null,
            position: { x: null, y: null },
          },
        ],
        links: [
          { id: 'rel:1', source: 'entity:5', target: 'entity:6', predicate: 'route', label: '官道', weight: 2, description: '' },
          { id: 'rel:2', source_id: 6, target_id: 5, predicate: 'adjacent_to', label: '', weight: 1, description: '' },
        ],
        layers: [
          { id: 2, name: '人间界', description: '', background_image_url: '', width: 1000, height: 800, map_style: 'grid' },
        ],
        spatial_gaps: [
          { entity_id: 6, name: '鬼门关', gap_type: 'isolated', reason: '该地点未参与任何空间关系' },
          { entity_id: null, name: '', gap_type: '', reason: '' },
        ],
        change_log: [
          { id: 3, entity_id: 5, action: 'update', summary: '编辑地点「青云宗」', created_at: '2026-12-21 15:00:00' },
        ],
      },
    } as any);

    const overview = await novelApi.getWorldMapOverview('7');
    expect(overview.nodes[0].id).toBe('entity:5');
    expect(overview.nodes[0].entityId).toBe(5);
    expect(overview.nodes[0].description).toBe('剑修宗门');
    expect(overview.nodes[0].position).toEqual({ x: 120, y: 80 });
    expect(overview.nodes[0].mapLayerId).toBe(2);
    expect(overview.nodes[0].importance).toBe(4);
    expect(overview.nodes[1].description).toBe('边关要塞');
    expect(overview.nodes[1].position).toBeNull();
    expect(overview.nodes[1].importance).toBe(3);
    expect(overview.edges).toHaveLength(2);
    expect(overview.edges[0]).toMatchObject({ source: 'entity:5', target: 'entity:6', predicate: 'route', label: '官道' });
    expect(overview.edges[1]).toMatchObject({ source: 'entity:6', target: 'entity:5', predicate: 'adjacent_to' });
    expect(overview.layers).toEqual([
      { id: 2, name: '人间界', description: '', backgroundImageUrl: '', width: 1000, height: 800, mapStyle: 'grid' },
    ]);
    // 空间提醒真字段映射（此前只认 title/message 渲染成空白橙条），空条过滤
    expect(overview.spatialGaps).toEqual([
      { entityId: 6, name: '鬼门关', gapType: 'isolated', reason: '该地点未参与任何空间关系' },
    ]);
    expect(overview.nodes[0].locationType).toBe('宗门');
    expect(overview.nodes[0].parentId).toBe(1);
    expect(overview.nodes[0].chapters).toEqual([1, 3]);
    expect(overview.nodes[0].characters).toEqual([{ name: '林渊', relation: '常驻' }]);
    expect(overview.nodes[0].events).toEqual([{ id: 9, title: '宗门大比', chapterNo: 3 }]);
    expect(overview.changeLog).toEqual([
      { id: 3, entityId: 5, action: 'update', summary: '编辑地点「青云宗」', createdAt: '2026-12-21 15:00:00' },
    ]);
  });

  it('edges 字段同样认，空响应不崩', async () => {
    mockedGet.mockResolvedValue({ data: { nodes: [], edges: [], layers: [] } } as any);
    const overview = await novelApi.getWorldMapOverview('7');
    expect(overview).toEqual({ nodes: [], edges: [], layers: [], spatialGaps: [], pendingProposals: [], changeLog: [] });
  });
});
