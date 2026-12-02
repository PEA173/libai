// @vitest-environment jsdom
/**
 * 「段」是侧栏结构的承重件：VS Code 实测的侧栏就是一个容器里纵向并列多个段，
 * 段头自己就是折叠按钮（可访问名「X部分: 内容名」），段级动作长在段头右侧。
 * 这里钉三件事：段头折叠语义、折叠后内容真的不挂载（不是靠 CSS 藏起来）、
 * 点动作不会顺手把段折叠掉。
 */
import { describe, it, expect, vi } from 'vitest';
import type { ComponentProps } from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import SideSection from '../sidebarViews/SideSection';

function renderSection(props?: Partial<ComponentProps<typeof SideSection>>) {
  const onToggle = vi.fn();
  const utils = render(
    <SideSection title="章节" objectName="大道朝天" collapsed={false} onToggle={onToggle} {...props}>
      <div data-testid="section-body">章节树</div>
    </SideSection>,
  );
  return { onToggle, ...utils };
}

describe('SideSection', () => {
  it('段头可访问名是「X部分: 内容名」', () => {
    renderSection();
    expect(screen.getByRole('button', { name: '章节部分: 大道朝天' })).toBeInTheDocument();
  });

  it('无内容名时只显示「X部分」', () => {
    renderSection({ objectName: null });
    expect(screen.getByRole('button', { name: '章节部分' })).toBeInTheDocument();
  });

  it('展开态 aria-expanded=true，且 aria-controls 指向真实存在的内容区', () => {
    renderSection();
    const head = screen.getByRole('button', { name: '章节部分: 大道朝天' });
    expect(head).toHaveAttribute('aria-expanded', 'true');
    const controls = head.getAttribute('aria-controls');
    expect(controls).toBeTruthy();
    expect(document.getElementById(controls as string)).toHaveTextContent('章节树');
  });

  it('折叠态 aria-expanded=false，且 children 不渲染', () => {
    renderSection({ collapsed: true });
    const head = screen.getByRole('button', { name: '章节部分: 大道朝天' });
    expect(head).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByTestId('section-body')).not.toBeInTheDocument();
  });

  it('点段头触发折叠回调，且段头是原生 button（Enter/Space 由浏览器免费给）', () => {
    const { onToggle } = renderSection();
    const head = screen.getByRole('button', { name: '章节部分: 大道朝天' });
    expect(head.tagName).toBe('BUTTON');
    // 正 tabindex 会把侧栏段头插到整页焦点顺序前面，破坏 Tab 流
    expect(head).not.toHaveAttribute('tabindex');
    fireEvent.click(head);
    expect(onToggle).toHaveBeenCalledTimes(1);
  });

  it('点段头动作不触发折叠', () => {
    const onAction = vi.fn();
    const { onToggle } = renderSection({
      actions: <button type="button" aria-label="新建章节" onClick={onAction} />,
    });
    fireEvent.click(screen.getByLabelText('新建章节'));
    expect(onAction).toHaveBeenCalledTimes(1);
    expect(onToggle).not.toHaveBeenCalled();
  });

  it('动作区渲染在段头一侧，折叠状态下依然可见', () => {
    renderSection({
      collapsed: true,
      actions: <button type="button" aria-label="刷新" />,
    });
    expect(screen.getByLabelText('刷新')).toBeInTheDocument();
    expect(screen.queryByTestId('section-body')).not.toBeInTheDocument();
  });
});
