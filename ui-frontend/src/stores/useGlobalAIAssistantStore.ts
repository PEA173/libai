// 全局 AI 助手 UI 壳仓储（useGlobalAIAssistantStore）
// 职责边界：专职管理面板几何尺寸、展开/折叠、同屏 marginRight 布局；
// 后台 Agent 意图与通知事件流由 useGlobalAIStore 独立承载。
// 展开状态提升到 store 级：MainLayout 读取后让页面内容收缩 marginRight，
// 与面板并排显示（同 ChapterEditor 右侧 AI 助手效果），不再覆盖遮挡页面。
import { create } from 'zustand';
import { persist } from 'zustand/middleware';

/**
 * 对话列表这一列的宽度。**CSS 与本文件都必须用它**：
 * 曾经 CSS 写 260、公式按 `base - 280` 算，两边各差 20px，
 * 列表展开后主区凭空少 20，且没人能一眼看出哪个数是真的。
 */
export const AI_CHAT_LIST_WIDTH = 260;
/** 聊天主区下限：窄于此就是"半截"，此时宁可不给展开列表（见 chatListFits） */
export const AI_CHAT_MIN_WIDTH = 320;
/**
 * 列表展开时中间内容区的保底（比平时的 400 小）：
 * 用户主动展开列表 = 接受更窄的内容区，但聊天列自己的下限不放宽。
 */
export const AI_PANEL_LIST_CONTENT_RESERVE = 240;
/** 拖拽宽度限制（口径 = 含列表的总宽，见下方 panelWidth 的说明） */
export const AI_PANEL_MIN_WIDTH = AI_CHAT_LIST_WIDTH + AI_CHAT_MIN_WIDTH;
export const AI_PANEL_MAX_WIDTH = 1200;
/** 默认总宽：聊天列 540 + 列表 260 */
export const AI_PANEL_DEFAULT_WIDTH = 800;
/** 中间内容区最小保底宽度：面板宽度不允许把内容区压得比这更窄（防面板遮盖页面） */
export const AI_PANEL_MIN_CONTENT_WIDTH = 400;
/**
 * 壳的常驻 chrome 宽度：活动栏 48 + 主侧栏 260 + 分隔条 4 = 312。
 *
 * 为什么保底要算上它：面板的让位是从**整个窗口**里扣的，而正文是在扣掉 chrome 之后
 * 的那块里排。只按「窗口 - 400」收口的话，1100 宽的窗口下面板吃掉 700，
 * 壳只剩 400，再减掉 312 的 chrome，编辑器正文实测只剩 **48px**（1440 下 388px）。
 * 侧栏收起时这个常数偏保守（面板会比理论值窄一点），但保守的方向是"不挤没正文"，
 * 而且它只在这一处定义——按调用方各自传不同的可用宽度，正是三面板宽度对不齐的成因。
 */
export const SHELL_CHROME_WIDTH = 312;

/**
 * 面板有效宽度的唯一计算处（MainLayout 的 marginRight 与面板自身 width 都必须用它，
 * 两处公式一旦不一致就会出现面板遮盖内容区）。全局/孵化/创作三个面板必须传相同的
 * 实参组合，宽度才会一致（用户 2026-09-30 要求三面板同宽）。
 *
 * **口径：`panelWidth` 存的是「含列表的总宽」，聊天列 = `panelWidth - AI_CHAT_LIST_WIDTH`，
 * 与列表此刻在不在无关。** 所以展开列表是「面板整体加宽 260」，不是「从聊天列里切 260」——
 * 后者就是 2026-10-01 用户报的「对话列表展开是向右挤压」：展开前后总宽都是 520，
 * 聊天列从 520 掉到 260（900 视口下实测只剩 88px），右缘贴住视口不动、左缘被推向右。
 *
 * @param chatListWidth 本面板此刻给对话列表留多少宽（0 = 没有这一列：列表收起、
 *                      视口放不下、或孵化/创作面板本来就没有列表）。
 *                      用 `chatListWidthFor()` 算，别在调用方各自发明。
 * @param viewportWidth 传入窗口宽度时，会把上限压到
 * 「窗口 - 壳常驻 chrome - 内容区保底宽度」，避免窄窗口下面板把正文挤没。
 */
export function computeEffectivePanelWidth(
  panelWidth: number,
  chatListWidth: number,
  viewportWidth?: number,
  availableWidth?: number,
  contentMinWidth: number = AI_PANEL_MIN_CONTENT_WIDTH
): number {
  const stored = panelWidth || AI_PANEL_DEFAULT_WIDTH;
  /* 聊天列目标宽度 = 总宽 − 列表那一列。
     T-229 起列表宽是用户可调的，所以这里扣的是**真实列表宽**而不是常量 260；
     列表收起（传 0）时扣用户设的那个宽 —— 收起本来就该让面板窄回去。
     列表宽 = 260 时本式与旧口径数值完全一致，历史不变式一条没破。 */
  const listForMath = chatListWidth > 0
    ? chatListWidth
    : (useGlobalAIAssistantStore.getState()?.chatListWidth ?? AI_CHAT_LIST_WIDTH);
  const chat = Math.max(AI_CHAT_MIN_WIDTH, stored - listForMath);
  const reserve = chatListWidth > 0 ? AI_PANEL_LIST_CONTENT_RESERVE : contentMinWidth;
  // 视口能给面板的最大总宽（含列表），且永远容得下「列表 + 聊天列下限」
  let max = AI_PANEL_MAX_WIDTH;
  const floor = chatListWidth + AI_CHAT_MIN_WIDTH;
  if (viewportWidth) max = Math.min(max, Math.max(floor, viewportWidth - SHELL_CHROME_WIDTH - reserve));
  if (availableWidth) max = Math.min(max, Math.max(floor, availableWidth - reserve));
  return Math.min(max, chat + chatListWidth);
}

/**
 * 这一列对话列表此刻放不放得下：需要「列表宽 + 聊天列下限 320」，
 * 还要给中间内容区留出展开态的保底 240（壳常驻 chrome 另算）。
 * 放不下时展开按钮**整项消失**，而不是把聊天列压成一条缝（用户口径：不留半截）。
 *
 * @param width 这一列当前的宽度（用户可拖拽，故不再是常量）。默认仍是
 *              AI_CHAT_LIST_WIDTH，保持「没拖过 = 老口径」。
 */
export function chatListFits(viewportWidth: number, width: number = AI_CHAT_LIST_WIDTH): boolean {
  return (
    viewportWidth - SHELL_CHROME_WIDTH - AI_PANEL_LIST_CONTENT_RESERVE >=
    width + AI_CHAT_MIN_WIDTH
  );
}

/* ── T-229：对话列表宽度可由用户拖拽（右边缘把手） ────────────────────
   为什么边界住在这里：拖拽、键盘、双击复位、持久化读取这四条路径都改同一个数，
   边界只写一处才不会「拖拽夹住了、键盘没夹住」这种一半对一半错。 */
/** 最窄：再窄列表项标题就只剩省略号 */
export const CHAT_LIST_MIN_WIDTH = 180;
/** 最宽：列表再宽就比聊天列还宽，主次颠倒 */
export const CHAT_LIST_MAX_WIDTH = 420;
/** 上限还要被视口压一道：宽列表在窄窗口里会把聊天列挤没 */
export const CHAT_LIST_MAX_VIEWPORT_RATIO = 0.4;
/** 键盘 ←/→ 每按一次调多少 */
export const CHAT_LIST_KEYBOARD_STEP = 16;
/** 右边缘拖拽把手的宽度（用户口径 4–6px） */
export const CHAT_LIST_RESIZE_HANDLE_WIDTH = 5;

/** 视口允许的最大列表宽（视口未知时只按静态上限） */
export function chatListMaxWidthFor(viewportWidth?: number): number {
  if (!viewportWidth || viewportWidth <= 0) return CHAT_LIST_MAX_WIDTH;
  const byViewport = Math.round(viewportWidth * CHAT_LIST_MAX_VIEWPORT_RATIO);
  return Math.max(CHAT_LIST_MIN_WIDTH, Math.min(CHAT_LIST_MAX_WIDTH, byViewport));
}

/**
 * 面板外框的宽度：**与列表被拖到多宽无关**。
 *
 * T-229 的第二条铁律（用户 2026-10-26 追问后确定）：「我让你做的是拖列表的宽窄，
 * 怎么变成拖整个 AI 面板了」。所以面板总宽只按「列表默认一列」算，
 * 拖宽列表是**在面板内部重新分配**（列表吃、聊天列让），面板右边界一步都不动。
 *
 * 为什么聊天列必须让：列表 + 聊天列 = 面板宽，三个量里只能动两个。
 * 用户要的是"面板别变形"，那让的就只能是聊天列（下限 AI_CHAT_MIN_WIDTH）。
 */
export function emptyPanelWidthFor(
  panelWidth: number,
  listVisible: boolean,
  viewportWidth?: number,
): number {
  return computeEffectivePanelWidth(panelWidth, listVisible ? AI_CHAT_LIST_WIDTH : 0, viewportWidth);
}

/**
 * 列表宽度的上限（除了静态/视口上限，还要被"聊天列下限"顶住）：
 * 面板 580 时列表最多 260，再多聊天列就只剩 160 —— 那是"半截"，不给。
 */
export function chatListWidthCap(viewportWidth?: number, panelTotal?: number): number {
  const base = chatListMaxWidthFor(viewportWidth);
  if (!panelTotal || !Number.isFinite(panelTotal)) return base;
  return Math.min(base, Math.max(CHAT_LIST_MIN_WIDTH, Math.round(panelTotal) - AI_CHAT_MIN_WIDTH));
}

/** 把任意宽度夹进 [最窄, min(最宽, 视口 40%, 面板 - 聊天列下限)]；非数字回落默认宽 */
export function clampChatListWidth(
  width: number,
  viewportWidth?: number,
  extraMax?: number,
): number {
  const n = Number.isFinite(width) ? Math.round(width) : AI_CHAT_LIST_WIDTH;
  let max = chatListMaxWidthFor(viewportWidth);
  if (typeof extraMax === 'number' && Number.isFinite(extraMax)) {
    max = Math.min(max, Math.max(CHAT_LIST_MIN_WIDTH, Math.round(extraMax)));
  }
  return Math.max(CHAT_LIST_MIN_WIDTH, Math.min(max, n));
}

/**
 * 面板总宽此刻的允许上限（与 computeEffectivePanelWidth 里的那道上限同一个数）。
 * 拖列表时要用它：否则列表还能变宽、面板却被渲染侧夹住，
 * 就会出现"列表在动、对话区在缩"的错位（用户明确要求断言这条不存在）。
 */
export function panelWidthCapFor(viewportWidth?: number, listVisible = true): number {
  const reserve = listVisible ? AI_PANEL_LIST_CONTENT_RESERVE : AI_PANEL_MIN_CONTENT_WIDTH;
  const floor = (listVisible ? AI_CHAT_LIST_WIDTH : 0) + AI_CHAT_MIN_WIDTH;
  let max = AI_PANEL_MAX_WIDTH;
  if (viewportWidth) {
    max = Math.min(max, Math.max(floor, viewportWidth - SHELL_CHROME_WIDTH - reserve));
  }
  return max;
}

export interface ChatListDragState {
  panelWidth: number;
  chatListWidth: number;
}

/**
 * 拖列表左外沿的一步数学 —— T-229 的唯一一处，双向。
 *
 * @param dx 水平位移，**向左为正**（拖动列表左外沿向左 = 列表变宽）。
 *           向右拖是负数，两个量一起减，所以"右拖变窄"和"左拖变宽"是同一段代码。
 *
 * 不变式（用户 2026-10-26 拍板的口径）：两个量同加同减 ⇒ 对话区 = 面板 − 列表 不变。
 * 端点：列表 [180, min(420, 视口40%)]、面板 [AI_PANEL_MIN_WIDTH, panelWidthCapFor]。
 * **两个量共用同一个 delta**：谁先到头就一起停，绝不会"列表不动、面板还在变"。
 */
export function applyChatListDrag(
  start: ChatListDragState,
  dx: number,
  viewportWidth?: number,
): ChatListDragState {
  const startList = clampChatListWidth(start.chatListWidth, viewportWidth);
  const startPanel = Math.round(start.panelWidth || AI_PANEL_DEFAULT_WIDTH);
  const roomUp = Math.min(
    chatListMaxWidthFor(viewportWidth) - startList,
    panelWidthCapFor(viewportWidth, true) - startPanel,
  );
  const roomDown = Math.min(
    startList - CHAT_LIST_MIN_WIDTH,
    startPanel - AI_PANEL_MIN_WIDTH,
  );
  const step = Math.round(Number.isFinite(dx) ? dx : 0);
  const delta = Math.max(-Math.max(0, roomDown), Math.min(Math.max(0, roomUp), step));
  return {
    chatListWidth: startList + delta,
    panelWidth: startPanel + delta,
  };
}

/** 列表这一列该占多宽（收起 / 放不下 / 没有这一列 → 0） */
export function chatListWidthFor(sidebarCollapsed: boolean, viewportWidth?: number): number {
  if (sidebarCollapsed) return 0;
  const st = useGlobalAIAssistantStore.getState();
  const width = clampChatListWidth(st?.chatListWidth ?? AI_CHAT_LIST_WIDTH, viewportWidth);
  if (viewportWidth !== undefined && !chatListFits(viewportWidth, width)) return 0;
  return width;
}

export type AssistantFloatMode = 'panel' | 'centered';
export interface AssistantBallPos { x: number; y: number }

interface GlobalAIAssistantStore {
  isOpen: boolean;
  /** 批3 悬浮形态：panel=悬浮卡片面板，centered=展开居中窗；收起即悬浮球（isOpen=false） */
  floatMode: AssistantFloatMode;
  setFloatMode: (m: AssistantFloatMode) => void;
  /** 悬浮球位置（视口坐标，null=右下角默认位）；贴边隐藏时 ballEdge 非空 */
  ballPos: AssistantBallPos | null;
  ballEdge: 'left' | 'right' | null;
  setBallPos: (pos: AssistantBallPos | null, edge?: 'left' | 'right' | null) => void;
  /** 悬浮面板位置（视口坐标，null=右下角默认锚定）；头部拖动改它，双击头部清回默认 */
  panelPos: AssistantBallPos | null;
  setPanelPos: (pos: AssistantBallPos | null) => void;
  /** 悬浮面板高度（全框 resize 拖边改它；null=默认高 min(760, vh-110)，渲染时按视口钳制） */
  panelHeight: number | null;
  setPanelHeight: (h: number | null) => void;
  /** 全框 resize 松手一次提交：位置 + 存储宽 + 高度同一帧落地，不许分三次 set 闪跳 */
  setPanelFrame: (frame: { pos: AssistantBallPos; width: number; height: number }) => void;
  sidebarCollapsed: boolean;
  panelWidth: number;
  /** 对话列表这一列的用户宽度（T-229，拖拽/键盘/双击复位都改它） */
  chatListWidth: number;
  setOpen: (open: boolean) => void;
  toggleOpen: () => void;
  toggleSidebarCollapsed: () => void;
  setPanelWidth: (w: number) => void;
  setChatListWidth: (w: number) => void;
  resetChatListWidth: () => void;
  /** 拖列表时两个量必须同一帧落地：分两次 set 会有一帧"面板已变、列表没变" */
  setChatListAndPanelWidth: (listWidth: number, panelW: number) => void;
  /** 嵌入式 AI 面板（孵化/创作页）展开态：MainLayout 据此让整个壳体右让位，
   *  与全局面板的 marginRight 机制完全一致（面板 fixed 全高，壳体平移不遮挡）。 */
  embeddedOpen: boolean;
  setEmbeddedOpen: (v: boolean) => void;
  /** 外部唤起时预填入输入框的提示词 */
  pendingPrompt: string;
  setPendingPrompt: (p: string) => void;
  clearPendingPrompt: () => void;
}

export const useGlobalAIAssistantStore = create<GlobalAIAssistantStore>()(
  persist(
    (set) => ({
      isOpen: false,
      floatMode: 'panel',
      ballPos: null,
      ballEdge: null,
      panelPos: null,
      setPanelPos: (pos) => set({ panelPos: pos }),
      panelHeight: null,
      /* 视口上限在渲染侧夹（store 没有视口高），这里只守静态下限与 sanity 上限 */
      setPanelHeight: (h) => set({ panelHeight: h == null ? null : Math.max(420, Math.min(2400, Math.round(h))) }),
      setPanelFrame: ({ pos, width, height }) => set({
        panelPos: pos,
        panelWidth: Math.max(AI_PANEL_MIN_WIDTH, Math.min(AI_PANEL_MAX_WIDTH, Math.round(width))),
        panelHeight: Math.max(420, Math.min(2400, Math.round(height))),
      }),
      setFloatMode: (m) => set({ floatMode: m }),
      setBallPos: (pos, edge = null) => set({ ballPos: pos, ballEdge: edge }),
      sidebarCollapsed: true,
      panelWidth: AI_PANEL_DEFAULT_WIDTH,
      chatListWidth: AI_CHAT_LIST_WIDTH,
      embeddedOpen: false,
      pendingPrompt: '',
      setOpen: (open) => set((s) => ({ isOpen: open, embeddedOpen: open ? false : s.embeddedOpen })),
      toggleOpen: () => set((s) => {
        const nextOpen = !s.isOpen;
        return { isOpen: nextOpen, embeddedOpen: nextOpen ? false : s.embeddedOpen };
      }),
      toggleSidebarCollapsed: () => set((s) => ({ sidebarCollapsed: !s.sidebarCollapsed })),
      setPanelWidth: (w) => set({ panelWidth: Math.max(AI_PANEL_MIN_WIDTH, Math.min(AI_PANEL_MAX_WIDTH, Math.round(w))) }),
      /* 视口上限在调用方夹过一次（它有视口宽），这里只守静态上下限：
         两个夹子用的是同一对函数，不会一边 180 一边 150。 */
      setChatListWidth: (w) => set({ chatListWidth: clampChatListWidth(w) }),
      resetChatListWidth: () => set({ chatListWidth: AI_CHAT_LIST_WIDTH }),
      setChatListAndPanelWidth: (listWidth, panelW) => set({
        chatListWidth: clampChatListWidth(listWidth),
        panelWidth: Math.max(AI_PANEL_MIN_WIDTH, Math.min(AI_PANEL_MAX_WIDTH, Math.round(panelW))),
      }),
      setEmbeddedOpen: (v) => set((s) => ({ embeddedOpen: v, isOpen: v ? false : s.isOpen })),
      setPendingPrompt: (prompt) => set({ pendingPrompt: prompt }),
      clearPendingPrompt: () => set({ pendingPrompt: '' }),
    }),
    {
      name: 'ai-panel-storage',
      partialize: (s) => ({
        panelWidth: s.panelWidth,
        sidebarCollapsed: s.sidebarCollapsed,
        chatListWidth: s.chatListWidth,
        ballPos: s.ballPos,
        ballEdge: s.ballEdge,
        panelPos: s.panelPos,
        panelHeight: s.panelHeight,
      }),
    }
  )
);