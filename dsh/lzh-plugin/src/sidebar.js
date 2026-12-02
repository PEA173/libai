/**
 * 我们自己的侧栏（占 `sidebar` 座位，priority -1）。
 *
 * 这个文件承担的是「座位契约」，不是产品界面 —— 契约来自
 * ui-sidebar/src/client/index.ts:81-95（8 个子座位）与 SidebarRoot.tsx（渲染口径）：
 *
 *  1. `<nav>` 必须存在且就在列容器里：第三方插件用 `closest("nav")` + `nav.after()`
 *     把自己的侧栏区块插进来（dsh-threads dist/client.js:2839,2890）。删掉 <nav> =
 *     它的区块静默消失，不报错。
 *  2. 每个 panellist 行必须 `renderSlot(..., { only: id })`，否则所有图标会叠进同一格。
 *  3. owner props 的 `size` 是载荷：16 = 宽栏、18 = 窄轨。第三方插件用 size<18 判断
 *     "现在是宽栏吗"，传错就整块不渲染（dist/client.js:2843,2884）。
 *  4. 8 个子座位全部要渲染出来（品牌 mark/name、toggle.badge、panellist、
 *     panellist.actions、workspaces、settings、footer.action）—— 少渲染一个，
 *     往那个座位注册的插件界面就静默消失。
 */
import * as react from "react";
import { IslandHost } from "./island-host.js";

const h = react.createElement;

/** 窄轨阈值：内核 SIDEBAR_COLLAPSED = 56，展开态默认 ~280（ui-layout columns.ts）。 */
const WIDE_MIN_WIDTH = 120;

/** 列表标签可能是字符串或跟随 locale 的 thunk（同 ui-slots resolveSlotLabel）。 */
function labelOf(options) {
  try {
    const label = options.label;
    if (typeof label === "function") return String(label());
    if (typeof label === "string") return label;
  } catch (err) {
    console.warn("[lzh-plugin] 面板标签解析失败: " + String((err && err.message) || err));
  }
  return String(options.id || "panel");
}

function useSlotEntries(ctx, slot) {
  const read = () => ctx.slots.entriesOfSlot(slot);
  const [entries, setEntries] = react.useState(read);
  react.useEffect(() => ctx.slots.subscribe(slot, () => setEntries(read())), [ctx, slot]);
  return entries;
}

function useActivePanel(ctx) {
  const source = ctx.layout && ctx.layout.panelInfo;
  const read = () => (source && typeof source.getSnapshot === "function" ? (source.getSnapshot() || {}).activePanelId : null);
  const [activePanelId, setActivePanelId] = react.useState(read);
  react.useEffect(() => {
    if (!source || typeof source.subscribe !== "function") return undefined;
    return source.subscribe(() => setActivePanelId(read()));
  }, [source]);
  return activePanelId;
}

/**
 * 面板列表的「更多」：空位 (sidebar.panellist.actions) 的宿主外壳。
 * 只在我们自己的列里开一个弹层，行由往该座位注册的插件提供（契约要求）。
 * @param props - renderSlot、面板元数据与选中回调。
 * @returns 按钮 + 可选弹层。
 */
function MoreMenu(props) {
  const [open, setOpen] = react.useState(false);
  if (props.actions.length === 0) return null;
  const entries = props.panels.map((entry) => ({
    id: entry.options.id,
    label: labelOf(entry.options),
    pinned: true,
  }));
  return h(
    "div",
    { className: "lzh-more" },
    h(
      "button",
      {
        type: "button",
        className: "lzh-panel",
        "aria-haspopup": "menu",
        "aria-expanded": open,
        "data-lzh-more": "1",
        onClick: () => setOpen(!open),
      },
      h("span", { className: "lzh-panel-label" }, "更多"),
    ),
    open
      ? h(
        "div",
        { className: "lzh-more-list", role: "menu" },
        props.renderSlot("sidebar.panellist.actions", {
          entries,
          onOpen: (id) => { setOpen(false); props.onSelect(id); },
          onPinnedChange: () => {},
          onDismiss: () => setOpen(false),
        }),
      )
      : null,
  );
}

/**
 * 造 `sidebar` 座位的组件。
 * @param ctx - 客户端 root context（需要 slots 与 layout 两个服务）。
 * @returns 侧栏列组件。
 */
export function createSidebar(ctx) {
  function selectPanel(id) {
    try {
      ctx.layout.selectPanel(id);
    } catch (err) {
      console.warn("[lzh-plugin] 选中主面板失败（" + id + "）: " + String((err && err.message) || err));
    }
  }

  function expand() {
    try {
      ctx.layout.toggleSidebar();
    } catch (err) {
      console.warn("[lzh-plugin] 侧栏折叠失败: " + String((err && err.message) || err));
    }
  }

  /** 侧栏列本体。 */
  return function LzhSidebar(props) {
    const renderSlot = props.renderSlot;
    const wide = props.collapsed === true
      ? false
      : (typeof props.width === "number" ? props.width >= WIDE_MIN_WIDTH : window.innerWidth >= 720);

    const panels = useSlotEntries(ctx, "sidebar.panellist");
    const actions = useSlotEntries(ctx, "sidebar.panellist.actions");
    const brandMarks = useSlotEntries(ctx, "sidebar.brand.mark");
    const brandNames = useSlotEntries(ctx, "sidebar.brand.name");
    const activePanelId = useActivePanel(ctx);

    // 图标尺寸是载荷不是样式：16 = 宽栏、18 = 窄轨（见文件头第 3 条）。
    const glyphSize = wide ? 16 : 18;
    const rows = panels
      .slice()
      .sort((a, b) => (a.options.order || 0) - (b.options.order || 0))
      .map((entry) => {
        const id = entry.options.id;
        const label = labelOf(entry.options);
        const active = activePanelId === id;
        return h(
          "button",
          {
            key: id,
            type: "button",
            className: "lzh-panel",
            "data-panel-id": id,
            "data-active": active ? "true" : "false",
            "aria-label": label,
            "aria-current": active ? "page" : undefined,
            title: label,
            onClick: () => selectPanel(id),
          },
          h(
            "span",
            { className: "lzh-glyph", "data-glyph-size": String(glyphSize) },
            renderSlot("sidebar.panellist", { size: glyphSize, active }, { only: id }),
          ),
          wide ? h("span", { className: "lzh-panel-label" }, label) : null,
        );
      });

    return h(
      "div",
      { className: "lzh-sidebar", "data-lzh-sidebar": "1", "data-wide": wide ? "true" : "false" },
      h(
        "div",
        { className: "lzh-brand" },
        brandMarks.length > 0
          ? renderSlot("sidebar.brand.mark", { size: 20 })
          : h("span", { className: "lzh-brand-mark", "aria-hidden": "true" }, "梨"),
        wide
          ? (brandNames.length > 0 ? renderSlot("sidebar.brand.name", {}) : h("span", { "data-lzh-brand-name": "1" }, "梨最好食"))
          : null,
        h(
          "button",
          {
            type: "button",
            className: "lzh-toggle",
            "data-lzh-toggle": "1",
            "aria-label": wide ? "收起侧栏" : "展开侧栏",
            title: wide ? "收起侧栏" : "展开侧栏",
            onClick: expand,
          },
          renderSlot("sidebar.toggle.badge", {}),
          h("span", { "aria-hidden": "true" }, wide ? "‹" : "›"),
        ),
      ),
      h(
        "nav",
        { className: "lzh-nav", "data-lzh-nav": "1" },
        rows,
        wide ? h(MoreMenu, { renderSlot, panels, actions, onSelect: selectPanel }) : null,
      ),
      // 窄轨只放图标：岛屿是我们自己的宽栏内容（和内核原侧栏的"折叠后卸掉宽内容"同口径）。
      wide ? h(IslandHost) : null,
      h(
        "div",
        { className: "lzh-workspaces", "data-lzh-workspaces": "1" },
        renderSlot("sidebar.workspaces", { wide, expandSidebar: expand }),
      ),
      h(
        "div",
        { className: "lzh-foot", "data-lzh-foot": "1" },
        renderSlot("sidebar.settings", { wide }),
        renderSlot("sidebar.footer.action", { wide }),
      ),
    );
  };
}
