/* ========================================
 * useLayoutStore — 只存「用户偏好」，不存派生态
 *
 * 活动栏选中项与当前上下文都由 URL 现算（见 workspace/context.ts、
 * workspace/activityRegistry.tsx 的 matchActivityId），这里刻意只有折叠态、
 * 宽度、侧栏段折叠表三组真正需要跨刷新保留的值。往本 store 加 currentNovel /
 * activeView 属于禁止的「第二份真相」。
 * 模式对齐 useGlobalAIAssistantStore.ts:26-41。
 * ======================================== */
import { create } from 'zustand';
import { persist } from 'zustand/middleware';

/** 侧栏宽度下限：本体（deepseek-harness ui-layout/columns.ts:13）是 264，
 *  照搬会把 1280 屏的正文压到 ~700px（我们中间列还要放右侧 AI 面板），
 *  所以取 200——比本体窄，但已经把「拖成一条缝」的 100 挡在门外（审计 S-04）。
 *  T-418：240 时头部一行装不下标题 + 分段 + 折叠钮（固有宽度 175.4，
 *  见 docs/T-418-侧栏取证与方案.md），用户拍板改 200 并把头部拆成两行——
 *  两行之后头部不再争宽，下限才可以放宽。
 *  这个值必须靠 merge 里的 clamp 落地：只写在 setter 里的话，localStorage 里
 *  历史写下的值（如 177）刷新后照样生效。 */
export const SIDEBAR_MIN = 240;
export const SIDEBAR_MAX = 280;
/* 待拍板全改 C-1（2026-12-18）：默认宽 260→248（240–260 区间内最顺手：
   7 个短词入口 + 最近作品标题都装得下，内容区多拿 12px）。
   已持久化的用户宽度照旧保留（merge 只 clamp），不强行改用户拖过的值。 */
export const SIDEBAR_DEFAULT = 248;

/** 折叠态轨道（rail）宽：24px 图标列 + 两侧 16px 内边距 = 56，
 *  与本体 columns.ts:19 同值。折叠**不卸载**侧栏，靠它把图标常驻在左侧。 */
export const SIDEBAR_RAIL_WIDTH = 56;

/** 自动折叠断点（本体 columns.ts:23 的 1024）：窄于它就退成 rail。
 *  用 1023 作 max-width 是为了和「<1024」这个说法严格等价。 */
export const SIDEBAR_AUTO_COLLAPSE_MAX = 1023;

export function clampSideBarWidth(next: number): number {
  return Math.min(SIDEBAR_MAX, Math.max(SIDEBAR_MIN, Math.round(next)));
}

interface LayoutState {
  sideBarWidth: number;
  sideBarCollapsed: boolean;
  /** 侧栏段折叠表，key 是段的稳定标识（如 'novel-chapters'）；无 key = 展开 */
  collapsedSections: Record<string, boolean>;
  /** 资源管理器「作品列表」段的高度（px）；null = 默认弹性（最多占一半）。
   *  由两段之间的水平拖拽条写入，拖拽时按容器高度 clamp（组件侧做数学）。 */
  explorerNovelsHeight: number | null;
  setSideBarWidth: (width: number) => void;
  toggleSideBar: () => void;
  setSideBarCollapsed: (collapsed: boolean) => void;
  toggleSection: (key: string) => void;
  setExplorerNovelsHeight: (height: number | null) => void;
}

export function isSectionCollapsed(
  collapsedSections: Record<string, boolean> | undefined,
  key: string,
): boolean {
  return collapsedSections?.[key] === true;
}

export const useLayoutStore = create<LayoutState>()(
  persist(
    (set) => ({
      sideBarWidth: SIDEBAR_DEFAULT,
      sideBarCollapsed: false,
      collapsedSections: {},
      explorerNovelsHeight: null,
      setSideBarWidth: (width) => set({ sideBarWidth: clampSideBarWidth(width) }),
      toggleSideBar: () => set((s) => ({ sideBarCollapsed: !s.sideBarCollapsed })),
      setSideBarCollapsed: (collapsed) => set({ sideBarCollapsed: collapsed }),
      toggleSection: (key) =>
        set((s) => ({
          collapsedSections: { ...s.collapsedSections, [key]: !isSectionCollapsed(s.collapsedSections, key) },
        })),
      setExplorerNovelsHeight: (height) =>
        set({ explorerNovelsHeight: typeof height === 'number' ? Math.round(height) : null }),
    }),
    {
      name: 'lizuihaoshi-layout-v1',
      partialize: (s) => ({
        sideBarWidth: s.sideBarWidth,
        sideBarCollapsed: s.sideBarCollapsed,
        collapsedSections: s.collapsedSections,
        explorerNovelsHeight: s.explorerNovelsHeight,
      }),
      // 「段折叠」之前写下的旧数据里没有 collapsedSections 这一键。zustand 默认的浅 spread
      // 恰好会保留初始值，但那属于「碰巧对」：这里显式补默认值把它变成契约，同时挡住存储里
      // 该键是 null / 非对象（手写或写坏的一半）的情况——否则读取方拿到不是 object。
      merge: (persisted, current) => {
        const saved = (persisted ?? {}) as Partial<LayoutState>;
        return {
          ...current,
          ...saved,
          // T-418：持久化的宽度必须过 clamp。setter 里也 clamp，但 localStorage 里留着
          // 下限改动之前写下的值（实测 177），刷新后原样生效——用户量到的就是那条缝。
          sideBarWidth: clampSideBarWidth(
            typeof saved.sideBarWidth === 'number' ? saved.sideBarWidth : current.sideBarWidth,
          ),
          collapsedSections:
            saved.collapsedSections && typeof saved.collapsedSections === 'object'
              ? saved.collapsedSections
              : {},
        };
      },
    },
  ),
);
