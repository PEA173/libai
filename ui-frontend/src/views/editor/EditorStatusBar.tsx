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
import { Space, Popover, Typography, Tooltip, Progress, Tag } from 'antd';
import { CheckCircleOutlined, CloudSyncOutlined, SaveOutlined, SafetyCertificateOutlined } from '@ant-design/icons';

const { Text } = Typography;
import type { NotepadStats } from '../../hooks/useWordCountStats';
import {
  analyzeLocalProseMetrics,
  computeSigningProgress,
} from '../../utils/localProseMetrics';

/** 编辑器保存状态三态 */
export type SaveStatus = 'saved' | 'saving' | 'unsaved';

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
  /** 短篇模式动态每节字数进度（Phase 3.1） */
  shortStorySpec?: {
    targetWords: number;
    totalSections: number;
    completedSections: number;
  };
  /** 保存同步状态：saved=已同步 | saving=同步中 | unsaved=本地暂存 */
  saveStatus?: SaveStatus;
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
  shortStorySpec,
  saveStatus,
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

  const signingProgress = useMemo(
    () => computeSigningProgress(totalWordCount),
    [totalWordCount],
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
    // unsaved
    return {
      color: 'var(--ds-warning)',
      icon: <SaveOutlined style={{ fontSize: 11 }} />,
      label: '本地暂存',
      tip: '内容已在本地离线保护，网络恢复后自动同步',
    };
  }, [saveStatus]);
  return (
    /* 不再自带 36px 条与上边框：整条状态栏由壳持有，本组件只出内容
       （渲染位置见 StatusBarHost.tsx 的 portal 论证）。
       这里必须是**一个有 gap 的盒子**而不是 Fragment：portal 落进的是壳右组里
       的同一个 .ant-space-item，两组之间拿不到 antd Space 的 gap——
       实测渲染出来是「总字数：25,707最后修改：2026-06-26 01:27」贴在一起。 */
    <div style={{ display: 'inline-flex', alignItems: 'center', gap: 16 }}>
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
                <span style={{ color: theme.textSecondary, fontSize: 12 }}>正文字数（汉字/字母/数字）</span>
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
        <Text style={{ color: theme.textTertiary, fontSize: 12 }}>
          总字数：<span style={{ color: theme.textSecondary }}>{totalWordCount.toLocaleString()}</span>
        </Text>
        {/* Phase 1.1: 0 成本本地实时体检 + 签约进度条 */}
        <Popover
          content={
            <div style={{ padding: '4px 2px', width: 272 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                <span style={{ fontWeight: 600, fontSize: 13, color: theme.textPrimary }}>
                  本地实时体检（0 消耗）
                </span>
                <Tag
                  color={
                    proseMetrics.humanScore === null
                      ? 'default'
                      : proseMetrics.humanScore >= 80
                        ? 'success'
                        : proseMetrics.humanScore >= 65
                          ? 'warning'
                          : 'error'
                  }
                  style={{ marginInlineEnd: 0, fontSize: 11 }}
                >
                  {proseMetrics.humanScore === null
                    ? proseMetrics.gradeLabel
                    : `${proseMetrics.humanScore} 分 · ${proseMetrics.gradeLabel}`}
                </Tag>
              </div>
              {proseMetrics.humanScore === null ? (
                <div style={{ fontSize: 12, color: theme.textTertiary, marginBottom: 10 }}>
                  写满 80 字后自动评估句长节奏、对话占比与套话密度。
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 5, marginBottom: 10, fontSize: 12 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                    <span style={{ color: theme.textSecondary }}>句长突发性</span>
                    <span style={{ fontWeight: 600, color: theme.textPrimary }}>{proseMetrics.burstinessScore}</span>
                  </div>
                  <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                    <span style={{ color: theme.textSecondary }}>对话占比</span>
                    <span style={{ fontWeight: 600, color: theme.textPrimary }}>{proseMetrics.dialoguePercent}%</span>
                  </div>
                  <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                    <span style={{ color: theme.textSecondary }}>段落呼吸感</span>
                    <span style={{ fontWeight: 600, color: theme.textPrimary }}>
                      {proseMetrics.paragraphRhythmScore}
                      {proseMetrics.denseParagraphCount > 0 ? `（${proseMetrics.denseParagraphCount} 处超长段）` : ''}
                    </span>
                  </div>
                  <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                    <span style={{ color: theme.textSecondary }}>AI 套话命中</span>
                    <span style={{ fontWeight: 600, color: proseMetrics.clicheTotalCount > 0 ? 'var(--ds-warning)' : 'var(--ds-success)' }}>
                      {proseMetrics.clicheTotalCount} 处
                    </span>
                  </div>
                  {proseMetrics.clicheHits.length > 0 && (
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 2 }}>
                      {proseMetrics.clicheHits.slice(0, 6).map((hit) => (
                        <Tag key={hit.phrase} style={{ marginInlineEnd: 0, fontSize: 11 }}>
                          {hit.phrase}×{hit.count}
                        </Tag>
                      ))}
                    </div>
                  )}
                </div>
              )}
              {proseMetrics.redlineTotalCount > 0 && (
                <div style={{ marginBottom: 10, padding: '6px 8px', borderRadius: 6, background: 'var(--ds-error-soft, var(--ds-surface-hover))', fontSize: 11.5, color: 'var(--ds-error)' }}>
                  红线词初筛命中 {proseMetrics.redlineTotalCount} 处：
                  {proseMetrics.redlineHits.map((h) => `${h.word}(${h.count})`).join('、')}
                </div>
              )}
              <div style={{ borderTop: `1px solid ${theme.border}`, paddingTop: 8 }}>
                {shortProgress ? (
                  <>
                    <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, marginBottom: 4 }}>
                      <span style={{ color: theme.textSecondary }}>短篇进度（目标 {shortStorySpec!.targetWords.toLocaleString()} 字）</span>
                      <span style={{ fontWeight: 600, color: theme.textPrimary }}>{shortProgress.pct}%</span>
                    </div>
                    <Progress
                      percent={shortProgress.pct}
                      size="small"
                      showInfo={false}
                      strokeColor={shortProgress.pct >= 100 ? 'var(--ds-success)' : 'var(--ds-accent)'}
                    />
                    <div style={{ fontSize: 11, color: theme.textTertiary, marginTop: 2 }}>
                      {shortProgress.remWords === 0
                        ? '已达短篇目标总字数，可进入精修与投稿打包'
                        : `剩余 ${shortProgress.remSections} 节，每节建议约 ${shortProgress.perSection.toLocaleString()} 字`}
                    </div>
                  </>
                ) : (
                  <>
                    <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, marginBottom: 4 }}>
                      <span style={{ color: theme.textSecondary }}>签约里程碑（{signingProgress.stageLabel}）</span>
                      <span style={{ fontWeight: 600, color: theme.textPrimary }}>{signingProgress.percent}%</span>
                    </div>
                    <Progress
                      percent={signingProgress.percent}
                      size="small"
                      showInfo={false}
                      strokeColor={signingProgress.completedAll ? 'var(--ds-success)' : 'var(--ds-accent)'}
                    />
                    <div style={{ fontSize: 11, color: theme.textTertiary, marginTop: 2 }}>
                      {signingProgress.completedAll
                        ? `全书 ${signingProgress.currentWords.toLocaleString()} 字，已达 15 万字首秀门槛`
                        : `距 ${signingProgress.targetWords.toLocaleString()} 字还差 ${signingProgress.remainingWords.toLocaleString()} 字`}
                    </div>
                  </>
                )}
              </div>
            </div>
          }
          trigger={['hover', 'click']}
          placement="top"
        >
          <span
            data-testid="local-prose-metrics-badge"
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 5,
              fontSize: 12,
              cursor: 'pointer',
              color: theme.textTertiary,
              userSelect: 'none',
            }}
          >
            <SafetyCertificateOutlined style={{ fontSize: 11, color: humanScoreColor }} />
            <span style={{ color: humanScoreColor, fontWeight: 500 }}>
              {proseMetrics.humanScore === null ? '体检' : `人手写感 ${proseMetrics.humanScore}`}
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
            <span style={{ color: theme.textTertiary, fontSize: 11 }}>
              {shortProgress
                ? `· 短篇 ${shortProgress.pct}%${shortProgress.perSection > 0 ? ` (余节约${shortProgress.perSection}字)` : ''}`
                : `· ${signingProgress.stageLabel} ${signingProgress.percent}%`}
            </span>
          </span>
        </Popover>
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
        <Text style={{ color: theme.textTertiary, fontSize: 12 }}>
          最后修改：<span style={{ color: theme.textSecondary }}>{lastModifiedAt || '--'}</span>
        </Text>
        {/* H.2 — 保存同步状态指示灯（三态）*/}
        <Tooltip title={syncIndicator.tip} placement="top">
          <span
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 4,
              color: syncIndicator.color,
              fontSize: 11,
              cursor: 'default',
              userSelect: 'none',
            }}
          >
            {syncIndicator.icon}
            <span>{syncIndicator.label}</span>
          </span>
        </Tooltip>
      </Space>
    </div>
  );
};

export default EditorStatusBar;
