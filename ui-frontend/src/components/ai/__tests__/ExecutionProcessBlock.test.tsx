// @vitest-environment jsdom
import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import { ExecutionProcessBlock } from '../chat-renderer';

/**
 * 2026-10-21：回答过程中的组件改为对齐 DeepSeek Harness。
 * 头部不再自造「任务执行中 / 执行任务完成」，改为 DSH 的步骤行
 * （stepProcess：准备/正在/已完成 + 类型），并显示该类型的图标。
 */
describe('执行过程块：头部对齐 DSH 的步骤行', () => {
  it('联网工具进行中 → 显示 DSH 的「正在搜索网页」', () => {
    render(
      <ExecutionProcessBlock
        isDark={false}
        isStreaming
        toolCalls={[
          { id: 't1', name: 'web_search', arguments: {}, status: 'running', message: 'web_search 开始' },
        ]}
      />,
    );
    expect(screen.getByText('正在搜索网页')).toBeInTheDocument();
  });

  it('多步完成 → 显示 DSH 的合并步骤行「已读取文件并搜索网页」', () => {
    render(
      <ExecutionProcessBlock
        isDark={false}
        isStreaming={false}
        toolCalls={[
          { id: 't1', name: 'read_chapter_content', arguments: {}, status: 'success', result: 'x' },
          { id: 't2', name: 'web_search', arguments: {}, status: 'success', result: 'y' },
        ]}
      />,
    );
    expect(screen.getByText('已读取文件并搜索网页')).toBeInTheDocument();
  });

  it('不再使用自造状态文案，也不出现 emoji 图标', () => {
    const { container } = render(
      <ExecutionProcessBlock
        isDark={false}
        isStreaming={false}
        toolCalls={[{ id: 't1', name: 'web_search', arguments: {}, status: 'success', result: 'y' }]}
      />,
    );
    const text = container.textContent || '';
    expect(text).not.toContain('任务执行中');
    expect(text).not.toContain('执行任务完成');
    // 项目红线：UI 图标不得用 emoji（旧版这里是 ❌ / ✓）
    expect(text).not.toContain('❌');
    expect(text).not.toMatch(/\u2713/);
  });

  it('T-464 (D1-3): 发生错误时默认保持折叠，折叠行展示首行中性错误摘要，点击才展开', () => {
    render(
      <ExecutionProcessBlock
        isDark={false}
        isStreaming={false}
        toolCalls={[
          {
            id: 't-err',
            name: 'terminal',
            arguments: { command: 'node script.js' },
            status: 'error',
            error: 'Command failed: exit code 1',
            result: 'Error: Cannot find module',
          },
        ]}
      />,
    );
    // 默认折叠：不展开步骤树详情，展开按钮文本显示「展开明细」
    expect(screen.getByText(/展开明细/)).toBeInTheDocument();
    // 折叠行上醒目呈现脱敏后的中性错误胶囊与首行摘要
    expect(screen.getByTestId('execution-process-error-summary')).toBeInTheDocument();
    expect(screen.getByText('执行未完成')).toBeInTheDocument();
    expect(screen.getByText(/退出码 1/)).toBeInTheDocument();
  });
});
