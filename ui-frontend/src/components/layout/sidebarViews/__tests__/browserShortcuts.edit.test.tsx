// @vitest-environment jsdom
/**
 * 常用网站编辑（2026-10-14 用户：「常用网站要支持编辑」）。
 *
 * 钉四件事：
 *  1. 没编辑过 → 渲染出厂默认 8 个，不因为读本地存储而少一格；
 *  2. 增/删/排序真的落到 localStorage，且**新标签页那份磁贴立刻跟着变**
 *     （两处必须同源，否则用户会觉得「改了没保存」）；
 *  3. 脏输入被拦下来：空名称、不像网址的输入、重复网址都不得写库；
 *  4. 恢复默认能从任意编辑状态回到出厂 8 条。
 *
 * 负控制：把 persistShortcuts 改成不写 localStorage，2/3 立刻红；
 * 把 dispatchShortcutsChanged 删掉，「新标签页跟着变」那条立刻红。
 */
import { describe, it, expect, beforeEach, vi } from 'vitest';

vi.mock('antd', async (importOriginal) => {
  const actual = await importOriginal<Record<string, unknown>>();
  return {
    ...actual,
    message: {
      success: vi.fn(),
      warning: vi.fn(),
      error: vi.fn(),
      info: vi.fn(),
      destroy: vi.fn(),
    },
  };
});
import { render, screen, fireEvent, within } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';
import { MemoryRouter } from 'react-router-dom';

import BrowserSideView from '@/components/layout/sidebarViews/BrowserSideView';
import NewTabInstant from '@/components/browser/NewTabInstant';
import {
  LS_SHORTCUTS,
  DEFAULT_SHORTCUTS,
  readShortcuts,
  shortcutColorFor,
} from '@/components/browser/browserEvents';

function renderSide() {
  return render(
    <MemoryRouter initialEntries={['/browser/tab-1']}>
      <BrowserSideView />
    </MemoryRouter>,
  );
}

/**
 * 进入编辑模式并返回所在 <section>。
 * 必须在点击**之前**抓 section：点完按钮的 aria-label 会变成「完成常用网站编辑」。
 */
function enterEdit(): HTMLElement {
  const toggle = screen.getByLabelText('编辑常用网站');
  const section = toggle.closest('section')!;
  fireEvent.click(toggle);
  return section;
}

beforeEach(() => {
  localStorage.clear();
});

describe('常用网站：默认态', () => {
  it('没编辑过 → 渲染出厂 8 个磁贴，且不往 localStorage 写任何东西', () => {
    renderSide();
    const section = screen.getByText(/^常用网站部分/).closest('section')!;
    expect(within(section).getAllByRole('button').length).toBeGreaterThanOrEqual(8);
    // 出厂默认不该被「读一次就写回」：那会让默认值变成快照，日后改默认对老用户失效
    expect(localStorage.getItem(LS_SHORTCUTS)).toBeNull();
    expect(readShortcuts()).toHaveLength(DEFAULT_SHORTCUTS.length);
  });
});

describe('常用网站：增删改', () => {
  it('删除一条 → localStorage 少一条，恢复默认能救回来', () => {
    renderSide();
    const section = enterEdit();

    fireEvent.click(within(section).getByLabelText('删除 GitHub'));
    expect(readShortcuts()).toHaveLength(DEFAULT_SHORTCUTS.length - 1);
    expect(readShortcuts().some((s) => s.name === 'GitHub')).toBe(false);

    fireEvent.click(screen.getByText(/恢复默认/));
    expect(readShortcuts()).toHaveLength(DEFAULT_SHORTCUTS.length);
    expect(readShortcuts().some((s) => s.name === 'GitHub')).toBe(true);
  });

  it('新增：网址自动补 https://，颜色按网址稳定算出来', () => {
    renderSide();
    enterEdit();

    fireEvent.click(screen.getByText('添加网站'));
    fireEvent.change(screen.getByLabelText('网站名称'), { target: { value: '维基百科' } });
    fireEvent.change(screen.getByLabelText('网站地址'), {
      target: { value: 'zh.wikipedia.org' },
    });
    fireEvent.click(screen.getByText('保存'));

    const added = readShortcuts().find((s) => s.name === '维基百科');
    expect(added?.url).toBe('https://zh.wikipedia.org/');
    expect(added?.color).toBe(shortcutColorFor('https://zh.wikipedia.org/'));
  });

  it('改名不换网址 → 沿用原颜色（只想改个名字却看到图标变色，会被当成 bug）', () => {
    renderSide();
    const section = enterEdit();
    const before = readShortcuts()[0];

    fireEvent.click(within(section).getByLabelText(`编辑 ${before.name}`));
    fireEvent.change(screen.getByLabelText('网站名称'), { target: { value: '搜索' } });
    fireEvent.click(screen.getByText('保存'));

    const after = readShortcuts()[0];
    expect(after.name).toBe('搜索');
    expect(after.url).toBe(before.url);
    expect(after.color).toBe(before.color);
  });

  it('上移/下移真的换位', () => {
    renderSide();
    const section = enterEdit();
    const first = readShortcuts()[0].name;

    fireEvent.click(within(section).getByLabelText(`下移 ${first}`));
    expect(readShortcuts()[1].name).toBe(first);

    fireEvent.click(within(section).getByLabelText(`上移 ${first}`));
    expect(readShortcuts()[0].name).toBe(first);
  });
});

describe('常用网站：脏输入必须被拦下', () => {
  function tryAdd(name: string, url: string) {
    renderSide();
    enterEdit();
    fireEvent.click(screen.getByText('添加网站'));
    fireEvent.change(screen.getByLabelText('网站名称'), { target: { value: name } });
    fireEvent.change(screen.getByLabelText('网站地址'), { target: { value: url } });
    fireEvent.click(screen.getByText('保存'));
  }

  it('空名称 → 报错且不写库', () => {
    tryAdd('   ', 'www.example.com');
    expect(screen.getByText('名称不能为空')).toBeInTheDocument();
    expect(localStorage.getItem(LS_SHORTCUTS)).toBeNull();
  });

  it('网址不像网址 → 报错且不写库', () => {
    tryAdd('随便打的字', '   ');
    expect(screen.getByText(/网址看起来不对/)).toBeInTheDocument();
    expect(localStorage.getItem(LS_SHORTCUTS)).toBeNull();
  });

  it('重复网址 → 报错且不写库（否则新标签页会出现两个一模一样的磁贴）', () => {
    tryAdd('百度二号', 'https://www.baidu.com/');
    expect(screen.getByText('这个网址已经在列表里了')).toBeInTheDocument();
    expect(localStorage.getItem(LS_SHORTCUTS)).toBeNull();
  });
});

describe('常用网站 ↔ 新标签页：必须同源', () => {
  it('侧栏删掉一个 → 新标签页的磁贴立刻跟着少一个', () => {
    render(
      <MemoryRouter initialEntries={['/browser/tab-2']}>
        <BrowserSideView />
        <NewTabInstant onSearch={() => {}} onOpen={() => {}} />
      </MemoryRouter>,
    );

    // 初始：新标签页有 8 个链接磁贴
    expect(screen.getAllByRole('link')).toHaveLength(DEFAULT_SHORTCUTS.length);

    const toggle = screen.getByLabelText('编辑常用网站');
    fireEvent.click(toggle);
    const section = toggle.closest('section')!;
    fireEvent.click(within(section).getByLabelText('删除 GitHub'));

    expect(screen.getAllByRole('link')).toHaveLength(DEFAULT_SHORTCUTS.length - 1);
  });

  it('新标签页删掉一个 → 侧栏常用网站立刻跟着同步减少', () => {
    render(
      <MemoryRouter initialEntries={['/browser/tab-3']}>
        <BrowserSideView />
        <NewTabInstant onSearch={() => {}} onOpen={() => {}} />
      </MemoryRouter>,
    );

    const sidebarSection = screen.getByText(/^常用网站部分/).closest('section')!;
    expect(within(sidebarSection).getByText('GitHub')).toBeInTheDocument();

    // 在新标签页中 hover GitHub 磁贴并点击删除
    const githubTile = screen.getByTitle('GitHub').closest('div')!;
    fireEvent.mouseEnter(githubTile);
    const delBtn = within(githubTile).getByRole('button');
    fireEvent.click(delBtn);

    // 验证：侧栏立刻跟着少一个，底层存储也同步更新
    expect(within(sidebarSection).queryByText('GitHub')).toBeNull();
    expect(readShortcuts().some((s) => s.name === 'GitHub')).toBe(false);
  });
});
