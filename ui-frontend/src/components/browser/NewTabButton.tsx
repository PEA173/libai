/**
 * NewTabButton.tsx — 标签条右端的「浏览器」入口
 *
 * 与浏览器内核无关（它是标签行的控件），所以单独一个文件：
 * 之前和 BrowserTab 放一起，BrowserTab 改成默认导出后这个具名导出就丢了
 * （WorkbenchToolbar 报的 "no exported member 'NewTabButton'"）。
 *
 * 文案从「新建标签页」改成「浏览器」（2026-10-14）：它开的**不是**文档标签页，
 * 而是内置浏览器标签（WorkbenchToolbar.handleNewTab 建的是 kind:'browser'、
 * path=/browser/:id）。写「新建标签页」会让人以为点开是新建文档。
 */

import { PlusOutlined } from '@ant-design/icons';

export function NewTabButton({ onNewTab }: { onNewTab: () => void }) {
  return (
    <button
      type="button"
      className="ds-editor-tab-new"
      aria-label="浏览器"
      title="浏览器"
      onClick={onNewTab}
    >
      <PlusOutlined style={{ fontSize: 12 }} />
    </button>
  );
}