// @vitest-environment jsdom
/**
 * 起始页的引擎管理与「最近浏览」删除（T-448 的两条用户诉求）。
 *
 * 用户原话：
 *   ·「上面的搜索引擎不能删除或新增（比如删除百度，增加番茄小说）」
 *   ·「最近浏览记录没有删除按钮」（截图里还有两条一模一样的作家专区）
 *
 * 这里钉的是用户能看见的结果：删掉的引擎从条上消失、加的引擎能选中、搜索真的用它
 * （断言最终 URL 已编码）、最近浏览能删能清空、重复网址只留一条、刷新后仍然生效。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import NewTabInstant from '@/components/browser/NewTabInstant';
import {
  LS_SEARCH_ENGINES,
  readDefaultEngineId,
  readSearchEngines,
  resolveNavigationInput,
} from '@/components/browser/searchEngines';
import { LS_HISTORY } from '@/components/browser/browserEvents';

function seedHistory(rows: Array<{ id: string; url: string; title: string; visitedAt: number }>) {
  localStorage.setItem(LS_HISTORY, JSON.stringify(rows));
}

function readHistory(): Array<{ url: string; title: string }> {
  const raw = localStorage.getItem(LS_HISTORY);
  return raw ? JSON.parse(raw) : [];
}

/** 打开「管理搜索引擎」弹层，等它真的渲染出列表 */
async function openManager() {
  fireEvent.click(screen.getByTestId('browser-start-engine-manage'));
  return await screen.findByTestId('browser-engine-list');
}

function engineRow(list: HTMLElement, id: string): HTMLElement {
  const row = list.querySelector(`[data-engine-id="${id}"]`);
  if (!row) throw new Error(`没有找到引擎行 ${id}`);
  return row as HTMLElement;
}

function searchBox(value: string) {
  const input = screen.getByTestId('browser-start-search');
  fireEvent.change(input, { target: { value } });
  fireEvent.submit(input.closest('form') as HTMLFormElement);
}

beforeEach(() => {
  localStorage.clear();
  if (!window.matchMedia) {
    (window as any).matchMedia = () => ({
      matches: false,
      addEventListener: () => {},
      removeEventListener: () => {},
      addListener: () => {},
      removeListener: () => {},
      dispatchEvent: () => false,
    });
  }
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('搜索引擎：可删、可加、可设为默认', () => {
  it('删掉百度 → 引擎条不再出现百度，配置已落库', async () => {
    render(<NewTabInstant onSearch={() => {}} onOpen={() => {}} />);
    const pills = screen.getByTestId('browser-start-engines');
    expect(within(pills).getByText('百度')).toBeInTheDocument();

    const list = await openManager();
    fireEvent.click(within(engineRow(list, 'baidu')).getByTestId('browser-engine-row-remove'));
    fireEvent.click(screen.getByTestId('browser-engine-save'));

    expect(within(pills).queryByText('百度')).toBeNull();
    expect(readSearchEngines().map((e) => e.id)).toEqual(['bing', 'google', 'github', 'zhihu']);
    expect(JSON.parse(localStorage.getItem(LS_SEARCH_ENGINES) as string)).toHaveLength(4);
  });

  it('新增番茄小说并选中 → 搜「死亡游戏:开局欺诈师」用的是它，URL 已编码', async () => {
    const onSearch = vi.fn();
    render(<NewTabInstant onSearch={onSearch} onOpen={() => {}} />);

    await openManager();
    fireEvent.click(screen.getByTestId('browser-engine-preset-fanqie'));
    fireEvent.click(screen.getByTestId('browser-engine-save'));

    const pills = screen.getByTestId('browser-start-engines');
    const fanqie = within(pills).getByText('番茄小说');
    fireEvent.click(fanqie); // 选中它 = 设为默认并落库
    expect(readDefaultEngineId()).toBe('fanqie');

    searchBox('死亡游戏:开局欺诈师');
    expect(onSearch).toHaveBeenCalledWith('死亡游戏:开局欺诈师');

    // 父级（地址栏 / 起始页共用这一个函数）真正会打开的地址
    const resolved = resolveNavigationInput(
      '死亡游戏:开局欺诈师',
      readSearchEngines(),
      readDefaultEngineId(),
    );
    expect(resolved.engine?.label).toBe('番茄小说');
    expect(resolved.target).toBe(
      'https://fanqienovel.com/search/%E6%AD%BB%E4%BA%A1%E6%B8%B8%E6%88%8F%3A%E5%BC%80%E5%B1%80%E6%AC%BA%E8%AF%88%E5%B8%88',
    );
  });

  it('搜索框里像网址的输入直接打开，不走搜索', () => {
    const onSearch = vi.fn();
    const onOpen = vi.fn();
    render(<NewTabInstant onSearch={onSearch} onOpen={onOpen} />);
    searchBox('example.com');
    expect(onOpen).toHaveBeenCalledWith('https://example.com');
    expect(onSearch).not.toHaveBeenCalled();
  });

  it('地址模板缺 %s → 拦下并说明，不写进列表', async () => {
    render(<NewTabInstant onSearch={() => {}} onOpen={() => {}} />);
    const list = await openManager();
    const before = within(list).getAllByTestId('browser-engine-row').length;

    fireEvent.change(screen.getByTestId('browser-engine-add-label'), {
      target: { value: '我的站' },
    });
    fireEvent.change(screen.getByTestId('browser-engine-add-template'), {
      target: { value: 'https://example.org/search' },
    });
    fireEvent.click(screen.getByTestId('browser-engine-add-submit'));

    expect(screen.getByTestId('browser-engine-error')).toHaveTextContent('%s');
    expect(within(list).getAllByTestId('browser-engine-row')).toHaveLength(before);
  });

  it('模板填对了就能加；保存后重启（重新渲染）仍在', async () => {
    const first = render(<NewTabInstant onSearch={() => {}} onOpen={() => {}} />);
    await openManager();
    fireEvent.change(screen.getByTestId('browser-engine-add-label'), {
      target: { value: '我的站' },
    });
    fireEvent.change(screen.getByTestId('browser-engine-add-template'), {
      target: { value: 'https://example.org/s?q=%s' },
    });
    fireEvent.click(screen.getByTestId('browser-engine-add-submit'));
    fireEvent.click(screen.getByTestId('browser-engine-save'));
    first.unmount();

    render(<NewTabInstant onSearch={() => {}} onOpen={() => {}} />);
    expect(within(screen.getByTestId('browser-start-engines')).getByText('我的站')).toBeInTheDocument();
  });

  it('引擎全删光 → 只留必应兜底并说明，搜索仍然能出地址', async () => {
    render(<NewTabInstant onSearch={() => {}} onOpen={() => {}} />);
    const list = await openManager();
    for (const row of within(list).getAllByTestId('browser-engine-row')) {
      fireEvent.click(within(row).getByTestId('browser-engine-row-remove'));
    }
    expect(screen.getByTestId('browser-engine-empty')).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('browser-engine-save'));

    expect(screen.getByTestId('browser-start-engine-fallback')).toBeInTheDocument();
    const pills = screen.getByTestId('browser-start-engines');
    expect(within(pills).getAllByTestId('browser-start-engine')).toHaveLength(1);
    expect(within(pills).getByText('必应')).toBeInTheDocument();
    expect(readSearchEngines()).toEqual([]);
    expect(resolveNavigationInput('番茄小说', [], '').target).toBe(
      'https://www.bing.com/search?q=%E7%95%AA%E8%8C%84%E5%B0%8F%E8%AF%B4',
    );
  });

  it('默认引擎被删 → 自动切到剩下的第一个', async () => {
    render(<NewTabInstant onSearch={() => {}} onOpen={() => {}} />);
    const list = await openManager();
    // 默认是必应，删它
    fireEvent.click(within(engineRow(list, 'bing')).getByTestId('browser-engine-row-remove'));
    fireEvent.click(screen.getByTestId('browser-engine-save'));
    expect(readDefaultEngineId()).toBe('baidu');
    const active = screen
      .getByTestId('browser-start-engines')
      .querySelector('[data-engine-active="1"]') as HTMLElement;
    expect(active.textContent).toBe('百度');
  });
});

describe('最近浏览：能删、能清空、同一网址只留一条', () => {
  it('重复网址只显示一条，且是最新那条', () => {
    seedHistory([
      { id: 'a', url: 'https://fanqienovel.com/author', title: '作家专区-旧', visitedAt: 1000 },
      { id: 'b', url: 'https://fanqienovel.com/author', title: '作家专区-新', visitedAt: 2000 },
      { id: 'c', url: 'https://www.baidu.com', title: '百度一下', visitedAt: 3000 },
    ]);
    render(<NewTabInstant onSearch={() => {}} onOpen={() => {}} />);
    const chips = screen.getAllByTestId('browser-start-recent-item');
    expect(chips).toHaveLength(2);
    expect(chips[0].getAttribute('data-recent-url')).toBe('https://www.baidu.com');
    expect(within(chips[1]).getByText('作家专区-新')).toBeInTheDocument();
  });

  it('删一条 → 立刻消失，落库，重新渲染后仍然不在', () => {
    seedHistory([
      { id: 'a', url: 'https://fanqienovel.com/author', title: '作家专区', visitedAt: 2000 },
      { id: 'c', url: 'https://www.baidu.com', title: '百度一下', visitedAt: 3000 },
    ]);
    const first = render(<NewTabInstant onSearch={() => {}} onOpen={() => {}} />);
    const chip = screen.getAllByTestId('browser-start-recent-item')[0];
    fireEvent.mouseEnter(chip);
    fireEvent.click(within(chip).getByTestId('browser-start-recent-delete'));

    expect(screen.getAllByTestId('browser-start-recent-item')).toHaveLength(1);
    expect(readHistory().map((h) => h.url)).toEqual(['https://fanqienovel.com/author']);

    first.unmount();
    render(<NewTabInstant onSearch={() => {}} onOpen={() => {}} />);
    expect(screen.getAllByTestId('browser-start-recent-item')).toHaveLength(1);
    expect(screen.queryByText('百度一下')).toBeNull();
  });

  it('清空全部要二次确认：点一次只是问，确认后才空', () => {
    seedHistory([
      { id: 'a', url: 'https://fanqienovel.com/author', title: '作家专区', visitedAt: 2000 },
      { id: 'c', url: 'https://www.baidu.com', title: '百度一下', visitedAt: 3000 },
    ]);
    const first = render(<NewTabInstant onSearch={() => {}} onOpen={() => {}} />);
    fireEvent.click(screen.getByTestId('browser-start-recent-clear'));
    // 第一下不删：只是把按钮换成确认
    expect(screen.getAllByTestId('browser-start-recent-item')).toHaveLength(2);
    fireEvent.click(screen.getByTestId('browser-start-recent-clear-confirm'));

    expect(screen.queryByTestId('browser-start-recent')).toBeNull();
    expect(readHistory()).toEqual([]);

    first.unmount();
    render(<NewTabInstant onSearch={() => {}} onOpen={() => {}} />);
    expect(screen.queryByTestId('browser-start-recent')).toBeNull();
  });
});
