/**
 * T-096：热度徽章只由「本次榜单的相对门槛」决定，且不许再出现负面标签。
 *
 * 修之前（MarketRadar.tsx）：写死 10 万/50 万 两个绝对数，低于 10 万还打「低在读」。
 * 后果有两层：
 *  1) 30 本的分类榜里几乎没人过 10 万（真实在读数常在几万），等于全榜无徽章；
 *     换成另一条量级的榜又全员爆款 —— 门槛和榜单没关系，徽章就不说明任何事。
 *  2) 「低在读」是把"没上榜前 20%"写成对作者/作品的判断，而界面上同时挂着
 *     "热度≠作者实力"的说明，两句话互相打架。
 * 现在：前 5% 爆款、前 20% 热门，其余不发徽章（只显示在读人数）。
 */
// @vitest-environment jsdom
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, it, expect } from 'vitest';
import {
  buildHeatCutoffs,
  getBookHeatBadge,
  HEAT_TOP_RATIO,
  HEAT_SECOND_RATIO,
} from '../MarketRadar';

// vitest 的工作目录就是 ui-frontend/（import.meta.url 在这里不是 file: 协议）
const SOURCE = readFileSync(resolve(process.cwd(), 'src/views/market/MarketRadar.tsx'), 'utf-8');

/** 20 本，在读从 100 万逐级降到 5 万（换算成真实量级，避免造假数字）。 */
const READ_COUNTS = Array.from({ length: 20 }, (_, i) => 1000000 - i * 50000);

describe('热度徽章：相对门槛', () => {
  it('前 5% 是爆款、前 20% 是热门、其余没有徽章', () => {
    const cutoffs = buildHeatCutoffs(READ_COUNTS);
    expect(cutoffs).not.toBeNull();

    const texts = READ_COUNTS.map((n) => getBookHeatBadge(n, cutoffs)?.text ?? null);
    // ceil(20 × 5%) = 1 本 → 爆款
    expect(texts.filter((t) => t === '爆款')).toEqual(['爆款']);
    expect(texts[0]).toBe('爆款');
    // ceil(20 × 20%) = 4 本 → 前 4 名里除第 1 名外是热门
    expect(texts.slice(1, 4)).toEqual(['热门', '热门', '热门']);
    // 第 5 名及以后：没有徽章（不再打「低在读」）
    expect(texts.slice(4).every((t) => t === null)).toBe(true);
  });

  it('门槛跟着本次榜单走，不是写死的绝对数', () => {
    const small = buildHeatCutoffs([12000, 9000, 8000, 5000, 3000]);
    const large = buildHeatCutoffs([920000, 880000, 500000, 400000, 300000]);
    // 同一本 4 万在读：在小榜单里是头部，在大榜单里排不上
    expect(getBookHeatBadge(40000, small)?.text).toBe('爆款');
    expect(getBookHeatBadge(40000, large)).toBeNull();
  });

  it('读数为 0（平台没回传）不发徽章，且不进分布计算', () => {
    const cutoffs = buildHeatCutoffs([0, 0, 0, 1000, 2000]);
    expect(cutoffs).toEqual({ hit: 2000, hot: 2000 });
    expect(getBookHeatBadge(0, cutoffs)).toBeNull();
    expect(getBookHeatBadge(0, null)).toBeNull();
    expect(getBookHeatBadge(1000, cutoffs)).toBeNull();
    expect(buildHeatCutoffs([])).toBeNull();
    expect(buildHeatCutoffs([0, 0])).toBeNull();
  });

  it('同分拿同一个徽章（按值切，不按位置切）', () => {
    const cutoffs = buildHeatCutoffs([50000, 50000, 50000, 1000]);
    expect(cutoffs).toEqual({ hit: 50000, hot: 50000 });
    expect(getBookHeatBadge(50000, cutoffs)?.text).toBe('爆款');
  });
});

describe('徽章文案：人话，不带内部术语', () => {
  const FORBIDDEN = ['分位数', '阈值', '百分位', 'percentile', 'quantile', '低在读'];

  it('两种徽章的 tooltip 都不含内部术语', () => {
    const cutoffs = buildHeatCutoffs(READ_COUNTS);
    for (const n of READ_COUNTS) {
      const badge = getBookHeatBadge(n, cutoffs);
      if (!badge) continue;
      for (const word of FORBIDDEN) {
        expect(badge.tip.includes(word), `tooltip 出现内部术语「${word}」: ${badge.tip}`).toBe(false);
      }
    }
  });

  it('tooltip 说清排名口径与免责（前 5% / 前 20%，非作者实力）', () => {
    const cutoffs = buildHeatCutoffs(READ_COUNTS);
    const hit = getBookHeatBadge(READ_COUNTS[0], cutoffs)!;
    const hot = getBookHeatBadge(READ_COUNTS[1], cutoffs)!;
    expect(hit.tip).toContain(`前 ${Math.round(HEAT_TOP_RATIO * 100)}%`);
    expect(hot.tip).toContain(`前 ${Math.round(HEAT_SECOND_RATIO * 100)}%`);
    expect(hit.tip).toContain('本次榜单');
    expect(hit.tip).toContain('不是作者实力');
  });

  it('源码里不再有「低在读」这个负面标签', () => {
    expect(SOURCE.includes('低在读')).toBe(false);
  });
});

describe('徽章判定不再引用绝对在读门槛', () => {
  it('源码里没有 500000 / 100000 这类写死的徽章门槛', () => {
    // 只在徽章判定相关行上查，别的逻辑（分页、字数）另有数字
    const lines = SOURCE.split('\n');
    const start = lines.findIndex((l) => l.includes('getBookHeatBadge'));
    expect(start).toBeGreaterThan(-1);
    const badgeBlock = lines.slice(start - 30, start + 40).join('\n');
    expect(badgeBlock.includes('500000')).toBe(false);
    expect(badgeBlock.includes('100000')).toBe(false);
  });
});
