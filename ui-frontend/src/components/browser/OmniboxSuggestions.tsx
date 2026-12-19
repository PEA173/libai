/**
 * OmniboxSuggestions.tsx — 对标 Chrome / Edge 地址栏自动联想与智能搜索下拉面板
 *
 * 当用户在地址栏聚焦或输入时展开：
 * 1. 搜索引擎直达建议（必应 / 百度 / 谷歌）
 * 2. 匹配历史记录（按标题与网址实时模糊搜索）
 * 3. 匹配收藏书签（带星标高亮展示）
 * 4. 键盘上下键选择与回车确认
 */

import { useEffect, useLayoutEffect, useState, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import { DS_Z } from '@/design-system/tokens/layers';
import {
  SearchOutlined,
  GlobalOutlined,
  StarFilled,
  HistoryOutlined,
} from '@ant-design/icons';
import {
  readBookmarks,
  readHistory,
} from './browserEvents';

export interface OmniboxSuggestionsProps {
  open: boolean;
  query: string;
  onSelect: (url: string) => void;
  onClose: () => void;
  /**
   * 地址栏容器。给了就把下拉传送到 body、按它的矩形 fixed 定位：
   * 工具栏挂在面包屑行里，祖先的 overflow/层叠上下文会把 absolute 下拉裁掉或
   * 压到 webview 保活层（z=fab）下面——此前只能靠「打开联想时藏掉整个 guest」
   * 让下拉露出来，代价是点地址栏整页空白。传送到 body + panel 档后下拉浮在
   * 页面上方，guest 不用藏。没给则退回原来的 absolute 定位。
   */
  anchorRef?: RefObject<HTMLElement | null>;
}

interface SuggestionItem {
  id: string;
  type: 'search' | 'url' | 'bookmark' | 'history';
  title: string;
  subTitle?: string;
  targetUrl: string;
}

export default function OmniboxSuggestions({
  open,
  query,
  onSelect,
  onClose,
  anchorRef,
}: OmniboxSuggestionsProps) {
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [anchorRect, setAnchorRect] = useState<{ left: number; top: number; width: number } | null>(
    null,
  );

  // 打开期间跟随地址栏矩形（窗口缩放 / 布局变化时下拉不脱锚）
  useLayoutEffect(() => {
    if (!open || !anchorRef) {
      setAnchorRect(null);
      return;
    }
    const measure = () => {
      const el = anchorRef.current;
      if (!el || typeof el.getBoundingClientRect !== 'function') return;
      const r = el.getBoundingClientRect();
      setAnchorRect({ left: r.left, top: r.bottom + 4, width: r.width });
    };
    measure();
    window.addEventListener('resize', measure);
    document.addEventListener('scroll', measure, true);
    return () => {
      window.removeEventListener('resize', measure);
      document.removeEventListener('scroll', measure, true);
    };
  }, [open, anchorRef]);

  const raw = query.trim();
  const q = raw.toLowerCase();

  // 构造联想项
  const suggestions: SuggestionItem[] = [];

  if (raw) {
    // 1. 搜索项
    suggestions.push({
      id: 'search-bing',
      type: 'search',
      title: `在必应搜索：${raw}`,
      subTitle: '必应搜索引擎',
      targetUrl: `https://www.bing.com/search?q=${encodeURIComponent(raw)}`,
    });

    suggestions.push({
      id: 'search-baidu',
      type: 'search',
      title: `在百度搜索：${raw}`,
      subTitle: '百度搜索引擎',
      targetUrl: `https://www.baidu.com/s?wd=${encodeURIComponent(raw)}`,
    });

    // 2. 如果类似网址，提供直接访问
    if (raw.includes('.') && !raw.includes(' ') && !raw.startsWith('http')) {
      suggestions.push({
        id: 'direct-url',
        type: 'url',
        title: `访问：https://${raw}`,
        subTitle: '直接导航至网页',
        targetUrl: `https://${raw}`,
      });
    }

    // 3. 匹配书签
    const bookmarks = readBookmarks();
    const matchedBookmarks = bookmarks
      .filter((b) => b.title.toLowerCase().includes(q) || b.url.toLowerCase().includes(q))
      .slice(0, 3);
    for (const bm of matchedBookmarks) {
      suggestions.push({
        id: `bm-${bm.url}`,
        type: 'bookmark',
        title: bm.title || bm.url,
        subTitle: bm.url,
        targetUrl: bm.url,
      });
    }

    // 4. 匹配历史记录
    const history = readHistory();
    const matchedHistory = history
      .filter((h) => h.title.toLowerCase().includes(q) || h.url.toLowerCase().includes(q))
      .slice(0, 4);
    for (const h of matchedHistory) {
      suggestions.push({
        id: `h-${h.id}`,
        type: 'history',
        title: h.title || h.url,
        subTitle: h.url,
        targetUrl: h.url,
      });
    }
  } else {
    // 空输入时，展示最近的几个历史或书签
    const history = readHistory().slice(0, 5);
    for (const h of history) {
      suggestions.push({
        id: `h-${h.id}`,
        type: 'history',
        title: h.title || h.url,
        subTitle: h.url,
        targetUrl: h.url,
      });
    }
  }

  useEffect(() => {
    setSelectedIndex(0);
  }, [query]);

  useEffect(() => {
    if (!open) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        setSelectedIndex((prev) => (prev + 1) % Math.max(1, suggestions.length));
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setSelectedIndex((prev) => (prev - 1 + suggestions.length) % Math.max(1, suggestions.length));
      } else if (e.key === 'Escape') {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [open, suggestions.length, onClose]);

  if (!open || suggestions.length === 0) return null;

  const panel = (
    <div
      data-testid="browser-omnibox-suggestions"
      style={{
        ...(anchorRect
          ? {
              position: 'fixed' as const,
              top: anchorRect.top,
              left: anchorRect.left,
              width: anchorRect.width,
            }
          : {
              position: 'absolute' as const,
              top: 'calc(100% + 4px)',
              left: 0,
              right: 0,
            }),
        zIndex: DS_Z.panel,
        background: 'var(--ds-surface)',
        borderRadius: 8,
        boxShadow: 'var(--ds-shadow-dropdown)',
        border: '1px solid var(--ds-border)',
        overflow: 'hidden',
        padding: '4px 0',
      }}
      onMouseDown={(e) => {
        // 防止 input blur 导致下拉框提前关闭
        e.preventDefault();
      }}
    >
      {suggestions.map((item, idx) => {
        const isSelected = idx === selectedIndex;
        let icon = <SearchOutlined style={{ color: 'var(--ds-text-tertiary)' }} />;
        if (item.type === 'bookmark') {
          icon = <StarFilled style={{ color: 'var(--ds-warning)' }} />;
        } else if (item.type === 'history') {
          icon = <HistoryOutlined style={{ color: 'var(--ds-text-tertiary)' }} />;
        } else if (item.type === 'url') {
          icon = <GlobalOutlined style={{ color: 'var(--ds-primary)' }} />;
        }

        return (
          <div
            key={item.id}
            onClick={() => {
              onSelect(item.targetUrl);
              onClose();
            }}
            onMouseEnter={() => setSelectedIndex(idx)}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 10,
              padding: '7px 14px',
              cursor: 'pointer',
              background: isSelected ? 'var(--ds-hover-bg)' : 'transparent',
              transition: 'background 0.12s',
            }}
          >
            <div style={{ flex: 'none', display: 'flex', alignItems: 'center', fontSize: 13 }}>
              {icon}
            </div>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div
                style={{
                  fontSize: 12,
                  fontWeight: item.type === 'search' ? 500 : 400,
                  color: isSelected ? 'var(--ds-primary)' : 'var(--ds-text-primary)',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  whiteSpace: 'nowrap',
                }}
              >
                {item.title}
              </div>
              {item.subTitle && item.subTitle !== item.title && (
                <div
                  style={{
                    fontSize: 11,
                    color: 'var(--ds-text-tertiary)',
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                >
                  {item.subTitle}
                </div>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );

  // 有锚点矩形时传送到 body：脱离工具栏祖先的裁剪与层叠上下文，
  // 以 panel 档（> webview 保活层的 fab 档）浮在页面上方。
  if (anchorRect && typeof document !== 'undefined' && document.body) {
    return createPortal(panel, document.body);
  }
  return panel;
}
