// @vitest-environment jsdom
/**
 * 不可逆确认框的两件职责：核对身份、交代代价。再加一条纪律：**回车不许删**。
 * 这里测的是 props 与正文本身；"点行上的 ✕ 之后到底有没有先弹框"由
 * ObjectListView.delete.test.tsx 守。
 */
import { describe, it, expect, vi } from 'vitest';
import type { ReactElement } from 'react';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { confirmDestructive, destructiveModalProps, type DestructiveSpec } from '../confirmDestructive';

function makeSpec(over: Partial<DestructiveSpec> = {}): DestructiveSpec {
  return {
    title: '删除孵化项目《青玉坠的身世之谜》？',
    identity: [
      '有 6 个项目的名字都叫「新建孵化项目」——名字已经分不开它们，请按下面几行核对',
      '当前阶段：主线大纲（第 7/8 步）',
      '编号 …e5d6f1 · 最后保存 2026-10-02',
    ],
    consequence: ['将清掉：3 个已填阶段、13 张来源卡（灵感 5 · 拆书 8）。'],
    warning: '本地库与后端记录一并删除，不可恢复。',
    note: '已关联的正式作品不会被删除，只是失去孵化来源。',
    onConfirm: vi.fn(),
    ...over,
  };
}

describe('confirmDestructive', () => {
  it('身份、代价、后果、补充说明逐段进正文（少一段就是假确认）', () => {
    const props = destructiveModalProps(makeSpec());
    render(props.content as ReactElement);
    expect(screen.getByText(/名字已经分不开它们/)).toBeInTheDocument();
    expect(screen.getByText(/当前阶段：主线大纲（第 7\/8 步）/)).toBeInTheDocument();
    expect(screen.getByText(/将清掉：3 个已填阶段、13 张来源卡/)).toBeInTheDocument();
    expect(screen.getByText(/本地库与后端记录一并删除，不可恢复/)).toBeInTheDocument();
    expect(screen.getByText(/已关联的正式作品不会被删除/)).toBeInTheDocument();
  });

  it('没有身份行时不许端出一句空的「核对是哪一条：」', () => {
    const props = destructiveModalProps(makeSpec({ identity: [] }));
    render(props.content as ReactElement);
    expect(screen.queryByText(/核对是哪一条/)).toBeNull();
  });

  it('默认焦点在「取消」上（不可逆动作不该被一次回车完成）', () => {
    const props = destructiveModalProps(makeSpec());
    // 走 antd 的 autoFocusButton：按钮级 autoFocus 会被它盖掉（真浏览器实测删掉过一条）
    expect(props.autoFocusButton).toBe('cancel');
    expect(props.okButtonProps).toMatchObject({ danger: true });
  });

  it('onConfirm 只在 onOk 之后发生，且只发生一次', () => {
    const spec = makeSpec();
    const props = destructiveModalProps(spec);
    expect(spec.onConfirm).not.toHaveBeenCalled();
    props.onOk?.();
    props.onOk?.();
    expect(spec.onConfirm).toHaveBeenCalledTimes(2);
  });

  it('confirmDestructive 把同一份 props 交给传进来的 confirm（侧栏用 App 的 modal，不是静态 Modal）', () => {
    const confirm = vi.fn();
    const spec = makeSpec();
    confirmDestructive(confirm, spec);
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(confirm.mock.calls[0][0]).toMatchObject({ title: spec.title, okText: '删除' });
  });

  it('okText 由业务侧给（菜单入口叫「确认删除」）', () => {
    expect(destructiveModalProps(makeSpec({ okText: '确认删除' })).okText).toBe('确认删除');
  });
});
