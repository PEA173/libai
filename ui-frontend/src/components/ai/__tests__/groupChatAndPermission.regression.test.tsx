/**
 * @vitest-environment jsdom
 *
 * 多模型群聊与权限选择回归测试：
 * 1. 权限下拉菜单依赖的 --ds-surface-overlay / --ds-shadow-dropdown 令牌在 colors.css / shadows.css 中均有定义（浅/暗两套）
 * 2. checkOneModelReady 对精简 GroupModelOption（仅含 id/provider/name/modelId）能反查 store 完整配置，不再误报「未就绪」
 * 3. GroupModelSelectorModal 在群聊已开启时：点「取消」仅关闭弹窗不清空群聊，点「退出群聊」才退出
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { useSettingsStore } from '../../../stores/useSettingsStore';
import { checkOneModelReady } from '../../../lib/modelReadyGuard';
import { GroupModelSelectorModal } from '../assistant/GroupModelSelectorModal';

const COLORS_CSS = readFileSync(
  resolve(__dirname, '../../../design-system/tokens/colors.css'),
  'utf-8',
);
const SHADOWS_CSS = readFileSync(
  resolve(__dirname, '../../../design-system/tokens/shadows.css'),
  'utf-8',
);

describe('权限选择菜单视觉令牌回归', () => {
  it('colors.css 在浅色与暗色主题均定义 --ds-surface-overlay', () => {
    const matches = COLORS_CSS.match(/--ds-surface-overlay\s*:/g) ?? [];
    expect(matches.length).toBeGreaterThanOrEqual(2);
  });

  it('shadows.css 在浅色与暗色主题均定义 --ds-shadow-dropdown 与 --ds-shadow-lg', () => {
    expect((SHADOWS_CSS.match(/--ds-shadow-dropdown\s*:/g) ?? []).length).toBeGreaterThanOrEqual(2);
    expect((SHADOWS_CSS.match(/--ds-shadow-lg\s*:/g) ?? []).length).toBeGreaterThanOrEqual(2);
  });
});

describe('多模型群聊就绪检查与选择器回归', () => {
  const originalModels = useSettingsStore.getState().models;

  beforeEach(() => {
    cleanup();
    useSettingsStore.setState({
      models: [
        {
          id: 'm-google',
          name: 'Gemini 3.8 Flash',
          provider: 'google',
          model: 'gemini-3.8-flash',
          apiKey: 'sk-test-google-key',
          baseUrl: 'https://generativelanguage.googleapis.com/v1beta',
        } as any,
        {
          id: 'm-multi-key',
          name: 'DeepSeek V4',
          provider: 'deepseek',
          model: 'deepseek-chat',
          apiKey: '',
          apiKeys: [{ keyId: 'k-1', key: 'sk-ds-1', enabled: true }],
        } as any,
        {
          id: 'm-ollama',
          name: 'Qwen3 8B',
          provider: 'ollama',
          model: 'qwen3:8b',
        } as any,
        {
          id: 'm-no-key',
          name: 'Unconfigured Model',
          provider: 'openai',
          model: 'gpt-5',
          apiKey: '',
        } as any,
      ],
    });
  });

  afterEach(() => {
    cleanup();
    useSettingsStore.setState({ models: originalModels });
  });

  it('checkOneModelReady 接收精简 GroupModelOption 时能反查 store 完整配置', () => {
    // 仅含 GroupModelOption 四个字段（无 apiKey / apiKeys / model）
    expect(
      checkOneModelReady({
        id: 'm-google',
        provider: 'google',
        name: 'Gemini 3.8 Flash',
        modelId: 'gemini-3.8-flash',
      }).ok,
    ).toBe(true);

    expect(
      checkOneModelReady({
        id: 'm-multi-key',
        provider: 'deepseek',
        name: 'DeepSeek V4',
        modelId: 'deepseek-chat',
      }).ok,
    ).toBe(true);

    expect(
      checkOneModelReady({
        id: 'm-ollama',
        provider: 'ollama',
        name: 'Qwen3 8B',
        modelId: 'qwen3:8b',
      }).ok,
    ).toBe(true);

    // 确实没配 key 的在线模型仍应拦截
    expect(
      checkOneModelReady({
        id: 'm-no-key',
        provider: 'openai',
        name: 'Unconfigured Model',
        modelId: 'gpt-5',
      }).ok,
    ).toBe(false);
  });

  it('GroupModelSelectorModal 在群聊开启时提供独立「退出群聊」，点「取消」仅关闭弹窗', () => {
    const onClose = vi.fn();
    const onExitGroupChat = vi.fn();
    const onConfirmGroupChat = vi.fn();

    render(
      <GroupModelSelectorModal
        open={true}
        isGroupMode={true}
        models={[
          { id: 'm-google', provider: 'google', name: 'Gemini', model: 'gemini' },
          { id: 'm-multi-key', provider: 'deepseek', name: 'DeepSeek', model: 'deepseek-chat' },
        ]}
        selectedGroupModels={[
          { id: 'm-google', provider: 'google', name: 'Gemini', modelId: 'gemini' },
          { id: 'm-multi-key', provider: 'deepseek', name: 'DeepSeek', modelId: 'deepseek-chat' },
        ]}
        groupRounds={2}
        accent="var(--ds-accent)"
        textSecondary="var(--ds-text-secondary)"
        onClose={onClose}
        onExitGroupChat={onExitGroupChat}
        onSelectGroupRounds={vi.fn()}
        onToggleModel={vi.fn()}
        onConfirmGroupChat={onConfirmGroupChat}
      />,
    );

    fireEvent.click(screen.getByText('取消'));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(onExitGroupChat).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('group-chat-exit-btn'));
    expect(onExitGroupChat).toHaveBeenCalledTimes(1);
  });

  it('GroupModelSelectorModal 提供自动/并行/串行/混合四种协作模式与评审模型选择（批次 F）', () => {
    const onSelectGroupMode = vi.fn();
    const onSelectReviewerModel = vi.fn();

    render(
      <GroupModelSelectorModal
        open={true}
        isGroupMode={true}
        models={[
          { id: 'm-google', provider: 'google', name: 'Gemini', model: 'gemini' },
          { id: 'm-multi-key', provider: 'deepseek', name: 'DeepSeek', model: 'deepseek-chat' },
        ]}
        selectedGroupModels={[
          { id: 'm-google', provider: 'google', name: 'Gemini', modelId: 'gemini' },
          { id: 'm-multi-key', provider: 'deepseek', name: 'DeepSeek', modelId: 'deepseek-chat' },
        ]}
        groupRounds={2}
        groupMode="hybrid"
        groupReviewerModelId="m-multi-key"
        accent="var(--ds-accent)"
        textSecondary="var(--ds-text-secondary)"
        onClose={vi.fn()}
        onSelectGroupRounds={vi.fn()}
        onSelectGroupMode={onSelectGroupMode}
        onSelectReviewerModel={onSelectReviewerModel}
        onToggleModel={vi.fn()}
        onConfirmGroupChat={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByTestId('group-chat-mode-serial'));
    expect(onSelectGroupMode).toHaveBeenCalledWith('serial');
    fireEvent.click(screen.getByTestId('group-chat-mode-auto'));
    expect(onSelectGroupMode).toHaveBeenCalledWith('auto');

    const reviewer = screen.getByTestId('group-chat-reviewer-select') as HTMLSelectElement;
    expect(reviewer.value).toBe('m-multi-key');
    expect(Array.from(reviewer.options).map((o) => o.value)).toEqual(['', 'm-google', 'm-multi-key']);
    fireEvent.change(reviewer, { target: { value: 'm-google' } });
    expect(onSelectReviewerModel).toHaveBeenCalledWith('m-google');
    fireEvent.change(reviewer, { target: { value: '' } });
    expect(onSelectReviewerModel).toHaveBeenCalledWith('');
  });

  it('评审模型在串行/并行模式下仍可见但置灰（避免误以为没有该设置）', () => {
    render(
      <GroupModelSelectorModal
        open={true}
        isGroupMode={true}
        models={[
          { id: 'm-google', provider: 'google', name: 'Gemini', model: 'gemini' },
          { id: 'm-multi-key', provider: 'deepseek', name: 'DeepSeek', model: 'deepseek-chat' },
        ]}
        selectedGroupModels={[
          { id: 'm-google', provider: 'google', name: 'Gemini', modelId: 'gemini' },
          { id: 'm-multi-key', provider: 'deepseek', name: 'DeepSeek', modelId: 'deepseek-chat' },
        ]}
        groupRounds={2}
        groupMode="serial"
        accent="var(--ds-accent)"
        textSecondary="var(--ds-text-secondary)"
        onClose={vi.fn()}
        onSelectGroupRounds={vi.fn()}
        onSelectGroupMode={vi.fn()}
        onSelectReviewerModel={vi.fn()}
        onToggleModel={vi.fn()}
        onConfirmGroupChat={vi.fn()}
      />,
    );

    const reviewer = screen.getByTestId('group-chat-reviewer-select') as HTMLSelectElement;
    expect(reviewer).toBeTruthy();
    expect(reviewer.disabled).toBe(true);
    expect(screen.queryByText('仅自动 / 混合模式使用')).not.toBeNull();
  });
});
