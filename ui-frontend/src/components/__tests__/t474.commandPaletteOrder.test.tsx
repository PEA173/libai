// @vitest-environment jsdom
/**
 * T-474 c · 命令面板的**渲染顺序**等于排序器给的顺序，且命中字符真的被高亮
 *
 * 纯函数级别的「三个入口同顺序」在 src/utils/__tests__/t474.rankByName.test.tsx 里；
 * 这里补渲染这一层：DOM 里 [role="option"] 的先后必须与 rankPaletteEntries 的输出一致，
 * 否则「排序改好了但界面还在按原序画」这种半修状态没人发现。
 */
import { describe, it, expect, beforeEach, afterEach } from 'vitest';
import { render, cleanup, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';
import CommandPalette, { COMMAND_PALETTE_ENTRIES } from '../layout/CommandPalette';
import { rankPaletteEntries } from '@/utils/commandRanking';

const openPalette = () =>
  render(
    <MemoryRouter>
      <CommandPalette open onClose={() => {}} />
    </MemoryRouter>,
  );

const type = (value: string) => {
  const input = document.querySelector('input[aria-label="搜索页面或功能"]') as HTMLInputElement;
  expect(input).toBeTruthy();
  fireEvent.change(input, { target: { value } });
};

const renderedTitles = () =>
  Array.from(document.querySelectorAll('[role="option"]')).map(
    (node) => node.querySelector('span')?.textContent ?? '',
  );

describe('T-474 c · 命令面板渲染顺序 = rankPaletteEntries 顺序', () => {
  beforeEach(() => cleanup());
  afterEach(() => cleanup());

  it.each(['设', 'AI', 'a', '模型'])('query=%s 渲染顺序与排序器一致', (query) => {
    openPalette();
    type(query);
    const expected = rankPaletteEntries(COMMAND_PALETTE_ENTRIES, query).map((row) => row.item.title);
    expect(renderedTitles()).toEqual(expected);
    expect(expected.length).toBeGreaterThan(1);
  });

  it('空查询 ⇒ 渲染顺序就是策展序（排序器不改空查询）', () => {
    openPalette();
    type('');
    expect(renderedTitles()).toEqual(COMMAND_PALETTE_ENTRIES.map((entry) => entry.title));
  });

  it('命中字符落在 mark.ds-highlight-match 上，且文本等于查询串所在片段', () => {
    openPalette();
    type('设');
    const mark = document.querySelector('[role="option"] mark.ds-highlight-match');
    expect(mark).toBeTruthy();
    expect(mark?.textContent).toBe('设');
  });

  it('搜「写作」能搜到含「写作」的页面（T-474 之前斜杠菜单 startsWith 搜不到）', () => {
    openPalette();
    type('写作');
    const titles = renderedTitles();
    const expected = rankPaletteEntries(COMMAND_PALETTE_ENTRIES, '写作').map((row) => row.item.title);
    expect(titles).toEqual(expected);
  });
});
