/**
 * 中栏的「我的作品」页面（React 18，占 `main` 座位的一个 key）。
 *
 * 为什么是"一个 key"而不是"占住整个 main"：`main` 是 **keyed** 座位
 * （ui-layout/src/client/index.ts:73，AppFrame.tsx:42 用 entryKey 选派），
 * 谁都不独占它；我们注册自己的 key，第三方插件（项目面板等）注册它们自己的 key，
 * 由内核的 `ctx.layout.selectPanel` 决定中栏渲染哪一张。
 * 我们不遮蔽 `conversation` key，也不接管别人的 key —— 所以第三方主面板照旧能显示。
 *
 * 页面内容是真实数据：梨最好食后端 `GET /api/novel/list`（见 works-api.js）。
 */
import * as react from "react";
import { fetchWorks, metaOf } from "./works-api.js";

const h = react.createElement;

/** 中栏页面的座位 key，同时也是侧栏条目的 id（内核要求两者同一个 id）。 */
export const WORKS_PANEL_ID = "lzh-works";

function summaryOf(state) {
  if (state.status === "loading") return "正在读取作品…";
  if (state.status === "error") return "暂时读不到作品";
  if (state.total === 0) return "还没有作品";
  const stamp = state.fetchedAt instanceof Date
    ? state.fetchedAt.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" })
    : "";
  return "共 " + state.total + " 部" + (stamp.length > 0 ? " · " + stamp + " 读取" : "");
}

function WorkRow(work) {
  return h(
    "li",
    {
      key: work.id,
      className: "lzh-work",
      "data-lzh-work-id": work.id,
    },
    h("span", { className: "lzh-work-name" }, work.title),
    h("span", { className: "lzh-work-meta" }, metaOf(work)),
  );
}

/**
 * 造中栏面板组件。
 * @returns `main` 座位可用的组件。
 */
export function createWorksPanel() {
  return function WorksPanel() {
    const [state, setState] = react.useState({ status: "loading", works: [], total: 0, fetchedAt: null });
    // 用递增票据丢弃过期响应：连点"刷新"或卸载后，晚到的结果不许覆盖新状态。
    const ticket = react.useRef(0);

    const load = react.useCallback(() => {
      const mine = ticket.current + 1;
      ticket.current = mine;
      setState((previous) => ({ ...previous, status: "loading" }));
      fetchWorks()
        .then((result) => {
          if (ticket.current !== mine) return;
          setState({ status: "ready", works: result.works, total: result.total, fetchedAt: result.fetchedAt });
        })
        .catch((err) => {
          if (ticket.current !== mine) return;
          console.warn("[lzh-plugin] 读取作品失败: " + String((err && err.message) || err));
          setState({ status: "error", works: [], total: 0, fetchedAt: null });
        });
    }, []);

    react.useEffect(() => {
      load();
      return () => { ticket.current += 1; };
    }, [load]);

    const body = state.status === "ready" && state.works.length > 0
      ? h("ul", { className: "lzh-works-list", "data-lzh-works-list": "1" }, state.works.map(WorkRow))
      : h(
        "p",
        { className: "lzh-works-hint", "data-lzh-works-hint": "1" },
        state.status === "loading"
          ? "正在读取作品…"
          : state.status === "error"
            ? "暂时读不到作品，请稍后再试。"
            : "还没有作品，先建一部吧。",
      );

    return h(
      "section",
      {
        className: "lzh-works",
        "data-lzh-works": "1",
        "data-lzh-works-state": state.status,
        "data-lzh-works-total": String(state.total),
      },
      h(
        "header",
        { className: "lzh-works-head" },
        h(
          "div",
          { className: "lzh-works-heading" },
          h("h1", { className: "lzh-works-title" }, "我的作品"),
          h("p", { className: "lzh-works-sub", "data-lzh-works-summary": "1" }, summaryOf(state)),
        ),
        h(
          "button",
          { type: "button", className: "lzh-works-refresh", "data-lzh-works-refresh": "1", onClick: () => load() },
          "刷新",
        ),
      ),
      body,
    );
  };
}

/**
 * 侧栏里"我的作品"的图标（`sidebar.panellist` 条目）。
 * size 是载荷（16 宽栏 / 18 窄轨），直接给到 svg。
 */
export function WorksIcon(props) {
  const size = typeof props.size === "number" ? props.size : 16;
  return h(
    "svg",
    {
      width: size,
      height: size,
      viewBox: "0 0 16 16",
      fill: "none",
      stroke: "currentColor",
      strokeWidth: "1.4",
      "aria-hidden": "true",
    },
    h("path", { d: "M2.5 3.4c0-.5.4-.9.9-.9h3.2l1.2 1.5h4.8c.5 0 .9.4.9.9v7.7c0 .5-.4.9-.9.9H3.4c-.5 0-.9-.4-.9-.9V3.4Z" }),
    h("path", { d: "M5.6 8.2h4.8M5.6 10.6h3.2" }),
  );
}
