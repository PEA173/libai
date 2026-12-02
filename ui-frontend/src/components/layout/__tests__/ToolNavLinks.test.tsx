// @vitest-environment jsdom
/**
 * ToolNavLinks — 面包屑行左组的创作工具文字导航。
 *
 * 融合精简：按用户需求精简为「阅读分析」与「大纲设定总览」两大核心视界，
 * 六大维度（大纲、世界观百科、人物关系、地理空间、史诗时间线、势力冲突）全面合流沉淀至大纲设定总览。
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
  it('作品上下文（章节编辑器）渲染阅读分析与大纲设定总览两大核心视界', () => {
    renderAt('/chapters/42');
    for (const label of Object.values(TOOL_LABELS)) {
      expect(screen.getByRole('button', { name: label })).toBeInTheDocument();
    }
  });

  it('点击工具导航到 reader 库路由（创作 id → bridge 前缀）', () => {
    renderAt('/chapters/42');
    fireEvent.click(screen.getByRole('button', { name: '大纲设定总览' }));
    expect(screen.getByTestId('loc').textContent).toBe('/chapters/bridge-42/tools/outline');
  });

  it('工具页上当前工具带激活态（aria-current）', () => {
    renderAt('/chapters/bridge-42/tools/analysis');
    expect(screen.getByRole('button', { name: '阅读分析' })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByRole('button', { name: '大纲设定总览' })).not.toHaveAttribute('aria-current');
  });

  it('/books/:id 作品页同样可用（触发条件是作品上下文，不限于章节页）', () => {
    renderAt('/books/42/detail');
    expect(screen.getByRole('button', { name: '大纲设定总览' })).toBeInTheDocument();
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
