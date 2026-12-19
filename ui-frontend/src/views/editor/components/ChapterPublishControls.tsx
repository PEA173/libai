/**
 * ChapterPublishControls.tsx —— 章节发布入口 + 「已发布」徽标 + 版本记录（T-261）
 *
 * 后端契约（已就绪）：
 *   GET  /novel/{id}/chapters/{cid}/versions        倒序，不含正文
 *   GET  /novel/{id}/chapters/{cid}/versions/{v}    含正文
 *   POST /novel/{id}/chapters/{cid}/publish         可带 version，省略 = 最新一版
 *   GET  /novel/{id}/chapters/{cid}                 带 published_at / published_version
 *
 * 三条纪律：
 *  1. 徽标只在**确实有已发布版本**时出现；未发布什么都不显示（不给灰的「未发布」）。
 *  2. 读不到版本记录 ≠ 没有版本记录 —— 两种状态两种文案，绝不塌成「还没有版本记录」。
 *  3. 失败只说一句中性人话，不回显端点名 / 版本号 / 内部错误码。
 *
 * 所有中文文案来自 design-system/copy/plainCopy.ts，本文件不写中文字面量。
 */
import { useCallback, useEffect, useState } from 'react';
import { Button, Popover, Tooltip } from 'antd';
import { CloudUploadOutlined, HistoryOutlined } from '@ant-design/icons';
import { novelApi } from '@/api/novel';
import type { ChapterVersionDetail, ChapterVersionSummary } from '@/api/novel';
import {
  PUBLISH_ENTRY,
  PUBLISH_ENTRY_HINT,
  PUBLISH_FAILED,
  VERSION_BACK_TO_LIST,
  VERSION_PREVIEW_FAILED,
  VERSION_PREVIEW_LOADING,
  VERSION_PUBLISH_ONE,
  VERSION_PUBLISHED_MARK,
  VERSION_ROW_LABEL,
  VERSIONS_EMPTY,
  VERSIONS_LOADING,
  VERSIONS_PANEL_TITLE,
  VERSIONS_RETRY,
  VERSIONS_UNREADABLE,
  publishedAtHint,
  publishedBadge,
  versionPreviewTitle,
  versionSourceLabel,
  versionWords,
} from '@/design-system/copy/plainCopy';

export interface ChapterPublishControlsProps {
  novelId?: string;
  chapterId?: string;
  chapterTitle?: string;
  chapterContent?: string;
  /** 发布成功后通知外层（外层可据此刷新章节数据） */
  onPublished?: (version: number) => void;
  /** 工具栏窄宽时的短标签（如「定稿」）；aria 与 tooltip 仍用全称 */
  entryLabel?: string;
}

/** 版本列表四态：未开始 / 读取中 / 拿到（可能是 0 条）/ 没读通 */
type ListState =
  | { kind: 'idle' }
  | { kind: 'loading' }
  | { kind: 'ready'; versions: ChapterVersionSummary[] }
  | { kind: 'unreadable' };

/** 单版预览四态 */
type PreviewState =
  | { kind: 'idle' }
  | { kind: 'loading'; version: number }
  | { kind: 'ready'; detail: ChapterVersionDetail }
  | { kind: 'unreadable'; version: number };

/** ISO（2026-11-02T09:05:11.123456）→ 2026-11-02 09:05；认不出来就原样给，绝不编时间 */
function formatStamp(raw: string): string {
  const text = String(raw || '').trim();
  if (!text) return '';
  const hit = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/.exec(text);
  return hit ? hit[1] + ' ' + hit[2] : text;
}

/** 版本正文可能是 HTML 片段，预览按纯文本展示（React 默认转义，不注入） */
function toPreviewText(raw: string): string {
  return String(raw || '')
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/(p|div|h[1-6]|li|tr)>/gi, '\n')
    .replace(/<[^>]+>/g, '')
    .replace(/&nbsp;/g, ' ')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

const mutedText = { fontSize: 12, color: 'var(--ds-text-secondary)' } as const;

export default function ChapterPublishControls({
  novelId,
  chapterId,
  onPublished,
  entryLabel,
}: ChapterPublishControlsProps) {
  const [published, setPublished] = useState<{ version: number; at: string } | null>(null);
  const [publishing, setPublishing] = useState(false);
  const [publishError, setPublishError] = useState('');
  const [panelOpen, setPanelOpen] = useState(false);
  const [listState, setListState] = useState<ListState>({ kind: 'idle' });
  const [preview, setPreview] = useState<PreviewState>({ kind: 'idle' });

  /* 发布状态：以章节自身的 published_version 为唯一真相。
     读不到就只是「不显示徽标」—— 绝不因此宣称「未发布」。 */
  useEffect(() => {
    setPublished(null);
    setPublishError('');
    setPanelOpen(false);
    setListState({ kind: 'idle' });
    setPreview({ kind: 'idle' });
    if (!novelId || !chapterId) return;
    let cancelled = false;
    void novelApi
      .getChapterPublishState(novelId, chapterId)
      .then((state) => {
        if (cancelled) return;
        if (state.publishedVersion > 0) {
          setPublished({ version: state.publishedVersion, at: state.publishedAt });
        }
      })
      .catch((err) => {
        // 状态读不到：不给徽标（也就不会谎称未发布），真实原因只进控制台
        console.warn('[ChapterPublish] 发布状态读取失败：', err);
      });
    return () => {
      cancelled = true;
    };
  }, [novelId, chapterId]);

  const loadVersions = useCallback(async () => {
    if (!novelId || !chapterId) return;
    setListState({ kind: 'loading' });
    try {
      const versions = await novelApi.listChapterVersions(novelId, chapterId);
      setListState({ kind: 'ready', versions });
    } catch (err) {
      console.warn('[ChapterPublish] 版本列表读取失败：', err);
      setListState({ kind: 'unreadable' });
    }
  }, [novelId, chapterId]);

  const openPanel = useCallback(
    (next: boolean) => {
      setPanelOpen(next);
      if (!next) return;
      setPreview({ kind: 'idle' });
      void loadVersions();
    },
    [loadVersions],
  );

  const handlePublish = useCallback(
    async (version?: number) => {
      if (!novelId || !chapterId) return;
      setPublishing(true);
      setPublishError('');
      try {
        const result = await novelApi.publishChapter(novelId, chapterId, version);
        setPublished({ version: result.publishedVersion, at: result.publishedAt });
        onPublished?.(result.publishedVersion);
        // 列表里的「已发布」标记要与徽标指同一版，发完就重读
        await loadVersions();
      } catch (err) {
        console.warn('[ChapterPublish] 发布失败：', err);
        setPublishError(PUBLISH_FAILED);
      } finally {
        setPublishing(false);
      }
    },
    [novelId, chapterId, onPublished, loadVersions],
  );

  const openVersion = useCallback(
    async (version: number) => {
      if (!novelId || !chapterId) return;
      setPreview({ kind: 'loading', version });
      try {
        const detail = await novelApi.getChapterVersion(novelId, chapterId, version);
        setPreview({ kind: 'ready', detail });
      } catch (err) {
        console.warn('[ChapterPublish] 版本正文读取失败：', err);
        setPreview({ kind: 'unreadable', version });
      }
    },
    [novelId, chapterId],
  );

  if (!novelId || !chapterId) return null;

  const backToList = () => setPreview({ kind: 'idle' });

  function renderList() {
    if (listState.kind === 'idle' || listState.kind === 'loading') {
      return <div style={mutedText}>{VERSIONS_LOADING}</div>;
    }
    if (listState.kind === 'unreadable') {
      // 读不到 ≠ 没有：这句话里不出现「还没有版本记录」
      return (
        <div>
          <div data-testid="chapter-version-unreadable" style={mutedText}>
            {VERSIONS_UNREADABLE}
          </div>
          <Button type="link" size="small" onClick={() => void loadVersions()}>
            {VERSIONS_RETRY}
          </Button>
        </div>
      );
    }
    if (listState.versions.length === 0) {
      return (
        <div data-testid="chapter-version-empty" style={mutedText}>
          {VERSIONS_EMPTY}
        </div>
      );
    }
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
        {listState.versions.map((item) => (
          <button
            key={item.version}
            type="button"
            data-testid={'chapter-version-row-' + item.version}
            onClick={() => void openVersion(item.version)}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 8,
              padding: '4px 6px',
              border: 'none',
              borderRadius: 6,
              background: 'transparent',
              cursor: 'pointer',
              textAlign: 'left',
              font: 'inherit',
            }}
          >
            <span style={{ fontSize: 12, fontWeight: 600 }}>{VERSION_ROW_LABEL(item.version)}</span>
            <span style={mutedText}>{formatStamp(item.createdAt)}</span>
            <span style={mutedText}>{versionWords(item.wordCount)}</span>
            <span style={mutedText}>{versionSourceLabel(item.source)}</span>
            {item.published && (
              <span style={{ fontSize: 12, color: 'var(--ds-success)' }}>{VERSION_PUBLISHED_MARK}</span>
            )}
          </button>
        ))}
      </div>
    );
  }

  function renderPreview() {
    if (preview.kind === 'loading') return <div style={mutedText}>{VERSION_PREVIEW_LOADING}</div>;
    if (preview.kind === 'unreadable') {
      return (
        <div>
          <div data-testid="chapter-version-preview-error" style={mutedText}>
            {VERSION_PREVIEW_FAILED}
          </div>
          <Button type="link" size="small" onClick={backToList}>
            {VERSION_BACK_TO_LIST}
          </Button>
        </div>
      );
    }
    if (preview.kind !== 'ready') return null;
    const detail = preview.detail;
    return (
      <div>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
          <span style={{ fontSize: 12, fontWeight: 600 }}>{versionPreviewTitle(detail.version)}</span>
          <span style={mutedText}>{versionWords(detail.wordCount)}</span>
        </div>
        <div
          data-testid="chapter-version-preview"
          style={{
            maxHeight: 180,
            overflowY: 'auto',
            border: '1px solid var(--ds-border)',
            borderRadius: 6,
            padding: 8,
            fontSize: 12,
            lineHeight: 1.7,
            color: 'var(--ds-text-secondary)',
            whiteSpace: 'pre-wrap',
          }}
        >
          {toPreviewText(detail.content)}
        </div>
        <div style={{ display: 'flex', gap: 6, marginTop: 6 }}>
          <Button size="small" type="primary" loading={publishing} onClick={() => void handlePublish(detail.version)}>
            {VERSION_PUBLISH_ONE}
          </Button>
          <Button size="small" type="text" onClick={backToList}>
            {VERSION_BACK_TO_LIST}
          </Button>
        </div>
      </div>
    );
  }

  const badgeTitle = published && published.at ? publishedAtHint(formatStamp(published.at)) : undefined;

  return (
    <div
      data-testid="chapter-publish-controls"
      style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}
    >
      <Tooltip title={PUBLISH_ENTRY_HINT}>
        <Button
          type="text"
          size="small"
          icon={<CloudUploadOutlined />}
          aria-label={PUBLISH_ENTRY}
          loading={publishing}
          onClick={() => void handlePublish()}
          style={{ color: 'var(--ds-accent)', flexShrink: 0, padding: '0 6px', gap: 4 }}
        >
          <span style={{ fontSize: 13 }}>{entryLabel || PUBLISH_ENTRY}</span>
        </Button>
      </Tooltip>

      {/* 已发布徽标：只有这一章确实有已发布版本时才渲染；否则这块什么都不出现 */}
      {published && (
        <span
          data-testid="chapter-publish-badge"
          title={badgeTitle}
          style={{
            fontSize: 12,
            lineHeight: '18px',
            padding: '0 8px',
            borderRadius: 9,
            color: 'var(--ds-success)',
            background: 'var(--ds-success-soft)',
            whiteSpace: 'nowrap',
          }}
        >
          {publishedBadge(published.version)}
        </span>
      )}

      {publishError && (
        <span data-testid="chapter-publish-error" style={mutedText}>
          {publishError}
        </span>
      )}

      <Popover
        trigger="click"
        placement="bottomLeft"
        open={panelOpen}
        onOpenChange={openPanel}
        content={
          <div data-testid="chapter-version-panel" style={{ width: 300, maxHeight: 320, overflowY: 'auto' }}>
            <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>{VERSIONS_PANEL_TITLE}</div>
            {preview.kind === 'idle' ? renderList() : renderPreview()}
          </div>
        }
      >
        <Tooltip title={VERSIONS_PANEL_TITLE}>
          <Button
            type="text"
            size="small"
            icon={<HistoryOutlined />}
            aria-label={VERSIONS_PANEL_TITLE}
            style={{ color: 'var(--ds-text-secondary)', flexShrink: 0, padding: '0 6px' }}
          />
        </Tooltip>
      </Popover>
    </div>
  );
}
