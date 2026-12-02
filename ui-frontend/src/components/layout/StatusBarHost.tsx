/* ========================================
 * StatusBarHost — 编辑器状态项的「渲染宿主桥」
 *
 * 为什么是 portal，而不是把字数/选中/最后修改搬进壳里自己算：
 * 这些值来自 ChapterEditor 的 chapterStats / totalWordCount / chapters 本地状态，
 * 其中字数是 tiptap 实时文档算出来的。在壳里再算一份就是第二套真值——
 * 两套数字不一致时用户看到的是「软件自己数错了」，而自动保存用的还是编辑器那一份。
 * 所以：数据留在编辑器原地不动，只把渲染位置桥进壳的底部状态栏，全应用只有一条状态栏。
 *
 * 与 ExplorerHost / ToolbarActions 同语义：找不到宿主时退回原地渲染，
 * 主功能信息静默消失比位置不对严重得多。
 * ======================================== */
import { createContext, useContext, useState, type Dispatch, type ReactNode, type SetStateAction } from 'react';
import { createPortal } from 'react-dom';
/* 状态栏布局收缩规则（T-414 ②：模型名走省略号，不把同排次要段顶出右沿）。
   放在这里而不是 styles/components.css：那份文件是壳级全局样式，
   状态栏的「哪一段先让位」属于状态栏自己的布局契约。 */
import '@/design-system/layout/statusBarFit.css';

/** 宿主 DOM（由壳的 Footer 持有；页面侧 StatusBarSlot 读它做 portal） */
export const StatusBarHostContext = createContext<HTMLElement | null>(null);
/** 宿主注册器 */
export const StatusBarHostSetterContext = createContext<Dispatch<SetStateAction<HTMLElement | null>> | null>(null);

/**
 * 必须包住 Footer 与页面 children：Footer 在 .ds-app-shell-body 外面，
 * 只包 body 的话宿主节点拿不到 setter，编辑器的 portal 会一直走退回分支。
 */
export function StatusBarHostProvider({ children }: { children: ReactNode }) {
  const [host, setHost] = useState<HTMLElement | null>(null);
  return (
    <StatusBarHostContext.Provider value={host}>
      <StatusBarHostSetterContext.Provider value={setHost}>
        {children}
      </StatusBarHostSetterContext.Provider>
    </StatusBarHostContext.Provider>
  );
}

/**
 * 状态栏右组里的宿主洞。ref 卸载时 React 回传 null，
 * 页面侧 StatusBarSlot 自动退回原地渲染，不会 portal 进游离节点。
 */
export function StatusBarHostOutlet() {
  const setHost = useContext(StatusBarHostSetterContext);
  if (!setHost) return null;
  return <span ref={setHost} className="ds-status-editor-host" data-status-id="status.editor.metrics" />;
}

/** 页面（当前只有章节编辑器）把状态项桥进壳的状态栏右组 */
export function StatusBarSlot({ children }: { children: ReactNode }) {
  const host = useContext(StatusBarHostContext);
  if (!host) return <span className="ds-status-editor-fallback">{children}</span>;
  return createPortal(children, host);
}
