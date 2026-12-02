// @vitest-environment jsdom
/**
 * T-219 闸门（模型卡这一半）：窗口四级兜底与「来源标注」。
 *
 * 背景：T-214 之后界面开始如实显示「未知」，但本机 7 个模型都没写 contextWindow，
 * 于是满屏「未知」——数字等于没了。收法是按优先级查目录，**查到了就把来源说清**：
 *   ① 模型自己声明 → 标「模型声明」
 *   ② models.dev 目录 → 标「目录」
 *   ③ 内置模型目录 → 标「目录」
 *   ④ 都没有 → 未知（不编数字）
 *
 * 反向验证靶子：把顺序改成「目录优先于声明」⇒ e 红；去掉第三级 ⇒ c 红。
 */
import { describe, it, expect, beforeEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import { ModelHoverCard } from '../ModelHoverCard';
import { __setContextCatalogForTest } from '@/lib/contextCatalog';
import type { ModelConfig } from '@/stores/useSettingsStore';

/** 一条最小可用的模型声明（provider union 用 as 收窄） */
const modelOf = (patch: Partial<ModelConfig>): ModelConfig => ({
  id: 'm-1',
  name: '测试模型',
  provider: 'custom',
  model: 'test-model',
  maxTokens: 8192,
  temperature: 1,
  ...patch,
} as ModelConfig);

const sourceEl = () => screen.getByTestId('hover-context-source');

beforeEach(() => {
  cleanup();
  // 默认没有 models.dev 目录：不显式喂目录的用例，第二级必须是「没有」
  __setContextCatalogForTest(null);
});

describe('T-219 模型卡的窗口来源标注', () => {
  it('a) 声明值优先：128k ⇒ 128,000 + 「模型声明」', () => {
    render(<ModelHoverCard model={modelOf({ contextWindow: 128_000 })} />);
    expect(screen.getByText('128,000')).toBeInTheDocument();
    expect(sourceEl().textContent).toBe('模型声明');
    expect(sourceEl().getAttribute('data-source')).toBe('model');
  });

  it('b) 未声明但 models.dev 有 ⇒ 目录值 + 「目录」', () => {
    __setContextCatalogForTest({ custom: { 'test-model': { context: 200_000, output: null } } });
    render(<ModelHoverCard model={modelOf({})} />);
    expect(screen.getByText('200,000')).toBeInTheDocument();
    expect(sourceEl().textContent).toBe('目录');
    expect(sourceEl().getAttribute('data-source')).toBe('catalog');
  });

  it('c) 前两级都没有但内置目录有（agnes-2.5-flash）⇒ 512,000 + 「目录」', () => {
    render(<ModelHoverCard model={modelOf({ provider: 'agnes', model: 'agnes-2.5-flash' })} />);
    expect(screen.getByText('512,000')).toBeInTheDocument();
    expect(sourceEl().textContent).toBe('目录');
  });

  it('d) 四级都查不到 ⇒ 未知，且不给任何来源标注', () => {
    render(<ModelHoverCard model={modelOf({ provider: 'custom', model: '网文-私有大模型-v9' })} />);
    expect(screen.getByText('未知')).toBeInTheDocument();
    expect(sourceEl().getAttribute('data-source')).toBe('unknown');
    expect(sourceEl().textContent).toBe('');
  });

  it('e) 反向验证靶子：声明 > models.dev > 内置（三级都给出不同数字）', () => {
    __setContextCatalogForTest({ agnes: { 'agnes-2.5-flash': { context: 999_999, output: null } } });
    render(
      <ModelHoverCard
        model={modelOf({ provider: 'agnes', model: 'agnes-2.5-flash', contextWindow: 64_000 })}
      />,
    );
    // 声明赢：既不是目录的 999,999，也不是内置的 512,000
    expect(screen.getByText('64,000')).toBeInTheDocument();
    expect(screen.queryByText('999,999')).not.toBeInTheDocument();
    expect(screen.queryByText('512,000')).not.toBeInTheDocument();
    expect(sourceEl().textContent).toBe('模型声明');
  });

  it('f) 目录优先于内置：dev 有值时不再回落到内置的 512,000', () => {
    __setContextCatalogForTest({ agnes: { 'agnes-2.5-flash': { context: 999_999, output: null } } });
    render(<ModelHoverCard model={modelOf({ provider: 'agnes', model: 'agnes-2.5-flash' })} />);
    expect(screen.getByText('999,999')).toBeInTheDocument();
    expect(screen.queryByText('512,000')).not.toBeInTheDocument();
  });

  it('g) 越界的存量声明值不参与展示（继续往目录走）', () => {
    render(
      <ModelHoverCard
        model={modelOf({ provider: 'agnes', model: 'agnes-2.5-flash', contextWindow: 999 })}
      />,
    );
    expect(screen.getByText('512,000')).toBeInTheDocument();
    expect(sourceEl().textContent).toBe('目录');
  });
});
