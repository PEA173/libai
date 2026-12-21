import { describe, it, expect } from 'vitest';
import {
  contourPath,
  forestPoints,
  generateTerrain,
  landFraction,
  peakPoints,
  sampleHeight,
  traceRivers,
} from '../worldMapTerrain';
import type { TerrainAnchor } from '../worldMapTerrain';
import { WORLD_MAP_STYLES, WORLD_MAP_STYLES_DARK } from '@/design-system/tokens/worldMapStyles';

const A = (
  id: string, x: number, y: number, type: string, depth = 2,
  territory: TerrainAnchor['territory'] = null,
): TerrainAnchor => ({ id, x, y, type, depth, importance: 3, territory });

// 23 地点规模：大陆 > 3 州 > 宗门/城市/山川/水域…
const ANCHORS: TerrainAnchor[] = [
  A('continent', 800, 500, '大陆', 0, { x: 98, y: 78, w: 1404, h: 844 }),
  A('z1', 420, 430, '州郡', 1, { x: 130, y: 150, w: 560, h: 620 }),
  A('z2', 980, 430, '州郡', 1, { x: 720, y: 150, w: 480, h: 620 }),
  A('z3', 1340, 430, '州郡', 1, { x: 1220, y: 150, w: 260, h: 620 }),
  A('sect', 430, 330, '宗门', 2, { x: 330, y: 250, w: 220, h: 180 }),
  A('city1', 300, 520, '城市'), A('mt1', 560, 620, '山川'),
  A('b1', 380, 300, '建筑'), A('b2', 490, 380, '建筑'), A('b3', 430, 450, '建筑'),
  A('secret', 620, 700, '秘境', 3), A('b4', 350, 580, '建筑'),
  A('port', 900, 560, '城市'), A('gate', 1080, 640, '城市'),
  A('river', 980, 470, '水域'), A('dock', 860, 650, '建筑', 3),
  A('inn', 1150, 300, '村镇'), A('battle', 700, 260, '其他'),
  A('gorge', 1240, 560, '山川'), A('cliff', 1400, 300, '其他'),
  A('valley', 1330, 700, '秘境'), A('herb', 1260, 780, '建筑', 3),
];

describe('真地形引擎：高度场', () => {
  it('种子确定性：同种子同地形，不同种子不同地形', () => {
    const f1 = generateTerrain('book-1', ANCHORS, 1600, 1000);
    const f2 = generateTerrain('book-1', ANCHORS, 1600, 1000);
    const f3 = generateTerrain('book-2', ANCHORS, 1600, 1000);
    expect(Array.from(f1.heights)).toEqual(Array.from(f2.heights));
    expect(Array.from(f1.heights)).not.toEqual(Array.from(f3.heights));
  });

  it('陆地占比合理，边缘是海，非水域地点都在陆地上、水域在洼地、山川是高山', () => {
    for (const seed of ['book-1', 'book-2', '1797859192519']) {
      const f = generateTerrain(seed, ANCHORS, 1600, 1000);
      const frac = landFraction(f);
      expect(frac).toBeGreaterThan(0.3);
      expect(frac).toBeLessThan(0.72);
      // 四边中点是海（海岸不贴框）
      for (const [x, y] of [[800, 6], [800, 994], [6, 500], [1594, 500]]) {
        expect(sampleHeight(f, x, y)).toBeLessThan(f.seaLevel);
      }
      for (const a of ANCHORS) {
        const h = sampleHeight(f, a.x, a.y);
        if (a.type === '水域') expect(h).toBeLessThan(f.seaLevel);
        else if (a.depth >= 1) expect(h).toBeGreaterThan(f.seaLevel);
        if (a.type === '山川') expect(h).toBeGreaterThan(f.seaLevel + 0.3);
      }
    }
  });

  it('海岸线是高度场等值线闭合环，浅海/等高线都有路径', () => {
    const f = generateTerrain('book-1', ANCHORS, 1600, 1000);
    const coast = contourPath(f, f.seaLevel);
    expect(coast.length).toBeGreaterThan(2000);
    expect(coast).toContain('Z');
    expect(contourPath(f, f.seaLevel - 0.07).length).toBeGreaterThan(500);
    expect(contourPath(f, f.seaLevel + 0.26).length).toBeGreaterThan(200);
  });

  it('河流汇流：多条、从高处流向海/湖、汇流量达标', () => {
    const f = generateTerrain('book-1', ANCHORS, 1600, 1000);
    const rivers = traceRivers(f);
    expect(rivers.length).toBeGreaterThanOrEqual(5);
    for (const river of rivers) {
      expect(river.points.length).toBeGreaterThanOrEqual(4);
      expect(river.accumulation).toBeGreaterThanOrEqual(90);
      const head = river.points[0];
      const tail = river.points[river.points.length - 1];
      // 河口不高于源头（往低处流），且河口接近海平面或汇入主河
      expect(sampleHeight(f, tail[0], tail[1])).toBeLessThanOrEqual(
        sampleHeight(f, head[0], head[1]) + 0.05,
      );
    }
    // 至少一条主河真正流进海/湖
    const reachesWater = rivers.some((river) => {
      const tail = river.points[river.points.length - 1];
      return sampleHeight(f, tail[0], tail[1]) <= f.seaLevel + 0.03;
    });
    expect(reachesWater).toBe(true);
  });

  it('森林按海拔湿度成片、山峰只在高处，都避开图钉', () => {
    const f = generateTerrain('book-1', ANCHORS, 1600, 1000);
    const avoid = ANCHORS.map((a) => ({ x: a.x, y: a.y, r: 36 }));
    const forest = forestPoints(f, avoid);
    expect(forest.length).toBeGreaterThan(20);
    for (const t of forest) {
      const h = sampleHeight(f, t.x, t.y);
      expect(h).toBeGreaterThan(f.seaLevel);
      expect((h - f.seaLevel) / 0.55).toBeLessThan(0.55);
      for (const a of ANCHORS) expect(Math.hypot(a.x - t.x, a.y - t.y)).toBeGreaterThanOrEqual(35);
    }
    const peaks = peakPoints(f, avoid.map((a) => ({ ...a, r: 34 })));
    for (const pk of peaks) {
      expect(sampleHeight(f, pk.x, pk.y - 8)).toBeGreaterThan(f.seaLevel + 0.2);
    }
  });

  it('三风格浅/深两套配色齐全：浅底亮、深底暗、地形分层都在', () => {
    const lum = (hex: string) => {
      const v = parseInt(hex.replace('#', ''), 16);
      return (((v >> 16) & 255) + ((v >> 8) & 255) + (v & 255)) / 3;
    };
    for (const key of ['simple', 'parchment', 'ink'] as const) {
      expect(lum(WORLD_MAP_STYLES[key].bg)).toBeGreaterThan(170);
      expect(lum(WORLD_MAP_STYLES_DARK[key].bg)).toBeLessThan(90);
      expect(lum(WORLD_MAP_STYLES_DARK[key].labelColor)).toBeGreaterThan(180);
      for (const style of [WORLD_MAP_STYLES[key], WORLD_MAP_STYLES_DARK[key]]) {
        expect(style.terrain.seaDeep).toBeTruthy();
        expect(style.terrain.snow).toBeTruthy();
        expect(style.terrain.coast).toBeTruthy();
        expect(style.terrain.shade).toBeGreaterThan(0.3);
      }
    }
    // 三风格真区别：底色/海岸/等高线强度互不相同
    const bgs = new Set(['simple', 'parchment', 'ink'].map((k) => WORLD_MAP_STYLES[k as 'simple'].bg));
    expect(bgs.size).toBe(3);
    expect(WORLD_MAP_STYLES.parchment.terrain.contourOpacity)
      .toBeGreaterThan(WORLD_MAP_STYLES.simple.terrain.contourOpacity);
  });
});
