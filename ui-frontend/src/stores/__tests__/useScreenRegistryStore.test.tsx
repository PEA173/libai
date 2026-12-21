// @vitest-environment jsdom
import { describe, it, expect, beforeEach } from 'vitest';
import { renderHook } from '@testing-library/react';
import {
  useScreenRegistryStore,
  useScreenRegistration,
  describeScreenCapsule,
  describeScreenForPrompt,
} from '../useScreenRegistryStore';

describe('当前画面登记表', () => {
  beforeEach(() => {
    useScreenRegistryStore.setState({ entries: {} });
  });

  it('胶囊文案：页面 + 面板开着 + 状态', () => {
    const text = describeScreenCapsule('章节编辑器', {
      'editor-workbench': { label: '大纲管理', detail: '大纲剧情页签 · 大纲0条' },
      'editor-left': { label: '章节目录' },
    });
    expect(text).toBe('章节编辑器 · 大纲管理开着 · 大纲剧情页签 · 大纲0条 · 章节目录开着');
  });

  it('没面板时只有页面名', () => {
    expect(describeScreenCapsule('书架主页', {})).toBe('书架主页');
  });

  it('进对话的说明明说不含正文、防脑补', () => {
    const text = describeScreenForPrompt('孵化工作区', {
      'incubation-stage': { label: '孵化阶段', detail: '《测试书》· 世界观' },
    });
    expect(text).toContain('孵化工作区');
    expect(text).toContain('孵化阶段（《测试书》· 世界观）');
    expect(text).toContain('不含正文');
    expect(text).toContain('不要脑补');
  });

  it('hook 登记、更新、传 null 注销、卸载注销', () => {
    const { rerender, unmount } = renderHook(
      ({ entry }: { entry: { label: string; detail?: string } | null }) =>
        useScreenRegistration('editor-workbench', entry),
      { initialProps: { entry: { label: '大纲管理', detail: '大纲0条' } as { label: string; detail?: string } | null } },
    );
    expect(useScreenRegistryStore.getState().entries['editor-workbench'])
      .toEqual({ label: '大纲管理', detail: '大纲0条' });

    rerender({ entry: { label: '大纲管理', detail: '大纲3条' } });
    expect(useScreenRegistryStore.getState().entries['editor-workbench'].detail).toBe('大纲3条');

    rerender({ entry: null });
    expect(useScreenRegistryStore.getState().entries['editor-workbench']).toBeUndefined();

    rerender({ entry: { label: 'AI成文工作台' } });
    expect(useScreenRegistryStore.getState().entries['editor-workbench']).toBeDefined();
    unmount();
    expect(useScreenRegistryStore.getState().entries['editor-workbench']).toBeUndefined();
  });
});
