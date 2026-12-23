/**
 * EditorHealthStrip.tsx
 * 本地实时体检条（in-flow，底栏上方，只展示结果）。
 *
 * 2026-12-20 菜单合并线B：状态栏徽章下线、GuardPanel 只挂审稿菜单一份，
 * 本条不再开第二份体检弹窗、不再有跨链钮；头行常驻展示分数/套话/红线，
 * 点「展开详情」看指标卡（展开态持久化，沿用原钉住存储键）。
 * 指标引擎 localProseMetrics 不动（0 消耗纯本地）。
 */
import React, { useDeferredValue, useEffect, useMemo, useRef, useState } from 'react';
import { Progress } from 'antd';
import { SafetyCertificateOutlined } from '@ant-design/icons';
import {
  analyzeLocalProseMetrics,
  computeSigningProgress,
} from '../../utils/localProseMetrics';
import { analyzeChapterRanking } from '../../utils/chapterRankingCheck';
import { novelApi } from '../../api/novel';
import { aiApi } from '../../api/ai';
import { fetchModelQueue, formatQueueAhead } from '../../api/modelQueue';
import {
  applyHealthFixToText,
  buildHealthFixPlan,
  buildHealthFixRequestText,
  collectHealthIssues,
  collectRankingIssues,
  healthFixFocus,
  parseHealthFixResponse,
  type HealthFixPlan,
  type HealthFixResultItem,
} from '../../utils/healthFix';

/** 体检条 DOM id */
export const EDITOR_HEALTH_STRIP_ID = 'editor-health-strip';
/** 详情展开态持久化键（沿用原钉住键，老用户钉住=展开） */
export const EDITOR_HEALTH_EXPANDED_KEY = 'lzh_editor_health_pinned';

export interface EditorHealthStripProps {
  /** 当前章纯文本（500ms 防抖链） */
  chapterText?: string;
  /** 1-based 章号（上榜维度：开篇/黄金三章判定） */
  chapterNo?: number;
  /** 作品 id + 前三章 id（黄金三章拉取正文；当前章用 chapterText 实时值） */
  novelId?: string;
  currentChapterId?: string;
  openingChapterIds?: string[];
  chapterCount?: number;
  totalWordCount: number;
  shortStorySpec?: {
    targetWords: number;
    totalSections: number;
    completedSections: number;
  };
  /** 悬浮球在右下角时右端预留球位，「展开详情」不被球压住（球 890 档口径不变） */
  reserveRightForBall?: boolean;
  /**
   * 一键修复采纳：把拼回的全文写进编辑器（复用 AI 改动留痕/撤销）。
   * 返回 false 表示没写进去，界面明示失败。不传则一键修复按钮置灰明示。
   */
  onApplyHealthFix?: (newText: string, label: string) => boolean;
  theme: {
    border: string;
    toolbarBg: string;
    textPrimary: string;
    textSecondary: string;
    textTertiary: string;
    accent: string;
  };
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
  chapterText,
  chapterNo,
  novelId,
  currentChapterId,
  openingChapterIds,
  chapterCount,
  totalWordCount,
  shortStorySpec,
  reserveRightForBall = false,
  onApplyHealthFix,
  theme,
}) => {
  const [expanded, setExpanded] = useState<boolean>(() => {
    try { return localStorage.getItem(EDITOR_HEALTH_EXPANDED_KEY) === 'true'; } catch { return false; }
  });
  const toggleExpanded = () => {
    setExpanded((v) => {
      try { localStorage.setItem(EDITOR_HEALTH_EXPANDED_KEY, String(!v)); } catch { /* ignore */ }
      return !v;
    });
  };
  const [moreOpen, setMoreOpen] = useState(false);

  /* 打字帧率（2026-12-23）：体检重算走 deferred value——打字输入优先，
     指标计算在空闲帧补上，不与按键同帧抢主线程（字数链本身已有 500ms 防抖）。 */
  const deferredChapterText = useDeferredValue(chapterText || '');
  const proseMetrics = useMemo(
    () => analyzeLocalProseMetrics(deferredChapterText),
    [deferredChapterText],
  );
  const signingProgress = useMemo(
    () => computeSigningProgress(totalWordCount),
    [totalWordCount],
  );

  // 黄金三章：展开时拉前三章正文（当前章用编辑器实时文本，含未保存改动）；
  // 拉取失败/未齐 → 引擎明示未评分，不拿单章冒充。按作品+三章 id 缓存，避免打字重拉。
  const openingIdsKey = (openingChapterIds || []).slice(0, 3).join(',');
  const [openingFetch, setOpeningFetch] = useState<{ key: string; texts: (string | null)[] } | null>(null);
  const openingFetchKeyRef = useRef('');
  useEffect(() => {
    if (!expanded || !novelId || !openingIdsKey) return;
    const ids = openingIdsKey.split(',').filter(Boolean);
    if (ids.length < 3) return;
    const key = `${novelId}:${openingIdsKey}`;
    if (openingFetchKeyRef.current === key) return;
    openingFetchKeyRef.current = key;
    let cancelled = false;
    void Promise.all(ids.map(async (id) => {
      if (id === currentChapterId) return chapterText || '';
      try {
        const resp: any = await novelApi.getChapter(novelId, id);
        return String(resp?.content ?? resp?.data?.content ?? '');
      } catch {
        return null;
      }
    })).then((texts) => {
      if (!cancelled) setOpeningFetch({ key, texts });
    });
    return () => { cancelled = true; };
    // chapterText/currentChapterId 只用于首拉时跳过当前章，实时值在下方计算时覆盖
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [expanded, novelId, openingIdsKey]);

  const ranking = useMemo(() => {
    const ids = openingIdsKey ? openingIdsKey.split(',').filter(Boolean) : [];
    let openingChapters: string[] | undefined;
    if (ids.length >= 3 && openingFetch && openingFetch.key === `${novelId}:${openingIdsKey}`) {
      const texts = ids.map((id, i) => (id === currentChapterId ? (chapterText || '') : openingFetch.texts[i]));
      if (texts.every((t): t is string => typeof t === 'string')) openingChapters = texts;
    }
    return analyzeChapterRanking({
      chapterText: deferredChapterText,
      chapterNo: chapterNo || 0,
      openingChapters,
      chapterCount,
    });
  }, [deferredChapterText, chapterNo, openingIdsKey, openingFetch, novelId, currentChapterId, chapterCount]);
  /* ---- 一键修复：机械问题 + 上榜维度低分都算问题，分开标注；
     只送问题段落，预览采纳才进正文（点按钮即显式确认送模型） ---- */
  const mechanicalIssues = useMemo(() => collectHealthIssues(proseMetrics), [proseMetrics]);
  const rankingIssues = useMemo(
    () => collectRankingIssues(ranking, chapterNo),
    [ranking, chapterNo],
  );
  const healthIssues = useMemo(
    () => [...mechanicalIssues, ...rankingIssues],
    [mechanicalIssues, rankingIssues],
  );
  const fixableIssues = healthIssues.filter((i) => i.fixable !== false);
  const unfixableIssues = healthIssues.filter((i) => i.fixable === false);
  const [fixPhase, setFixPhase] = useState<'idle' | 'running' | 'preview' | 'error' | 'done'>('idle');
  const [fixElapsed, setFixElapsed] = useState(0);
  const [fixQueueNote, setFixQueueNote] = useState('');
  const [fixError, setFixError] = useState('');
  const [fixPlan, setFixPlan] = useState<HealthFixPlan | null>(null);
  const [fixItems, setFixItems] = useState<HealthFixResultItem[]>([]);
  const [fixDoneNote, setFixDoneNote] = useState('');
  const fixAbortRef = useRef<AbortController | null>(null);
  const fixScoreBeforeRef = useRef<number | null>(null);

  useEffect(() => {
    if (fixPhase !== 'running') { setFixElapsed(0); setFixQueueNote(''); return; }
    const started = Date.now();
    const tick = () => setFixElapsed(Math.floor((Date.now() - started) / 1000));
    tick();
    const timer = window.setInterval(tick, 1000);
    const poll = () => {
      void fetchModelQueue().then((items) => setFixQueueNote(formatQueueAhead(items, '体检修复')));
    };
    poll();
    const queueTimer = window.setInterval(poll, 3000);
    return () => { window.clearInterval(timer); window.clearInterval(queueTimer); };
  }, [fixPhase]);

  const cancelHealthFix = () => {
    fixAbortRef.current?.abort();
  };

  const runHealthFix = async () => {
    if (fixPhase === 'running' || !fixableIssues.length) return;
    const plan = buildHealthFixPlan(chapterText || '', proseMetrics, ranking, chapterNo);
    if (!plan.paragraphs.length) {
      setFixError('查出问题但定位不到具体段落，没法定向修，请展开详情手动看。');
      setFixPhase('error');
      return;
    }
    setExpanded(true);
    setFixPlan(plan);
    setFixItems([]);
    setFixError('');
    setFixDoneNote('');
    fixScoreBeforeRef.current = proseMetrics.humanScore;
    setFixPhase('running');
    const abort = new AbortController();
    fixAbortRef.current = abort;
    const timeout = window.setTimeout(() => abort.abort(), 120_000);
    try {
      const res: any = await aiApi.polish({
        text: buildHealthFixRequestText(plan),
        focus: healthFixFocus(plan),
        signal: abort.signal,
      });
      const payload = res?.data ?? res;
      const polished = String(payload?.polished_text ?? payload?.content ?? '');
      const items = parseHealthFixResponse(polished, plan);
      if (!items) {
        setFixError('模型返回的段落对不上号，为防改错正文已整份丢弃，原稿没动。可以再点一次重试。');
        setFixPhase('error');
        return;
      }
      setFixItems(items);
      setFixPhase('preview');
    } catch (err: any) {
      if (abort.signal.aborted) {
        setFixError('已取消（或等了 120 秒没回来自动取消），原稿没动。模型可能正被导入识别等任务占用，稍后再试。');
      } else {
        const detail = err?.response?.data?.detail;
        setFixError(detail ? `修复失败：${detail}` : '修复失败：模型没返回，原稿没动，稍后再试。');
      }
      setFixPhase('error');
    } finally {
      window.clearTimeout(timeout);
      fixAbortRef.current = null;
    }
  };

  const applyHealthFix = () => {
    if (!fixPlan || !fixItems.length || !onApplyHealthFix) return;
    const newText = applyHealthFixToText(fixPlan, fixItems);
    const ok = onApplyHealthFix(newText, '体检一键修复');
    if (!ok) {
      setFixError('采纳没写进编辑器，正文没动。可以关掉预览再试一次。');
      setFixPhase('error');
      return;
    }
    // 采纳后自动重查：用新文本现算，不等编辑器防抖链
    const after = analyzeLocalProseMetrics(newText);
    const before = fixScoreBeforeRef.current;
    const rest = collectHealthIssues(after);
    const rankingAfter = analyzeChapterRanking({
      chapterText: newText, chapterNo: chapterNo || 0, chapterCount,
    });
    const rankingRest = collectRankingIssues(rankingAfter, chapterNo)
      .filter((i) => i.dimensionKey !== 'golden_three');
    setFixDoneNote(
      `已采纳，通顺度 ${before ?? '—'} → ${after.humanScore ?? '—'} 分。` +
      (rest.length
        ? `还剩：${rest.map((i) => i.label).join('、')}，可以再点一次一键修复，或展开详情看。`
        : '本地机械问题已清。') +
      (rankingRest.length
        ? `上榜维度仍低分：${rankingRest.map((i) => i.label).join('、')}（信号启发式，可再修或手动改）。`
        : '上榜维度本章信号已无红黄牌（黄金三章需展开详情重查）。') +
      '改得不满意可用正文上方的一键撤销。',
    );
    setFixPhase('done');
    setFixItems([]);
    setFixPlan(null);
  };

  const shortProgress = useMemo(() => {
    if (!shortStorySpec || shortStorySpec.targetWords <= 0) return null;
    const remWords = Math.max(0, shortStorySpec.targetWords - totalWordCount);
    const remSections = Math.max(1, shortStorySpec.totalSections - shortStorySpec.completedSections);
    const perSection = remWords > 0 ? Math.round(remWords / remSections) : 0;
    const pct = Math.min(100, Math.round((totalWordCount / shortStorySpec.targetWords) * 100));
    return { remWords, remSections, perSection, pct };
  }, [shortStorySpec, totalWordCount]);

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
      data-expanded={expanded ? 'true' : 'false'}
      data-ball-reserve={reserveRightForBall ? 'true' : 'false'}
      data-more-open={moreOpen ? 'true' : 'false'}
      role="region"
      aria-label="本地实时体检"
      className="editor-health-strip"
      style={{
        flexShrink: 0,
        borderTop: '1px solid var(--ds-separator)',
        background: 'var(--ds-surface)',
        // 球在右下（52px 球 + 14px 边距）时右端让出 84px，展开详情完整可见可点
        padding: expanded
          ? `8px ${reserveRightForBall ? 84 : 16}px 10px 16px`
          : `5px ${reserveRightForBall ? 84 : 16}px 5px 16px`,
        maxHeight: expanded ? '40vh' : undefined,
        overflowY: 'auto',
      }}
    >
      <style>{STRIP_CSS}</style>
      {/* 头行：标题 + 分数芯片 + 套话/红线摘要 + 展开详情（只展示，不开弹窗） */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: expanded ? 8 : 0 }}>
        <SafetyCertificateOutlined style={{ fontSize: 13, color: scoreTone.color }} />
        <span style={{ fontWeight: 600, fontSize: 13, color: theme.textPrimary }}>
          本地体检（0 消耗 · 启发式）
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
            : `通顺度 ${proseMetrics.humanScore} 分 · ${proseMetrics.gradeLabel}`}
        </span>
        {proseMetrics.clicheTotalCount > 0 && (
          <span style={{ fontSize: 11, color: 'var(--ds-warning)' }}>套话 {proseMetrics.clicheTotalCount} 处</span>
        )}
        {proseMetrics.redlineTotalCount > 0 && (
          <span style={{ fontSize: 11, fontWeight: 600, color: 'var(--ds-error)' }}>红线 {proseMetrics.redlineTotalCount} 处</span>
        )}
        {shortProgress && (
          <span style={{ fontSize: 11, color: theme.textTertiary }}>短篇 {shortProgress.pct}%</span>
        )}
        <span style={{ flex: 1 }} />
        <button
          type="button"
          className="editor-health-btn"
          data-testid="editor-health-fix"
              disabled={!fixableIssues.length || fixPhase === 'running' || !onApplyHealthFix}
          title={
            !onApplyHealthFix
              ? '一键修复没接上：请刷新开发版；仍不行就到编辑器打开章节再用'
              : fixableIssues.length
                ? `把有问题的段落送模型定向改（调一次模型），改完先看对比，采纳才进正文。${mechanicalIssues.length ? `本地机械问题：${mechanicalIssues.map((i) => i.label).join('、')}。` : '本地机械问题无。'}${rankingIssues.length ? `上榜维度低分需改写：${rankingIssues.map((i) => i.label).join('、')}。` : ''}`
                : unfixableIssues.length
                  ? `本地机械问题无；${unfixableIssues.map((i) => i.label).join('、')}不在当前章修得了，请回前三章改开篇`
                  : '没查出问题：本地机械与上榜维度均无低分，不用修'
          }
          style={{
            ...actionBtnStyle,
            opacity: !fixableIssues.length || fixPhase === 'running' || !onApplyHealthFix ? 0.45 : 1,
            cursor: !fixableIssues.length || fixPhase === 'running' || !onApplyHealthFix ? 'not-allowed' : 'pointer',
            color: fixableIssues.length ? 'var(--ds-accent)' : theme.textSecondary,
            fontWeight: fixableIssues.length ? 600 : 400,
          }}
          onClick={() => void runHealthFix()}
        >
          {fixPhase === 'running' ? `修复中…已等 ${fixElapsed} 秒` : '一键修复'}
        </button>
        <button
          type="button"
          className="editor-health-btn"
          data-testid="editor-health-toggle"
          aria-expanded={expanded}
          aria-controls={EDITOR_HEALTH_STRIP_ID}
          style={actionBtnStyle}
          onClick={toggleExpanded}
        >
          {expanded ? '收起详情' : '展开详情'}
        </button>
      </div>

      {expanded && (
      <>
      {(fixPhase !== 'idle' || healthIssues.length > 0) && (
        <div
          data-testid="editor-health-fix-panel"
          style={{
            border: '1px solid var(--ds-separator)',
            borderRadius: 8,
            padding: '8px 10px',
            marginBottom: 8,
            fontSize: 12,
            color: theme.textSecondary,
          }}
        >
          {fixPhase === 'idle' && healthIssues.length > 0 && (
            <div>
              {mechanicalIssues.length > 0
                ? `本地机械问题：${mechanicalIssues.map((i) => i.label).join('、')}。`
                : '本地机械问题无。'}
              {rankingIssues.length > 0 &&
                `上榜维度低分（信号启发式，需改写）：${rankingIssues.map((i) => i.label).join('、')}。`}
              {unfixableIssues.length > 0 &&
                `${unfixableIssues.map((i) => i.label).join('、')}不在当前章修得了，请回前三章改开篇。`}
              {fixableIssues.length > 0 &&
                '点「一键修复」会把相关段落送模型定向改写（调一次模型，只改送修段、不改剧情事实），改完先看对比，你点采纳才进正文；不点就不会把正文送给模型。'}
            </div>
          )}
          {fixPhase === 'running' && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <span>正在修 {fixPlan?.paragraphs.length ?? 0} 段，已等 {fixElapsed} 秒…</span>
              {fixQueueNote && <span style={{ color: 'var(--ds-warning)' }}>{fixQueueNote}</span>}
              <button type="button" className="editor-health-btn" data-testid="editor-health-fix-cancel" style={actionBtnStyle} onClick={cancelHealthFix}>
                取消
              </button>
            </div>
          )}
          {fixPhase === 'error' && (
            <div style={{ color: 'var(--ds-error)' }}>{fixError}</div>
          )}
          {fixPhase === 'done' && (
            <div style={{ color: 'var(--ds-success)' }}>{fixDoneNote}</div>
          )}
          {fixPhase === 'preview' && (
            <div>
              <div style={{ fontWeight: 600, color: theme.textPrimary, marginBottom: 6 }}>
                改前改后对比（{fixItems.filter((i) => i.changed).length} 段有改动），采纳才进正文，不采纳原样不动
              </div>
              <div style={{ display: 'grid', gap: 8, maxHeight: 260, overflowY: 'auto' }}>
                {fixItems.map((item, i) => (
                  <div key={item.index} data-testid={`editor-health-fix-item-${i}`} style={{ borderTop: '1px solid var(--ds-separator)', paddingTop: 6 }}>
                    <div style={{ fontSize: 11, color: 'var(--ds-warning)', marginBottom: 4 }}>
                      问题段 {i + 1} · {item.reasons.join('、')}{item.changed ? '' : ' · 模型未改动'}
                    </div>
                    <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
                      <div>
                        <div style={labelStyle}>改前</div>
                        <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.6 }}>{item.before}</div>
                      </div>
                      <div>
                        <div style={labelStyle}>改后</div>
                        <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.6, color: theme.textPrimary }}>{item.after}</div>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
              <div style={{ display: 'flex', gap: 8, marginTop: 8 }}>
                <button
                  type="button"
                  className="editor-health-btn"
                  data-testid="editor-health-fix-apply"
                  style={{ ...actionBtnStyle, color: 'var(--ds-accent)', fontWeight: 600 }}
                  onClick={applyHealthFix}
                >
                  采纳改动
                </button>
                <button
                  type="button"
                  className="editor-health-btn"
                  data-testid="editor-health-fix-discard"
                  style={actionBtnStyle}
                  onClick={() => { setFixPhase('idle'); setFixItems([]); setFixPlan(null); }}
                >
                  不采纳
                </button>
              </div>
            </div>
          )}
        </div>
      )}
      <div style={{ fontSize: 11, color: theme.textTertiary, marginBottom: 8 }}>
        分数口径：通顺度只测句长/对话占比/段落/套话，不是质量分、更不是上榜分；没检出毛病封顶 88 分，普通文本多在 50–70 分；红线词命中直接扣分（首处 -20、其后每处 -8）并列出命中词；上榜维度另测开篇钩子/爽点兑现/章末悬念/黄金三章的显性信号。
        两者都是本地启发式，未经榜单或读者数据校准，与句段节奏分、AI 审稿分不可直接比较，也不是过签/上榜预测；无数据或样本不足明示未评分。
      </div>
      <div className="editor-health-grid">
        {/* 总分（窄宽保留项） */}
        <div className="editor-health-card">
          <div style={labelStyle}>通顺度（非质量分）</div>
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
              {proseMetrics.redlineHits.map((h) => `${h.word}(${h.count})`).join('、')}{proseMetrics.redlinePenalty > 0 ? `，已扣 ${proseMetrics.redlinePenalty} 分` : ''}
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

      {/* 上榜维度（合同 4.4/4.5/4.9/4.14/4.15）：钩子/爽点/章末/黄金三章，封顶校准同 prose-check */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', margin: '12px 0 8px' }}>
        <span style={{ fontWeight: 600, fontSize: 13, color: theme.textPrimary }}>上榜维度</span>
        <span
          data-testid="editor-ranking-score-chip"
          style={{
            fontSize: 11, fontWeight: 600, borderRadius: 999, padding: '1px 8px',
            color: ranking.score === null ? theme.textTertiary
              : ranking.score >= 70 ? 'var(--ds-success)' : ranking.score >= 45 ? 'var(--ds-warning)' : 'var(--ds-error)',
            background: ranking.score === null ? 'var(--ds-surface-hover)'
              : ranking.score >= 70 ? 'var(--ds-success-soft)' : ranking.score >= 45 ? 'var(--ds-warning-soft)' : 'var(--ds-error-soft)',
          }}
        >
          {ranking.score === null ? '未评分' : `参考分 ${ranking.score}（封顶 ${ranking.scoreCap}）`}
        </span>
        <span style={{ fontSize: 11, color: theme.textTertiary }}>{ranking.capReasons.join('；')}</span>
      </div>
      <div className="editor-health-grid" data-testid="editor-ranking-grid">
        {ranking.dimensions.map((dim) => {
          const tone = dim.status === 'pass' ? 'var(--ds-success)'
            : dim.status === 'warning' ? 'var(--ds-warning)'
            : dim.status === 'fail' ? 'var(--ds-error)' : theme.textTertiary;
          const statusLabel = dim.status === 'pass' ? '信号齐'
            : dim.status === 'warning' ? '黄牌'
            : dim.status === 'fail' ? '红牌'
            : dim.status === 'not_applicable' ? '不适用' : '未评分';
          const misses = dim.checks.filter((c) => c.ok === false);
          return (
            <div key={dim.key} className="editor-health-card" data-testid={`editor-ranking-${dim.key}`}>
              <div style={labelStyle}>{dim.name} · {statusLabel}</div>
              <div style={{ ...valueStyle, color: tone }}>
                {dim.score === null ? '未评分' : dim.score}
                {dim.score !== null && <span style={{ fontSize: 11, fontWeight: 400, color: theme.textTertiary }}> 分</span>}
              </div>
              <div style={{ fontSize: 11, color: theme.textSecondary, marginTop: 2 }}>{dim.headline}</div>
              {misses.length > 0 && (
                <div style={{ fontSize: 11, color: 'var(--ds-warning)', marginTop: 4 }}>
                  缺：{misses.map((c) => c.label).join('、')}
                </div>
              )}
              {dim.fix && (
                <div style={{ fontSize: 11, color: theme.textTertiary, marginTop: 4 }}>{dim.fix}</div>
              )}
            </div>
          );
        })}
      </div>
      <div style={{ fontSize: 11, color: theme.textTertiary, marginTop: 6 }}>{ranking.scoreBasis}</div>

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
      </>
      )}
    </section>
  );
};

export default React.memo(EditorHealthStrip);
