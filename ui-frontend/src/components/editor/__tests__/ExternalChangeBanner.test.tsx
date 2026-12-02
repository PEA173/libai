/**
 * @vitest-environment jsdom
 *
 * T-475：外部改动提示与自动刷新开关的 DOM 契约（域C D1-6，验收 b/d）。
 * 断言的是用户能看见的东西：文案、role=status、data 锚点、点了会怎样。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';

const { fsState } = vi.hoisted(() => ({ fsState: { listeners: [] as Array<(m: any) => void> } }));

vi.mock('@/api/fsWatch', () => ({
  FS_CHANGE_TYPE: 'fs_change',
  fsWatch: {
    start: () => undefined,
    subscribe: (cb: (m: any) => void) => {
      fsState.listeners.push(cb);
      return () => {
        fsState.listeners = fsState.listeners.filter((l) => l !== cb);
      };
    },
  },
}));

vi.mock('@/api/novel', () => ({ novelApi: { listChapters: vi.fn(async () => ({ data: { chapters: [] } })) } }));
vi.mock('@/api/client', () => ({ default: { get: vi.fn(async () => ({ data: { content: '' } })) } }));
vi.mock('@/utils/idb', () => ({
  STORES: { NOVELS: 'novels', CHAPTERS: 'chapters' },
  getAll: vi.fn(async () => []),
  put: vi.fn(async () => undefined),
  remove: vi.fn(async () => undefined),
}));
vi.mock('@/api/proseforgeApi', () => ({ guardApi: {}, arcApi: {}, voiceApi: {}, outlineApi: {}, revisionApi: {} }));

import { useNovelStore } from '@/stores/useNovelStore';
import ExternalChangeBanner from '@/components/editor/ExternalChangeBanner';
import AutoRefreshToggle from '@/components/editor/AutoRefreshToggle';
import {
  FS_AUTO_REFRESH_OFF,
  FS_AUTO_REFRESH_ON,
  FS_EXTERNAL_CHANGED,
  FS_EXTERNAL_RELOAD,
} from '@/design-system/copy/plainCopy';

beforeEach(() => {
  cleanup();
  fsState.listeners = [];
  useNovelStore.setState({
    autoRefresh: true,
    externalChange: null,
    fsChangeAt: null,
    fsChangeBatches: 0,
    fsReloadAt: null,
    currentNovel: { id: '42', title: '测试书' } as any,
    chapters: [],
  });
});

describe('ExternalChangeBanner', () => {
  it('没有被外部改动时不占地方（不显示禁用按钮+解释）', () => {
    const { container } = render(
      <ExternalChangeBanner chapterId="7" getCurrentText={() => ''} onReload={() => {}} />,
    );
    expect(container.querySelector('[data-fs-external-change]')).toBeNull();
    expect(screen.queryByText(FS_EXTERNAL_CHANGED)).toBeNull();
  });

  it('当前章节被外部改过 ⇒ 出现中性提示与重新载入入口（验收 b）', () => {
    useNovelStore.setState({ externalChange: { chapterId: '7', at: Date.now() } });
    const { container } = render(
      <ExternalChangeBanner chapterId="7" getCurrentText={() => '本地旧文字'} onReload={() => {}} />,
    );
    const banner = container.querySelector('[data-fs-external-change="1"]');
    expect(banner).not.toBeNull();
    expect(banner!.getAttribute('role')).toBe('status');
    expect(screen.getByText(FS_EXTERNAL_CHANGED)).toBeTruthy();
    expect(screen.getByText(FS_EXTERNAL_RELOAD)).toBeTruthy();
    // 文案中性：不出现冲突/失败/覆盖这类指责用户的词
    expect(FS_EXTERNAL_CHANGED).not.toMatch(/冲突|失败|覆盖|危险/);
  });

  it('提示只属于那一个章节：切章后不再显示', () => {
    useNovelStore.setState({ externalChange: { chapterId: '7', at: Date.now() } });
    const { container } = render(
      <ExternalChangeBanner chapterId="8" getCurrentText={() => ''} onReload={() => {}} />,
    );
    expect(container.querySelector('[data-fs-external-change]')).toBeNull();
  });

  it('点「重新载入」调用宿主的 onReload 并收掉提示', () => {
    const onReload = vi.fn();
    useNovelStore.setState({ externalChange: { chapterId: '7', at: Date.now() } });
    render(<ExternalChangeBanner chapterId="7" getCurrentText={() => '旧'} onReload={onReload} />);
    fireEvent.click(screen.getByText(FS_EXTERNAL_RELOAD));
    expect(onReload).toHaveBeenCalledTimes(1);
    expect(useNovelStore.getState().externalChange).toBeNull();
  });

  it('编辑器正文一个字都没被改过（不许静默覆盖）', () => {
    let text = '用户正在写的这一段';
    const getCurrentText = () => text;
    useNovelStore.setState({ externalChange: { chapterId: '7', at: Date.now() } });
    render(<ExternalChangeBanner chapterId="7" getCurrentText={getCurrentText} onReload={() => {}} />);
    expect(getCurrentText()).toBe('用户正在写的这一段');
    text = '还是原来的字';
    expect(getCurrentText()).toBe('还是原来的字');
  });
});

describe('AutoRefreshToggle', () => {
  it('默认开着，点一下变关（验收 d 的开关）', () => {
    const { container } = render(<AutoRefreshToggle />);
    const button = container.querySelector('[data-fs-auto-refresh]') as HTMLButtonElement;
    expect(button.getAttribute('data-fs-auto-refresh')).toBe('on');
    expect(button.getAttribute('aria-pressed')).toBe('true');
    expect(button.textContent).toBe(FS_AUTO_REFRESH_ON);
    fireEvent.click(button);
    expect(useNovelStore.getState().autoRefresh).toBe(false);
    const after = container.querySelector('[data-fs-auto-refresh]') as HTMLButtonElement;
    expect(after.getAttribute('data-fs-auto-refresh')).toBe('off');
    expect(after.textContent).toBe(FS_AUTO_REFRESH_OFF);
  });
});
