// @vitest-environment jsdom
/**
 * T-463 · 融合源搜索「零结果」时界面必须说清，并且说具体「怎么换」。
 *
 * 断点背景（T-450 L10）：「搜『闭环样书』→ 零结果」。隔离实例实测这条链路是通的
 * （真书名「斗破苍穹」返回 10 条 / 共 300），所以「闭环样书」零结果是**正常**的 ——
 * 问题只剩说法：空列表本身不解释任何事。本文件把空态那一句钉住，并把渲染出来的
 * DOM 落盘，作为「界面到底长什么样」的取证材料（不靠记忆描述界面）。
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { mkdirSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import type { ReactNode } from 'react';
import { FUSION_SEARCH_NO_RESULT } from '@/design-system/copy/plainCopy';

class ROStub { observe() {} unobserve() {} disconnect() {} }
globalThis.ResizeObserver = ROStub as unknown as typeof ResizeObserver;

vi.mock('react-router-dom', () => ({
  useNavigate: () => vi.fn(),
  MemoryRouter: ({ children }: { children: ReactNode }) => children,
}));

vi.mock('@/services/rankingApi', () => ({
  getRanking: vi.fn(async () => ({ books: [], total: 0 })),
  getPlatforms: vi.fn(async () => []),
}));
vi.mock('@/api/fanqieSiteSearch', () => ({
  searchFanqieBooks: vi.fn(async () => ({
    ok: true, keyword: '闭环样书', effectiveKeyword: '闭环样书', page: 0, pageSize: 10,
    total: 0, hasMore: false, items: [], error: null, message: '',
  })),
}));
vi.mock('@/stores/useNovelStore', () => {
  const state = { novels: [], loadNovels: vi.fn() };
  return { useNovelStore: (sel: any) => sel(state) };
});
vi.mock('@/stores/useFusionStore', () => {
  const state = { createSession: vi.fn() };
  return { useFusionStore: (sel: any) => sel(state) };
});

import FusionBookPicker from '../FusionBookPicker';

// 取证目录按当前机器的临时目录取，别写死别人的用户名路径（否则换机就 ENOENT）
const DOM_DUMP = join(tmpdir(), 't463', 'fusion_empty_dom.html');

beforeEach(() => {
  sessionStorage.setItem('ai_panel_web_search', 'auto');
});

describe('L10 · 融合源搜索零结果的界面说法', () => {
  it('零结果时说出「没搜到这本书，换个书名或作者试试」并落 DOM 取证', async () => {
    render(<FusionBookPicker open onClose={() => {}} />);
    const input = screen.getByPlaceholderText('书名 / 作者 / 标签 / 简介');
    fireEvent.change(input, { target: { value: '闭环样书' } });

    const empty = await screen.findByText(FUSION_SEARCH_NO_RESULT);
    expect(empty).toBeInTheDocument();
    // 说法要具体：怎么换、换成什么
    expect(FUSION_SEARCH_NO_RESULT).toBe('没搜到这本书，换个书名或作者试试');
    // 两种空态互斥：故障话术不许同时出现
    expect(screen.queryByText('搜索暂时不可用，请稍后再试')).not.toBeInTheDocument();

    const card = empty.closest('.ant-empty') || empty.parentElement?.parentElement || document.body;
    mkdirSync(join(tmpdir(), 't463'), { recursive: true });
    writeFileSync(DOM_DUMP, (card as HTMLElement).outerHTML, 'utf8');
  });
});
