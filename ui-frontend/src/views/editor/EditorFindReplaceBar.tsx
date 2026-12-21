/**
 * EditorFindReplaceBar.tsx — 编辑器专属浮动查找与替换栏 (Ctrl+F)
 *
 * 专为 ProseMirror / TipTap 设计：
 * 1. Ctrl+F 唤起，Esc 关闭；
 * 2. 关键词匹配计数（例如：2 / 15）；
 * 3. 上一个 / 下一个精准跳转并滚动视口；
 * 4. 替换当前 / 全部替换（事务级无损替换并保留撤销栈）。
 */

import { memo, useState, useEffect, useRef, useCallback } from 'react';
import { Button, Input, Tooltip, message, Space, Segmented, Modal } from 'antd';
import {
  SearchOutlined,
  ArrowUpOutlined,
  ArrowDownOutlined,
  CloseOutlined,
  SwapOutlined,
} from '@ant-design/icons';
import type { Editor } from '@tiptap/react';
import { DS_Z } from '@/design-system/tokens/layers';
import client from '@/api/client';

export interface EditorFindReplaceBarProps {
  open: boolean;
  editor: Editor | null;
  novelId?: string;
  onClose: () => void;
  onChanged?: () => void;
  onBookReplaced?: () => void;
  /** P1-3：每次 Ctrl+F 递增——栏已开着时也要把焦点抢回查找输入框 */
  focusSignal?: number;
  /** P1-3：每次 Ctrl+H 递增——展开替换行并聚焦替换输入框（栏已开着同样生效） */
  replaceSignal?: number;
}

interface MatchPosition {
  from: number;
  to: number;
}

function EditorFindReplaceBar({
  open,
  editor,
  novelId,
  onClose,
  onChanged,
  onBookReplaced,
  focusSignal = 0,
  replaceSignal = 0,
}: EditorFindReplaceBarProps) {
  const [query, setQuery] = useState('');
  const [replaceText, setReplaceText] = useState('');
  const [showReplace, setShowReplace] = useState(false);
  const [scope, setScope] = useState<'chapter' | 'book'>('chapter');
  const [matches, setMatches] = useState<MatchPosition[]>([]);
  const [currentIndex, setCurrentIndex] = useState(-1);
  const [bookMatchSummary, setBookMatchSummary] = useState<{ chapters: number; total: number } | null>(null);
  const [bookBusy, setBookBusy] = useState(false);
  const [bookScanFailed, setBookScanFailed] = useState(false);
  const bookScanSeqRef = useRef(0);

  /* 查找栏开着时抑制选区 AI 浮层：跳转匹配会程序化选中正文，
     不抑制就会弹改写浮层挡字（实测截图）。关栏自动恢复。 */
  useEffect(() => {
    if (!open) return;
    (window as any).__libaiFindReplaceOpen = true;
    return () => {
      (window as any).__libaiFindReplaceOpen = false;
    };
  }, [open]);

  const queryInputRef = useRef<any>(null);
  const replaceInputRef = useRef<any>(null);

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

  /* 正文被改动后匹配位置会过期：旧实现只在 query 变化时扫描，
     开着查找栏改正文再点替换，会按旧位置换错地方。现在监听文档
     更新重扫（不跳转、不抢焦点），当前序号钳制在新结果内。 */
  useEffect(() => {
    if (!open || !editor) return;
    const onUpdate = () => {
      if (!query.trim()) return;
      const found = scanMatches(query);
      setMatches(found);
      setCurrentIndex((prev) =>
        found.length === 0 ? -1 : Math.min(Math.max(prev, 0), found.length - 1),
      );
    };
    editor.on('update', onUpdate);
    return () => {
      editor.off('update', onUpdate);
    };
  }, [open, editor, query, scanMatches]);

  /** 替换前核对该位置现在还是查找词，防过期位置换错字 */
  const matchStillValid = (m: MatchPosition): boolean => {
    if (!editor) return false;
    try {
      return editor.state.doc.textBetween(m.from, m.to) === query;
    } catch {
      return false;
    }
  };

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
    if (!matchStillValid(curr)) {
      setMatches(scanMatches(query));
      message.warning('正文已变化，匹配位置已刷新，请再点一次替换');
      return;
    }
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
    if (!matches.every(matchStillValid)) {
      setMatches(scanMatches(query));
      message.warning('正文已变化，匹配位置已刷新，请再点一次全部替换');
      return;
    }
    const count = matches.length;
    // 从后往前替换，保证前面的 offset 不发生漂移
    const reversed = [...matches].reverse();
    const { tr } = editor.state;
    reversed.forEach((m) => {
      tr.insertText(replaceText, m.from, m.to);
    });
    editor.view.dispatch(tr);
    onChanged?.();
    // 按钮随匹配清零变灰、焦点会丢到 body，Ctrl+Z 就到不了正文；
    // 焦点还给正文，提示的「按 Ctrl+Z 撤销」才真能用。
    editor.commands.focus();
    setMatches([]);
    setCurrentIndex(-1);
    message.success(`已全部替换 ${count} 处（按 Ctrl+Z 可一键撤销）`);
  };

  /* P1-3 打开/再次 Ctrl+F 自动聚焦查找框。旧实现只在 open 变 true 时
     50ms 后 focus 一次：正文编辑器在同一帧把焦点抢回去时打字进不了框
     （视觉路实测须先点一下）。现在 rAF + 80ms 双段聚焦并校验落点，
     focusSignal 让「栏已开着再按 Ctrl+F」也能抢回焦点。 */
  useEffect(() => {
    if (!open) return;
    const focusQuery = () => {
      queryInputRef.current?.focus();
      queryInputRef.current?.select();
    };
    const raf = requestAnimationFrame(focusQuery);
    const timer = window.setTimeout(() => {
      const active = document.activeElement;
      const input = queryInputRef.current?.input as HTMLElement | undefined;
      if (input && active !== input) focusQuery();
    }, 80);
    return () => {
      cancelAnimationFrame(raf);
      window.clearTimeout(timer);
    };
  }, [open, focusSignal]);

  /* P1-3 Ctrl+H 直达替换：展开替换行并聚焦替换框（信号驱动，栏已开也生效） */
  useEffect(() => {
    if (!open || replaceSignal === 0) return;
    setShowReplace(true);
    const raf = requestAnimationFrame(() => replaceInputRef.current?.focus());
    const timer = window.setTimeout(() => replaceInputRef.current?.focus(), 80);
    return () => {
      cancelAnimationFrame(raf);
      window.clearTimeout(timer);
    };
  }, [open, replaceSignal]);

  /* Esc 关闭已收编进快捷键注册表（editor.esc 分层派发，见 ChapterEditor），
     本组件不再自挂 keydown，避免与浮层/专注/助手面板的 Esc 双触发。 */

  // 全书搜词预览（防抖 300ms）；Hooks 必须在提前返回之前，开关时数量不变
  useEffect(() => {
    if (!open || scope !== 'book' || !novelId || !query.trim()) {
      setBookMatchSummary(null);
      return;
    }
    const seq = ++bookScanSeqRef.current;
    setBookScanFailed(false);
    const timer = window.setTimeout(() => {
      void client
        .post(`/novel/${encodeURIComponent(novelId)}/replace-all`, {
          find_text: query,
          replace_text: '',
          dry_run: true,
        })
        .then((res: any) => {
          if (bookScanSeqRef.current !== seq) return; // 旧请求不覆盖新词结果
          const d = res?.data ?? res;
          setBookMatchSummary({
            chapters: Array.isArray(d?.matched_chapters) ? d.matched_chapters.length : 0,
            total: Number(d?.total_matches || 0),
          });
        })
        .catch((err) => {
          if (bookScanSeqRef.current !== seq) return;
          console.warn('[FindReplaceBar] 全书搜词失败:', err);
          setBookMatchSummary(null);
          setBookScanFailed(true);
        });
    }, 300);
    return () => window.clearTimeout(timer);
  }, [open, scope, novelId, query]);

  if (!open) return null;

  const doBookReplaceAll = async () => {
    if (!novelId || !query.trim() || bookBusy) return;
    setBookBusy(true);
    try {
      const res: any = await client.post(`/novel/${encodeURIComponent(novelId)}/replace-all`, {
        find_text: query,
        replace_text: replaceText,
        dry_run: false,
      });
      const d = res?.data ?? res;
      const replaced = Number(d?.replaced_chapters || 0);
      const total = Number(d?.total_matches || 0);
      const snaps = Number(d?.snapshot_count || 0);
      if (total > 0) {
        message.success(`全书替换完成：共替换 ${replaced} 章 ${total} 处（已自动保存 ${snaps} 份改前快照）`);
        setBookMatchSummary({ chapters: 0, total: 0 });
        onBookReplaced?.();
      } else {
        message.info('全书未找到匹配内容');
      }
    } catch (err) {
      console.error('[FindReplaceBar] 全书批量替换失败:', err);
      message.error('全书替换失败，请稍后再试');
    } finally {
      setBookBusy(false);
    }
  };

  /* 全书替换不可 Ctrl+Z 撤销（靠改前快照回滚），执行前必须确认范围；
     替换词为空等于删掉全书所有命中，必须明说。 */
  const handleBookReplaceAll = () => {
    if (!bookMatchSummary || bookMatchSummary.total === 0) return;
    Modal.confirm({
      title: '确认全书替换？',
      content: replaceText
        ? `将把全书 ${bookMatchSummary.chapters} 章共 ${bookMatchSummary.total} 处「${query}」替换为「${replaceText}」。每章改前自动存快照，可在版本记录里回滚。`
        : `替换词为空，将删掉全书 ${bookMatchSummary.chapters} 章共 ${bookMatchSummary.total} 处「${query}」。每章改前自动存快照，可在版本记录里回滚。`,
      okText: '确认替换',
      okButtonProps: { danger: !replaceText },
      cancelText: '取消',
      onOk: () => doBookReplaceAll(),
    });
  };

  return (
    <div
      role="search"
      aria-label="编辑器查找与替换"
      onKeyDown={(e) => {
        // 焦点在查找栏时 Ctrl+Z 默认撤销的是输入框文字，正文替换撤不回；
        // 明确转给正文撤销栈，提示文案才算数。
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') {
          e.preventDefault();
          if (e.shiftKey) editor?.chain().focus().redo().run();
          else editor?.chain().focus().undo().run();
        }
      }}
      style={{
        position: 'absolute',
        top: 10,
        right: 28,
        zIndex: DS_Z.sticky,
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
        {novelId && (
          <Segmented
            size="small"
            value={scope}
            onChange={(v) => setScope(v as 'chapter' | 'book')}
            options={[
              { value: 'chapter', label: '本章' },
              { value: 'book', label: '全书' },
            ]}
          />
        )}
        <Input
          ref={queryInputRef}
          size="small"
          placeholder={scope === 'book' ? '全书搜词...' : '查找正文...'}
          aria-label="查找正文"
          prefix={<SearchOutlined style={{ color: 'var(--ds-text-tertiary)', fontSize: 12 }} />}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onPressEnter={(e) => {
            if (scope === 'book') return;
            if (e.shiftKey) handlePrev();
            else handleNext();
          }}
          style={{ flex: 1, fontSize: 12 }}
        />

        {query.trim() && (
          <span style={{ fontSize: 11, color: 'var(--ds-text-secondary)', minWidth: 52, textAlign: 'center' }}>
            {scope === 'book'
              ? bookScanFailed
                ? '扫描失败'
                : bookMatchSummary
                  ? `${bookMatchSummary.chapters}章/${bookMatchSummary.total}处`
                  : '扫描中'
              : matches.length > 0
                ? `${currentIndex + 1}/${matches.length}`
                : '无匹配'}
          </span>
        )}

        <Tooltip title={scope === 'book' ? '全书模式只报总数，逐处跳转请切回本章' : '上一个 (Shift+Enter)'}>
          <Button
            size="small"
            type="text"
            icon={<ArrowUpOutlined />}
            aria-label="上一个匹配"
            onClick={handlePrev}
            disabled={scope === 'book' || matches.length === 0}
          />
        </Tooltip>

        <Tooltip title={scope === 'book' ? '全书模式只报总数，逐处跳转请切回本章' : '下一个 (Enter)'}>
          <Button
            size="small"
            type="text"
            icon={<ArrowDownOutlined />}
            aria-label="下一个匹配"
            onClick={handleNext}
            disabled={scope === 'book' || matches.length === 0}
          />
        </Tooltip>

        <Tooltip title={showReplace ? '隐藏替换' : '展开替换'}>
          <Button
            size="small"
            type={showReplace ? 'primary' : 'text'}
            icon={<SwapOutlined />}
            aria-label={showReplace ? '隐藏替换行' : '展开替换行'}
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
            ref={replaceInputRef}
            size="small"
            placeholder="替换为..."
            aria-label="替换为"
            value={replaceText}
            onChange={(e) => setReplaceText(e.target.value)}
            onPressEnter={handleReplaceOne}
            style={{ flex: 1, fontSize: 12 }}
          />

          <Space size={4}>
            {scope === 'chapter' ? (
              <>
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
              </>
            ) : (
              <Button
                size="small"
                type="primary"
                loading={bookBusy}
                disabled={!bookMatchSummary || bookMatchSummary.total === 0}
                onClick={handleBookReplaceAll}
                style={{ fontSize: 12, padding: '0 8px' }}
              >
                全书替换（先存快照）
              </Button>
            )}
          </Space>
        </div>
      )}
    </div>
  );
}

export default memo(EditorFindReplaceBar);
