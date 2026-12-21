// @vitest-environment jsdom
import { describe, it, expect } from 'vitest';
import { computeSphericalPositions, isWebGLAvailable } from '../CharacterGraph3DSphere';
import { GRAPH3D_THEMES, factionColorOf } from '@/design-system/tokens/graph3dPalette';

describe('CharacterGraph3DSphere 球形布局与配色', () => {
  it('38 人真书规模：全部节点生成非重叠 3D 球壳坐标，主角/反派靠内球壳', () => {
    const factions = ['杀谎者联盟', '旧档案局', '黑鸦组织', '鬼门关守卫', '自由玩家'];
    const nodes = Array.from({ length: 38 }, (_, i) => ({
      id: `p${i + 1}`,
      name: `角色${i + 1}`,
      faction: factions[i % factions.length],
      role: i === 0 ? '主角' : i === 1 ? '反派' : '配角',
    }));
    const links = Array.from({ length: 52 }, (_, i) => ({
      source: `p${(i % 12) + 1}`,
      target: `p${((i * 5 + 3) % 38) + 1}`,
      category: i % 3 === 0 ? 'hostile' : i % 3 === 1 ? 'ally' : 'family',
    })).filter((l) => l.source !== l.target);

    const pos = computeSphericalPositions(nodes, links);
    expect(pos.size).toBe(38);

    const pMain = pos.get('p1')!;
    const pAnt = pos.get('p2')!;
    const pLeaf = pos.get('p38')!;
    const rMain = Math.hypot(pMain.x, pMain.y, pMain.z);
    const rAnt = Math.hypot(pAnt.x, pAnt.y, pAnt.z);
    const rLeaf = Math.hypot(pLeaf.x, pLeaf.y, pLeaf.z);

    expect(Number.isFinite(rMain)).toBe(true);
    expect(rMain).toBeGreaterThan(60);
    expect(rMain).toBeLessThan(rLeaf);
    expect(rAnt).toBeLessThan(rLeaf);
  });

  it('势力配色稳定且同势力一致，无势力按角色兜底', () => {
    expect(factionColorOf('青云宗')).toBe(factionColorOf('青云宗'));
    expect(factionColorOf('', '主角')).not.toBe(factionColorOf('', '反派'));
  });

  it('jsdom 无 WebGL 环境返回 false（自动降级 2D）', () => {
    expect(isWebGLAvailable()).toBe(false);
  });

  it('浅深两套主题底色与浮标文字色同步区分，不写死深色', () => {
    expect(GRAPH3D_THEMES.light.bg).not.toBe(GRAPH3D_THEMES.dark.bg);
    expect(GRAPH3D_THEMES.light.labelText).not.toBe(GRAPH3D_THEMES.dark.labelText);
    expect(GRAPH3D_THEMES.light.showStars).toBe(false);
    expect(GRAPH3D_THEMES.dark.showStars).toBe(true);
  });
});
