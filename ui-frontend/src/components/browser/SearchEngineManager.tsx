/**
 * SearchEngineManager.tsx — 「管理搜索引擎」弹层（T-448）
 *
 * 用户原话「上面的搜索引擎不能删除或新增（比如删除百度，增加番茄小说）」。
 * 这里只做一件事：把引擎当成**可编辑的一行配置**（名称 + 带 %s 的地址模板），
 * 增 / 删 / 改 / 排序 / 设为默认全部落在同一个列表上，保存后写 localStorage。
 *
 * 校验只有一条硬规则：地址模板必须含 %s。没有 %s 的「搜索地址」只是打开一个固定
 * 页面，用户点了会以为搜索坏了 —— 所以在添加与保存时都拦。
 */
import { useEffect, useState } from 'react';
import { Button, Input, Modal, Tooltip, type ButtonProps } from 'antd';
import {
  ArrowDownOutlined,
  ArrowUpOutlined,
  DeleteOutlined,
  StarFilled,
  StarOutlined,
} from '@ant-design/icons';
import {
  DEFAULT_SEARCH_ENGINES,
  SEARCH_ENGINE_PRESETS,
  createEngineId,
  nextDefaultEngineId,
  templateError,
  type SearchEngine,
} from './searchEngines';
import {
  BROWSER_ENGINE_ADD,
  BROWSER_ENGINE_ADD_SECTION,
  BROWSER_ENGINE_CANCEL,
  BROWSER_ENGINE_DELETE,
  BROWSER_ENGINE_DIALOG_TITLE,
  BROWSER_ENGINE_EMPTY_NOTICE,
  BROWSER_ENGINE_IS_DEFAULT,
  BROWSER_ENGINE_LABEL_FIELD,
  BROWSER_ENGINE_LABEL_PLACEHOLDER,
  BROWSER_ENGINE_LIST_NAME,
  BROWSER_ENGINE_MOVE_DOWN,
  BROWSER_ENGINE_MOVE_UP,
  BROWSER_ENGINE_PRESETS,
  BROWSER_ENGINE_RESTORE_DEFAULT,
  BROWSER_ENGINE_SAVE,
  BROWSER_ENGINE_SET_DEFAULT,
  BROWSER_ENGINE_TEMPLATE_FIELD,
  BROWSER_ENGINE_TEMPLATE_HINT,
  BROWSER_ENGINE_TEMPLATE_PLACEHOLDER,
} from '@/design-system/copy/plainCopy';

export interface SearchEngineManagerProps {
  open: boolean;
  engines: SearchEngine[];
  defaultEngineId: string;
  onClose: () => void;
  onSave: (engines: SearchEngine[], defaultEngineId: string) => void;
}

const ROW_INPUT_WIDTH = 420;

export default function SearchEngineManager({
  open,
  engines,
  defaultEngineId,
  onClose,
  onSave,
}: SearchEngineManagerProps) {
  const [draft, setDraft] = useState<SearchEngine[]>([]);
  const [draftDefault, setDraftDefault] = useState('');
  const [newLabel, setNewLabel] = useState('');
  const [newTemplate, setNewTemplate] = useState('');
  const [error, setError] = useState('');

  // 每次打开都以「当前生效的配置」为草稿；关掉的改动不落库（改坏了还能取消）
  useEffect(() => {
    if (!open) return;
    setDraft(engines.map((e) => ({ ...e })));
    setDraftDefault(defaultEngineId);
    setNewLabel('');
    setNewTemplate('');
    setError('');
  }, [open, engines, defaultEngineId]);

  const patchRow = (id: string, patch: Partial<SearchEngine>) => {
    setDraft((cur) => cur.map((e) => (e.id === id ? { ...e, ...patch } : e)));
    setError('');
  };

  const removeRow = (id: string) => {
    setDraft((cur) => {
      const next = cur.filter((e) => e.id !== id);
      setDraftDefault((curDefault) => nextDefaultEngineId(next, id, curDefault));
      return next;
    });
    setError('');
  };

  const moveRow = (index: number, delta: number) => {
    setDraft((cur) => {
      const to = index + delta;
      if (to < 0 || to >= cur.length) return cur;
      const next = [...cur];
      [next[index], next[to]] = [next[to], next[index]];
      return next;
    });
  };

  const addEngine = (label: string, urlTemplate: string) => {
    const cleanLabel = label.trim();
    const cleanTemplate = urlTemplate.trim();
    if (!cleanLabel) {
      setError('请给这个引擎起个名字');
      return;
    }
    const problem = templateError(cleanTemplate);
    if (problem) {
      setError(problem);
      return;
    }
    setDraft((cur) => [
      ...cur,
      { id: createEngineId(cleanLabel, cur), label: cleanLabel, urlTemplate: cleanTemplate },
    ]);
    setNewLabel('');
    setNewTemplate('');
    setError('');
  };

  const addPreset = (preset: SearchEngine) => {
    const exists = draft.some((e) => e.urlTemplate === preset.urlTemplate);
    if (exists) {
      setError(`「${preset.label}」已经在列表里了`);
      return;
    }
    const id = draft.some((e) => e.id === preset.id) ? createEngineId(preset.label, draft) : preset.id;
    setDraft((cur) => [...cur, { ...preset, id }]);
    setError('');
  };

  const restoreDefaults = () => {
    setDraft(DEFAULT_SEARCH_ENGINES.map((e) => ({ ...e })));
    setDraftDefault(DEFAULT_SEARCH_ENGINES[0].id);
    setError('');
  };

  const handleSave = () => {
    for (const row of draft) {
      if (!row.label.trim()) {
        setError('每个引擎都要有名字');
        return;
      }
      const problem = templateError(row.urlTemplate);
      if (problem) {
        setError(`「${row.label}」的地址模板不对：${problem}`);
        return;
      }
    }
    const resolvedDefault = draft.some((e) => e.id === draftDefault) ? draftDefault : (draft[0]?.id ?? '');
    onSave(
      draft.map((e) => ({ ...e, label: e.label.trim(), urlTemplate: e.urlTemplate.trim() })),
      resolvedDefault,
    );
  };

  return (
    <Modal
      open={open}
      onCancel={onClose}
      onOk={handleSave}
      title={BROWSER_ENGINE_DIALOG_TITLE}
      okText={BROWSER_ENGINE_SAVE}
      cancelText={BROWSER_ENGINE_CANCEL}
      okButtonProps={{ 'data-testid': 'browser-engine-save' } as ButtonProps}
      cancelButtonProps={{ 'data-testid': 'browser-engine-cancel' } as ButtonProps}
      width={560}
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14, padding: '8px 0' }}>
        <div
          data-testid="browser-engine-list"
          role="list"
          aria-label={BROWSER_ENGINE_LIST_NAME}
          style={{ display: 'flex', flexDirection: 'column', gap: 10 }}
        >
          {draft.map((row, index) => (
            <div
              key={row.id}
              role="listitem"
              data-testid="browser-engine-row"
              data-engine-id={row.id}
              style={{
                display: 'flex',
                alignItems: 'center',
                gap: 6,
                padding: 8,
                borderRadius: 10,
                background: 'var(--ds-canvas-secondary)',
              }}
            >
              <Input
                size="small"
                data-testid="browser-engine-row-label"
                aria-label={`${row.label} ${BROWSER_ENGINE_LABEL_FIELD}`}
                value={row.label}
                onChange={(e) => patchRow(row.id, { label: e.target.value })}
                maxLength={24}
                style={{ width: 110, flexShrink: 0 }}
              />
              <Input
                size="small"
                data-testid="browser-engine-row-template"
                aria-label={`${row.label} ${BROWSER_ENGINE_TEMPLATE_FIELD}`}
                value={row.urlTemplate}
                onChange={(e) => patchRow(row.id, { urlTemplate: e.target.value })}
                style={{ flex: 1, minWidth: 0 }}
              />
              <Tooltip title={row.id === draftDefault ? BROWSER_ENGINE_IS_DEFAULT : BROWSER_ENGINE_SET_DEFAULT}>
                <Button
                  type="text"
                  size="small"
                  data-testid="browser-engine-row-default"
                  aria-label={row.id === draftDefault ? BROWSER_ENGINE_IS_DEFAULT : BROWSER_ENGINE_SET_DEFAULT}
                  aria-pressed={row.id === draftDefault}
                  icon={row.id === draftDefault ? <StarFilled /> : <StarOutlined />}
                  onClick={() => setDraftDefault(row.id)}
                />
              </Tooltip>
              <Tooltip title={BROWSER_ENGINE_MOVE_UP}>
                <Button
                  type="text"
                  size="small"
                  data-testid="browser-engine-row-up"
                  aria-label={BROWSER_ENGINE_MOVE_UP}
                  disabled={index === 0}
                  icon={<ArrowUpOutlined />}
                  onClick={() => moveRow(index, -1)}
                />
              </Tooltip>
              <Tooltip title={BROWSER_ENGINE_MOVE_DOWN}>
                <Button
                  type="text"
                  size="small"
                  data-testid="browser-engine-row-down"
                  aria-label={BROWSER_ENGINE_MOVE_DOWN}
                  disabled={index === draft.length - 1}
                  icon={<ArrowDownOutlined />}
                  onClick={() => moveRow(index, 1)}
                />
              </Tooltip>
              <Tooltip title={BROWSER_ENGINE_DELETE}>
                <Button
                  type="text"
                  size="small"
                  danger
                  data-testid="browser-engine-row-remove"
                  aria-label={BROWSER_ENGINE_DELETE}
                  icon={<DeleteOutlined />}
                  onClick={() => removeRow(row.id)}
                />
              </Tooltip>
            </div>
          ))}
        </div>

        {draft.length === 0 && (
          <div data-testid="browser-engine-empty" style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
            {BROWSER_ENGINE_EMPTY_NOTICE}
          </div>
        )}

        <div style={{ borderTop: '1px solid var(--ds-separator)', paddingTop: 12 }}>
          <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 8 }}>{BROWSER_ENGINE_ADD_SECTION}</div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            <Input
              size="small"
              data-testid="browser-engine-add-label"
              placeholder={BROWSER_ENGINE_LABEL_PLACEHOLDER}
              aria-label={BROWSER_ENGINE_LABEL_FIELD}
              value={newLabel}
              onChange={(e) => setNewLabel(e.target.value)}
              maxLength={24}
              style={{ width: 140 }}
            />
            <Input
              size="small"
              data-testid="browser-engine-add-template"
              placeholder={BROWSER_ENGINE_TEMPLATE_PLACEHOLDER}
              aria-label={BROWSER_ENGINE_TEMPLATE_FIELD}
              value={newTemplate}
              onChange={(e) => setNewTemplate(e.target.value)}
              onPressEnter={() => addEngine(newLabel, newTemplate)}
              style={{ width: ROW_INPUT_WIDTH, maxWidth: '100%', flex: 1, minWidth: 180 }}
            />
            <Button
              size="small"
              type="primary"
              data-testid="browser-engine-add-submit"
              onClick={() => addEngine(newLabel, newTemplate)}
            >
              {BROWSER_ENGINE_ADD}
            </Button>
          </div>
          <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginTop: 6 }}>
            {BROWSER_ENGINE_TEMPLATE_HINT}
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 10, flexWrap: 'wrap' }}>
            <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>{BROWSER_ENGINE_PRESETS}</span>
            {SEARCH_ENGINE_PRESETS.map((preset) => (
              <Button
                key={preset.engine.id}
                size="small"
                data-testid={`browser-engine-preset-${preset.engine.id}`}
                title={preset.hint}
                onClick={() => addPreset(preset.engine)}
              >
                {preset.label}
              </Button>
            ))}
            <Button size="small" data-testid="browser-engine-restore" onClick={restoreDefaults}>
              {BROWSER_ENGINE_RESTORE_DEFAULT}
            </Button>
          </div>

          {error && (
            <div
              data-testid="browser-engine-error"
              role="alert"
              style={{ fontSize: 12, color: 'var(--ds-danger)', marginTop: 8 }}
            >
              {error}
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
}
