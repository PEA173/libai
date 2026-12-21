// @vitest-environment jsdom
/**
 * Aris 面板优化（2026-12-18 P0+P1+P2）定向测试：
 * 承接胶囊计数真实/无数据不编造、五段记忆卡、宽表展开、步骤行工具链。
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

vi.mock('@/api/memoryCenter', () => ({
  memoryCenterApi: {
    overview: vi.fn(async () => ({ enabled: true, capsules: [] })),
  },
}));

import {
  ArisCarryBar,
  arisCarryLabel,
  summarizeCapsule,
  type ArisCarryData,
} from '@/components/ai/assistant/AssistantMemoryDrawer';
import { renderMessageContent, stepChainLabel } from '@/components/ai/chat-renderer';
import type { MemoryCapsule } from '@/api/memoryCenter';

const capsule = (sections: Record<string, string[]>, locked = false, content = ''): MemoryCapsule => ({
  scope_key: 'novel:1',
  kind: 'novel',
  content,
  sections,
  locked,
  version: 1,
  chars: content.length,
  budget: 2000,
  updated_at: 0,
});

const carryOf = (cap: MemoryCapsule | null): ArisCarryData => ({
  state: 'ready',
  capsule: cap,
  ...summarizeCapsule(cap),
});

describe('Aris 承接胶囊', () => {
  it('计数来自五段真实条目', () => {
    const carry = carryOf(capsule({ goal: ['目标一'], decided: ['定A', '定B'], open: ['未决一'], rejected: [], next: [] }));
    expect(carry.counts.decided).toBe(2);
    expect(carry.counts.open).toBe(1);
    expect(arisCarryLabel(carry, '测试书')).toBe('承接记忆 · 决定 2 · 未决 1');
  });

  it('无记忆不摆暂无一行，书名不在胶囊重复，通用无数据隐藏', () => {
    expect(arisCarryLabel(carryOf(null), '测试书')).toBeNull();
    expect(arisCarryLabel(carryOf(null), null)).toBeNull();
    const hidden: ArisCarryData = { state: 'hidden', capsule: null, counts: {}, countsKnown: true, total: 0 };
    expect(arisCarryLabel(hidden, '测试书')).toBeNull();
  });

  it('无记忆时只留小「记忆」入口，点开仍能看五段卡', () => {
    render(<ArisCarryBar carry={carryOf(null)} scopeLabel="测试书" />);
    const btn = screen.getByTestId('aris-carry-capsule');
    expect(btn.textContent).not.toContain('测试书');
    expect(btn.textContent).not.toContain('暂无承接记忆');
    fireEvent.click(btn);
    expect(screen.getByTestId('aris-memory-card')).toBeTruthy();
  });

  it('人工锁定版不编造 0 计数', () => {
    const carry = carryOf(capsule({}, true, '人工写的承接记忆'));
    expect(carry.countsKnown).toBe(false);
    expect(arisCarryLabel(carry, '测试书')).toContain('人工版');
  });

  it('点开胶囊显示五段记忆卡，空段明写暂无记录', () => {
    const carry = carryOf(capsule({ goal: ['冲榜'], decided: ['定A'], open: [], rejected: [], next: ['写细纲'] }));
    render(<ArisCarryBar carry={carry} scopeLabel="测试书" />);
    // 有承接记忆时首挂自动展开 3 秒；未展开才点
    if (!screen.queryByTestId('aris-memory-card')) {
      fireEvent.click(screen.getByTestId('aris-carry-capsule'));
    }
    const card = screen.getByTestId('aris-memory-card');
    for (const label of ['当前目标', '已拍板', '否掉方案及原因', '未决问题', '下一步']) {
      expect(card.textContent).toContain(label);
    }
    expect(card.textContent).toContain('冲榜');
    expect(card.textContent).toContain('暂无记录');
  });
});

describe('宽表与步骤行', () => {
  it('五列表格进横滚容器，展开浮层可开可关', () => {
    const md = ['| 甲 | 乙 | 丙 | 丁 | 戊 |', '|---|---|---|---|---|', '| 1 | 2 | 3 | 4 | 5 |'].join('\n');
    const { container } = render(<>{renderMessageContent(md)}</>);
    expect(container.querySelector('.ai-md-table-wrap > table.ai-md-table')).not.toBeNull();
    fireEvent.click(screen.getByTestId('ai-md-table-expand'));
    expect(screen.getByTestId('ai-md-table-overlay')).toBeTruthy();
    fireEvent.click(screen.getByTestId('ai-md-table-overlay-close'));
    expect(screen.queryByTestId('ai-md-table-overlay')).toBeNull();
  });

  it('工具链语义标签按序去重相邻重复', () => {
    const chain = stepChainLabel(['read_chapter', 'read_chapter', 'web_search']);
    expect(chain).toContain('→');
    expect(chain.split('→').length).toBe(2);
  });
});
