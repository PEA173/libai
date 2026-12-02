/**
 * 梨最好食的 React 19 岛屿（侧栏里的「创作工作台」卡片）。
 *
 * 为什么是「岛屿」：座位组件的 `require("react")` 恒为宿主那份 React 18
 * （内核 packages/client/web/src/platform.ts 的模块表），我们自己的 React 19 组件
 * 不能直接当座位成员。做法是在 React 18 渲染出的容器上再开一个独立 root。
 *
 * 岛脚本由 build.mjs 打包成 IIFE 文本内联在宿主产物里（内核只把插件的 ./client
 * 产物拼成 combo 脚本下发，运行时取不到同目录的其它静态文件）。
 *
 * 内容是真实数据（后端 /api/novel/list），并且**不显示任何调试读数**：
 * 颜色跟随宿主主题变量，但界面上不出现色值。
 */
import { useEffect, useRef, useState, version } from "react";
import { createRoot } from "react-dom/client";
import { fetchWorks } from "../works-api.js";

/** 展开后最多列几部。 */
const RECENT_LIMIT = 3;

/** 卡片里的摘要文案（没有数字堆砌，只有"共 N 部"这一条真数据）。 */
function summaryOf(state) {
  if (state.status === "loading") return "正在读取作品…";
  if (state.status === "error") return "暂时读不到作品";
  if (state.total === 0) return "还没有作品";
  return "共 " + state.total + " 部";
}

function WorkbenchIsland() {
  const [state, setState] = useState({ status: "loading", works: [], total: 0 });
  const [expanded, setExpanded] = useState(false);
  const ticket = useRef(0);

  const load = () => {
    const mine = ticket.current + 1;
    ticket.current = mine;
    setState((previous) => ({ ...previous, status: "loading" }));
    fetchWorks()
      .then((result) => {
        if (ticket.current !== mine) return;
        setState({ status: "ready", works: result.works, total: result.total });
      })
      .catch((err) => {
        if (ticket.current !== mine) return;
        console.warn("[lzh-plugin] 岛屿读取作品失败: " + String((err && err.message) || err));
        setState({ status: "error", works: [], total: 0 });
      });
  };

  useEffect(() => {
    load();
    return () => { ticket.current += 1; };
    // 只挂载时取一次；刷新走卡片里的按钮。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const recent = state.works.slice(0, RECENT_LIMIT);

  return (
    <section
      data-lzh-island="react19"
      data-react-version={version}
      data-island-status={state.status}
      style={{
        display: "flex",
        flexDirection: "column",
        gap: "6px",
        padding: "10px",
        borderRadius: "10px",
        border: "1px solid var(--dsw-alias-border-l1, rgba(0,0,0,.12))",
        background: "var(--dsw-alias-bg-layer-1)",
        color: "var(--dsw-alias-label-primary)",
        fontFamily: "'Microsoft YaHei', system-ui, sans-serif",
        fontSize: "12px",
      }}
    >
      <strong data-island-title="1">创作工作台</strong>
      <span data-island-summary="1">{summaryOf(state)}</span>
      <button
        type="button"
        data-island-action="toggle"
        aria-expanded={expanded}
        onClick={() => setExpanded((value) => !value)}
        style={{
          padding: "6px 8px",
          borderRadius: "8px",
          border: "1px solid var(--dsw-alias-border-l2, rgba(0,0,0,.16))",
          background: "var(--dsw-alias-bg-layer-2)",
          color: "inherit",
          font: "inherit",
          cursor: "pointer",
        }}
      >
        {expanded ? "收起最近作品" : "最近作品"}
      </button>
      {expanded ? (
        <ul data-island-recent="1" style={{ margin: 0, paddingLeft: "16px", display: "flex", flexDirection: "column", gap: "2px" }}>
          {recent.length > 0
            ? recent.map((work) => (
              <li key={work.id} data-island-recent-id={work.id} style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                {work.title}
              </li>
            ))
            : <li>{state.status === "loading" ? "正在读取…" : state.status === "error" ? "暂时读不到作品" : "还没有作品"}</li>}
        </ul>
      ) : null}
    </section>
  );
}

/**
 * 岛入口：在一个由宿主 React 18 渲染出的容器上开 React 19 独立 root。
 * @param el - 容器元素。
 * @returns 卸载函数。
 */
export function mount(el) {
  window.__LZH_ISLAND19_REACT__ = version;
  const root = createRoot(el);
  root.render(<WorkbenchIsland />);
  return () => root.unmount();
}
