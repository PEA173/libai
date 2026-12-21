// @vitest-environment jsdom
/** 王者式同心圆：中心大圆/内圈邻居/外圈灰白、只画中心边+胶囊、点人换中心、点线/双选看故事、无3D */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import CharacterGraph3D, { layoutEgoPositions, egoNeighborIds } from '../CharacterGraph3D';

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
vi.mock('@/api/novel', () => ({
  novelApi: {
    listChapters: vi.fn().mockResolvedValue({ data: { chapters: [
      { id: 'c1', chapter_number: 1, title: '拜师' },
      { id: 'c2', chapter_number: 2, title: '下山' },
      { id: 'c3', chapter_number: 3, title: '决战' },
    ] } }),
    getChapter: vi.fn().mockImplementation((_n: string, id: string) => Promise.resolve({
      data: { content: id === 'c1' ? '林渊拜沈孤鸿为师，苏晚在旁。' : id === 'c2' ? '林渊与夜无痕交手。' : '众人决战，路人甲围观。' },
    })),
  },
}));
vi.mock('@/api/modelQueue', () => ({
  fetchModelQueue: vi.fn().mockResolvedValue([]),
  formatQueueAhead: () => '',
}));

const DATA = {
  nodes: [
    { id: '林渊', name: '林渊', faction: '青云宗', role: '主角', character_id: 1, source: 'library' },
    { id: '苏晚', name: '苏晚', faction: '青云宗', role: '配角', character_id: 2, source: 'library' },
    { id: '沈孤鸿', name: '沈孤鸿', faction: '青云宗', role: '配角', character_id: 3, source: 'library' },
    { id: '夜无痕', name: '夜无痕', faction: '魔教', role: '反派', character_id: 4, source: 'library' },
    { id: '路人甲', name: '路人甲', faction: '散修', role: '配角', character_id: 5, source: 'library' },
  ],
  links: [
    { source: '林渊', target: '苏晚', relation: '道侣', category: 'intimate' },
    { source: '沈孤鸿', target: '林渊', relation: '师父', category: 'mentor' },
    { source: '夜无痕', target: '林渊', relation: '宿敌', category: 'hostile' },
    { source: '苏晚', target: '沈孤鸿', relation: '同门', category: 'social' },
  ],
} as any;

describe('同心圆布局纯逻辑', () => {
  it('中心居中、邻居内圈、其余外圈', () => {
    const pos = layoutEgoPositions('林渊', DATA.nodes, DATA.links);
    expect(pos.get('林渊')).toEqual({ x: 450, y: 320 });
    expect(egoNeighborIds('林渊', DATA.nodes, DATA.links).sort()).toEqual(['夜无痕', '沈孤鸿', '苏晚'].sort());
    const dist = (id: string) => Math.hypot(pos.get(id)!.x - 450, pos.get(id)!.y - 320);
    expect(dist('路人甲')).toBeGreaterThan(dist('苏晚'));
  });
});

describe('同心圆界面', () => {
  it('无3D切换、只画中心边、胶囊在线上、点人换中心', () => {
    render(<CharacterGraph3D data={DATA} isDark={false} novelId="n1" />);
    expect(screen.queryByTestId('graph-dim-3d')).toBeNull();
    expect(screen.queryByTestId('graph-dim-2d')).toBeNull();
    expect(screen.getByTestId('character-node-林渊')).toHaveAttribute('data-ring', 'center');
    expect(screen.getByTestId('character-node-苏晚')).toHaveAttribute('data-ring', 'inner');
    expect(screen.getByTestId('character-node-路人甲')).toHaveAttribute('data-ring', 'outer');
    // 默认中心边全画 3 条，邻居之间的同门线永不画
    expect(document.querySelectorAll('[data-testid="graph-link"]').length).toBe(3);
    expect(screen.getByTestId('graph-relation-capsule-夜无痕')).toHaveTextContent('宿敌');
    // 关掉爱情/师徒图例：只剩宿敌 1 条
    fireEvent.click(screen.getByTestId('graph-legend-intimate'));
    fireEvent.click(screen.getByTestId('graph-legend-mentor'));
    expect(document.querySelectorAll('[data-testid="graph-link"]').length).toBe(1);
    // 点外圈路人甲换中心：他成中心，原中心去外圈
    fireEvent.click(screen.getByTestId('character-node-路人甲'));
    expect(screen.getByTestId('character-node-路人甲')).toHaveAttribute('data-ring', 'center');
    expect(screen.getByTestId('character-node-林渊')).toHaveAttribute('data-ring', 'outer');
  });

  it('点胶囊看两人故事：关系+共同章节（正文推断）', async () => {
    render(<CharacterGraph3D data={DATA} isDark={false} novelId="n1" />);
    fireEvent.click(screen.getByTestId('graph-relation-capsule-夜无痕'));
    expect(await screen.findByTestId('graph-story-panel')).toBeInTheDocument();
    expect(screen.getByTestId('graph-story-relations')).toHaveTextContent('宿敌');
    // 第2章林渊与夜无痕共同出现
    expect((await screen.findAllByText(/第2章/)).length).toBeGreaterThan(0);
    expect(screen.getByTestId('graph-story-chapters')).toHaveTextContent('下山');
  });

  it('底部双选看故事 + 章节滑杆存在', async () => {
    render(<CharacterGraph3D data={DATA} isDark={false} novelId="n1" />);
    expect(screen.getByTestId('graph-bottom-bar')).toBeInTheDocument();
    expect(screen.getByTestId('graph-chapter-slider')).toBeInTheDocument();
    expect(screen.getByTestId('graph-story-open')).toBeDisabled();
  });
});
