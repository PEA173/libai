/**
 * NewTabButton.tsx — 标签条右端的「+」
 *
 * 用户纠正（2026-12-19）：「+」点击 = 新建内置浏览器标签（可输入网址/搜索），
 * 恢复浏览器语义；新建作品保留书架/主页入口与「+」右键菜单项。
 */

import { useEffect, useRef, useState } from 'react';
import { PlusOutlined } from '@ant-design/icons';

export function NewTabButton({
  onNewWork,
  onNewBrowserTab,
  creating = false,
}: {
  onNewWork: () => void;
  onNewBrowserTab: () => void;
  creating?: boolean;
}) {
  const [menu, setMenu] = useState<{ x: number; y: number } | null>(null);
  const btnRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!menu) return undefined;
    const onDown = (e: MouseEvent) => {
      if (!(e.target as HTMLElement | null)?.closest?.('.ds-editor-tab-menu')) setMenu(null);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMenu(null);
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [menu]);

  return (
    <>
      <button
        ref={btnRef}
        type="button"
        className="ds-editor-tab-new"
        aria-label="新建标签"
        title="新建标签（右键更多）"
        onClick={onNewBrowserTab}
        onContextMenu={(e) => {
          e.preventDefault();
          const r = btnRef.current?.getBoundingClientRect();
          setMenu({ x: r ? r.left : e.clientX, y: r ? r.bottom : e.clientY });
        }}
      >
        <PlusOutlined style={{ fontSize: 12 }} />
      </button>
      {menu && (
        <div
          className="ds-editor-tab-menu"
          role="menu"
          aria-label="新建"
          style={{
            left: Math.max(4, Math.min(menu.x, window.innerWidth - 208)),
            top: menu.y + 4,
          }}
        >
          <button
            type="button"
            role="menuitem"
            className="ds-editor-tab-menu-item"
            onClick={() => { setMenu(null); onNewBrowserTab(); }}
          >
            新建标签
          </button>
          <button
            type="button"
            role="menuitem"
            className="ds-editor-tab-menu-item"
            disabled={creating}
            onClick={() => { setMenu(null); onNewWork(); }}
          >
            新建作品
          </button>
        </div>
      )}
    </>
  );
}
