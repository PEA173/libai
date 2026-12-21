/**
 * ChapterPublishControls.tsx —— 章节定稿入口 + 「已定稿」徽标
 *
 * 2026-12-20 菜单合并线A：版本记录 Popover 下线（与工具菜单「章节快照」同源，
 * 快照是超集，版本只留快照一个入口）；定稿先保存——onBeforePublish 落盘成功
 * 才定稿，保存失败中止并明示，不再定已落库的旧版冒充眼前文本。
 *
 * 后端契约：
 *   POST /novel/{id}/chapters/{cid}/publish         省略 version = 最新一版
 *   GET  /novel/{id}/chapters/{cid}                 带 published_at / published_version
 *
 * 纪律：
 *  1. 徽标只在**确实有已定稿版本**时出现；未定稿什么都不显示。
 *  2. 失败只说一句中性人话，不回显端点名 / 版本号 / 内部错误码。
 *
 * 所有中文文案来自 design-system/copy/plainCopy.ts，本文件不写中文字面量
 * （保存失败中止一句除外：plainCopy 无对应条目，就地写明）。
 */
import { useCallback, useEffect, useState } from 'react';
import { Button, Tooltip } from 'antd';
import { CloudUploadOutlined } from '@ant-design/icons';
import { novelApi } from '@/api/novel';
import {
  PUBLISH_EMPTY,
  PUBLISH_ENTRY,
  PUBLISH_ENTRY_HINT,
  PUBLISH_FAILED,
  publishedAtHint,
  publishedBadge,
} from '@/design-system/copy/plainCopy';

export interface ChapterPublishControlsProps {
  novelId?: string;
  chapterId?: string;
  chapterTitle?: string;
  chapterContent?: string;
  /** 定稿前先保存当前编辑器内容；抛错则中止定稿（不许定旧落库版） */
  onBeforePublish?: () => Promise<void>;
  /** 定稿成功后通知外层（外层可据此刷新章节数据） */
  onPublished?: (version: number) => void;
  /** 工具栏窄宽时的短标签（如「定稿」）；aria 与 tooltip 仍用全称 */
  entryLabel?: string;
}

/** ISO（2026-11-02T09:05:11.123456）→ 2026-11-02 09:05；认不出来就原样给，绝不编时间 */
function formatStamp(raw: string): string {
  const text = String(raw || '').trim();
  if (!text) return '';
  const hit = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})/.exec(text);
  return hit ? hit[1] + ' ' + hit[2] : text;
}

/** 正文可能是 HTML 片段，空章判定按纯文本 */
function toPlainText(raw: string): string {
  return String(raw || '')
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/(p|div|h[1-6]|li|tr)>/gi, '\n')
    .replace(/<[^>]+>/g, '')
    .replace(/&nbsp;/g, ' ')
    .trim();
}

const mutedText = { fontSize: 12, color: 'var(--ds-text-secondary)' } as const;

export default function ChapterPublishControls({
  novelId,
  chapterId,
  chapterContent,
  onBeforePublish,
  onPublished,
  entryLabel,
}: ChapterPublishControlsProps) {
  const [published, setPublished] = useState<{ version: number; at: string } | null>(null);
  const [publishing, setPublishing] = useState(false);
  const [publishError, setPublishError] = useState('');

  /* 定稿状态：以章节自身的 published_version 为唯一真相。
     读不到就只是「不显示徽标」—— 绝不因此宣称「未定稿」。 */
  useEffect(() => {
    setPublished(null);
    setPublishError('');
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
        console.warn('[ChapterPublish] 定稿状态读取失败：', err);
      });
    return () => {
      cancelled = true;
    };
  }, [novelId, chapterId]);

  const handlePublish = useCallback(async () => {
    if (!novelId || !chapterId) return;
    // 空章定稿前端拦截（后端 publish 同步校验，双保险）
    if (chapterContent !== undefined && !toPlainText(chapterContent)) {
      setPublishError(PUBLISH_EMPTY);
      return;
    }
    setPublishing(true);
    setPublishError('');
    try {
      // 先保存再定稿：眼前文本落盘后，最新一版才是要定的这一版
      if (onBeforePublish) {
        try {
          await onBeforePublish();
        } catch (err) {
          console.warn('[ChapterPublish] 定稿前保存失败，已中止定稿：', err);
          setPublishError('保存失败，未定稿——先保存成功再定稿');
          return;
        }
      }
      const result = await novelApi.publishChapter(novelId, chapterId);
      setPublished({ version: result.publishedVersion, at: result.publishedAt });
      onPublished?.(result.publishedVersion);
    } catch (err) {
      console.warn('[ChapterPublish] 定稿失败：', err);
      setPublishError(PUBLISH_FAILED);
    } finally {
      setPublishing(false);
    }
  }, [novelId, chapterId, chapterContent, onBeforePublish, onPublished]);

  if (!novelId || !chapterId) return null;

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

      {/* 已定稿徽标：只有这一章确实有已定稿版本时才渲染；否则这块什么都不出现 */}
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
    </div>
  );
}
