/**
 * 客户端半边（源文件）：由 build.mjs 打包成 lib/client.js（宿主可加载的产物）。
 *
 * 它做四件事，互相独立：
 *  1. shell.overlay 角标（原有行为，未改）—— 加法型座位。
 *  2. 座位级壳反转：占 `sidebar`（priority -1）+ 重新声明 8 个子座位 + 自己渲染。
 *  3. 中栏：注册 `main` 座位的**我们自己的 key**（lzh-works），并在首屏把中栏
 *     切到它（`main` 是 keyed 座位，谁都不独占 —— 第三方插件注册它们自己的 key，
 *     点它们的图标，中栏照旧渲染它们的面板）。
 *  4. 侧栏：注册 `sidebar.panellist` 里"我的作品"的图标（id 与 main key 同名，
 *     内核就是靠这个同名 id 把侧栏条目和中栏面板配起来的）。
 *
 * 两条硬前提（T-095 实测）：
 *  - profile 里必须 `disabled: ui-sidebar`（子座位只能有一个声明者，
 *    ui-slots/src/index.ts:1245-1250；重复声明 = 整页白屏）。
 *  - 重新声明出来的 8 个子座位必须真的渲染（见 sidebar.js 文件头）。
 */
import { GateBadge } from "./badge.js";
import { createSidebar } from "./sidebar.js";
import { ensureStyles } from "./styles.js";
import { WORKS_PANEL_ID, WorksIcon, createWorksPanel } from "./works-panel.js";

/** 侧栏的 8 个子座位声明表，逐字对齐 ui-sidebar/src/client/index.ts:81-95。 */
const SIDEBAR_CHILDREN = {
  "sidebar.brand.mark": { kind: "single", scope: "root" },
  "sidebar.brand.name": { kind: "single", scope: "root" },
  "sidebar.toggle.badge": { kind: "single", scope: "root" },
  "sidebar.panellist": { kind: "list", scope: "root" },
  "sidebar.panellist.actions": { kind: "list", scope: "root" },
  "sidebar.workspaces": { kind: "single", scope: "root" },
  "sidebar.settings": { kind: "single", scope: "root" },
  "sidebar.footer.action": { kind: "list", scope: "root" },
};

/** 客户端 cordis 服务：slots（座位）+ layout（主面板选中 / 侧栏折叠）。 */
export const inject = ["slots", "layout"];

function note(patch) {
  const slice = window.__LZH_UI_SLICE__ || (window.__LZH_UI_SLICE__ = {});
  Object.assign(slice, patch);
  return slice;
}

function describe(err) {
  return String((err && err.message) || err);
}

/** 启动自检：把"这个座位到底由谁占着"记到 window 上，供验证脚本断言。 */
function selfCheck(ctx) {
  try {
    const owners = ctx.slots.entriesOfSlot("sidebar").map((entry) => String((entry.options && entry.options.priority) || 0));
    const mainKeys = ctx.slots.entriesOfSlot("main").map((entry) => String((entry.options && entry.options.key) || ""));
    note({
      sidebar: "lzh-plugin",
      children: Object.keys(SIDEBAR_CHILDREN),
      sidebarEntries: owners,
      mainKeys,
      error: null,
    });
  } catch (err) {
    note({ error: "self-check: " + describe(err) });
  }
}

/**
 * 中栏默认值：内核的初始 `activePanelId` 是 null（AppFrame 于是退回内核会话页），
 * 产品首屏要看到我们自己的页面，所以注册完自己的 key 就切过去。
 * 已经有选中项（用户停在哪张就停在哪张）时不动 —— 不抢别人的面板。
 * @returns 最终生效的 key（或 null）。
 */
function selectWorksOnFirstScreen(ctx) {
  const panelInfo = ctx.layout && ctx.layout.panelInfo;
  const snapshot = panelInfo && typeof panelInfo.getSnapshot === "function" ? (panelInfo.getSnapshot() || {}) : {};
  const active = snapshot.activePanelId === undefined ? null : snapshot.activePanelId;
  if (active !== null && active !== undefined) return active;
  ctx.layout.selectPanel(WORKS_PANEL_ID);
  return WORKS_PANEL_ID;
}

/** 产品名（浏览器标签/窗口标题）。内核默认写的是 `brand.localBuild`（"DSH 本地构建"），
 *  二开之后这里只有梨最好食 —— 用户不该在内核的牌子下面做事。 */
const PRODUCT_TITLE = "梨最好食";

/**
 * 标题守卫：内核的 DocumentTitle 会随会话/面板改写 document.title，
 * 我们把 <title> 钉在"梨最好食"。自己写回不算改动（值相同就直接返回）。
 */
function installTitleGuard() {
  if (typeof document === "undefined") return;
  const apply = () => {
    if (document.title === PRODUCT_TITLE) return;
    const node = document.querySelector("title");
    if (node === null) document.title = PRODUCT_TITLE;
    else node.textContent = PRODUCT_TITLE;
  };
  apply();
  const head = document.head;
  if (head === null) return;
  const observer = new MutationObserver(apply);
  observer.observe(head, { childList: true, subtree: true, characterData: true });
}

/** 注册中栏面板，并把首屏切到它。 */
function registerMainPanel(ctx) {
  ctx.slots.inject("main", () => {
    let dispose;
    try {
      dispose = ctx.slots.register({ name: "main", key: WORKS_PANEL_ID }, createWorksPanel());
    } catch (err) {
      // 不抛：一条插件失败 = 整页白屏（T-095 实验二）。退化形态是"中栏还是内核页"，
      // 验证脚本会断言这里没有 error。
      note({ error: "main-register: " + describe(err) });
      console.error("[lzh-plugin] 中栏座位被拒: " + describe(err));
      return () => {};
    }
    try {
      note({ mainSelection: selectWorksOnFirstScreen(ctx) });
    } catch (err) {
      note({ error: "main-select: " + describe(err) });
      console.warn("[lzh-plugin] 首屏切到我的作品失败: " + describe(err));
    }
    return dispose;
  });
}

/** 注册侧栏里"我的作品"的图标（id 必须与 main key 相同）。 */
function registerWorksEntry(ctx) {
  ctx.slots.inject("sidebar.panellist", () =>
    ctx.slots.register({ name: "sidebar.panellist", id: WORKS_PANEL_ID, order: -50, label: "我的作品" }, WorksIcon),
  );
}

/**
 * 客户端插件入口。
 * @param ctx - 客户端 root context。
 */
export function apply(ctx) {
  ensureStyles();

  ctx.slots.inject("shell.overlay", () =>
    ctx.slots.register({ name: "shell.overlay", id: "lzh-gate-badge", order: 1 }, GateBadge),
  );

  installTitleGuard();
  registerWorksEntry(ctx);
  registerMainPanel(ctx);

  // 验证用只读钩子（与 T-102 的 window.__LZH_UI_SLICE__ 同源，不参与产品逻辑）：
  // 允许验证脚本把中栏切到某个 key（例如 null = 内核会话面板），用来证明
  // "删掉商业界面之后，选模型的能力还在"。
  note({
    selectPanel: (key) => {
      try {
        ctx.layout.selectPanel(key === undefined ? null : key);
        return true;
      } catch (err) {
        return describe(err);
      }
    },
  });

  // "选模型"的能力登记：我们禁用的是账号/商业模式的界面包，不是模型选择本身。
  // 这里把证据记下来 —— 座位还在、目录服务还在（验证脚本 A14 断言）。
  ctx.slots.inject("conversation.input.model", () => {
    note({ modelSeats: ctx.slots.entriesOfSlot("conversation.input.model").length });
    return () => {};
  });
  // 服务要**不要求 inject 地读**：cordis 的 ctx.<服务> 访问器在没声明 inject 时直接抛
  // （vendor/cordis/lib/index.js:676），而这是 apply() 顶层的裸访问 —— 一抛就是
  // "1 entry did not activate"、整页白屏（T-108F 复验就是这么挂的）。ctx.reflect.get 缺席返回 undefined。
  const modelDirectories = ctx.reflect && typeof ctx.reflect.get === "function"
    ? ctx.reflect.get("modelDirectories")
    : null;
  note({ modelDirectoryService: typeof modelDirectories === "object" && modelDirectories !== null });

  ctx.slots.inject("sidebar", () => {
    let dispose;
    try {
      dispose = ctx.slots.register(
        { name: "sidebar", priority: -1, children: SIDEBAR_CHILDREN },
        createSidebar(ctx),
      );
    } catch (err) {
      // 不抛：抛出去会让整个 web 起不来（T-095 实验二：一条插件失败 = 白屏）。
      // 退化形态是"保留内核原侧栏"，产品仍可用；验证脚本会断言这里没有 error。
      note({ error: "sidebar-register: " + describe(err) });
      console.error("[lzh-plugin] 侧栏座位被拒（profile 里有 disabled: ui-sidebar 吗？）: " + describe(err));
      return () => {};
    }
    selfCheck(ctx);
    return dispose;
  });
}
