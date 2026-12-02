/**
 * BrowserSideView — 内置浏览器的侧栏面板
 *
 * 内置浏览器**不依赖工作区上下文**（它不跟任何作品 / 孵化项目绑定），
 * 所以 SideBar 的常规分派在这里没有归属，会落到「这个地址不属于任何视图」
 * 那句提示——对浏览器来说这是误导：不是没归属，是它本来就不需要归属。
 *
 * 与其让侧栏空着，不如把这块地方还给浏览器自己用：常用网站 + 书签。
 * 点击通过 window 事件转给主区的标签页（见 browserEvents.ts 的说明）。
 *
 * 常用网站**可编辑**（2026-10-14）：增/改名/改网址/排序/删除/恢复默认，
 * 存 localStorage，与书签同一套范式（书签也是纯 localStorage，没有后端）。
 * 改完派发 BROWSER_SHORTCUTS_CHANGED_EVENT，新标签页那份磁贴会立刻跟着变。
 */
import { useCallback, useEffect, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { Icon } from '@/design-system/icons';
import {
  BROWSER_BOOKMARKS_CHANGED_EVENT,
  BROWSER_SHORTCUTS_CHANGED_EVENT,
  BROWSER_HISTORY_CHANGED_EVENT,
  DEFAULT_SHORTCUTS,
  dispatchBookmarksChanged,
  dispatchBrowserNavigate,
  dispatchShortcutsChanged,
  normalizeShortcutUrl,
  readBookmarks,
  readShortcuts,
  readHistory,
  removeHistoryItem,
  clearHistory,
  shortcutColorFor,
  shortcutGlyph,
  writeBookmarks,
  writeShortcuts,
  type BrowserShortcut,
  type BrowserBookmarkItem,
  type BrowserHistoryItem,
} from '@/components/browser/browserEvents';
import SideSection from './SideSection';

/** 从 /browser/:tabId 取当前标签页 id（与 BrowserTab 的路由参数同一口径） */
function tabIdFromPath(pathname: string): string {
  const m = /^\/browser\/([^/]+)/.exec(pathname);
  return m ? decodeURIComponent(m[1]) : '';
}

/** 表单草稿：draftIndex 为 null 表示「新增」，否则表示在改第 draftIndex 条 */
interface ShortcutDraft {
  name: string;
  url: string;
}

export default function BrowserSideView() {
  const location = useLocation();
  const sessionId = tabIdFromPath(location.pathname);

  const [bookmarks, setBookmarks] = useState<BrowserBookmarkItem[]>(() => readBookmarks());
  const [shortcuts, setShortcuts] = useState<BrowserShortcut[]>(() => readShortcuts());
  const [history, setHistory] = useState<BrowserHistoryItem[]>(() => readHistory());
  const [shortcutsOpen, setShortcutsOpen] = useState(true);
  const [bookmarksOpen, setBookmarksOpen] = useState(true);
  const [historyOpen, setHistoryOpen] = useState(false);

  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<ShortcutDraft | null>(null);
  const [draftIndex, setDraftIndex] = useState<number | null>(null);
  const [formError, setFormError] = useState('');

  useEffect(() => {
    const refresh = () => setBookmarks(readBookmarks());
    // 自定义事件覆盖「同一个标签页里收藏」；storage 覆盖「另一个标签页里收藏」
    window.addEventListener(BROWSER_BOOKMARKS_CHANGED_EVENT, refresh);
    window.addEventListener('storage', refresh);
    return () => {
      window.removeEventListener(BROWSER_BOOKMARKS_CHANGED_EVENT, refresh);
      window.removeEventListener('storage', refresh);
    };
  }, []);

  useEffect(() => {
    const refresh = () => setShortcuts(readShortcuts());
    window.addEventListener(BROWSER_SHORTCUTS_CHANGED_EVENT, refresh);
    window.addEventListener('storage', refresh);
    return () => {
      window.removeEventListener(BROWSER_SHORTCUTS_CHANGED_EVENT, refresh);
      window.removeEventListener('storage', refresh);
    };
  }, []);

  useEffect(() => {
    const refresh = () => setHistory(readHistory());
    window.addEventListener(BROWSER_HISTORY_CHANGED_EVENT, refresh);
    window.addEventListener('storage', refresh);
    return () => {
      window.removeEventListener(BROWSER_HISTORY_CHANGED_EVENT, refresh);
      window.removeEventListener('storage', refresh);
    };
  }, []);

  useEffect(() => {
    setShortcuts(readShortcuts());
    setBookmarks(readBookmarks());
    setHistory(readHistory());
  }, [sessionId]);

  const open = useCallback(
    (url: string) => {
      if (sessionId) dispatchBrowserNavigate(sessionId, url);
    },
    [sessionId],
  );

  const removeBookmark = useCallback((url: string) => {
    const next = readBookmarks().filter((u) => u.url !== url);
    if (writeBookmarks(next)) {
      setBookmarks(next);
      dispatchBookmarksChanged();
    }
  }, []);

  /* ---------- 常用网站编辑 ---------- */

  const persistShortcuts = useCallback((next: BrowserShortcut[]) => {
    if (!writeShortcuts(next)) {
      setFormError('保存失败：浏览器拒绝写入本地存储（隐私模式或配额已满）');
      return false;
    }
    setShortcuts(next);
    dispatchShortcutsChanged();
    return true;
  }, []);

  const closeDraft = useCallback(() => {
    setDraft(null);
    setDraftIndex(null);
    setFormError('');
  }, []);

  const startAdd = useCallback(() => {
    setDraftIndex(null);
    setDraft({ name: '', url: '' });
    setFormError('');
  }, []);

  const startEdit = useCallback((i: number) => {
    const s = readShortcuts()[i];
    if (!s) return;
    setDraftIndex(i);
    setDraft({ name: s.name, url: s.url });
    setFormError('');
  }, []);

  const submitDraft = useCallback(() => {
    if (!draft) return;
    const name = draft.name.trim();
    const rawUrl = draft.url.trim();
    const canonical = normalizeShortcutUrl(rawUrl);
    if (!name) {
      setFormError('名称不能为空');
      return;
    }
    if (!canonical) {
      setFormError('网址看起来不对，例如 www.example.com');
      return;
    }
    // 同一网址只留一条：重复项在新标签页会渲染成两个一模一样的磁贴，点哪个都一样。
    // 两边都过一次 normalizeShortcutUrl —— 存量里可能是 `https://a.com`，
    // 新输入补完协议是 `https://a.com/`，直接比字符串会漏判（2026-10-14 实测踩到）。
    const dup = shortcuts.findIndex(
      (s, i) => i !== draftIndex && normalizeShortcutUrl(s.url) === canonical,
    );
    if (dup >= 0) {
      setFormError('这个网址已经在列表里了');
      return;
    }
    const original = draftIndex === null ? null : shortcuts[draftIndex];
    // 用户没动网址就原样存回：normalize 会给 `https://a.com` 补个尾斜杠，
    // 只想改个名字却把网址改写了，属于悄悄动了用户没让动的东西。
    const url = original && rawUrl === original.url ? original.url : canonical;
    // 改网址时沿用原颜色，避免用户只是想改个跳转地址却看到图标换了颜色
    const color = original ? original.color : shortcutColorFor(url);
    const next = [...shortcuts];
    if (draftIndex === null) next.push({ name, url, color });
    else next[draftIndex] = { ...next[draftIndex], name, url };
    if (!persistShortcuts(next)) return;
    closeDraft();
  }, [draft, draftIndex, shortcuts, persistShortcuts, closeDraft]);

  const moveShortcut = useCallback(
    (i: number, delta: number) => {
      const j = i + delta;
      if (j < 0 || j >= shortcuts.length) return;
      const next = [...shortcuts];
      const tmp = next[i];
      next[i] = next[j];
      next[j] = tmp;
      persistShortcuts(next);
    },
    [shortcuts, persistShortcuts],
  );

  const removeShortcut = useCallback(
    (i: number) => {
      // 正在改这一条就把表单收起来，否则保存会写到一个已经不存在的位置
      if (draftIndex === i) closeDraft();
      else if (draftIndex !== null && draftIndex > i) setDraftIndex(draftIndex - 1);
      persistShortcuts(shortcuts.filter((_, k) => k !== i));
    },
    [shortcuts, draftIndex, persistShortcuts, closeDraft],
  );

  const resetShortcuts = useCallback(() => {
    persistShortcuts(DEFAULT_SHORTCUTS.map((s) => ({ ...s })));
    closeDraft();
  }, [persistShortcuts, closeDraft]);

  const toggleEditing = useCallback(() => {
    // 从编辑模式退出时把没保存的草稿丢掉：留着一个半填的表单比空表单更让人困惑
    setEditing((v) => {
      if (v) closeDraft();
      return !v;
    });
  }, [closeDraft]);

  return (
    <div style={{ padding: 'var(--ds-space-2)' }}>
      <SideSection
        title="常用网站"
        objectName={editing ? '编辑中' : shortcuts.length ? String(shortcuts.length) : null}
        collapsed={!shortcutsOpen}
        onToggle={() => setShortcutsOpen((v) => !v)}
        actions={
          <button
            type="button"
            className="ds-side-head-btn"
            aria-pressed={editing}
            aria-label={editing ? '完成常用网站编辑' : '编辑常用网站'}
            title={editing ? '完成' : '编辑常用网站'}
            onClick={toggleEditing}
          >
            <Icon name={editing ? 'check' : 'edit'} size={13} />
          </button>
        }
      >
        {editing ? (
          <>
            <div style={{ display: 'flex', flexDirection: 'column' }}>
              {shortcuts.map((s, i) => (
                <div key={s.url} className="ds-shortcut-row" title={s.url}>
                  <div className="ds-shortcut-row-main">
                    <span
                      className="ds-browser-tile-ico"
                      style={{ background: s.color, width: 18, height: 18, fontSize: 10, flex: 'none' }}
                    >
                      {shortcutGlyph(s.name)}
                    </span>
                    <span className="ds-shortcut-row-text">
                      <span className="ds-side-row-title">{s.name}</span>
                      <span className="ds-side-row-meta">
                        {(() => {
                          try {
                            return new URL(s.url).host;
                          } catch {
                            return s.url;
                          }
                        })()}
                      </span>
                    </span>
                  </div>
                  <span className="ds-side-row-btns">
                    <button
                      type="button"
                      className="ds-side-row-btn"
                      disabled={i === 0}
                      aria-label={`上移 ${s.name}`}
                      title="上移"
                      onClick={() => moveShortcut(i, -1)}
                    >
                      <Icon name="arrow-up" size={12} />
                    </button>
                    <button
                      type="button"
                      className="ds-side-row-btn"
                      disabled={i === shortcuts.length - 1}
                      aria-label={`下移 ${s.name}`}
                      title="下移"
                      onClick={() => moveShortcut(i, 1)}
                    >
                      <Icon name="arrow-down" size={12} />
                    </button>
                    <button
                      type="button"
                      className="ds-side-row-btn"
                      aria-label={`编辑 ${s.name}`}
                      title="编辑"
                      onClick={() => startEdit(i)}
                    >
                      <Icon name="edit" size={12} />
                    </button>
                    <button
                      type="button"
                      className="ds-side-row-btn ds-side-row-btn-danger"
                      aria-label={`删除 ${s.name}`}
                      title="删除"
                      onClick={() => removeShortcut(i)}
                    >
                      <Icon name="trash" size={12} />
                    </button>
                  </span>
                </div>
              ))}
            </div>

            {draft && (
              <div className="ds-shortcut-form">
                <input
                  value={draft.name}
                  maxLength={24}
                  placeholder="名称，例如 百度"
                  aria-label="网站名称"
                  onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                />
                <input
                  value={draft.url}
                  placeholder="网址，例如 www.example.com"
                  aria-label="网站地址"
                  onChange={(e) => setDraft({ ...draft, url: e.target.value })}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') submitDraft();
                  }}
                />
                {formError && <div className="ds-shortcut-err">{formError}</div>}
                <div className="ds-shortcut-form-row">
                  <button type="button" className="ds-shortcut-form-btn" onClick={closeDraft}>
                    取消
                  </button>
                  <button
                    type="button"
                    className="ds-shortcut-form-btn ds-shortcut-form-btn-primary"
                    onClick={submitDraft}
                  >
                    保存
                  </button>
                </div>
              </div>
            )}

            {!draft && formError && <div className="ds-shortcut-err">{formError}</div>}

            <button type="button" className="ds-side-action" onClick={startAdd}>
              <Icon name="plus" size={12} /> 添加网站
            </button>
            <button type="button" className="ds-side-action" onClick={resetShortcuts}>
              <Icon name="refresh" size={12} /> 恢复默认（{DEFAULT_SHORTCUTS.length} 个）
            </button>
          </>
        ) : (
          <div className="ds-browser-tiles">
            {shortcuts.length === 0 ? (
              <div className="ds-side-empty" style={{ gridColumn: '1 / -1' }}>
                常用网站已清空。点右上角铅笔重新添加。
              </div>
            ) : (
              shortcuts.map((s) => (
                <button
                  key={s.url}
                  type="button"
                  className="ds-browser-tile"
                  onClick={() => open(s.url)}
                  title={s.url}
                  disabled={!sessionId}
                >
                  <span className="ds-browser-tile-ico" style={{ background: s.color }}>
                    {shortcutGlyph(s.name)}
                  </span>
                  <span className="ds-browser-tile-name">{s.name}</span>
                </button>
              ))
            )}
          </div>
        )}
      </SideSection>

      <SideSection
        title="书签"
        objectName={bookmarks.length ? String(bookmarks.length) : null}
        collapsed={!bookmarksOpen}
        onToggle={() => setBookmarksOpen((v) => !v)}
      >
        {bookmarks.length === 0 ? (
          <div className="ds-side-empty">
            还没有书签。在地址栏右侧点星标即可收藏当前网页。
          </div>
        ) : (
          bookmarks.map((bm) => (
            <div
              key={bm.url}
              className="ds-side-row-wrap"
              role="button"
              tabIndex={0}
              title={bm.title ? `${bm.title}\n${bm.url}` : bm.url}
              onClick={() => open(bm.url)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') open(bm.url);
              }}
            >
              <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
                <span className="ds-side-row-title">
                  <Icon name="globe" size={13} /> {bm.title || bm.url.replace(/^https?:\/\//, '')}
                </span>
                {bm.title ? (
                  <span className="ds-side-row-meta" style={{ paddingLeft: 18 }}>
                    {bm.url.replace(/^https?:\/\//, '')}
                  </span>
                ) : null}
              </div>
              <button
                type="button"
                className="ds-side-row-delete"
                aria-label={`删除书签 ${bm.title || bm.url}`}
                title="删除"
                onClick={(e) => {
                  e.stopPropagation();
                  removeBookmark(bm.url);
                }}
              >
                <Icon name="close" size={12} />
              </button>
            </div>
          ))
        )}
      </SideSection>

      <SideSection
        title="浏览历史"
        objectName={history.length ? String(history.length) : null}
        collapsed={!historyOpen}
        onToggle={() => setHistoryOpen((v) => !v)}
        actions={
          history.length > 0 ? (
            <button
              type="button"
              className="ds-side-head-btn"
              aria-label="清空历史记录"
              title="清空历史记录"
              onClick={clearHistory}
            >
              <Icon name="trash" size={13} />
            </button>
          ) : null
        }
      >
        {history.length === 0 ? (
          <div className="ds-side-empty">暂无浏览历史</div>
        ) : (
          history.map((h) => (
            <div
              key={h.id}
              className="ds-side-row-wrap"
              role="button"
              tabIndex={0}
              title={`${h.title || h.url}\n${new Date(h.visitedAt).toLocaleString()}`}
              onClick={() => open(h.url)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') open(h.url);
              }}
            >
              <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
                <span className="ds-side-row-title">
                  <Icon name="clock" size={13} /> {h.title || h.url.replace(/^https?:\/\//, '')}
                </span>
                <span className="ds-side-row-meta" style={{ paddingLeft: 18 }}>
                  {h.url.replace(/^https?:\/\//, '')}
                </span>
              </div>
              <button
                type="button"
                className="ds-side-row-delete"
                aria-label={`删除记录 ${h.title || h.url}`}
                title="删除"
                onClick={(e) => {
                  e.stopPropagation();
                  removeHistoryItem(h.id);
                }}
              >
                <Icon name="close" size={12} />
              </button>
            </div>
          ))
        )}
      </SideSection>
    </div>
  );
}
