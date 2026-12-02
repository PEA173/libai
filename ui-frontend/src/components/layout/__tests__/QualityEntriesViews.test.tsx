// @vitest-environment jsdom
/**
 * EntriesView 的数据源必须是 navigationRegistry，不能在活动栏里另写一份标题。
 * 两边各写一份，改标题只改一处 → 用户看到的同一个功能有两个名字。
 *
 * 原 QualityView 用例随「质检」活动项一并移除（2026-09-29）：
 * 它没有路由承载、runGuardCheck 零调用方，是点了没反应的空壳。
 * 守卫引擎（api/guard.py）仍在，等质检面板真正做回来时再补用例。
 */
import { describe, it, expect, vi } from 'vitest';
import type { ReactNode } from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
// vitest 未开 globals，jest-dom 匹配器须每个 jsdom 用例文件自行注册
import '@testing-library/jest-dom/vitest';
import { App } from 'antd';
import { MemoryRouter } from 'react-router-dom';
import EntriesView from '../sidebarViews/EntriesView';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

const navigate = vi.fn();
vi.mock('react-router-dom', async (importOriginal) => {
  const actual = await importOriginal<typeof import('react-router-dom')>();
  return { ...actual, useNavigate: () => navigate };
});

function wrap(ui: ReactNode) {
  return render(<MemoryRouter initialEntries={['/']}><App>{ui}</App></MemoryRouter>);
}

describe('EntriesView', () => {
  it('按 itemIds 渲染标题并导航到该项 path', () => {
    /* learning（学习引擎）已于 2026-09-30 归位为书架抽屉，注册表里只剩 skills，
       用例改用现存 id 驱动：标题来自 navigationRegistry，注册表删项用例必须跟着改 */
    wrap(<EntriesView itemIds={['skills']} />);
    expect(screen.getByText('技能管理')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /技能管理/ }));
    expect(navigate).toHaveBeenCalledWith('/ai/skills');
  });

  it('引用了不存在的 id 时显示可见缺陷提示，不静默少一项', () => {
    wrap(<EntriesView itemIds={['no-such-item']} />);
    expect(screen.getByText(/注册表缺失/)).toBeInTheDocument();
  });
});
