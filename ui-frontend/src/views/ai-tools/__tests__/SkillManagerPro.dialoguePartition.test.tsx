// @vitest-environment jsdom
/**
 * 功能漏批4 C-02/C-03：技能页分区明示 + 同步失败不报假成功。
 * - 对话可用（dialogue_available）区有开关；内部流水线区无开关、只有标签。
 * - setActive 回 code=2（已保存但对话侧同步失败）时弹 warning 明示，
 *   开关状态照常更新（保存确实落库了）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';

import SkillManagerPro from '../SkillManagerPro';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;
if (!window.matchMedia) {
  (window as any).matchMedia = () => ({
    matches: false, addListener() {}, removeListener() {},
    addEventListener() {}, removeEventListener() {}, dispatchEvent() { return false; },
  });
}

const mk = (id: string, dialogue: boolean) => ({
  id, name: id, display_name: id, description: `${id} 的用途说明`,
  type: 'builtin', tier: 'product', active: true, slug: id,
  dialogue_available: dialogue,
});

const SKILLS = [
  mk('brainhole_framework', true),
  mk('deconstruct', true),
  mk('melt_split_book', false),
  mk('cover_prompt_designer', false),
];

const h = vi.hoisted(() => ({
  setActive: vi.fn(async (_ids: string[]) => ({ code: 0, data: { dsh_catalog_ok: true } })),
}));

vi.mock('@/api/skill', () => ({
  skillApi: {
    list: vi.fn(async () => ({ code: 0, data: { skills: SKILLS } })),
    getActive: vi.fn(async () => ({
      code: 0,
      data: { is_configured: true, active_skill_ids: SKILLS.map((s) => s.id) },
    })),
    storage: vi.fn(async () => ({
      code: 0,
      data: {
        root: 'skills', exists: true, writable: true, env_override: false,
        stats: { builtin: 4, custom: 0, learned: 0, total_bytes: 100, product_bytes: 100, system_bytes: 0 },
        layout: [],
      },
    })),
    archived: vi.fn(async () => ({ code: 0, data: { items: [] } })),
    usage: vi.fn(async () => ({ code: 0, data: { usage: [] } })),
    setActive: h.setActive,
    exportUrl: vi.fn(() => ''),
  },
}));

function wrap() {
  return render(
    <MemoryRouter><App><SkillManagerPro /></App></MemoryRouter>,
  );
}

beforeEach(() => {
  h.setActive.mockClear();
  h.setActive.mockResolvedValue({ code: 0, data: { dsh_catalog_ok: true } });
});

describe('SkillManagerPro 对话可用 / 内部流水线分区', () => {
  it('两区明示：对话区有开关，内部区无开关只有标签', async () => {
    wrap();
    await waitFor(() => {
      expect(screen.getByText(/对话可用（2）/)).toBeInTheDocument();
    });
    expect(screen.getByText(/内部流水线（2）/)).toBeInTheDocument();
    const dialogue = document.querySelector('[data-skill-section="dialogue"]') as HTMLElement;
    const pipeline = document.querySelector('[data-skill-section="pipeline"]') as HTMLElement;
    expect(dialogue).not.toBeNull();
    expect(pipeline).not.toBeNull();
    expect(within(dialogue).getByText('brainhole_framework')).toBeInTheDocument();
    expect(within(dialogue).getAllByRole('switch')).toHaveLength(2);
    expect(within(pipeline).getByText('melt_split_book')).toBeInTheDocument();
    expect(within(pipeline).queryAllByRole('switch')).toHaveLength(0);
    expect(within(pipeline).getAllByText('内部流水线').length).toBeGreaterThan(0);
  });

  it('同步失败 code=2：warning 明示，不报假成功', async () => {
    h.setActive.mockResolvedValue({
      code: 2,
      message: '激活列表已保存，但对话侧技能目录同步失败，启停暂未在对话里生效',
      data: { dsh_catalog_ok: false, dsh_catalog: '技能目录已同步；失败：x: frontmatter 缺 name' },
    } as any);
    wrap();
    await waitFor(() => {
      expect(screen.getByText(/对话可用（2）/)).toBeInTheDocument();
    });
    const dialogue = document.querySelector('[data-skill-section="dialogue"]') as HTMLElement;
    fireEvent.click(within(dialogue).getAllByRole('switch')[0]);
    await waitFor(() => {
      expect(document.body.textContent).toContain('对话侧技能目录同步失败');
    });
    expect(document.body.textContent).toContain('frontmatter 缺 name');
  });
});
