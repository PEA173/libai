/**
 * EditorFindReplaceBar.tsx — 编辑器专属浮动查找与替换栏 (Ctrl+F)
 *
 * 专为 ProseMirror / TipTap 设计：
 * 1. Ctrl+F 唤起，Esc 关闭；
 * 2. 关键词匹配计数（例如：2 / 15）；
 * 3. 上一个 / 下一个精准跳转并滚动视口；
 * 4. 替换当前 / 全部替换（事务级无损替换并保留撤销栈）。
 */

import { useState, useEffect, useRef, useCallback } from 'react';
import { Button, Input, Tooltip, message, Space } from 'antd';
import {
  SearchOutlined,
  ArrowUpOutlined,
  ArrowDownOutlined,
  CloseOutlined,
  SwapOutlined,
} from '@ant-design/icons';
import type { Editor } from '@tiptap/react';
import { DS_Z } from '@/design-system/tokens/layers';

export interface EditorFindReplaceBarProps {
  open: boolean;
  editor: Editor | null;
  onClose: () => void;
  onChanged?: () => void;
}

interface MatchPosition {
  from: number;
  to: number;
}

export default function EditorFindReplaceBar({
  open,
  editor,
  onClose,
  onChanged,
}: EditorFindReplaceBarProps) {
  const [query, setQuery] = useState('');
  const [replaceText, setReplaceText] = useState('');
  const [showReplace, setShowReplace] = useState(false);
  const [matches, setMatches] = useState<MatchPosition[]>([]);
  const [currentIndex, setCurrentIndex] = useState(-1);

  const queryInputRef = useRef<any>(null);

  // 扫描全文匹配项
  const scanMatches = useCallback((searchQuery: string): MatchPosition[] => {
    if (!editor || !searchQuery.trim()) return [];
    const list: MatchPosition[] = [];
    const q = searchQuery;
    const qLen = q.length;

    editor.state.doc.descendants((node, pos) => {
      if (node.isText && node.text) {
        let start = 0;
        while (start < node.text.length) {
          const idx = node.text.indexOf(q, start);
          if (idx === -1) break;
          list.push({
            from: pos + idx,
            to: pos + idx + qLen,
          });
          start = idx + Math.max(1, qLen);
        }
      }
      return true;
    });

    return list;
  }, [editor]);

  // 当 query 或文档变化时重新扫描
  useEffect(() => {
    if (!open || !query.trim()) {
      setMatches([]);
      setCurrentIndex(-1);
      return;
    }
    const found = scanMatches(query);
    setMatches(found);
    if (found.length > 0) {
      setCurrentIndex(0);
      focusMatch(found[0]);
    } else {
      setCurrentIndex(-1);
    }
  }, [query, open, scanMatches]);

  const focusMatch = (m: MatchPosition) => {
    if (!editor) return;
    editor.commands.setTextSelection({ from: m.from, to: m.to });
    editor.commands.scrollIntoView();
  };

  const handleNext = () => {
    if (matches.length === 0) return;
    const nextIdx = (currentIndex + 1) % matches.length;
    setCurrentIndex(nextIdx);
    focusMatch(matches[nextIdx]);
  };

  const handlePrev = () => {
    if (matches.length === 0) return;
    const prevIdx = (currentIndex - 1 + matches.length) % matches.length;
    setCurrentIndex(prevIdx);
    focusMatch(matches[prevIdx]);
  };

  // 替换当前
  const handleReplaceOne = () => {
    if (!editor || matches.length === 0 || currentIndex < 0) return;
    const curr = matches[currentIndex];
    editor.chain().focus().insertContentAt({ from: curr.from, to: curr.to }, replaceText).run();
    onChanged?.();
    // 重新扫描并跳到下一个
    const newMatches = scanMatches(query);
    setMatches(newMatches);
    if (newMatches.length > 0) {
      const nextIdx = Math.min(currentIndex, newMatches.length - 1);
      setCurrentIndex(nextIdx);
      focusMatch(newMatches[nextIdx]);
    } else {
      setCurrentIndex(-1);
      message.info('已无更多匹配项');
    }
  };

  // 全部替换（单事务原子批量替换，避免拆散撤销历史，按一次 Ctrl+Z 即可全部回滚）
  const handleReplaceAll = () => {
    if (!editor || !query.trim() || matches.length === 0) return;
    const count = matches.length;
    // 从后往前替换，保证前面的 offset 不发生漂移
    const reversed = [...matches].reverse();
    const { tr } = editor.state;
    reversed.forEach((m) => {
      tr.insertText(replaceText, m.from, m.to);
    });
    editor.view.dispatch(tr);
    onChanged?.();
    setMatches([]);
    setCurrentIndex(-1);
    message.success(`已全部替换 ${count} 处（按 Ctrl+Z 可一键撤销）`);
  };

  // 打开时自动聚焦输入框
  useEffect(() => {
    if (open) {
      setTimeout(() => {
        queryInputRef.current?.focus();
        queryInputRef.current?.select();
      }, 50);
    }
  }, [open]);

  // Esc 键关闭
  useEffect(() => {
    if (!open) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown, true);
    return () => window.removeEventListener('keydown', handleKeyDown, true);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      role="search"
      aria-label="编辑器查找与替换"
      style={{
        position: 'absolute',
        top: 10,
        right: 28,
        zIndex: DS_Z.panel,
        display: 'flex',
        flexDirection: 'column',
        gap: 6,
        padding: '8px 12px',
        background: 'var(--ds-surface)',
        border: '1px solid var(--ds-border)',
        borderRadius: 8,
        boxShadow: 'var(--ds-shadow-lg)',
        backdropFilter: 'blur(10px)',
        minWidth: 320,
      }}
    >
      {/* 查找行 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        <Input
          ref={queryInputRef}
          size="small"
          placeholder="查找正文..."
          prefix={<SearchOutlined style={{ color: 'var(--ds-text-tertiary)', fontSize: 12 }} />}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onPressEnter={(e) => {
            if (e.shiftKey) handlePrev();
            else handleNext();
          }}
          style={{ flex: 1, fontSize: 12 }}
        />

        {query.trim() && (
          <span style={{ fontSize: 11, color: 'var(--ds-text-secondary)', minWidth: 44, textAlign: 'center' }}>
            {matches.length > 0 ? `${currentIndex + 1}/${matches.length}` : '无匹配'}
          </span>
        )}

        <Tooltip title="上一个 (Shift+Enter)">
          <Button
            size="small"
            type="text"
            icon={<ArrowUpOutlined />}
            onClick={handlePrev}
            disabled={matches.length === 0}
          />
        </Tooltip>

        <Tooltip title="下一个 (Enter)">
          <Button
            size="small"
            type="text"
            icon={<ArrowDownOutlined />}
            onClick={handleNext}
            disabled={matches.length === 0}
          />
        </Tooltip>

        <Tooltip title={showReplace ? '隐藏替换' : '展开替换'}>
          <Button
            size="small"
            type={showReplace ? 'primary' : 'text'}
            icon={<SwapOutlined />}
            onClick={() => setShowReplace(!showReplace)}
          />
        </Tooltip>

        <Button
          size="small"
          type="text"
          icon={<CloseOutlined style={{ fontSize: 10 }} />}
          onClick={onClose}
          aria-label="关闭查找栏"
        />
      </div>

      {/* 替换行 */}
      {showReplace && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, paddingTop: 4, borderTop: '1px dashed var(--ds-border)' }}>
          <Input
            size="small"
            placeholder="替换为..."
            value={replaceText}
            onChange={(e) => setReplaceText(e.target.value)}
            onPressEnter={handleReplaceOne}
            style={{ flex: 1, fontSize: 12 }}
          />

          <Space size={4}>
            <Button
              size="small"
              onClick={handleReplaceOne}
              disabled={matches.length === 0}
              style={{ fontSize: 12, padding: '0 8px' }}
            >
              替换
            </Button>
            <Button
              size="small"
              type="primary"
              onClick={handleReplaceAll}
              disabled={matches.length === 0}
              style={{ fontSize: 12, padding: '0 8px' }}
            >
              全部替换
            </Button>
          </Space>
        </div>
      )}
    </div>
  );
}
