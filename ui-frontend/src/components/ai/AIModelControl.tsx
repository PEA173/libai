import React, { useEffect, useMemo, useState } from 'react';
import { BulbOutlined, CheckOutlined } from '@ant-design/icons';
import client, { unwrapData } from '@/api/client';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { ModelSelectDropdown } from './ModelSelectDropdown';
import {
  THINKING_STRENGTH,
  THINKING_AUTO,
  THINKING_OFF_LABEL,
} from '@/design-system/copy/plainCopy';
import { AUTO_EFFORT, GENERIC_MULTI_LEVELS } from '@/lib/effortSupport';
import { reasoningLevelLabel } from '@/lib/reasoning';

/**
 * 三个 AI 面板统一的模型与思考强度控制。
 *
 * 极简设计：
 * - 收起态单行展示 `模型名 · 思考档位`（如 `DeepSeek · 自动` / `· 关闭` / `· 低` / `· 中` / `· 高`）
 * - 展开后上半选模型，下半一行提供清晰的思考强度开关：自动 / 关闭 / 低 / 中 / 高（若模型声明 max 则补充 极高）
 * - 不发后台探针、不静默覆盖用户选择、不展示「想 / 不想」或冗长说明面板
 */

const DECLARABLE_EFFORTS = ['low', 'medium', 'high', 'max'];
const EFFORT_OFF = 'off';

type EffortsMap = Record<string, string[]>;

let effortsCache: EffortsMap | null = null;
let effortsLoading: Promise<EffortsMap> | null = null;

function sanitizeEfforts(raw: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  const out: string[] = [];
  raw.forEach((item) => {
    const value = String(item ?? '').trim().toLowerCase();
    if (DECLARABLE_EFFORTS.includes(value) && !out.includes(value)) out.push(value);
  });
  return out;
}

function fetchEffortsMap(): Promise<EffortsMap> {
  if (effortsCache) return Promise.resolve(effortsCache);
  if (effortsLoading) return effortsLoading;
  effortsLoading = client
    .get('/ai/models')
    .then((resp) => {
      const payload = unwrapData<{ configuredModels?: Record<string, unknown>[] }>(resp);
      const list = Array.isArray(payload?.configuredModels) ? payload!.configuredModels! : [];
      const map: EffortsMap = {};
      list.forEach((item) => {
        const efforts = sanitizeEfforts(item?.reasoning_efforts ?? item?.reasoningEfforts);
        [item?.config_id, item?.configId, item?.model_id, item?.modelId, item?.id].forEach((key) => {
          if (typeof key === 'string' && key) map[key] = efforts;
        });
      });
      effortsCache = map;
      return map;
    })
    .catch((err) => {
      effortsLoading = null;
      console.warn('[AIModelControl] 拉取模型推理档位失败，使用标准档位', err);
      return {} as EffortsMap;
    });
  return effortsLoading;
}

const EffortChip: React.FC<{
  value: string;
  label: string;
  title: string;
  selected: boolean;
  onSelect: (value: string) => void;
  testId?: string;
}> = ({ value, label, title, selected, onSelect, testId = 'effort-chip' }) => (
  <button
    type="button"
    data-testid={testId}
    data-effort={value}
    data-selected={selected ? 'true' : 'false'}
    aria-pressed={selected}
    title={title}
    onClick={() => onSelect(value)}
    style={{
      display: 'inline-flex',
      alignItems: 'center',
      gap: 4,
      padding: '2px 8px',
      borderRadius: 999,
      border: '1px solid ' + (selected ? 'var(--ds-status-success-border)' : 'var(--ds-border-subtle)'),
      backgroundColor: selected ? 'var(--ds-status-success-bg)' : 'transparent',
      color: selected ? 'var(--ds-status-success-fg)' : 'var(--ds-text-secondary)',
      fontSize: 12,
      fontWeight: selected ? 600 : 400,
      cursor: 'pointer',
      whiteSpace: 'nowrap',
      lineHeight: 1.5,
    }}
  >
    {selected && <CheckOutlined style={{ fontSize: 10 }} />}
    <span>{label}</span>
  </button>
);

export function shortModelLabel(name: string | null | undefined): string {
  const full = String(name || '').trim();
  if (!full) return '';
  const slash = full.lastIndexOf('/');
  const head = slash >= 0 ? full.slice(0, slash + 1) : '';
  const tail = slash >= 0 ? full.slice(slash + 1) : full;
  const parts = tail.split('-').filter((p) => p.length > 0);
  const short = parts.length > 2 ? parts.slice(0, 2).join('-') : tail;
  return head + short;
}

const LEVEL_HINTS: Record<string, string> = {
  auto: '自动：按问题复杂度自动决定是否开启深度思考',
  off: '关闭思考：直接快速回复',
  low: '低：开启思考，不附加要求',
  medium: '中：开启思考，并要求先列要点再作答（提示层区分）',
  high: '高：开启思考，并要求列要点后自查一遍（提示层区分）',
  max: '极高：模型声明的最大档，按声明发送',
};

export const AIModelControl: React.FC<{
  isDark?: boolean;
  modelId?: string | null;
  onChange?: (modelId: string) => void;
  capabilityFilter?: 'chat' | 'image' | 'video';
  size?: 'small' | 'middle';
  style?: React.CSSProperties;
  dense?: boolean;
}> = ({ isDark = false, modelId, onChange, capabilityFilter = 'chat', size = 'small', style, dense = false }) => {
  const models = useSettingsStore((s) => s.models);
  const currentModelId = useSettingsStore((s) => s.currentModelId);
  const reasoningEffort = useSettingsStore((s) => s.reasoningEffort);
  const setReasoningEffort = useSettingsStore((s) => s.setReasoningEffort);
  const [effortsMap, setEffortsMap] = useState<EffortsMap>(() => effortsCache ?? {});

  useEffect(() => {
    if (effortsCache) {
      setEffortsMap(effortsCache);
      return;
    }
    let cancelled = false;
    fetchEffortsMap().then((map) => {
      if (!cancelled) setEffortsMap(map);
    });
    return () => {
      cancelled = true;
    };
  }, [models.length]);

  const activeId = modelId || currentModelId;
  const storeModel = useMemo(
    () => (activeId ? models.find((m) => m.id === activeId) : undefined),
    [models, activeId],
  );

  // 标准档位：若模型有合法声明则按声明，否则统一提供标准三档（低/中/高）
  const levels = useMemo(() => {
    if (Array.isArray(storeModel?.reasoningEfforts)) {
      const clean = sanitizeEfforts(storeModel.reasoningEfforts);
      if (clean.length > 0) return clean;
    }
    const fromApi = activeId ? effortsMap[activeId] : undefined;
    if (fromApi && fromApi.length > 0) return fromApi;
    return [...GENERIC_MULTI_LEVELS];
  }, [storeModel, effortsMap, activeId]);

  const hasModel = Boolean(activeId);
  const declaredLevels = Boolean(
    (Array.isArray(storeModel?.reasoningEfforts) && sanitizeEfforts(storeModel.reasoningEfforts).length > 0)
    || (activeId && effortsMap[activeId] && effortsMap[activeId].length > 0),
  );

  // 仅当未选过（空串）时默认落成 auto；绝不私自覆盖用户已选的档位
  useEffect(() => {
    if (!hasModel) return;
    if (reasoningEffort === '') {
      setReasoningEffort(AUTO_EFFORT);
      return;
    }
    if (reasoningEffort === AUTO_EFFORT || reasoningEffort === EFFORT_OFF) return;
    if (!levels.includes(reasoningEffort)) {
      setReasoningEffort(AUTO_EFFORT);
    }
  }, [hasModel, reasoningEffort, levels, setReasoningEffort]);

  const autoSelected = reasoningEffort === AUTO_EFFORT || reasoningEffort === '';
  const offSelected = reasoningEffort === EFFORT_OFF;
  const levelSelected = !autoSelected && !offSelected && levels.includes(reasoningEffort)
    ? reasoningEffort
    : '';

  const currentLabel = autoSelected
    ? THINKING_AUTO
    : offSelected
      ? THINKING_OFF_LABEL
      : levelSelected
        ? reasoningLevelLabel(levelSelected)
        : THINKING_AUTO;

  const section = hasModel ? (
    <div
      data-testid="model-effort-section"
      style={{
        borderTop: '1px solid var(--ds-border-subtle)',
        padding: '8px 10px',
        display: 'flex',
        flexDirection: 'column',
        gap: 6,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 5, color: 'var(--ds-text-tertiary)', fontSize: 11 }}>
        <BulbOutlined style={{ fontSize: 12 }} />
        <span>{THINKING_STRENGTH}</span>
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5 }}>
        <EffortChip
          value={AUTO_EFFORT}
          label={THINKING_AUTO}
          title={LEVEL_HINTS.auto}
          selected={autoSelected}
          onSelect={setReasoningEffort}
        />
        <EffortChip
          value={EFFORT_OFF}
          label={THINKING_OFF_LABEL}
          title={LEVEL_HINTS.off}
          selected={offSelected}
          onSelect={setReasoningEffort}
        />
        {levels.map((level) => (
          <EffortChip
            key={level}
            value={level}
            label={reasoningLevelLabel(level)}
            title={LEVEL_HINTS[level] || reasoningLevelLabel(level)}
            selected={levelSelected === level}
            onSelect={setReasoningEffort}
          />
        ))}
      </div>
      <div data-testid="effort-truth-note" style={{ color: 'var(--ds-text-tertiary)', fontSize: 11, lineHeight: 1.5 }}>
        {declaredLevels
          ? '该模型声明了思考档位，按声明发送；中/高另外附带列要点/自查的提示要求。'
          : '该模型未声明原生思考档位：低/中/高主要靠提示要求区分（中=先列要点，高=列要点后自查），不是模型自带的推理量档位。'}
      </div>
    </div>
  ) : null;

  const suffix = hasModel ? (
    <span
      data-testid="effort-current-label"
      data-effort={autoSelected ? AUTO_EFFORT : offSelected ? EFFORT_OFF : levelSelected}
      style={{
        color: 'var(--ds-text-tertiary)',
        fontSize: size === 'small' ? 11 : 12,
        whiteSpace: 'nowrap',
        overflow: 'hidden',
        textOverflow: 'ellipsis',
      }}
    >
      {dense ? '' : '· '}
      {currentLabel}
    </span>
  ) : null;

  return (
    <div
      data-testid="ai-model-control"
      style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, ...style }}
    >
      <ModelSelectDropdown
        isDark={isDark}
        value={modelId}
        onChange={onChange}
        capabilityFilter={capabilityFilter}
        size={size}
        section={section}
        suffix={suffix}
        displayName={shortModelLabel((storeModel as { name?: string; model?: string } | undefined)?.name
          || (storeModel as { model?: string } | undefined)?.model)}
        dense={dense}
        style={{ flex: 1, minWidth: 0 }}
      />
    </div>
  );
};

export default AIModelControl;
