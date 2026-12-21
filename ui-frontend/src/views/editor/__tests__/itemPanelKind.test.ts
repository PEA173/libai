/**
 * 40簇小体量批·线B：世界观百科物品改/删打错表修复的归一化侧。
 * 物品与世界观混排同一页，必须靠 panelKind 区分来源表；
 * items/list 的 camelCase 主人/地点要归一回 owner_id/location_id。
 */
import { describe, it, expect } from 'vitest';
import { normalizePanelItem } from '../workMaterials';

describe('normalizePanelItem 来源标记', () => {
  it('物品：panelKind=item，主人/地点归一', () => {
    const item = normalizePanelItem('item', {
      id: 7,
      name: '青锋剑',
      effect: '削铁如泥',
      category: '神兵至宝',
      ownerId: '林玄',
      locationId: '青云宗',
    });
    expect(item).toMatchObject({
      id: '7',
      title: '青锋剑',
      content: '削铁如泥',
      panelKind: 'item',
      owner_id: '林玄',
      location_id: '青云宗',
    });
  });

  it('世界观：panelKind=world，不冒充物品', () => {
    const world = normalizePanelItem('world', {
      id: 7,
      name: '天道法则',
      category: '法则',
      description: '九重天',
    });
    expect(world.panelKind).toBe('world');
    expect(world.title).toBe('天道法则');
  });
});
