/* ========================================
 * ShortcutsSection — 设置页「快捷键」分区 + 快捷键清单页（T-473 · 审计 D1-4）
 *
 * 一张表回答三件事：有哪些快捷键（分组）、当前生效的组合是什么（默认/自定义）、
 * 怎么改（点「改键」录制、Esc 取消、撞别人就拒绝保存）。清单的**数据**全部来自
 * hooks/useKeyboardShortcuts 的 SHORTCUT_REGISTRY——这里不复制第二份键位表。
 *
 * 录制态故意不用 window keydown：那一处已经被注册表单例监听占住（全仓唯一），
 * 这里用 React 的 onKeyDown + stopPropagation，录制期间不会顺带触发别的快捷键。
 * ======================================== */
import { useEffect, useMemo, useRef, useState } from 'react';
import { EmptyState } from '@/design-system/feedback';
import { Button, Input, Tag, Typography } from 'antd';
import { useSettingsStore } from '../../stores/useSettingsStore';
import {
  SHORTCUT_REGISTRY,
  comboFromEvent,
  effectiveCombo,
  findComboConflict,
  findCrossScopeCombos,
  formatCombo,
  isCustomized,
  isMacPlatform,
  validateCombo,
  type ShortcutDefinition,
} from '../../hooks/useKeyboardShortcuts';
import {
  SHORTCUTS_EMPTY,
  SHORTCUTS_HINT,
  SHORTCUTS_SEARCH_PLACEHOLDER,
  SHORTCUTS_TITLE,
  SHORTCUT_CANCEL,
  SHORTCUT_COL_ACTION,
  SHORTCUT_COL_KEYS,
  SHORTCUT_CONFLICT_HINT,
  SHORTCUT_EDIT,
  SHORTCUT_NEEDS_MODIFIER_HINT,
  SHORTCUT_RECORDING_HINT,
  SHORTCUT_RESET_ALL,
  SHORTCUT_RESET_DEFAULT,
  SHORTCUT_SOURCE_CUSTOM,
} from '../../design-system/copy/plainCopy';

const { Text } = Typography;

interface ShortcutRow extends ShortcutDefinition {
  combo: string;
  customized: boolean;
  label: string;
}

/** 分组顺序按注册表首次出现的顺序，不在 UI 里另写一份 */
function groupOrder(): string[] {
  const seen: string[] = [];
  for (const def of SHORTCUT_REGISTRY) {
    if (!seen.includes(def.group)) seen.push(def.group);
  }
  return seen;
}

export function ShortcutsSection() {
  const overrides = useSettingsStore((s) => s.shortcutOverrides);
  const setShortcutOverride = useSettingsStore((s) => s.setShortcutOverride);
  const resetShortcut = useSettingsStore((s) => s.resetShortcut);
  const resetAllShortcuts = useSettingsStore((s) => s.resetAllShortcuts);
  const [query, setQuery] = useState('');
  const [recordingId, setRecordingId] = useState<string | null>(null);
  const [hint, setHint] = useState('');
  const recordingRef = useRef<HTMLDivElement | null>(null);
  const isMac = isMacPlatform();

  /** 录制框要真的拿到焦点，否则用户按下去什么都没有发生（div 的 autoFocus 不可靠） */
  useEffect(() => {
    if (recordingId) recordingRef.current?.focus();
  }, [recordingId]);

  const rows: ShortcutRow[] = useMemo(
    () => SHORTCUT_REGISTRY.map((def) => ({
      ...def,
      combo: effectiveCombo(def.id, overrides),
      customized: isCustomized(def.id, overrides),
      label: formatCombo(effectiveCombo(def.id, overrides), isMac),
    })),
    [overrides, isMac],
  );

  const q = query.trim().toLowerCase();
  const visible = rows.filter((row) => !q
    || row.description.toLowerCase().includes(q)
    || row.group.toLowerCase().includes(q)
    || row.label.toLowerCase().includes(q)
    || row.combo.toLowerCase().includes(q));

  const startRecording = (id: string) => {
    setRecordingId(id);
    setHint('');
  };

  const stopRecording = () => {
    setRecordingId(null);
    setHint('');
  };

  /** 录制：Esc 取消；不合法/冲突就留在录制态并给一句中性提示，绝不静默存下去 */
  const handleRecordKey = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (!recordingId) return;
    // 录制期间这一下不能漏到窗口级注册表（否则按 Mod+, 会顺手把设置页再跳一次）
    event.preventDefault();
    event.stopPropagation();
    if (event.key === 'Escape') {
      stopRecording();
      return;
    }
    const combo = comboFromEvent(event.nativeEvent);
    if (!combo) return;
    const verdict = validateCombo(combo);
    if (!verdict.ok) {
      setHint(verdict.reason === 'needs-modifier' ? SHORTCUT_NEEDS_MODIFIER_HINT : SHORTCUT_RECORDING_HINT);
      return;
    }
    const conflict = findComboConflict(recordingId, combo, overrides);
    if (conflict) {
      setHint(SHORTCUT_CONFLICT_HINT);
      return;
    }
    const cross = findCrossScopeCombos(recordingId, combo, overrides);
    setShortcutOverride(recordingId, combo);
    setRecordingId(null);
    // 跨 scope 同键能存，但不能装没事：明说还和谁同键、谁先触发
    setHint(cross.length > 0
      ? `已保存。注意：这个组合还用于「${cross.map((d) => d.description).join('」「')}」，不同位置按先后顺序触发，排在前面的先到。`
      : '');
  };

  const renderRow = (row: ShortcutRow) => {
    const isRecording = recordingId === row.id;
    return (
      <div
        key={row.id}
        data-testid={'shortcut-row-' + row.id}
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 12,
          padding: '10px 0',
          borderBottom: '1px solid var(--ds-separator)',
        }}
      >
        <Text style={{ flex: 1, minWidth: 120, color: 'var(--ds-text-primary)' }}>{row.description}</Text>
        {isRecording ? (
          <div
            ref={recordingRef}
            tabIndex={0}
            role="textbox"
            aria-label={SHORTCUT_RECORDING_HINT}
            data-testid={'shortcut-recording-' + row.id}
            onKeyDown={handleRecordKey}
            style={{
              minWidth: 180,
              padding: '4px 8px',
              borderRadius: 6,
              border: '1px dashed var(--ds-accent)',
              color: 'var(--ds-accent)',
              fontSize: 12,
            }}
          >
            {SHORTCUT_RECORDING_HINT}
          </div>
        ) : (
          <span data-testid={'shortcut-combo-' + row.id} style={{ minWidth: 180, display: 'inline-flex', gap: 4, flexWrap: 'wrap' }}>
            {row.label.split('+').map((key, i) => (
              <kbd key={i} style={{ fontFamily: 'monospace', fontSize: 11, padding: '1px 6px', borderRadius: 4, border: '1px solid var(--ds-border)', borderBottomWidth: 2, background: 'var(--ds-bg-subtle)', color: 'var(--ds-text-primary)' }}>{key.trim()}</kbd>
            ))}
          </span>
        )}
        {row.customized ? (
          <Tag data-testid={'shortcut-source-' + row.id} style={{ marginRight: 0 }}>
            {SHORTCUT_SOURCE_CUSTOM}
          </Tag>
        ) : (
          <span style={{ minWidth: 44 }} />
        )}
        <Button size="small" data-testid={'shortcut-record-' + row.id} onClick={() => (isRecording ? stopRecording() : startRecording(row.id))}>
          {isRecording ? SHORTCUT_CANCEL : SHORTCUT_EDIT}
        </Button>
        {row.customized ? (
          <Button size="small" data-testid={'shortcut-reset-' + row.id} onClick={() => resetShortcut(row.id)}>
            {SHORTCUT_RESET_DEFAULT}
          </Button>
        ) : null}
      </div>
    );
  };

  return (
    <div data-testid="shortcuts-section" style={{}}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 8, flexWrap: 'wrap' }}>
        <span style={{ fontSize: 13, color: 'var(--ds-text-primary)' }}>{SHORTCUTS_TITLE}</span>
        <Input
          allowClear
          size="small"
          data-testid="shortcut-search"
          placeholder={SHORTCUTS_SEARCH_PLACEHOLDER}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          style={{ maxWidth: 280 }}
        />
        <Button size="small" data-testid="shortcut-reset-all" onClick={() => { resetAllShortcuts(); stopRecording(); }}>
          {SHORTCUT_RESET_ALL}
        </Button>
      </div>
      <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 8 }}>{SHORTCUTS_HINT}</Text>
      {hint ? (
        <Text data-testid="shortcut-hint" style={{ fontSize: 12, display: 'block', marginBottom: 8, color: 'var(--ds-text-secondary)' }}>
          {hint}
        </Text>
      ) : null}
      <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', display: 'flex', gap: 12, paddingBottom: 4 }}>
        <span style={{ flex: 1 }}>{SHORTCUT_COL_ACTION}</span>
        <span style={{ minWidth: 180 }}>{SHORTCUT_COL_KEYS}</span>
      </div>
      {visible.length === 0 ? (
        <EmptyState icon="library" title={SHORTCUTS_EMPTY} size="compact" />
      ) : (
        groupOrder().map((group) => {
          const groupRows = visible.filter((row) => row.group === group);
          if (groupRows.length === 0) return null;
          return (
            <div key={group} data-testid={'shortcut-group-' + group} style={{ marginTop: 8 }}>
              <Text style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', display: 'block', marginBottom: 4 }}>{group}</Text>
              {groupRows.map(renderRow)}
            </div>
          );
        })
      )}
    </div>
  );
}

export default ShortcutsSection;
