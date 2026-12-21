import React, { useCallback, useState } from 'react';
import { App } from 'antd';
import client from '../../api/client';
import { setCachedChapterContent } from '../../stores/useNovelStore';
import {
  AI_UNDO_ACTION,
  AI_UNDO_COLLAPSE,
  AI_UNDO_CONFIRM_CANCEL,
  AI_UNDO_CONFIRM_OK,
  AI_UNDO_CONFIRM_TITLE,
  AI_UNDO_CONFLICT_OK,
  AI_UNDO_CONFLICT_TITLE,
  AI_UNDO_DONE,
  AI_UNDO_EXPAND,
  AI_UNDO_FAILED,
  aiUndoBarLabel,
  aiUndoKeepRecentHint,
  aiUndoSuccess,
} from '../../design-system/copy/plainCopy';

/**
 * AI 改动一键撤销（40簇线A）——写确认链的后悔药，唯一入口在统一 AI 面板
 * 工单区（AIWriteApprovalHost 输入区上方），不在编辑器另开一份。
 *
 * 数据真源是后端写前快照（agent_write_snapshot，落库）：刷新/重启后记录还在，
 * 这里只拉最近 N 条展示。撤回走 POST /agent/undo/{snapshot_id}：
 *   · 撤前二次确认（说清撤哪条、恢复成什么）；
 *   · 目标在 AI 改后又被改过 ⇒ 后端返回 needs_confirm，一个字节不改，
 *     这里明示冲突、用户再确认才带 confirm_overwrite 重试，绝不静默覆盖；
 *   · 已撤回的条目留在列表里标「已撤回」、按钮禁用，防重复撤；
 *   · 撤后明示结果，并把恢复内容同步回编辑器（正文走既有
 *     agent-action-executed 回填 + 清章节缓存防旧版复活；大纲广播
 *     novel-entities-changed 让资料树/大纲面板重拉）。
 */
export interface AIUndoItem {
  snapshot_id: string;
  tool: string;
  tool_label?: string;
  row_id: string;
  novel_id?: string;
  target: string;
  digest: string;
  restore_summary: string;
  status: string;
  created_at: string;
  undoable: boolean;
}

export interface AIUndoChangesProps {
  items: AIUndoItem[];
  keepRecent?: number;
  /** 撤回成功/失败后让宿主重拉列表（状态以服务端为准，不本地猜） */
  onRefresh: () => void;
}

/** created_at 是服务端本地时间 ISO（秒级）；解析不了就不显示，绝不编时间 */
export function undoItemTimeLabel(createdAt: string): string {
  const ts = Date.parse(createdAt);
  if (!Number.isFinite(ts)) return '';
  const d = new Date(ts);
  const pad = (n: number) => String(n).padStart(2, '0');
  return pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + ' ' + pad(d.getHours()) + ':' + pad(d.getMinutes());
}

export const AIUndoChanges: React.FC<AIUndoChangesProps> = ({ items, keepRecent = 5, onRefresh }) => {
  const { message: antdMessage, modal } = App.useApp();
  const [open, setOpen] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);

  const undoableCount = items.filter((item) => item.undoable).length;

  const syncEditorAfterUndo = useCallback((item: AIUndoItem, data: any) => {
    if (typeof window === 'undefined') return;
    const novelId = String(data?.novel_id || item.novel_id || '');
    if (item.tool === 'save_chapter_content') {
      // 清章节正文缓存：不清的话切章回来会把 AI 版从缓存复活进编辑器，
      // 下一次保存就把已撤回的内容又写回去。
      if (novelId && item.row_id) setCachedChapterContent(novelId, String(item.row_id), '');
      window.dispatchEvent(new CustomEvent('agent-action-executed', {
        detail: {
          tool: 'save_chapter_content',
          arguments: {
            chapter_id: item.row_id,
            content: typeof data?.restored_content === 'string' ? data.restored_content : '',
          },
          undo: true,
        },
      }));
    } else if (item.tool === 'outline.update') {
      window.dispatchEvent(new CustomEvent('novel-entities-changed', {
        detail: { novelId },
      }));
    }
  }, []);

  const postUndo = useCallback(async (item: AIUndoItem, confirmOverwrite: boolean): Promise<any> => {
    const resp: any = await client.post(
      '/agent/undo/' + encodeURIComponent(item.snapshot_id),
      { profile: 'lzh-assistant', confirm_overwrite: confirmOverwrite },
    );
    return resp?.data?.data !== undefined || resp?.data?.success !== undefined ? resp.data : resp;
  }, []);

  const runUndo = useCallback(async (item: AIUndoItem, confirmOverwrite: boolean) => {
    setBusyId(item.snapshot_id);
    try {
      const body = await postUndo(item, confirmOverwrite);
      const data = body?.data ?? {};
      if (body?.success) {
        antdMessage.success(aiUndoSuccess(item.target, data.restore_summary || item.restore_summary));
        syncEditorAfterUndo(item, data);
        onRefresh();
        return;
      }
      if (data?.needs_confirm && !confirmOverwrite) {
        // 冲突态：AI 改后又被改过（可能是你自己改的）。明示 + 再确认，取消则零改动。
        modal.confirm({
          title: AI_UNDO_CONFLICT_TITLE,
          content: (body?.message || '') + '（' + (data.restore_summary || item.restore_summary) + '）',
          okText: AI_UNDO_CONFLICT_OK,
          cancelText: AI_UNDO_CONFIRM_CANCEL,
          okButtonProps: { danger: true },
          onOk: () => runUndo(item, true),
        });
        return;
      }
      antdMessage.warning(body?.message || AI_UNDO_FAILED);
      onRefresh();
    } catch (err) {
      console.error('[AIUndoChanges] 撤回失败:', err);
      antdMessage.error(AI_UNDO_FAILED);
    } finally {
      setBusyId(null);
    }
  }, [antdMessage, modal, onRefresh, postUndo, syncEditorAfterUndo]);

  const confirmUndo = useCallback((item: AIUndoItem) => {
    modal.confirm({
      title: AI_UNDO_CONFIRM_TITLE,
      content: item.digest + '。撤回后' + item.restore_summary + '。',
      okText: AI_UNDO_CONFIRM_OK,
      cancelText: AI_UNDO_CONFIRM_CANCEL,
      onOk: () => runUndo(item, false),
    });
  }, [modal, runUndo]);

  if (items.length === 0) return null;

  return (
    <div
      data-testid="ai-undo-changes"
      style={{
        border: '1px solid var(--ds-border-default)',
        borderRadius: 8,
        background: 'var(--ds-bg-surface)',
        color: 'var(--ds-text-primary)',
        minWidth: 0,
      }}
    >
      <button
        type="button"
        data-testid="ai-undo-toggle"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
        style={{
          width: '100%',
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          padding: '5px 9px',
          border: 'none',
          background: 'transparent',
          color: 'var(--ds-text-primary)',
          fontSize: 11.5,
          textAlign: 'left',
          cursor: 'pointer',
        }}
      >
        <span style={{ flex: '1 1 auto', minWidth: 0 }}>
          {aiUndoBarLabel(items.length, undoableCount)}
        </span>
        <span style={{ flex: '0 0 auto', color: 'var(--ds-text-secondary)' }}>
          {open ? AI_UNDO_COLLAPSE : AI_UNDO_EXPAND}
        </span>
      </button>
      {open && (
        <div data-testid="ai-undo-list" style={{ padding: '0 9px 7px', display: 'flex', flexDirection: 'column', gap: 6 }}>
          {items.map((item) => {
            const time = undoItemTimeLabel(item.created_at);
            const busy = busyId === item.snapshot_id;
            return (
              <div
                key={item.snapshot_id}
                data-testid="ai-undo-item"
                data-snapshot-id={item.snapshot_id}
                style={{
                  display: 'flex',
                  alignItems: 'flex-start',
                  gap: 8,
                  paddingTop: 6,
                  borderTop: '1px solid var(--ds-border-default)',
                  minWidth: 0,
                }}
              >
                <div style={{ flex: '1 1 auto', minWidth: 0, fontSize: 11.5, lineHeight: 1.55 }}>
                  <div style={{ overflowWrap: 'anywhere' }}>
                    {(item.tool_label || '修改内容') + '：' + (item.target || item.digest)}
                    {time ? <span style={{ color: 'var(--ds-text-tertiary)' }}>{' · ' + time}</span> : null}
                  </div>
                  <div style={{ color: 'var(--ds-text-secondary)', overflowWrap: 'anywhere' }}>
                    {item.restore_summary}
                  </div>
                </div>
                <button
                  type="button"
                  data-testid="ai-undo-action"
                  disabled={!item.undoable || busy}
                  onClick={() => confirmUndo(item)}
                  style={{
                    flex: '0 0 auto',
                    height: 24,
                    padding: '0 10px',
                    borderRadius: 6,
                    fontSize: 11.5,
                    border: '1px solid var(--ds-border-default)',
                    background: 'transparent',
                    color: item.undoable ? 'var(--ds-text-primary)' : 'var(--ds-text-tertiary)',
                    cursor: item.undoable && !busy ? 'pointer' : 'not-allowed',
                    opacity: busy ? 0.6 : 1,
                  }}
                >
                  {item.undoable ? AI_UNDO_ACTION : AI_UNDO_DONE}
                </button>
              </div>
            );
          })}
          <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
            {aiUndoKeepRecentHint(keepRecent)}
          </div>
        </div>
      )}
    </div>
  );
};

export default AIUndoChanges;
