// @vitest-environment jsdom
/**
 * 2026-12-19 口径：助手模式只保留智能自适应，精简/标准/定制手动锁定卡已删，
 * 页面不再提供切换入口。
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { App as AntApp } from 'antd';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { AssistantModeSettings } from '../AssistantModeSettings';

if (typeof window !== 'undefined' && !window.matchMedia) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false, media: query, onchange: null,
      addListener: vi.fn(), removeListener: vi.fn(),
      addEventListener: vi.fn(), removeEventListener: vi.fn(), dispatchEvent: vi.fn(),
    })),
  });
}

const SRC = readFileSync(resolve(__dirname, '../AssistantModeSettings.tsx'), 'utf-8');

describe('助手模式恒自适应', () => {
  beforeEach(() => {
    render(
      <AntApp>
        <AssistantModeSettings />
      </AntApp>,
    );
  });

  it('只展示智能自适应（当前使用）', () => {
    expect(screen.getByTestId('assistant-modes')).toBeInTheDocument();
    expect(screen.getByText('智能自适应')).toBeInTheDocument();
    expect(screen.getByText('当前使用')).toBeInTheDocument();
    expect(screen.queryByText('精简')).not.toBeInTheDocument();
    expect(screen.queryByText('定制模式')).not.toBeInTheDocument();
    expect(screen.queryByText(/手动锁定/)).not.toBeInTheDocument();
  });

  it('源码无切换入口与模式接口调用', () => {
    expect(SRC).not.toContain('setCurrentMode');
    expect(SRC).not.toContain('listModes');
    expect(SRC).not.toContain('mode-select');
  });
});
