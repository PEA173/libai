// @vitest-environment jsdom
/**
 * ToolNavLinks — 面包屑行左组的创作工具文字导航。
 *
 * 2026-12-19 收敛：顶栏只留「阅读分析」；「大纲设定总览」入口已删（路由保留）。
 * 2026-12-20 菜单合并线A：章节编辑器页不常驻阅读分析，作品页/工具页保留。
 */
import { describe, it, expect } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { App } from 'antd';
import { ToolNavLinks } from '../WorkbenchToolbar';
import { TOOL_LABELS } from '@/reader/toolLabels';

/** 把当前 pathname 摆出来，断言导航真的发生了路由变化而不是只调了 history */
function LocationProbe() {
  const location = useLocation();
  return <span data-testid="loc">{location.pathname}</span>;
}

function renderAt(pathname: string) {
  return render(
    <MemoryRouter initialEntries={[pathname]}>
      <App>
        <ToolNavLinks />
        <LocationProbe />
      </App>
    </MemoryRouter>,
  );
}

describe('ToolNavLinks', () => {
  it('章节编辑器页顶栏不常驻阅读分析（菜单合并线A）', () => {
    renderAt('/chapters/42');
    expect(screen.queryByRole('button', { name: TOOL_LABELS.analysis })).toBeNull();
    expect(screen.queryByLabelText('创作工具')).toBeNull();
  });

  it('点击阅读分析导航到 reader 库路由（创作 id → bridge 前缀）', () => {
    renderAt('/books/42/detail');
    fireEvent.click(screen.getByRole('button', { name: '阅读分析' }));
    expect(screen.getByTestId('loc').textContent).toBe('/chapters/bridge-42/tools/analysis');
  });

  it('工具页上当前工具带激活态（aria-current）', () => {
    renderAt('/chapters/bridge-42/tools/analysis');
    expect(screen.getByRole('button', { name: '阅读分析' })).toHaveAttribute('aria-current', 'page');
    expect(screen.queryByRole('button', { name: '大纲设定总览' })).toBeNull();
  });

  it('/books/:id 作品页同样可用（触发条件是作品上下文，不限于章节页）', () => {
    renderAt('/books/42/detail');
    expect(screen.getByRole('button', { name: '阅读分析' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '大纲设定总览' })).toBeNull();
  });

  it('孵化项目页不渲染这排按钮（那一行放工作区自己的页头）', () => {
    renderAt('/incubate/ip_1/workspace');
    expect(screen.queryByLabelText('创作工具')).toBeNull();
  });

  it('无上下文（书架）不渲染——不再有全局常驻入口', () => {
    renderAt('/');
    expect(screen.queryByLabelText('创作工具')).toBeNull();
  });
});
