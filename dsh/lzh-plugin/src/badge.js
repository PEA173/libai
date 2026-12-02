/**
 * 门禁联调角标（原有行为，未改）：点一下就把「当前档位下 lzh_query_novels 是否放行」
 * 问一遍后端，用来肉眼确认「DSH 里的调用真的回了梨最好食门禁」。
 *
 * 它注册在 shell.overlay —— 加法型座位，与侧栏替换互不影响（T-095 实验一/三都验过）。
 */
import * as react from "react";

const GATE_URL = "http://127.0.0.1:8000/api/agent/authorize";

export function GateBadge() {
  const [state, setState] = react.useState({ text: "梨最好食 · 点我验门禁", tone: "#2b3240" });
  const onClick = react.useCallback(async () => {
    setState({ text: "询问门禁中…", tone: "#2b3240" });
    try {
      const res = await fetch(GATE_URL, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ tool: "lzh_query_novels", profile: "lzh-assistant" }),
      });
      const body = await res.json();
      if (body && body.allowed === true) {
        setState({ text: "放行 ✓", tone: "#14532d" });
      } else {
        setState({ text: "拒绝：" + ((body && body.message) || "未授权"), tone: "#7f1d1d" });
      }
    } catch (err) {
      setState({ text: "门禁不可达（后端没起？）", tone: "#7f1d1d" });
    }
  }, []);
  return react.createElement(
    "button",
    {
      onClick,
      title: "梨最好食 · 状态角标",
      "data-lzh-badge": "gate",
      style: {
        pointerEvents: "auto",
        position: "fixed",
        right: "16px",
        bottom: "16px",
        padding: "8px 14px",
        borderRadius: "10px",
        border: "1px solid #374151",
        background: state.tone,
        color: "#f2f4f8",
        fontSize: "13px",
        cursor: "pointer",
        fontFamily: "'Microsoft YaHei', system-ui, sans-serif",
      },
    },
    state.text,
  );
}
