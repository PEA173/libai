/**
 * QualityCheckPanel - 「作品孵化质量检查」浮层内容（T-221）
 *
 * 用户原话：「作品孵化质量检查也需要检查优化」——改造前它只干一件事：
 * 报 6 条红（书名未填写 / 世界观核心层未完成…），每条点不动、不说怎样算完成，
 * 末尾还挂一句半截话的病句（把"完整报告"和"前往修复入口"硬拼在一句里）。
 *
 * 现在这一层负责五件事，每件都必须真能用，用不了就不渲染：
 * 1. 顶部统计：阻断几项 / 提醒几项 / 什么时候查的（数字由报告现算，不写死）；
 * 2. 按阶段分组：每组一句话进度（已完成 1/4），并说明"需要几项";
 * 3. 每条可点：跳到那个阶段，并把缺的那一格滚进视野 + 聚焦（找不到就不假装高亮过）；
 * 4. 每组「让 AI 补齐这一阶段」：直接调该阶段已有的整模块补齐通道（generateStageModule），
 *    写回后由 project 变化自动重算，所以列表与统计会当场变少；
 * 5. 与步骤条的口径差：同一句常量 STAGE_CHECK_RULE（T-220 的步骤条引用的也是它）。
 *
 * 不走 antd message：浮层的反馈就地写在分组里，用户不用去追 3 秒就消失的 toast。
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Button, Tooltip } from 'antd';
import { ExclamationCircleFilled, LoadingOutlined, ReloadOutlined, ThunderboltOutlined, WarningFilled } from '@ant-design/icons';
import type { IncubationProject, IncubationStageKey } from '@/types/incubation';
import { stageLabel } from '@/constants/incubationStages';
import { checkIncubationCompleteness, type CompletenessIssue, type IncubationCheckReport } from '@/utils/incubationCheck';
import { buildIncubateContext, checkStagePrereqs } from '@/utils/incubationContext';
import { generateStageModule } from '@/api/incubate';
import { zhErr } from '@/api/client';
import type { RoutedStage } from '@/lib/deconDimensions';
import type { FieldSection } from './FrameworkFieldsPanel';
import { SECTIONS as WORLD_SECTIONS } from './WorldViewPanel';
import { SECTIONS as GOLD_FINGER_SECTIONS } from './GoldFingerPanel';
import { SECTIONS as CHARACTER_SECTIONS, SHORT_SECTIONS as SHORT_CHARACTER_SECTIONS } from './CharactersPanel';
import { SECTIONS as OUTLINE_SECTIONS, SHORT_SECTIONS as SHORT_OUTLINE_SECTIONS } from './OutlinePanel';
import {
  QUALITY_CHECK_ALL_PASSED,
  QUALITY_CHECK_FILL_STAGE,
  QUALITY_CHECK_RECHECK,
  QUALITY_CHECK_TERM,
  STAGE_CHECK_RULE,
} from '@/design-system/copy/plainCopy';

/** 一个阶段"到底要填哪几项"——只列必填项，和 utils/incubationCheck 的判据逐项对应 */
export interface StageRequirement {
  stage: IncubationStageKey;
  fields: Array<{ key: string; label: string }>;
  /** 这几项里至少要有几项非空（金手指是「四选二」，其余是全部必填） */
  min: number;
  /** 该阶段有「AI 补齐空格」通道才给按钮：分类与书名没有这条通道，就不画这个按钮 */
  fillable: boolean;
  /** 补齐时送给模型的格子定义（标签/提示/占位取自该阶段面板自身，不另抄一份） */
  sections: FieldSection[];
}

const pick = (sections: FieldSection[], keys: string[]): Array<{ key: string; label: string }> =>
  keys.map((key) => ({ key, label: sections.find((s) => s.key === key)?.label ?? key }));

const WORLD_KEYS = ['cognition', 'core_variable', 'iron_rules', 'three_layers'];
const GOLD_FINGER_KEYS = ['external_form', 'mechanism', 'inner_core', 'protagonist_fit'];
const CHARACTER_KEYS = ['protagonist', 'growth_path'];
const OUTLINE_KEYS = ['starting_point', 'core_conflict', 'main_goal', 'development_stages', 'final_direction'];

/**
 * 六个被检查的阶段（顺序 = 阶段流程顺序）。
 * 分类与书名两项的值在 blueprint 上（不是 stage_contents），所以 sections 传空表：
 * 它们没有整模块补齐通道，按钮不会出现，sections 也不会被用到。
 */
export const STAGE_REQUIREMENTS: StageRequirement[] = [
  {
    stage: 'category',
    fields: [
      { key: 'channel', label: '频道' },
      { key: 'category', label: '分类' },
    ],
    min: 2,
    fillable: false,
    sections: [],
  },
  {
    stage: 'title',
    fields: [
      { key: 'title', label: '书名' },
      { key: 'intro', label: '作品简介' },
    ],
    min: 2,
    fillable: false,
    sections: [],
  },
  {
    stage: 'world',
    fields: pick(WORLD_SECTIONS, WORLD_KEYS),
    min: WORLD_KEYS.length,
    fillable: true,
    sections: WORLD_SECTIONS,
  },
  {
    stage: 'gold_finger',
    fields: pick(GOLD_FINGER_SECTIONS, GOLD_FINGER_KEYS),
    min: 2,
    fillable: true,
    sections: GOLD_FINGER_SECTIONS,
  },
  {
    stage: 'characters',
    fields: pick(CHARACTER_SECTIONS, CHARACTER_KEYS),
    min: CHARACTER_KEYS.length,
    fillable: true,
    sections: CHARACTER_SECTIONS,
  },
  {
    stage: 'outline',
    fields: pick(OUTLINE_SECTIONS, OUTLINE_KEYS),
    min: OUTLINE_KEYS.length,
    fillable: true,
    sections: OUTLINE_SECTIONS,
  },
];

/** 短篇检查口径：无世界观/金手指，标题导语/人设含对手/大纲五格（与 incubationCheck 同尺） */
export const SHORT_STAGE_REQUIREMENTS: StageRequirement[] = [
  {
    stage: 'category',
    fields: [{ key: 'category', label: '短篇题材' }],
    min: 1,
    fillable: false,
    sections: [],
  },
  {
    stage: 'title',
    fields: [
      { key: 'title', label: '短篇标题' },
      { key: 'intro', label: '开篇导语' },
    ],
    min: 2,
    fillable: false,
    sections: [],
  },
  {
    stage: 'characters',
    fields: pick(SHORT_CHARACTER_SECTIONS, ['protagonist', 'antagonist', 'growth_path']),
    min: 3,
    fillable: true,
    sections: SHORT_CHARACTER_SECTIONS,
  },
  {
    stage: 'outline',
    fields: pick(SHORT_OUTLINE_SECTIONS, OUTLINE_KEYS),
    min: OUTLINE_KEYS.length,
    fillable: true,
    sections: SHORT_OUTLINE_SECTIONS,
  },
];

export function requirementsFor(project: IncubationProject): StageRequirement[] {
  return project.blueprint?.story_length === 'short' ? SHORT_STAGE_REQUIREMENTS : STAGE_REQUIREMENTS;
}

/** 与 utils/incubationCheck 同一口径：这些都是"写了等于没写"的占位 */
const PLACEHOLDER_RE = /^(暂无|无|没有|未定|待定|不适用|无传统金手指|暂不采用|无)$/;

export function isFilled(value: unknown): boolean {
  return typeof value === 'string' && value.trim().length > 0 && !PLACEHOLDER_RE.test(value.trim());
}

/** 某阶段各项的当前值：分类与书名在 blueprint 上，其余在 stage_contents[stage].fields */
export function stageValues(project: IncubationProject, stage: IncubationStageKey): Record<string, string> {
  if (stage === 'category') {
    return {
      channel: String(project.blueprint.channel ?? ''),
      category: String(project.blueprint.category ?? ''),
    };
  }
  if (stage === 'title') {
    return {
      title: String(project.blueprint.title ?? ''),
      intro: String(project.blueprint.lead ?? project.blueprint.intro ?? ''),
    };
  }
  const fields = project.stage_contents?.[stage]?.fields ?? {};
  return Object.fromEntries(Object.entries(fields).map(([k, v]) => [k, String(v ?? '')]));
}

export interface StageProgress {
  done: number;
  total: number;
  min: number;
  /** 还没填的必填项（补齐按钮就补这一批） */
  missing: Array<{ key: string; label: string }>;
  /** 够不够格（够 min 就说明这一阶段的必填项已达标） */
  satisfied: boolean;
}

export function stageProgress(project: IncubationProject, req: StageRequirement): StageProgress {
  const values = stageValues(project, req.stage);
  const missing = req.fields.filter((f) => !isFilled(values[f.key]));
  const done = req.fields.length - missing.length;
  return { done, total: req.fields.length, min: req.min, missing, satisfied: done >= req.min };
}

/** 进度那句话：金手指是「四选二」，要把它说出来，否则用户不知道 1/4 已经够格 */
export function progressText(p: StageProgress): string {
  const need = p.min < p.total ? `需要 ${p.total} 项里至少 ${p.min} 项` : `需要 ${p.total} 项`;
  return `${need} · 已完成 ${p.done}/${p.total}`;
}

/** 把某一格滚进视野并聚焦。找不到就返回 null —— 不做"假装高亮过"的假动作 */
export function applyFieldHighlight(
  stage: IncubationStageKey,
  fieldKey: string,
  label: string,
  doc: Document = document
): HTMLElement | null {
  const controls = Array.from(
    doc.querySelectorAll<HTMLElement>('textarea, input:not([type="hidden"]):not([type="checkbox"]):not([type="radio"])')
  );
  let best: { el: HTMLElement; size: number } | null = null;
  for (const el of controls) {
    let box: HTMLElement | null = el.parentElement;
    for (let depth = 0; box && depth < 6; depth += 1, box = box.parentElement) {
      const text = box.textContent ?? '';
      if (label && text.includes(label) && text.length < 2000) {
        if (!best || text.length < best.size) best = { el, size: text.length };
        break;
      }
    }
  }
  if (!best) return null;
  const el = best.el;
  el.scrollIntoView?.({ block: 'center' });
  el.focus?.();
  el.setAttribute('data-qc-focus', `${stage}:${fieldKey}`);
  const prevOutline = el.style.outline;
  el.style.outline = '2px solid var(--ds-interactive-bg)';
  el.style.outlineOffset = '2px';
  window.setTimeout(() => {
    el.style.outline = prevOutline;
    el.removeAttribute('data-qc-focus');
  }, 2400);
  return el;
}

function clockText(d: Date): string {
  return d.toLocaleTimeString('zh-CN', { hour12: false });
}

/** 报告里的一条问题落在哪一格：阶段级问题就归到这一阶段第一个没填的项 */
export function fieldOfIssue(project: IncubationProject, issue: CompletenessIssue): { key: string; label: string } {
  const req = requirementsFor(project).find((r) => r.stage === issue.stage);
  if (!req) return { key: '', label: '' };
  if (issue.stage === 'title') {
    return issue.message.includes('简介') ? req.fields[1] : req.fields[0];
  }
  if (issue.stage === 'category') {
    return issue.message.includes('分类') ? req.fields[1] : req.fields[0];
  }
  const p = stageProgress(project, req);
  return p.missing[0] ?? req.fields[0];
}

export interface QualityCheckPanelProps {
  project: IncubationProject;
  /** 只保留给调用方表达主题意图：面板自身全部走令牌变量，深浅色由令牌切换 */
  isDark?: boolean;
  /** 切到目标阶段（页面负责把 current_stage 落库） */
  onNavigate: (stage: IncubationStageKey) => void;
  /** 补齐结果落库（Footer 注入 autoSave 通道）。不传就不给补齐按钮：用不了不渲染 */
  onFieldsFilled?: (stage: IncubationStageKey, fields: Record<string, string>) => void;
  /** 覆盖报告（不传就按 project 现算，补齐后自动跟着变） */
  report?: IncubationCheckReport | null;
}

export const QualityCheckPanel: React.FC<QualityCheckPanelProps> = ({
  project,
  onNavigate,
  onFieldsFilled,
  report: reportProp,
}) => {
  /** 手动重查：project 没变但别处改过内容时，也能把时间戳与结论重算一遍 */
  const [checkTick, setCheckTick] = useState(0);
  const report = useMemo(
    () => reportProp ?? checkIncubationCompleteness(project),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [reportProp, project, checkTick]
  );
  const [checkedAt, setCheckedAt] = useState<Date>(() => new Date());
  useEffect(() => {
    setCheckedAt(new Date());
  }, [report]);

  const [filling, setFilling] = useState<IncubationStageKey | null>(null);
  const [fillNote, setFillNote] = useState<Partial<Record<IncubationStageKey, string>>>({});
  const abortRef = useRef<AbortController | null>(null);
  useEffect(() => () => abortRef.current?.abort(), []);

  const blocking = report.blocking;
  const suggestions = report.suggestions;

  const requirements = requirementsFor(project);
  const groups = useMemo(
    () =>
      requirements.map((req) => ({
        req,
        progress: stageProgress(project, req),
        blocking: blocking.filter((b) => b.stage === req.stage),
        suggestions: suggestions.filter((s) => s.stage === req.stage),
      })).filter((g) => g.blocking.length + g.suggestions.length > 0),
    [project, blocking, suggestions]
  );

  const passedStages = useMemo(
    () => requirements.filter((req) => stageProgress(project, req).satisfied).length,
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [project]
  );

  const goto = useCallback(
    (issue: CompletenessIssue) => {
      const target = fieldOfIssue(project, issue);
      onNavigate(issue.stage);
      // 阶段面板要等这一帧渲染完才存在，所以下一轮再找控件
      window.setTimeout(() => applyFieldHighlight(issue.stage, target.key, target.label), 60);
    },
    [onNavigate, project]
  );

  const fillStage = useCallback(
    async (req: StageRequirement) => {
      if (!onFieldsFilled) return;
      const p = stageProgress(project, req);
      if (p.missing.length === 0) return;
      const prereq = checkStagePrereqs(project, req.stage);
      if (prereq.length > 0) {
        setFillNote((prev) => ({
          ...prev,
          [req.stage]: `先完成「${prereq.join('、')}」再补这一阶段——前置没内容时 AI 只能编。`,
        }));
        return;
      }
      setFilling(req.stage);
      setFillNote((prev) => ({ ...prev, [req.stage]: '' }));
      const controller = new AbortController();
      abortRef.current = controller;
      const wanted = new Set(p.missing.map((m) => m.key));
      try {
        const out = await generateStageModule(
          req.stage,
          p.missing.map((m) => {
            const s = req.sections.find((x) => x.key === m.key);
            return {
              key: m.key,
              label: s?.label ?? m.label,
              hint: s?.hint ?? '',
              placeholder: s?.placeholder ?? '',
              current: '',
              revise: false,
            };
          }),
          // 四个可补齐的阶段都是框架阶段（RoutedStage 内），与 FrameworkFieldsPanel 同一处口径
          buildIncubateContext(project, req.stage as RoutedStage),
          controller.signal
        );
        const written = Object.fromEntries(
          Object.entries(out.fields ?? {})
            .filter(([k, v]) => wanted.has(k) && isFilled(v))
            .map(([k, v]) => [k, String(v)])
        );
        if (Object.keys(written).length === 0) {
          setFillNote((prev) => ({ ...prev, [req.stage]: '这次没生成出能用的内容，稍后再试一次。' }));
          return;
        }
        onFieldsFilled(req.stage, written);
        setCheckTick((n) => n + 1);
        setFillNote((prev) => ({
          ...prev,
          [req.stage]: out.unfilled.length > 0
            ? `已补 ${Object.keys(written).length} 项；这次没写出来的：${out.unfilled.join('、')}`
            : `已补 ${Object.keys(written).length} 项，列表已按最新内容重算。`,
        }));
      } catch (err) {
        setFillNote((prev) => ({ ...prev, [req.stage]: zhErr(err instanceof Error ? err.message : err) }));
      } finally {
        setFilling(null);
        abortRef.current = null;
      }
    },
    [onFieldsFilled, project]
  );

  const muted = 'var(--ds-text-secondary)';
  const cardBg = 'var(--ds-bg-surface)';

  return (
    <div
      data-qc-panel
      style={{
        width: 'min(420px, calc(100vw - 48px))',
        maxHeight: 420,
        overflowY: 'auto',
        fontSize: 12,
        color: 'var(--ds-text-primary)',
      }}
    >
      {/* 顶部统计：阻断 / 提醒 / 检查时间 —— 数字全部现算 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          flexWrap: 'wrap',
          gap: 10,
          padding: '2px 0 8px',
          borderBottom: '1px solid var(--ds-border-subtle)',
        }}
      >
        <span data-qc-stat="blocking" style={{ color: blocking.length ? 'var(--ds-status-error-fg)' : 'var(--ds-status-success-fg)', fontWeight: 600 }}>
          <ExclamationCircleFilled /> 阻断 {blocking.length} 项
        </span>
        <span data-qc-stat="suggestions" style={{ color: suggestions.length ? 'var(--ds-status-warning-fg)' : muted, fontWeight: 600 }}>
          <WarningFilled /> 提醒 {suggestions.length} 项
        </span>
        <span data-qc-stat="passed" style={{ color: muted }}>
          已通过 {passedStages} / {requirements.length} 个阶段
        </span>
        <span data-qc-stat="checked-at" style={{ color: muted, marginLeft: 'auto' }}>
          检查于 {clockText(checkedAt)}
        </span>
        <Tooltip title="按当前内容重算一遍（在别的页面改过内容时用得上）">
          <Button
            size="small"
            type="text"
            icon={<ReloadOutlined />}
            data-qc-recheck
            onClick={() => {
              setCheckTick((n) => n + 1);
              setCheckedAt(new Date());
            }}
            style={{ fontSize: 12, height: 22, padding: '0 6px', color: muted }}
          >
            {QUALITY_CHECK_RECHECK}
          </Button>
        </Tooltip>
      </div>

      {/* 口径差：步骤条的勾 ≠ 这里的通过（同一句常量，步骤条那边也在用） */}
      <div data-qc-note style={{ margin: '8px 0', color: muted, lineHeight: 1.6 }}>
        {STAGE_CHECK_RULE}
      </div>

      {blocking.length === 0 && suggestions.length === 0 && (
        <div data-qc-empty style={{ padding: '10px 0', color: 'var(--ds-status-success-fg)', fontWeight: 600 }}>
          ✓ {QUALITY_CHECK_ALL_PASSED}
        </div>
      )}

      {groups.map(({ req, progress, blocking: rows, suggestions: tips }) => (
        <div
          key={req.stage}
          data-qc-group={req.stage}
          style={{
            marginBottom: 10,
            padding: '8px 10px',
            borderRadius: 10,
            background: cardBg,
            border: '1px solid var(--ds-border-subtle)',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
            <span style={{ fontWeight: 700 }}>{project.blueprint?.story_length === 'short' && req.stage === 'category' ? '短篇定位与题材' : project.blueprint?.story_length === 'short' && req.stage === 'title' ? '标题与导语' : project.blueprint?.story_length === 'short' && req.stage === 'characters' ? '核心人设与冲突' : project.blueprint?.story_length === 'short' && req.stage === 'outline' ? '节拍与反转大纲' : stageLabel(req.stage)}</span>
            {rows.length > 0 && (
              <span style={{ color: 'var(--ds-status-error-fg)' }}>阻断 {rows.length}</span>
            )}
            {tips.length > 0 && <span style={{ color: 'var(--ds-status-warning-fg)' }}>提醒 {tips.length}</span>}
            <span data-qc-progress={req.stage} style={{ color: muted, marginLeft: 'auto' }}>
              {progressText(progress)}
            </span>
          </div>

          {[...rows, ...tips].map((issue, idx) => {
            const field = fieldOfIssue(project, issue);
            const severity = idx < rows.length ? 'blocking' : 'suggestion';
            return (
              <button
                key={`${severity}-${idx}-${issue.message}`}
                type="button"
                data-qc-row
                data-severity={severity}
                data-stage={req.stage}
                data-field={field.key}
                onClick={() => goto(issue)}
                style={{
                  display: 'block',
                  width: '100%',
                  textAlign: 'left',
                  border: 'none',
                  cursor: 'pointer',
                  background: 'transparent',
                  padding: '3px 0',
                  color: severity === 'blocking' ? 'var(--ds-status-error-fg)' : 'var(--ds-status-warning-fg)',
                  fontSize: 12,
                  lineHeight: 1.55,
                }}
              >
                <span style={{ fontWeight: 600 }}>
                  {severity === 'blocking' ? '✕' : '!'} {issue.message}
                </span>
                <span style={{ color: muted }}>　→ 点这里去「{stageLabel(req.stage)}」补</span>
                <div style={{ color: muted }}>
                  {progressText(progress)}
                  {issue.hint ? `｜${issue.hint}` : ''}
                </div>
              </button>
            );
          })}

          {req.fillable && onFieldsFilled && progress.missing.length > 0 && (
            <Button
              size="small"
              type="text"
              data-qc-fill={req.stage}
              icon={filling === req.stage ? <LoadingOutlined /> : <ThunderboltOutlined />}
              disabled={filling === req.stage}
              onClick={() => void fillStage(req)}
              style={{ marginTop: 4, fontSize: 12, height: 24, padding: '0 6px', color: 'var(--ds-interactive-text)' }}
            >
              {filling === req.stage ? '正在补齐…（几分钟）' : QUALITY_CHECK_FILL_STAGE}
            </Button>
          )}
          {fillNote[req.stage] && (
            <div data-qc-fill-note={req.stage} style={{ color: muted, marginTop: 2 }}>
              {fillNote[req.stage]}
            </div>
          )}
        </div>
      ))}

      <div style={{ color: muted, lineHeight: 1.6 }}>
        「{QUALITY_CHECK_TERM}」只看必填项填没填全；写得对不对，还要看「孵化完成」阶段的 AI 检查。
      </div>
    </div>
  );
};

export default QualityCheckPanel;
