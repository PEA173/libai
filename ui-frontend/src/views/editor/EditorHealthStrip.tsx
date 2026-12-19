/**
 * EditorHealthStrip.tsx
 * 本地实时体检展开条（in-flow，底栏上方 / 备忘录上方）。
 *
 * 替代原 EditorStatusBar 徽章上的 antd Popover（hover+click 双触发、
 * 脱离文档流向上盖住正文末行）：展开条是中央编辑列的 flexShrink:0
 * 兄弟节点，展开时正文滚动区被顶起变矮，永不遮挡纸面。
 *
 * 状态机由 ChapterEditor 持有（单一真源）：
 *  - closed：不渲染
 *  - open（pinned=false）：临时展开，Esc / 关闭钮 / 再点徽章收起
 *  - pinned：钉住常开，跨切章保持、localStorage 持久化，Esc 不关
 * 本组件只负责渲染指标与回调，不持有开合状态（窄宽「更多」折叠除外）。
 * 指标口径与原浮层一致，引擎 localProseMetrics 不动（0 消耗纯本地）。
 */
import React, { useMemo, useState } from 'react';
import { Progress } from 'antd';
import {
  CloseOutlined,
  PushpinFilled,
  PushpinOutlined,
  SafetyCertificateOutlined,
} from '@ant-design/icons';
import {
  analyzeLocalProseMetrics,
  computeSigningProgress,
} from '../../utils/localProseMetrics';

/** 展开条 DOM id：底栏徽章 aria-controls 指向它 */
export const EDITOR_HEALTH_STRIP_ID = 'editor-health-strip';
/** 钉住持久化键（ChapterEditor 读写） */
export const EDITOR_HEALTH_PINNED_KEY = 'lzh_editor_health_pinned';

export interface EditorHealthStripProps {
  open: boolean;
  pinned: boolean;
  /** 当前章纯文本（500ms 防抖链，与底栏徽章同源） */
  chapterText?: string;
  totalWordCount: number;
  shortStorySpec?: {
    targetWords: number;
    totalSections: number;
    completedSections: number;
  };
  theme: {
    border: string;
    toolbarBg: string;
    textPrimary: string;
    textSecondary: string;
    textTertiary: string;
    accent: string;
  };
  /** 关闭钮：收起（钉住态同时取消钉住，由持有方处理） */
  onClose: () => void;
  /** 钉住开关：钉住↔取消钉住（取消后仍保持临时展开） */
  onTogglePin: () => void;
  /** 跨链：文风润色体检（深度审读，可修补） */
  onOpenMicroAesthetic?: () => void;
  /** 跨链：章节质量体检（全章终审） */
  onOpenGuardPanel?: () => void;
}

const STRIP_CSS = `
@keyframes editorHealthStripIn {
  from { opacity: 0; transform: translateY(6px); }
  to { opacity: 1; transform: translateY(0); }
}
.editor-health-strip {
  container-type: inline-size;
  animation: editorHealthStripIn 0.2s ease;
}
.editor-health-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(132px, 1fr));
  gap: 8px;
}
.editor-health-card {
  border: 1px solid var(--ds-separator);
  border-radius: 8px;
  padding: 8px 10px;
  min-width: 0;
  background: var(--ds-surface-hover, transparent);
}
.editor-health-progress-card { grid-column: span 2; }
.editor-health-more-btn { display: none; }
.editor-health-btn:focus-visible {
  outline: 2px solid var(--ds-focus-ring);
  outline-offset: 1px;
}
@container (max-width: 719px) {
  .editor-health-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .editor-health-progress-card { grid-column: 1 / -1; }
}
@container (max-width: 479px) {
  .editor-health-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .editor-health-secondary { display: none; }
  .editor-health-strip[data-more-open='true'] .editor-health-secondary { display: block; }
  .editor-health-more-btn { display: inline-flex; }
}
@media (prefers-reduced-motion: reduce) {
  .editor-health-strip { animation: none; }
}
`;

const EditorHealthStrip: React.FC<EditorHealthStripProps> = ({
  open,
  pinned,
  chapterText,
  totalWordCount,
  shortStorySpec,
  theme,
  onClose,
  onTogglePin,
  onOpenMicroAesthetic,
  onOpenGuardPanel,
}) => {
  const [moreOpen, setMoreOpen] = useState(false);

  const proseMetrics = useMemo(
    () => analyzeLocalProseMetrics(chapterText || ''),
    [chapterText],
  );
  const signingProgress = useMemo(
    () => computeSigningProgress(totalWordCount),
    [totalWordCount],
  );
  const shortProgress = useMemo(() => {
    if (!shortStorySpec || shortStorySpec.targetWords <= 0) return null;
    const remWords = Math.max(0, shortStorySpec.targetWords - totalWordCount);
    const remSections = Math.max(1, shortStorySpec.totalSections - shortStorySpec.completedSections);
    const perSection = remWords > 0 ? Math.round(remWords / remSections) : 0;
    const pct = Math.min(100, Math.round((totalWordCount / shortStorySpec.targetWords) * 100));
    return { remWords, remSections, perSection, pct };
  }, [shortStorySpec, totalWordCount]);

  if (!open) return null;

  const scoreTone =
    proseMetrics.redlineTotalCount > 0 || (proseMetrics.humanScore !== null && proseMetrics.humanScore < 65)
      ? { color: 'var(--ds-error)', bg: 'var(--ds-error-soft)' }
      : proseMetrics.humanScore === null
        ? { color: theme.textTertiary, bg: 'var(--ds-surface-hover)' }
        : proseMetrics.humanScore >= 80
          ? { color: 'var(--ds-success)', bg: 'var(--ds-success-soft)' }
          : { color: 'var(--ds-warning)', bg: 'var(--ds-warning-soft)' };

  const labelStyle: React.CSSProperties = { fontSize: 11, color: theme.textTertiary, marginBottom: 2 };
  const valueStyle: React.CSSProperties = { fontSize: 15, fontWeight: 600, color: theme.textPrimary, lineHeight: 1.25 };
  const actionBtnStyle: React.CSSProperties = {
    display: 'inline-flex',
    alignItems: 'center',
    gap: 4,
    border: '1px solid var(--ds-separator)',
    background: 'transparent',
    borderRadius: 6,
    padding: '3px 8px',
    fontSize: 12,
    cursor: 'pointer',
    color: theme.textSecondary,
    whiteSpace: 'nowrap',
  };

  return (
    <section
      id={EDITOR_HEALTH_STRIP_ID}
      data-testid="editor-health-strip"
      data-pinned={pinned ? 'true' : 'false'}
      data-more-open={moreOpen ? 'true' : 'false'}
      role="region"
      aria-label="本地实时体检"
      className="editor-health-strip"
      style={{
        flexShrink: 0,
        borderTop: '1px solid var(--ds-separator)',
        background: 'var(--ds-surface)',
        padding: '8px 16px 10px',
        maxHeight: '40vh',
        overflowY: 'auto',
      }}
    >
      <style>{STRIP_CSS}</style>
      {/* 头行：标题 + 分数芯片 + 跨链 / 钉住 / 关闭 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 8 }}>
        <SafetyCertificateOutlined style={{ fontSize: 13, color: scoreTone.color }} />
        <span style={{ fontWeight: 600, fontSize: 13, color: theme.textPrimary }}>
          本地实时体检（0 消耗）
        </span>
        <span
          data-testid="editor-health-score-chip"
          style={{
            fontSize: 11,
            fontWeight: 600,
            color: scoreTone.color,
            background: scoreTone.bg,
            borderRadius: 999,
            padding: '1px 8px',
          }}
        >
          {proseMetrics.humanScore === null
            ? proseMetrics.gradeLabel
            : `${proseMetrics.humanScore} 分 · ${proseMetrics.gradeLabel}`}
        </span>
        {pinned && (
          <span style={{ fontSize: 11, color: theme.textTertiary }}>已钉住 · 边改边看</span>
        )}
        <span style={{ flex: 1 }} />
        {onOpenMicroAesthetic && (
          <button
            type="button"
            className="editor-health-btn"
            data-testid="editor-health-open-micro"
            style={actionBtnStyle}
            onClick={onOpenMicroAesthetic}
          >
            文风润色体检（深度）
          </button>
        )}
        {onOpenGuardPanel && (
          <button
            type="button"
            className="editor-health-btn"
            data-testid="editor-health-open-guard"
            style={{ ...actionBtnStyle, border: 'none', color: theme.accent }}
            onClick={onOpenGuardPanel}
          >
            章节质量体检
          </button>
        )}
        <button
          type="button"
          className="editor-health-btn"
          data-testid="editor-health-pin"
          aria-pressed={pinned}
          aria-label={pinned ? '取消钉住体检' : '钉住体检'}
          title={pinned ? '取消钉住（保持展开，Esc 可收起）' : '钉住常开，跨切章保持'}
          style={{
            ...actionBtnStyle,
            color: pinned ? 'var(--ds-accent)' : theme.textSecondary,
            background: pinned ? 'var(--ds-accent-soft)' : 'transparent',
          }}
          onClick={onTogglePin}
        >
          {pinned ? <PushpinFilled /> : <PushpinOutlined />}
          {pinned ? '已钉住' : '钉住'}
        </button>
        <button
          type="button"
          className="editor-health-btn"
          data-testid="editor-health-close"
          aria-label="关闭体检"
          title="关闭体检"
          style={{ ...actionBtnStyle, padding: '3px 6px' }}
          onClick={onClose}
        >
          <CloseOutlined />
        </button>
      </div>

      <div className="editor-health-grid">
        {/* 总分（窄宽保留项） */}
        <div className="editor-health-card">
          <div style={labelStyle}>文风总分</div>
          <div style={{ ...valueStyle, color: scoreTone.color, fontSize: 20 }}>
            {proseMetrics.humanScore === null ? '待充实' : proseMetrics.humanScore}
            {proseMetrics.humanScore !== null && (
              <span style={{ fontSize: 11, fontWeight: 400, color: theme.textTertiary }}> 分</span>
            )}
          </div>
          {proseMetrics.humanScore === null && (
            <div style={{ fontSize: 11, color: theme.textTertiary }}>
              写满 80 字后自动评估句长节奏、对话占比与套话密度。
            </div>
          )}
        </div>

        {proseMetrics.humanScore !== null && (
          <>
            <div className="editor-health-card editor-health-secondary">
              <div style={labelStyle}>句长突发性</div>
              <div style={valueStyle}>{proseMetrics.burstinessScore}</div>
            </div>
            <div className="editor-health-card editor-health-secondary">
              <div style={labelStyle}>对话占比</div>
              <div style={valueStyle}>{proseMetrics.dialoguePercent}%</div>
            </div>
            <div className="editor-health-card editor-health-secondary">
              <div style={labelStyle}>段落呼吸感</div>
              <div style={valueStyle}>
                {proseMetrics.paragraphRhythmScore}
                {proseMetrics.denseParagraphCount > 0 && (
                  <span style={{ fontSize: 11, fontWeight: 400, color: 'var(--ds-warning)' }}>
                    {' '}（{proseMetrics.denseParagraphCount} 处超长段）
                  </span>
                )}
              </div>
            </div>
          </>
        )}

        {/* AI 套话（窄宽保留项） */}
        <div className="editor-health-card">
          <div style={labelStyle}>AI 套话命中</div>
          <div
            style={{
              ...valueStyle,
              color: proseMetrics.clicheTotalCount > 0 ? 'var(--ds-warning)' : 'var(--ds-success)',
            }}
          >
            {proseMetrics.clicheTotalCount} 处
          </div>
          {proseMetrics.clicheHits.length > 0 && (
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginTop: 4 }}>
              {proseMetrics.clicheHits.slice(0, 6).map((hit) => (
                <span
                  key={hit.phrase}
                  style={{
                    fontSize: 11,
                    color: 'var(--ds-warning)',
                    background: 'var(--ds-warning-soft)',
                    borderRadius: 4,
                    padding: '0 5px',
                  }}
                >
                  {hit.phrase}×{hit.count}
                </span>
              ))}
            </div>
          )}
        </div>

        {/* 红线（窄宽保留项；命中时软底高亮，不自动展开打断写作） */}
        <div
          className="editor-health-card"
          style={
            proseMetrics.redlineTotalCount > 0
              ? { background: 'var(--ds-error-soft)', borderColor: 'var(--ds-error-soft)' }
              : undefined
          }
        >
          <div style={labelStyle}>红线词初筛</div>
          <div
            style={{
              ...valueStyle,
              color: proseMetrics.redlineTotalCount > 0 ? 'var(--ds-error)' : 'var(--ds-success)',
            }}
          >
            {proseMetrics.redlineTotalCount > 0 ? `${proseMetrics.redlineTotalCount} 处` : '无命中'}
          </div>
          {proseMetrics.redlineTotalCount > 0 && (
            <div style={{ fontSize: 11, color: 'var(--ds-error)', marginTop: 2 }}>
              {proseMetrics.redlineHits.map((h) => `${h.word}(${h.count})`).join('、')}
            </div>
          )}
        </div>

        {/* 签约 / 短篇进度（窄宽进「更多」） */}
        <div className="editor-health-card editor-health-secondary editor-health-progress-card">
          {shortProgress ? (
            <>
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12 }}>
                <span style={{ color: theme.textSecondary }}>
                  短篇进度（目标 {shortStorySpec!.targetWords.toLocaleString()} 字）
                </span>
                <span style={{ fontWeight: 600, color: theme.textPrimary }}>{shortProgress.pct}%</span>
              </div>
              <Progress
                percent={shortProgress.pct}
                size="small"
                showInfo={false}
                strokeColor={shortProgress.pct >= 100 ? 'var(--ds-success)' : 'var(--ds-accent)'}
              />
              <div style={{ fontSize: 11, color: theme.textTertiary }}>
                {shortProgress.remWords === 0
                  ? '已达短篇目标总字数，可进入精修与投稿打包'
                  : `剩余 ${shortProgress.remSections} 节，每节建议约 ${shortProgress.perSection.toLocaleString()} 字`}
              </div>
            </>
          ) : (
            <>
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12 }}>
                <span style={{ color: theme.textSecondary }}>签约里程碑（{signingProgress.stageLabel}）</span>
                <span style={{ fontWeight: 600, color: theme.textPrimary }}>{signingProgress.percent}%</span>
              </div>
              <Progress
                percent={signingProgress.percent}
                size="small"
                showInfo={false}
                strokeColor={signingProgress.completedAll ? 'var(--ds-success)' : 'var(--ds-accent)'}
              />
              <div style={{ fontSize: 11, color: theme.textTertiary }}>
                {signingProgress.completedAll
                  ? `全书 ${signingProgress.currentWords.toLocaleString()} 字，已达 15 万字首秀门槛`
                  : `距 ${signingProgress.targetWords.toLocaleString()} 字还差 ${signingProgress.remainingWords.toLocaleString()} 字`}
              </div>
            </>
          )}
        </div>
      </div>

      {/* 窄宽（<480px 容器）才出现的「更多」折叠开关 */}
      <button
        type="button"
        className="editor-health-btn editor-health-more-btn"
        data-testid="editor-health-more"
        aria-expanded={moreOpen}
        /* display 必须交给 .editor-health-more-btn 的容器查询控制（宽屏隐藏），
           不能用 actionBtnStyle 的 inline-flex 内联覆盖 */
        style={{ ...actionBtnStyle, display: undefined, marginTop: 8 }}
        onClick={() => setMoreOpen((v) => !v)}
      >
        {moreOpen ? '收起更多指标' : '更多指标（句长 / 对话 / 段落 / 进度）'}
      </button>
    </section>
  );
};

export default React.memo(EditorHealthStrip);
