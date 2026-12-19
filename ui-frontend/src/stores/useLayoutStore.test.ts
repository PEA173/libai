// @vitest-environment jsdom
/**
 * 侧栏宽度必须 clamp。原因：拖出窗口后刷新会恢复成一个把内容区压成 0 宽的值，
 * 且用户看不出为什么——这类 bug 只在持久化之后才出现，所以在这里锁死。
 * 段折叠表同属「只有持久化之后才暴露」的那类：磁盘上躺着的是没有这个字段的旧数据。
 */
import { describe, it, expect, beforeEach } from 'vitest';
import {
  isSectionCollapsed,
  useLayoutStore,
  SIDEBAR_MIN,
  SIDEBAR_MAX,
  SIDEBAR_DEFAULT,
  SIDEBAR_RAIL_WIDTH,
  SIDEBAR_AUTO_COLLAPSE_MAX,
} from './useLayoutStore';

const STORAGE_KEY = 'lizuihaoshi-layout-v1';
/** persist 的 setItem 走 promise 链，写入落在微任务里，读盘前必须冲一次 */
const flushPersistWrite = () => new Promise((r) => setTimeout(r, 0));

describe('useLayoutStore', () => {
  beforeEach(() => {
    useLayoutStore.setState({
      sideBarWidth: SIDEBAR_DEFAULT,
      sideBarCollapsed: false,
      collapsedSections: {},
    });
  });

  it('默认宽度 248（C-1 定版）', () => {
    expect(SIDEBAR_DEFAULT).toBe(248);
  });

  it('最窄宽度 200：用户 2026-11-03 拍板允许更窄（原 240，本体 264）', () => {
    // 100 能把侧栏拖成一条缝，正文跟着被压成 0；200 是用户明确选的更窄档，
    // 配合两行头部（标题+折叠钮 / 视图切换独占一行）不会再出现控件被压盖。
    expect(SIDEBAR_MIN).toBe(200);
  });

  it('折叠轨道宽 56、自动折叠断点 1023（本体 columns.ts:19,23）', () => {
    expect(SIDEBAR_RAIL_WIDTH).toBe(56);
    expect(SIDEBAR_AUTO_COLLAPSE_MAX).toBe(1023);
  });

  it('setSideBarWidth 超上限被夹到上限', () => {
    useLayoutStore.getState().setSideBarWidth(5000);
    expect(useLayoutStore.getState().sideBarWidth).toBe(SIDEBAR_MAX);
  });

  it('setSideBarWidth 低于下限被夹到下限', () => {
    useLayoutStore.getState().setSideBarWidth(10);
    expect(useLayoutStore.getState().sideBarWidth).toBe(SIDEBAR_MIN);
  });

  it('toggleSideBar 往返', () => {
    useLayoutStore.getState().toggleSideBar();
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(true);
    useLayoutStore.getState().toggleSideBar();
    expect(useLayoutStore.getState().sideBarCollapsed).toBe(false);
  });
});

describe('侧栏段折叠表', () => {
  beforeEach(() => {
    useLayoutStore.setState({ sideBarWidth: SIDEBAR_DEFAULT, sideBarCollapsed: false, collapsedSections: {} });
  });

  it('默认全部展开：没点过的段一律读成 false', () => {
    expect(useLayoutStore.getState().collapsedSections).toEqual({});
    expect(isSectionCollapsed(useLayoutStore.getState().collapsedSections, 'novel-chapters')).toBe(false);
  });

  it('isSectionCollapsed 容忍 undefined（旧数据 / 未持久化路径）', () => {
    expect(isSectionCollapsed(undefined, 'novel-chapters')).toBe(false);
  });

  it('toggleSection 只动自己那一段', () => {
    useLayoutStore.getState().toggleSection('novel-chapters');
    useLayoutStore.getState().toggleSection('novel-outline');
    expect(isSectionCollapsed(useLayoutStore.getState().collapsedSections, 'novel-chapters')).toBe(true);
    expect(isSectionCollapsed(useLayoutStore.getState().collapsedSections, 'novel-outline')).toBe(true);
    useLayoutStore.getState().toggleSection('novel-chapters');
    expect(isSectionCollapsed(useLayoutStore.getState().collapsedSections, 'novel-chapters')).toBe(false);
    expect(isSectionCollapsed(useLayoutStore.getState().collapsedSections, 'novel-outline')).toBe(true);
  });

  it('折叠表进 partialize，刷新后还在', async () => {
    useLayoutStore.getState().toggleSection('novel-chapters');
    await flushPersistWrite();
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '{}') as {
      state?: { collapsedSections?: Record<string, boolean> };
    };
    expect(saved.state?.collapsedSections).toEqual({ 'novel-chapters': true });
  });

  it('磁盘上是段功能之前的旧数据时，折叠表补成 {} 而不是 undefined', async () => {
    // 先冲掉 beforeEach 那次 setState 排队的写入：persist 的 setItem 走微任务，
    // 不冲的话它会在下面这行夹具之后才落盘，把旧数据覆盖成新数据，测的就不是旧数据了
    await flushPersistWrite();
    localStorage.setItem(
      STORAGE_KEY,
      JSON.stringify({ state: { sideBarWidth: 320, sideBarCollapsed: true }, version: 0 }),
    );
    await useLayoutStore.persist?.rehydrate();
    expect(useLayoutStore.getState().collapsedSections).toEqual({});
    expect(useLayoutStore.getState().sideBarWidth).toBe(320);
    expect(isSectionCollapsed(useLayoutStore.getState().collapsedSections, 'novel-chapters')).toBe(false);
    // merge 之后动作必须还在：persist 用 set(..., true) 整体替换，漏带函数就是全站瘫
    expect(typeof useLayoutStore.getState().toggleSection).toBe('function');
  });
});
