/* ========================================
 * useEditorTabsStore — 编辑区多标签（VS Code tabs 语义）
 *
 * 单一职责：记录「打开了哪些对象页 + 每个对象最近访问的路径」。
 * 激活态不由本 store 保存——由 URL 派生（workspace/context 的唯一真相原则），
 * 关闭激活标签时的去向由渲染层按邻居 path 导航。
 *
 * 持久化 localStorage（VS Code 重启恢复标签同语义）；恢复不做对象存在性校验——
 * 存在性校验要读数据层，那是渲染层的活：对象被删后由 EditorTabRow 拿
 * novels/projects 对账并调 closeTabs 把标签（连同焦点）收走（2026-10-22）。
 * ======================================== */
import { create } from 'zustand';

export type EditorTabKind = 'novel' | 'project' | 'session' | 'page' | 'browser';

export interface EditorTab {
  /** `${kind}:${id}` —— 同对象只开一个标签 */
  key: string;
  kind: EditorTabKind;
  id: string;
  /** 该对象最近访问的完整路径（同对象换子页时更新，切回直达最后位置） */
  path: string;
  /** 打开时的名称快照（实时名优先从数据层查，此处是删除后的兜底） */
  title: string;
  /** 是否固定标签页（VS Code / Chrome Pin Tab 语义：常驻左侧、不被关闭其他/右侧关闭） */
  pinned?: boolean;
  /** 是否静音标签页（针对内置浏览器 browser 类型标签页） */
  muted?: boolean;
  /** 关闭该标签时优先返回的来源页面路径（如从扫榜/排行榜点击阅读进入阅读页） */
  returnTo?: string;
  /** 来源页面的按钮文案（如「返回 AI 解读」）；缺省按「返回书架」展示 */
  returnLabel?: string;
}

export const TABS_CAP = 20;

interface EditorTabsState {
  tabs: EditorTab[];
  /** 最近关闭的标签栈（最多保留 10 条，供右键「重新打开关闭的标签页」恢复） */
  recentlyClosed: EditorTab[];
  /** 打开或聚焦标签：已存在（按 key）→ 更新 path/title；否则追加（超 CAP 裁最旧） */
  openTab: (tab: EditorTab) => void;
  /** 重新打开最近关闭的标签页，返回恢复的标签；若栈为空返回 null */
  reopenLastClosedTab: () => EditorTab | null;
  /** 关闭标签，返回关闭后建议聚焦的邻居（被关项的右邻优先，否则左邻）；无邻居返回 null */
  closeTab: (key: string) => EditorTab | null;
  /**
   * 批量关闭（「对象被删除」一次可能带走好几条），返回关闭后建议聚焦的邻居。
   * anchorKey = 用户当时正看着的那个被关标签，邻居按它的位次算（右邻优先，否则左邻）；
   * 不给 anchorKey 时按 keys 里**第一个存在的**标签定位。无存活邻居返回 null。
   */
  closeTabs: (keys: string[], anchorKey?: string) => EditorTab | null;
  /** 关掉除 key 以外的全部（Chrome/Edge 右键「关闭其他标签页」） */
  closeOthers: (key: string) => void;
  /** 关掉 key 及其右侧（Chrome/Edge 右键「关闭右侧标签页」） */
  closeToRight: (key: string) => void;
  /** 拖拽重排：把 fromKey 放到 toKey 当前所在的位次；任一不存在或同位则 no-op */
  moveTab: (fromKey: string, toKey: string) => void;
  /** 清空（测试与「全部关闭」用） */
  resetTabs: () => void;
  /** 切换固定状态（固定后排在左侧，且不被批量关闭） */
  togglePin: (key: string) => void;
  /** 切换静音状态（内置浏览器专用） */
  toggleMute: (key: string) => void;
}

const LS_KEY = 'editor-tabs-v1';

function loadPersisted(): EditorTab[] {
  try {
    const raw = localStorage.getItem(LS_KEY);
    if (!raw) return [];
    const arr = JSON.parse(raw);
    if (!Array.isArray(arr)) return [];
    return arr
      .filter(
        (t): t is EditorTab =>
          t && typeof t.key === 'string' && typeof t.path === 'string' &&
          typeof t.title === 'string' && typeof t.id === 'string' &&
          (t.kind === 'novel' || t.kind === 'project' || t.kind === 'session' ||
            t.kind === 'page' || t.kind === 'browser'),
      )
      .map((t) => {
        // 自愈旧版本（v1.0.24）因路由归并误改写的共享标签路径，避免「AI 扫榜/排行榜」与「AI 解读」指向同一路由无法切换
        let healedPath = t.path;
        if (
          t.key === 'page:market' &&
          (t.path.startsWith('/ranking/insight') ||
            t.path.startsWith('/ranking/cross-platform') ||
            t.path.startsWith('/read/'))
        ) {
          healedPath = '/ranking';
        } else if (t.key === 'page:materials' && t.path.split('?')[0] === '/fusion') {
          healedPath = '/inspirations';
        }
        return {
          ...t,
          path: healedPath,
          pinned: Boolean(t.pinned),
          muted: Boolean(t.muted),
        };
      });
  } catch {
    return [];
  }
}

function persist(tabs: EditorTab[]) {
  try {
    localStorage.setItem(LS_KEY, JSON.stringify(tabs));
  } catch {
    /* 存储满/不可写：多标签退化为会话内记忆，不阻断 */
  }
}

export const useEditorTabsStore = create<EditorTabsState>((set, get) => ({
  tabs: loadPersisted(),
  recentlyClosed: [],

  reopenLastClosedTab: () => {
    const stack = get().recentlyClosed;
    if (!stack.length) return null;
    const [last, ...rest] = stack;
    set({ recentlyClosed: rest });
    get().openTab(last);
    return last;
  },

  openTab: (tab) => {
    const current = get().tabs;
    const idx = current.findIndex((t) => t.key === tab.key);
    let next: EditorTab[];
    if (idx >= 0) {
      const old = current[idx];
      // 用 !== undefined 判断：显式传 '' 表示「清空来源」（从别处新进入该页时），不能当成没传
      const nextReturnTo = tab.returnTo !== undefined ? tab.returnTo : old.returnTo;
      const nextReturnLabel = tab.returnLabel !== undefined ? tab.returnLabel : old.returnLabel;
      if (
        old.path === tab.path && old.title === tab.title &&
        old.returnTo === nextReturnTo && old.returnLabel === nextReturnLabel
      ) return; // 无变化不触发订阅
      next = current.map((t, i) => (i === idx ? { ...t, path: tab.path, title: tab.title, pinned: tab.pinned ?? t.pinned, muted: tab.muted ?? t.muted, returnTo: nextReturnTo, returnLabel: nextReturnLabel } : t));
    } else {
      const normalizedTab: EditorTab = {
        ...tab,
        pinned: Boolean(tab.pinned),
        muted: Boolean(tab.muted),
      };
      next = [...current, normalizedTab];
      if (next.length > TABS_CAP) next = next.slice(next.length - TABS_CAP);
    }
    set({ tabs: next });
    persist(next);
  },

  /**
   * 批量关闭。锚点只决定「关完去哪」，不决定「关谁」——被删对象有几个就关几个，
   * 锚点选哪个被关标签的位次都改不了这个事实，但会决定焦点落到哪：
   * 一次删两个（书架批删）时锚在最左边那条上，焦点就会跳过用户正看着的邻位往右窜。
   * 所以调用方知道「用户当时在看哪条」时必须传 anchorKey。
   */
  closeTabs: (keys, anchorKey) => {
    const current = get().tabs;
    const kill = new Set(keys);
    const anchor =
      anchorKey && kill.has(anchorKey)
        ? anchorKey
        : keys.find((k) => current.some((t) => t.key === k));
    const idx = anchor ? current.findIndex((t) => t.key === anchor) : -1;
    if (idx < 0) return null;
    const anchorTab = current[idx];
    const survives = (t: EditorTab) => !kill.has(t.key);
    // 右邻优先（Chrome/VS Code 同语义：关掉当前标签后接上右边那个），
    // 右边一条不剩才退左邻；两侧都没有 = 关完就空了，由调用方回书架。
    const right = current.slice(idx + 1).find(survives) ?? null;
    const left = current.slice(0, idx).reverse().find(survives) ?? null;
    const closed = current.filter((t) => kill.has(t.key));
    const next = current.filter(survives);
    if (next.length === current.length) return null;
    const nextClosed = [
      ...closed.map((t) => ({ ...t, pinned: false })),
      ...get().recentlyClosed.filter((t) => !kill.has(t.key)),
    ].slice(0, 10);
    set({ tabs: next, recentlyClosed: nextClosed });
    persist(next);

    // 若被关闭的标签记录了 returnTo（如从扫榜/排行榜点开阅读页），优先返回跳转前的来源页面
    const returnTo = (anchorTab?.returnTo || '').trim();
    if (returnTo) {
      const returnBase = returnTo.split('?')[0];
      const matchedTab =
        next.find((t) => t.path === returnTo) ??
        next.find((t) => t.path.split('?')[0] === returnBase) ??
        null;
      if (matchedTab) return matchedTab;
      return {
        ...anchorTab,
        path: returnTo,
      };
    }

    const neighbor = right ?? left ?? null;
    return neighbor;
  },

  closeTab: (key) => get().closeTabs([key], key),

  resetTabs: () => {
    set({ tabs: [] });
    persist([]);
  },

  closeOthers: (key) => {
    const cur = get().tabs;
    // 保留当前目标标签以及所有已固定的标签
    const next = cur.filter((t) => t.key === key || t.pinned);
    // 空 = 这个 key 根本不在了且无固定标签，此时不许当成把全部关掉
    if (!next.length || next.length === cur.length) return;
    set({ tabs: next });
    persist(next);
  },

  closeToRight: (key) => {
    const cur = get().tabs;
    const idx = cur.findIndex((t) => t.key === key);
    if (idx < 0 || idx === cur.length - 1) return;
    // 锚点及其左侧全保留；右侧保留已固定的标签
    const next = cur.filter((t, i) => i <= idx || t.pinned);
    if (next.length === cur.length) return;
    set({ tabs: next });
    persist(next);
  },

  moveTab: (fromKey, toKey) => {
    const cur = get().tabs;
    const from = cur.findIndex((t) => t.key === fromKey);
    const to = cur.findIndex((t) => t.key === toKey);
    if (from < 0 || to < 0 || from === to) return;
    /* 固定区守卫：固定标签只能在固定区内重排，未固定不能进固定区 */
    const pinnedCount = cur.filter((x) => x.pinned).length;
    if (cur[from].pinned && to >= pinnedCount) return;
    if (!cur[from].pinned && to < pinnedCount) return;
    const next = [...cur];
    const [moved] = next.splice(from, 1);
    next.splice(to, 0, moved);
    set({ tabs: next });
    persist(next);
  },

  togglePin: (key) => {
    const current = get().tabs;
    const idx = current.findIndex((t) => t.key === key);
    if (idx < 0) return;
    const target = current[idx];
    const nextPinned = !target.pinned;
    const updated: EditorTab = { ...target, pinned: nextPinned };
    const others = current.filter((t) => t.key !== key);
    let next: EditorTab[];
    if (nextPinned) {
      // 变为固定：移到最后一个固定标签后面，未固定标签前面
      const lastPinnedIdx = others.map((t) => Boolean(t.pinned)).lastIndexOf(true);
      if (lastPinnedIdx >= 0) {
        others.splice(lastPinnedIdx + 1, 0, updated);
        next = others;
      } else {
        next = [updated, ...others];
      }
    } else {
      // 取消固定：放回已固定标签之后
      const firstUnpinnedIdx = others.findIndex((t) => !t.pinned);
      if (firstUnpinnedIdx >= 0) {
        others.splice(firstUnpinnedIdx, 0, updated);
        next = others;
      } else {
        next = [...others, updated];
      }
    }
    set({ tabs: next });
    persist(next);
  },

  toggleMute: (key) => {
    const current = get().tabs;
    const idx = current.findIndex((t) => t.key === key);
    if (idx < 0) return;
    const next = current.map((t, i) => (i === idx ? { ...t, muted: !t.muted } : t));
    set({ tabs: next });
    persist(next);
  },
}));
