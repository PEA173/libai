// @vitest-environment jsdom
/** 批4 人物图谱：分类图例/概览/密度自适应/抽取预览合并 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import CharacterGraph3D, {
  effectiveDensity,
  visibleNodeIdsForDensity,
  coreGraphNodeIds,
  isImportantRelation,
  graphOverview,
  mergeExtractPreview,
  dedupeGraph,
  canonicalCharacterName,
} from '../CharacterGraph3D';

if (typeof window !== 'undefined' && !window.matchMedia) {
  window.matchMedia = ((query: string) => ({
    matches: false, media: query, onchange: null,
    addListener: () => {}, removeListener: () => {},
    addEventListener: () => {}, removeEventListener: () => {},
    dispatchEvent: () => false,
  })) as any;
}

vi.mock('@/api/creative', () => ({
  characterGraph3DApi: { getGraph: vi.fn().mockResolvedValue({ data: { nodes: [], links: [] } }) },
}));
vi.mock('@/api/novel', () => ({ novelApi: { listChapters: vi.fn(), getChapter: vi.fn() } }));
vi.mock('@/api/modelQueue', () => ({
  fetchModelQueue: vi.fn().mockResolvedValue([]),
  formatQueueAhead: () => '',
}));

function makeData(n: number) {
  const nodes = Array.from({ length: n }, (_, i) => ({
    id: `人物${i}`, name: `人物${i}`, faction: i % 2 ? '青云宗' : '魔教',
    role: i === 0 ? '主角' : i === 1 ? '反派' : '配角',
    character_id: i + 1, source: 'library', description: `简介${i}`,
  }));
  const cats = ['family', 'intimate', 'mentor', 'hostile', 'ally', 'hierarchical'];
  const links = Array.from({ length: n - 1 }, (_, i) => ({
    source: '人物0', target: `人物${i + 1}`,
    relation: ['父亲', '道侣', '师父', '宿敌', '盟友', '上司'][i % 6],
    category: cats[i % 6], relation_id: i + 1, source_kind: 'library',
  }));
  return { nodes, links } as any;
}

describe('批4 密度与概览纯逻辑', () => {
  it('自适应：人少全看，人多默认只画核心人物', () => {
    expect(effectiveDensity('auto', 12)).toBe('all');
    expect(effectiveDensity('auto', 20)).toBe('core');
    expect(effectiveDensity('auto', 38)).toBe('core');
    expect(effectiveDensity('auto', 300)).toBe('core');
    expect(effectiveDensity('core', 30)).toBe('core');
  });

  it('核心人物约 10 人封顶 12，主角反派必入；重要关系只有敌对/同盟/亲情', () => {
    const data = makeData(38);
    const core = coreGraphNodeIds(data.nodes, data.links);
    expect(core.size).toBeGreaterThanOrEqual(8);
    expect(core.size).toBeLessThanOrEqual(12);
    expect(core.has('人物0')).toBe(true);
    expect(core.has('人物1')).toBe(true);
    expect(isImportantRelation({ category: 'hostile' })).toBe(true);
    expect(isImportantRelation({ category: 'ally' })).toBe(true);
    expect(isImportantRelation({ category: 'family' })).toBe(true);
    expect(isImportantRelation({ category: 'mentor' })).toBe(false);
    expect(isImportantRelation({ category: 'social' })).toBe(false);
  });

  it('只看核心/展开层级控制节点数', () => {
    const data = makeData(60);
    const core = visibleNodeIdsForDensity(data.nodes, data.links, 'core');
    expect(core.size).toBeLessThan(60);
    expect(core.has('人物0')).toBe(true);
    const layer1 = visibleNodeIdsForDensity(data.nodes, data.links, 'layer1', '人物0');
    expect(layer1.size).toBe(60); // 主角连所有人，1 层即全部
    const all = visibleNodeIdsForDensity(data.nodes, data.links, 'all');
    expect(all.size).toBe(60);
  });

  it('概览：核心人物与主要对立', () => {
    const data = makeData(10);
    const ov = graphOverview(data.nodes, data.links);
    expect(ov.totalNodes).toBe(10);
    expect(ov.core[0].name).toBe('人物0');
    expect(ov.hostile.length).toBeGreaterThan(0);
  });

  it('抽取预览合并去重 + 已在库标记', () => {
    const merged = mergeExtractPreview(
      [
        { characters: [{ name: '林渊' }, { name: '苏晚' }],
          relationships: [{ source: '林渊', target: '苏晚', relation_type: '道侣' }] },
        { characters: [{ name: '苏晚' }, { name: '沈孤鸿' }],
          relationships: [{ source: '苏晚', target: '林渊', relation_type: '道侣' }] },
      ],
      new Set(['林渊']),
      new Set(),
    );
    expect(merged.characters.map((c: any) => c.name)).toEqual(['林渊', '苏晚', '沈孤鸿']);
    expect(merged.characters[0].exists).toBe(true);
    expect(merged.relationships).toHaveLength(1);
  });
});

describe('批4 图谱界面', () => {
  it('概览条 + 默认中心关系全画 + 图例开关增减 + 悬停看全部 + 隐藏连线', () => {
    render(<CharacterGraph3D data={makeData(12)} isDark novelId="n1" />);
    expect(screen.getByTestId('graph-overview')).toHaveTextContent('共 12 人');
    expect(screen.getByTestId('graph-overview')).toHaveTextContent('核心人物');
    expect(screen.getByTestId('graph-legend-hostile')).toHaveTextContent('敌对');
    expect(screen.getByTestId('graph-legend-mentor')).toHaveTextContent('师徒');
    // 中心人物0 的 11 条中心边默认全画（只画中心边，不画邻居之间）
    const linesBefore = document.querySelectorAll('[data-testid="graph-link"]').length;
    expect(linesBefore).toBe(11);
    expect(screen.getByTestId('graph-legend-hostile')).toHaveAttribute('data-on', 'true');
    expect(screen.getByTestId('graph-legend-mentor')).toHaveAttribute('data-on', 'true');
    // 关掉师徒类别：少 2 条
    fireEvent.click(screen.getByTestId('graph-legend-mentor'));
    expect(document.querySelectorAll('[data-testid="graph-link"]').length).toBe(9);
    // 关掉敌对类别：再少 2 条
    fireEvent.click(screen.getByTestId('graph-legend-hostile'));
    expect(document.querySelectorAll('[data-testid="graph-link"]').length).toBe(7);
    // 悬停主角：他的全部 11 条关系都显示
    fireEvent.mouseEnter(screen.getByTestId('character-node-人物0'));
    expect(document.querySelectorAll('[data-testid="graph-link"]').length).toBe(11);
    fireEvent.mouseLeave(screen.getByTestId('character-node-人物0'));
    fireEvent.click(screen.getByTestId('graph-hide-links'));
    expect(document.querySelectorAll('[data-testid="graph-link"]').length).toBe(0);
  });

  it('点人出详情：库内人物可改错，推演人物明示入库', () => {
    const data = makeData(4);
    data.nodes[3] = { ...data.nodes[3], character_id: null, source: 'reader' };
    render(<CharacterGraph3D data={data} isDark novelId="n1" />);
    fireEvent.click(screen.getByTestId('character-node-人物0'));
    expect(screen.getByTestId('graph-edit-open')).toBeInTheDocument();
    expect(screen.getByTestId('graph-delete-person')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('graph-edit-open'));
    expect(screen.getByTestId('graph-edit-name')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('character-node-人物3'));
    expect(screen.getByTestId('graph-reader-actions')).toBeInTheDocument();
    expect(screen.getByTestId('graph-import-reader')).toBeInTheDocument();
  });
});

describe('重复提及去重与占位不算核心', () => {
  it('马修两次提及并成一人，占位不进核心，0关系核心为空', () => {
    expect(canonicalCharacterName('马修（第二次提及）')).toBe('马修');
    const nodes = [
      { id: '1', name: '马修' }, { id: '2', name: '马修（第二次提及）' },
      { id: '3', name: '（待命名主角）', role: '主角' }, { id: '4', name: '陈然' },
    ];
    const { nodes: out, links, merged } = dedupeGraph(nodes, [
      { source: '2', target: '4', relation: '朋友' },
      { source: '1', target: '4', relation: '朋友' },
    ]);
    expect(merged).toBe(1);
    expect(out.map((n: any) => n.name)).toEqual(['马修', '（待命名主角）', '陈然']);
    expect(links).toHaveLength(1);
    const ov = graphOverview(out, []);
    expect(ov.totalNodes).toBe(2);
    expect(ov.placeholderCount).toBe(1);
    expect(ov.core).toEqual([]);
  });
});
