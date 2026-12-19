/**
 * EditorStatusBar.tsx
 * 编辑器底部状态栏组件
 *
 * 功能：
 * - 记事本标准字数统计（含 Hover 详情气泡）
 * - 最后修改时间显示
 * - 本地/云端同步状态指示（三态：已保存 / 本地暂存 / 同步中）
 */
import React, { useMemo } from 'react';
import { Space, Popover, Typography, Tooltip } from 'antd';
import { CheckCircleOutlined, CloudSyncOutlined, SaveOutlined, SafetyCertificateOutlined, ExclamationCircleOutlined, PushpinFilled } from '@ant-design/icons';

const { Text } = Typography;
import type { NotepadStats } from '../../hooks/useWordCountStats';
import { analyzeLocalProseMetrics } from '../../utils/localProseMetrics';
import { EDITOR_HEALTH_STRIP_ID } from './EditorHealthStrip';

/** 编辑器保存状态（单一真源，ChapterEditor/useChapterSave 同此口径）：
 *  error=保存失败、草稿在本地退避重试中，与 unsaved 待保存分开显。 */
export type SaveStatus = 'saved' | 'saving' | 'unsaved' | 'error';

interface EditorStatusBarProps {
  chapterStats: NotepadStats;
  totalWordCount: number;
  lastModifiedAt?: string;
  // P0-004 选中文本字数 + 目标进度
  selectedTextCount?: number;
  targetWords?: number;
  /** 锁定的选中文本，非空时显示锁定状态指示 */
  lockedText?: string;
  /** 当前章纯文本（用于 0 成本本地实时体检） */
  chapterText?: string;
  /** 体检展开条是否展开（状态真源在 ChapterEditor，展开条 in-flow 不遮挡正文） */
  healthOpen?: boolean;
  /** 体检是否钉住常开（徽章上显钉图标） */
  healthPinned?: boolean;
  /** 点击徽章开合体检展开条；hover 只出 Tooltip 摘要，不再弹 Popover 盖正文 */
  onToggleHealth?: () => void;
  /** 短篇模式动态每节字数进度（Phase 3.1） */
  shortStorySpec?: {
    targetWords: number;
    totalSections: number;
    completedSections: number;
  };
  /** 保存同步状态：saved=已同步 | saving=同步中 | unsaved=待保存 | error=失败重试中 */
  saveStatus?: SaveStatus;
  /** 上次成功保存到服务端的时间（ISO）；有则在保存状态旁显示 HH:mm:ss */
  lastSavedAt?: string | null;
  /** B4：未保存/保存失败时点状态块立即保存（工具栏没有「保存」按钮，别再指它） */
  onSave?: () => void;
  theme: {
    border: string;
    toolbarBg: string;
    textPrimary: string;
    textSecondary: string;
    textTertiary: string;
    accent: string;
  };
}

const EditorStatusBar: React.FC<EditorStatusBarProps> = ({
  chapterStats,
  totalWordCount,
  lastModifiedAt,
  selectedTextCount,
  targetWords,
  lockedText,
  chapterText,
  healthOpen,
  healthPinned,
  onToggleHealth,
  shortStorySpec,
  saveStatus,
  lastSavedAt,
  onSave,
  theme,
}) => {
  const progressPct = targetWords && targetWords > 0 ? Math.min(100, Math.round((chapterStats.textCount / targetWords) * 100)) : null;

  const shortProgress = useMemo(() => {
    if (!shortStorySpec || shortStorySpec.targetWords <= 0) return null;
    const remWords = Math.max(0, shortStorySpec.targetWords - totalWordCount);
    const remSections = Math.max(1, shortStorySpec.totalSections - shortStorySpec.completedSections);
    const perSection = remWords > 0 ? Math.round(remWords / remSections) : 0;
    const pct = Math.min(100, Math.round((totalWordCount / shortStorySpec.targetWords) * 100));
    return { remWords, remSections, perSection, pct };
  }, [shortStorySpec, totalWordCount]);

  const proseMetrics = useMemo(
    () => analyzeLocalProseMetrics(chapterText || ''),
    [chapterText],
  );

  const humanScoreColor = useMemo(() => {
    if (proseMetrics.redlineTotalCount > 0) return 'var(--ds-error)';
    if (proseMetrics.humanScore === null) return theme.textTertiary;
    if (proseMetrics.humanScore >= 80) return 'var(--ds-success)';
    if (proseMetrics.humanScore >= 65) return 'var(--ds-warning)';
    return 'var(--ds-error)';
  }, [proseMetrics.humanScore, proseMetrics.redlineTotalCount, theme.textTertiary]);

  /** 三态同步指示灯：saved=绿点 | unsaved=黄点 | saving=灰动画 */
  const syncIndicator = useMemo(() => {
    if (!saveStatus || saveStatus === 'saved') {
      return {
        color: 'var(--ds-success)',
        icon: <CheckCircleOutlined style={{ fontSize: 11 }} />,
        label: '已保存',
        tip: '内容已同步到服务器',
      };
    }
    if (saveStatus === 'saving') {
      return {
        color: theme.textTertiary,
        icon: <CloudSyncOutlined style={{ fontSize: 11 }} spin />,
        label: '同步中',
        tip: '正在保存至服务器…',
      };
    }
    if (saveStatus === 'error') {
      return {
        color: 'var(--ds-error)',
        icon: <ExclamationCircleOutlined style={{ fontSize: 11 }} />,
        label: '保存失败·重试中',
        tip: '服务端保存失败，草稿已存本地并在自动重试；点这里立即重试（或 Ctrl+S）',
      };
    }
    // unsaved
    return {
      color: 'var(--ds-warning)',
      icon: <SaveOutlined style={{ fontSize: 11 }} />,
      label: '未保存',
      tip: '有未保存的修改，点这里立即保存（或 Ctrl+S / 等自动保存）',
    };
  }, [saveStatus, theme.textTertiary]);
  const lastSavedLabel = useMemo(() => {
    if (!lastSavedAt) return null;
    const d = new Date(lastSavedAt);
    if (Number.isNaN(d.getTime())) return null;
    const pad = (n: number) => String(n).padStart(2, '0');
    return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  }, [lastSavedAt]);
  return (
    /* 不再自带 36px 条与上边框：整条状态栏由壳持有，本组件只出内容
       （渲染位置见 StatusBarHost.tsx 的 portal 论证）。
       这里必须是**一个有 gap 的盒子**而不是 Fragment：portal 落进的是壳右组里
       的同一个 .ant-space-item，两组之间拿不到 antd Space 的 gap——
       实测渲染出来是「总字数：25,707最后修改：2026-06-26 01:27」贴在一起。 */
    <div className="editor-status-bar-root" style={{ display: 'inline-flex', alignItems: 'center', gap: 16 }}>
      {/* 底栏窄宽退化阶梯（容器 = 壳状态栏 statusbar，见 styles/components.css）：
          先藏「最后修改」，再藏「总字数」，保文风体检徽章 + 保存状态到最后。
          藏 .ant-space-item 本体而非内层，避免留 0 宽条目 + gap 空位。 */}
      <style>{`
        .editor-health-badge:focus-visible { outline: 2px solid var(--ds-focus-ring); outline-offset: 1px; }
        @container statusbar (max-width: 980px) {
          .editor-status-bar-root .ant-space-item:has(> .editor-status-last-modified) { display: none; }
        }
        @container statusbar (max-width: 760px) {
          .editor-status-bar-root .ant-space-item:has(> .editor-status-total-words) { display: none; }
        }
      `}</style>
      <Space size={16} align="center">
        <Popover
          content={
            <div style={{ padding: '4px 0', minWidth: 220 }}>
              <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 8, color: theme.textPrimary }}>
                本章字符统计详情
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
                <span style={{ color: theme.textSecondary, fontSize: 12 }}>总字符数（含空白换行）</span>
                <span style={{ fontWeight: 600, color: theme.textPrimary, fontSize: 12 }}>{chapterStats.total.toLocaleString()}</span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4, paddingLeft: 12 }}>
                <span style={{ color: theme.textSecondary, fontSize: 12 }}>正文字数（含标点，不含空白换行）</span>
                <span style={{ fontWeight: 600, color: theme.textPrimary, fontSize: 12 }}>{chapterStats.textCount.toLocaleString()}</span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4, paddingLeft: 12 }}>
                <span style={{ color: theme.textSecondary, fontSize: 12 }}>非文本字符数</span>
                <span style={{ fontWeight: 600, color: theme.textPrimary, fontSize: 12 }}>{chapterStats.nonText.toLocaleString()}</span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4, paddingLeft: 24 }}>
                <span style={{ color: theme.textTertiary, fontSize: 11 }}>标点符号</span>
                <span style={{ color: theme.textSecondary, fontSize: 11 }}>{chapterStats.punctuation.toLocaleString()}</span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4, paddingLeft: 24 }}>
                <span style={{ color: theme.textTertiary, fontSize: 11 }}>空白字符</span>
                <span style={{ color: theme.textSecondary, fontSize: 11 }}>{chapterStats.spaces.toLocaleString()}</span>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', paddingLeft: 24 }}>
                <span style={{ color: theme.textTertiary, fontSize: 11 }}>换行符</span>
                <span style={{ color: theme.textSecondary, fontSize: 11 }}>{chapterStats.newlines.toLocaleString()}</span>
              </div>
            </div>
          }
          trigger="hover"
          placement="top"
        >
          <Text style={{ color: theme.textTertiary, fontSize: 12, cursor: 'default' }}>
            本章字数：<span style={{ color: theme.textSecondary }}>{chapterStats.textCount.toLocaleString()}</span>
          </Text>
        </Popover>
        <Text className="editor-status-total-words" style={{ color: theme.textTertiary, fontSize: 12 }}>
          总字数：<span style={{ color: theme.textSecondary }}>{totalWordCount.toLocaleString()}</span>
        </Text>
        {/* 本地实时体检入口：点击开合 in-flow 展开条（EditorHealthStrip，
            正文被顶起不被盖）；hover 只出 Tooltip 一行摘要，路过不打扰。
            原 hover+click Popover 大浮层已删（遮挡正文末行、无关闭/钉住）。 */}
        <Tooltip
          placement="top"
          title={
            `本地实时 · 0 消耗` +
            (proseMetrics.humanScore === null ? ' · 写满 80 字后评估' : ` · ${proseMetrics.humanScore} 分`) +
            (proseMetrics.clicheTotalCount > 0 ? ` · 套话 ${proseMetrics.clicheTotalCount} 处` : '') +
            (proseMetrics.redlineTotalCount > 0 ? ` · 红线 ${proseMetrics.redlineTotalCount} 处` : '') +
            (healthPinned ? ' · 已钉住，点击收起并取消钉住' : healthOpen ? ' · 点击收起体检' : ' · 点击展开体检')
          }
        >
          <button
            type="button"
            className="editor-health-badge"
            data-testid="local-prose-metrics-badge"
            data-status-id="status.editor.health"
            aria-expanded={Boolean(healthOpen)}
            aria-controls={EDITOR_HEALTH_STRIP_ID}
            aria-label={
              proseMetrics.humanScore === null
                ? '文风体检，本地实时，点击展开'
                : `文风体检 ${proseMetrics.humanScore} 分，本地实时，点击${healthOpen ? '收起' : '展开'}`
            }
            onClick={onToggleHealth}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 5,
              fontSize: 12,
              cursor: 'pointer',
              color: theme.textTertiary,
              userSelect: 'none',
              background: healthOpen ? 'var(--ds-accent-soft)' : 'transparent',
              border: 'none',
              borderRadius: 6,
              padding: '2px 6px',
              fontFamily: 'inherit',
              lineHeight: 1.4,
            }}
          >
            <SafetyCertificateOutlined style={{ fontSize: 11, color: humanScoreColor }} />
            <span style={{ color: humanScoreColor, fontWeight: 500 }}>
              {proseMetrics.humanScore === null ? '文风体检' : `文风体检 ${proseMetrics.humanScore}`}
            </span>
            {proseMetrics.clicheTotalCount > 0 && (
              <span style={{ color: 'var(--ds-warning)', fontSize: 11 }}>
                套话{proseMetrics.clicheTotalCount}
              </span>
            )}
            {proseMetrics.redlineTotalCount > 0 && (
              <span style={{ color: 'var(--ds-error)', fontSize: 11, fontWeight: 600 }}>
                红线{proseMetrics.redlineTotalCount}
              </span>
            )}
            {shortProgress ? (
              <span style={{ color: theme.textTertiary, fontSize: 11 }}>
                {`· 短篇 ${shortProgress.pct}%`}
              </span>
            ) : null}
            {healthPinned && (
              <PushpinFilled style={{ fontSize: 10, color: 'var(--ds-accent)' }} aria-hidden />
            )}
          </button>
        </Tooltip>
        {selectedTextCount !== undefined && selectedTextCount > 0 && (
          <Text style={{ color: theme.textTertiary, fontSize: 12 }}>
            选中：<span style={{ color: theme.textSecondary }}>{selectedTextCount.toLocaleString()}</span>
          </Text>
        )}
        {progressPct !== null && (
          <Text style={{ color: theme.textTertiary, fontSize: 12 }}>
            目标{targetWords?.toLocaleString()}：<span style={{ color: progressPct >= 100 ? 'var(--ds-success)' : progressPct >= 80 ? 'var(--ds-warning)' : theme.textSecondary }}>{progressPct}%</span>
          </Text>
        )}
        {lockedText && (
          <Text style={{ color: theme.accent, fontSize: 12 }}>
            {'\u{1F512}'} 锁定：{lockedText.length}字
          </Text>
        )}
      </Space>

      <Space size={16} align="center">
        <Text className="editor-status-last-modified" style={{ color: theme.textTertiary, fontSize: 12 }}>
          最后修改：<span style={{ color: theme.textSecondary }}>{lastModifiedAt || '--'}</span>
        </Text>
        {/* H.2 — 保存同步状态指示灯（三态）*/}
        <Tooltip title={syncIndicator.tip} placement="top">
          <span
            data-testid="editor-save-status"
            role={onSave && (saveStatus === 'unsaved' || saveStatus === 'error') ? 'button' : undefined}
            aria-label={onSave && (saveStatus === 'unsaved' || saveStatus === 'error') ? '立即保存' : undefined}
            onClick={onSave && (saveStatus === 'unsaved' || saveStatus === 'error') ? onSave : undefined}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 4,
              color: syncIndicator.color,
              fontSize: 11,
              cursor: onSave && (saveStatus === 'unsaved' || saveStatus === 'error') ? 'pointer' : 'default',
              userSelect: 'none',
            }}
          >
            {syncIndicator.icon}
            <span>{syncIndicator.label}</span>
            {lastSavedLabel ? <span style={{ color: theme.textTertiary }}>· 上次保存 {lastSavedLabel}</span> : null}
          </span>
        </Tooltip>
      </Space>
    </div>
  );
};

/* P1-4：状态栏 memo——父组件每键重渲染时，props 未变（字数走防抖文本）不跟着重绘 */
export default React.memo(EditorStatusBar);
