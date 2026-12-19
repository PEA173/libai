import { describe, it, expect } from 'vitest';
import { meltCardToAsset } from '../MeltCardPicker';
import {
  COVER_PLATFORMS,
  COVER_PRESET_PLATFORM_GROUPS,
  coverPresetPlatformShortName,
} from '../../cover/coverPlatformSpecs';
import { PLATFORM_CHIP_ORDER } from '../../cover/coverCanvasOptions';
import type { MeltCard } from '@/api/melt';

const card = {
  id: 'c1', type: 'opening', title: '开篇钩子', content: '正文', category: '开篇',
  tags: [], rarity: 'fine', description: '说明', favorite: false,
  source_title: '某书', created_at: '', updated_at: '',
} as MeltCard;

describe('熔书库选卡 → 熔炉资产映射（与后端 card_to_fusion 同口径）', () => {
  it('source_ref=melt:<id>，类型映射 opening→opening_hook', () => {
    const a = meltCardToAsset(card);
    expect(a.source_ref).toBe('melt:c1');
    expect(a.source_work_id).toBe('melt:c1');
    expect(a.asset_type).toBe('opening_hook');
    expect(a.selected).toBe(true);
    expect(a.content).toBe('正文');
  });
});

describe('封面平台注册表唯一真源', () => {
  it('chip 顺序 = COVER_PLATFORMS 顺序，规格数字不变', () => {
    expect(PLATFORM_CHIP_ORDER).toEqual(COVER_PLATFORMS.map((p) => p.id));
    const byId = Object.fromEntries(COVER_PLATFORMS.map((p) => [p.id, p.sizes[0]]));
    expect(byId.qidian).toEqual({ width: 600, height: 800 });
    expect(byId.fanqie).toEqual({ width: 600, height: 800 });
    expect(byId.qimao).toEqual({ width: 600, height: 800 });
    expect(byId.jinjiang).toEqual({ width: 200, height: 280 });
    expect(byId['17k']).toEqual({ width: 188, height: 270 });
    expect(byId.zongheng).toEqual({ width: 210, height: 280 });
    expect(byId.feilu).toEqual({ width: 500, height: 700 });
  });
  it('盐言/自定义是预设专用组，不参与导出', () => {
    const yanyan = COVER_PRESET_PLATFORM_GROUPS.find((g) => g.id === 'yanyan');
    expect(yanyan?.exportable).toBe(false);
    expect(coverPresetPlatformShortName('fanqie')).toBe('番茄');
    expect(COVER_PRESET_PLATFORM_GROUPS.filter((g) => g.exportable)).toHaveLength(7);
  });
});
