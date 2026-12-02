/* ========================================
 * ExplorerHost — 章节树的「渲染宿主桥」
 *
 * 为什么是 portal，而不是把目录面板的 handler 抽成 hook 挂两处：
 * ChapterEditor 里目录的 6 个 handler 绑在 tiptap `editor` 实例 + 8 个 useState
 * + 2 个 useRef 上，其中 `localChapterId` 是自动保存的目标章节 id。抽成 hook
 * 同时挂两处时，侧栏那一份的 `editor` 是 undefined、setter 全是空操作 —— 侧栏
 * 删章后编辑器的 localChapterId 仍指向已删章节，随后自动保存往不存在的章节
 * PUT。那是丢稿，不是显示 bug。
 * 所以：状态与 handler 原地不动，只把「渲染位置」桥进壳侧栏，树始终只有一份。
 *
 * 与 WorkbenchToolbar 的 ToolbarActions 同语义：找不到宿主时退回原地渲染。
 * 章节树是主功能，静默消失比位置不对严重得多。
 * ======================================== */
import { createContext, useContext, useState, type Dispatch, type ReactNode, type SetStateAction } from 'react';
import { createPortal } from 'react-dom';

/** 宿主 DOM（由壳持有；页面侧 ExplorerSlot 读它做 portal） */
export const ExplorerHostContext = createContext<HTMLElement | null>(null);
/** 宿主注册器（由壳持有；侧栏侧 ExplorerHostOutlet 写它） */
export const ExplorerHostSetterContext = createContext<Dispatch<SetStateAction<HTMLElement | null>> | null>(null);

/**
 * 必须同时包住 <SideBar> 与页面 children：只包 children 的话，宿主节点在
 * provider 外面，编辑器的 portal 拿不到它，树会退回渲染在编辑器内部。
 * Context.Provider 不产生 DOM 节点，所以可以安全塞进 .ds-app-shell-body 的
 * flex 三列行里而不改变布局。
 */
export function ExplorerHostProvider({ children }: { children: ReactNode }) {
  const [host, setHost] = useState<HTMLElement | null>(null);
  return (
    <ExplorerHostContext.Provider value={host}>
      <ExplorerHostSetterContext.Provider value={setHost}>
        {children}
      </ExplorerHostSetterContext.Provider>
    </ExplorerHostContext.Provider>
  );
}

/**
 * 侧栏里的宿主洞。ref 卸载时 React 回传 null，宿主随之消失，
 * 页面侧 ExplorerSlot 自动退回原地渲染 —— 不会出现「树被 portal 进一个
 * 已经离开文档的游离节点」从而静默不可见。
 */
export function ExplorerHostOutlet({ className = 'ds-explorer-host' }: { className?: string }) {
  const setHost = useContext(ExplorerHostSetterContext);
  if (!setHost) return null;
  return <div ref={setHost} className={className} data-testid="explorer-host" />;
}

/** 页面（当前只有章节编辑器）把内容桥进侧栏宿主 */
export function ExplorerSlot({ children }: { children: ReactNode }) {
  const host = useContext(ExplorerHostContext);
  if (!host) return <div className="ds-explorer-fallback">{children}</div>;
  return createPortal(children, host);
}
