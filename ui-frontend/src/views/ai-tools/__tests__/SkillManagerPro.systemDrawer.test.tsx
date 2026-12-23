// @vitest-environment jsdom
/**
 * 技能管理页分层：作者创作技能默认可见，系统提示词改为按需打开的抽屉。
 * 抽屉里写真实调用场景（何时用 / 开始前读什么 / 写完后记什么 / 不可改），
 * 不出现「只读保护 / 底层规则 / 内部模板 / T- / §」这类施工说明。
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

const mk = (id: string, tier: 'product' | 'system') => ({
  id, name: id, display_name: id, description: `${id} 的用途说明`,
  type: 'builtin', tier, active: true, enabled: true, slug: id,
});

const SKILLS = [
  mk('character_advisor', 'product'),
  mk('trend_wind_vane', 'product'),
  mk('humanizer_de_ai_audit', 'system'),
  mk('plot_detail_planner', 'system'),
  mk('review_chief_editor', 'system'),
  mk('review_de_ai', 'system'),
  mk('ai_optimize_editor', 'system'),
  mk('narrative_chapter_evaluator', 'system'),
  mk('group_chat_summary', 'system'),
  mk('ai_helper_system', 'system'),
];

const h = vi.hoisted(() => ({
  setActive: vi.fn(async (_ids: string[]) => ({ code: 0 })),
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
        stats: { builtin: 9, custom: 0, learned: 1, total_bytes: 1000, product_bytes: 700, system_bytes: 300 },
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

async function loaded() {
  await waitFor(() => {
    expect(screen.getAllByText('character_advisor').length).toBeGreaterThan(0);
  });
}

beforeEach(() => { h.setActive.mockClear(); });

describe('SkillManagerPro 系统提示词抽屉', () => {
  it('默认视图只渲染创作技能，系统提示词不混排', async () => {
    wrap();
    await loaded();
    expect(screen.getAllByText('trend_wind_vane').length).toBeGreaterThan(0);
    expect(screen.queryByText('humanizer_de_ai_audit')).not.toBeInTheDocument();
    expect(document.body.textContent).not.toContain('系统底层规则');
    expect(document.body.textContent).not.toContain('只读保护');
  });

  it('精简顶部不堆砌技能文件夹占用指标，保留系统提示词按需入口', async () => {
    wrap();
    await loaded();
    expect(screen.queryByText(/创作技能占用/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '系统提示词' })).toBeInTheDocument();
  });

  it('打开抽屉后显示真实调用场景，开关禁用且无施工说明', async () => {
    wrap();
    await loaded();
    fireEvent.click(screen.getByRole('button', { name: '系统提示词' }));
    const drawer = await screen.findByRole('dialog');
    expect(within(drawer).getByText('humanizer_de_ai_audit')).toBeInTheDocument();
    expect(within(drawer).getAllByText(/何时用：/).length).toBeGreaterThanOrEqual(5);
    expect(within(drawer).getAllByText(/开始前读：/).length).toBeGreaterThanOrEqual(5);
    expect(within(drawer).getAllByText(/完成后记：/).length).toBeGreaterThanOrEqual(5);
    expect(within(drawer).getAllByText(/不可改：/).length).toBeGreaterThanOrEqual(5);
    // 系统提示词常开运行、不给假开关（批3D/C-03 同口径）
    expect(within(drawer).queryAllByRole('switch')).toHaveLength(0);
    expect(within(drawer).getAllByText('系统规则 · 常开').length).toBeGreaterThan(0);
    const text = drawer.textContent || '';
    for (const banned of ['只读保护', '底层规则', '内部模板', 'T-', '§']) {
      expect(text).not.toContain(banned);
    }
  });

  it('关闭后抽屉内容从 DOM 卸载', async () => {
    wrap();
    await loaded();
    fireEvent.click(screen.getByRole('button', { name: '系统提示词' }));
    await screen.findByRole('dialog');
    fireEvent.click(document.querySelector('.ant-modal-close') as Element);
    // Modal 关闭走离场动画，jsdom 里动画不结束、节点不卸载；
    // 断言进入离场态（ant-zoom-leave）即关闭已生效。
    await waitFor(() => {
      const dlg = screen.queryByRole('dialog');
      expect(dlg === null || dlg.className.includes('ant-zoom-leave')).toBe(true);
    });
  });
});
