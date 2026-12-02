import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Modal, Input, Button, Checkbox, Typography, theme,
} from 'antd';
import { SearchOutlined } from '@ant-design/icons';

const { Text } = Typography;

export interface ModelPickerItem {
  id: string;
  /** 展示全名（进 title 悬停）；缺省按 id 渲染，不编造 */
  name?: string;
  /**
   * 行的唯一键；缺省用 id。
   * 多提供商混合拉取时同一 model id 可能来自不同商，靠它区分两行。
   */
  uid?: string;
  /** 来源提供商 key（多提供商混合时用于每行标注来源；缺省不显示来源列） */
  provider?: string;
  /** 来源提供商的展示名（缺省回退 provider） */
  providerName?: string;
}

export interface ModelPickerModalProps {
  open: boolean;
  /** 本次拉取回来的全部候选模型（顺序即展示顺序） */
  models: ModelPickerItem[];
  /**
   * 已连接（已在目录/配置里）的 model id：**留在候选里**，勾着 + 标「已添加」。
   *
   * T-464 改口径（用户原话「已添加的模型无法取消勾选」）：
   *   · T-457 曾把已添加项做成「勾选 + disabled」，理由是"本弹窗是添加语义"；
   *     用户明确要能取消勾选 ⇒ 现在可点：取消勾选 = 标记「待移除」，**不立刻删**；
   *   · 真正落库只发生在点保存（ModelManagerModal 的保存链路）+ 一次移除确认之后；
   *   · 「全选/取消全选」仍然只作用于未添加项，避免一键把已连接的勾掉；
   *   · 行尾标签保留「已添加」（说明它现在已连接），取消勾选后变「待移除」。
   */
  existingIds?: string[];
  onCancel: () => void;
  /**
   * 确认：第一个参数是本次**要新增**的模型，第二个参数是用户取消勾选、
   * 标记为**待移除**的已添加模型。移除只是意图，落库由调用方的保存链路决定。
   */
  onConfirm: (picked: ModelPickerItem[], removed?: ModelPickerItem[]) => void;
}

export const PICKER_TITLE = '选择要添加的模型';
export const PICKER_HINT = '以下是模型提供商的可用模型，勾选要添加的模型。';
export const PICKER_SEARCH_PLACEHOLDER = '搜索模型';
export const PICKER_ADD_SELECTED = '添加所选';
export const PICKER_SAVE_CHANGES = '保存更改';
export const PICKER_SELECT_ALL = '全选';
export const PICKER_UNSELECT_ALL = '取消全选';
export const PICKER_NO_MATCH = '没有匹配的模型';
export const PICKER_NO_CANDIDATES = '这家没有返回模型';
export const PICKER_ALL_ADDED = '这些模型都已在列表里';
/** 行尾状态标注：这一条已经连上了 */
export const PICKER_ADDED_LABEL = '已添加';
/** 行尾状态标注：这一条被取消勾选、保存后才会真的移除 */
export const PICKER_REMOVE_LABEL = '待移除';
/** 取消勾选已添加项的口径说明（只在确实有已添加项时出现） */
export const PICKER_REMOVE_HINT = '取消勾选已添加的模型 = 保存时移除它，点保存后才会生效。';

/** 只有新增 ⇒ 「添加所选(N)」 */
export const pickerAddLabel = (n: number): string => PICKER_ADD_SELECTED + '(' + String(n) + ')';
/** 只有移除 ⇒ 「保存更改（移除 M）」 */
export const pickerRemoveLabel = (m: number): string =>
  PICKER_SAVE_CHANGES + '（移除 ' + String(m) + '）';
/** 两者都有 ⇒ 合并计数「保存更改（新增 N / 移除 M）」 */
export const pickerChangeLabel = (n: number, m: number): string =>
  PICKER_SAVE_CHANGES + '（新增 ' + String(n) + ' / 移除 ' + String(m) + '）';

const norm = (s: string): string => s.trim().toLowerCase();

/** 提取模型 id 的首字母分组键（A–Z，其余归入 #） */
const initialLetterOf = (id: string): string => {
  const ch = id.trim().charAt(0).toUpperCase();
  return ch >= 'A' && ch <= 'Z' ? ch : '#';
};

/** 候选行 = 本次拉回来的模型 + 已在目录里的标记（missingFromRemote = 服务商已不再返回，可能已下架） */
type PickerRow = ModelPickerItem & { added: boolean; missingFromRemote?: boolean };

/** 行的唯一键：多提供商混合时同 id 不同商是两个可勾项 */
const keyOf = (m: ModelPickerItem): string => m.uid || m.id;

/**
 * 「选择要添加的模型」对话框（T-422：与 DSH 本体 ModelListEditor 的 fetch 弹窗对齐）。
 *
 * 本体口径（packages/client/ui-settings-models/src/client/ModelListEditor.tsx）：
 * 1. 顶部只有「搜索框 + 全选/取消全选」，全选按钮文案随可见项是否全勾**动态切换**，
 *    无可见项时 disabled（:438-446）；
 * 2. 行只显示模型 id，全名放 title 悬停（:447-466）；候选集合本身就不含已添加项；
 * 3. 没有分页、没有「已勾选 N 项」（:445-466）；
 * 4. 空态中性（:445-446）。
 *
 * 与本体的一处保留差异：「添加所选」在零改动时禁用（T-124 立下的防静默无操作），
 * 本体(:423)未做该禁用。
 */
export const ModelPickerModal: React.FC<ModelPickerModalProps> = ({
  open,
  models,
  existingIds,
  onCancel,
  onConfirm,
}) => {
  const { token } = theme.useToken();
  const [query, setQuery] = useState('');
  /** 勾上的**未添加**项（= 要新增） */
  const [picked, setPicked] = useState<string[]>([]);
  /** 取消勾选的**已添加**项（= 待移除） */
  const [removed, setRemoved] = useState<string[]>([]);
  const [activeLetter, setActiveLetter] = useState<string | null>(null);
  const listRef = useRef<HTMLDivElement | null>(null);
  const letterAnchorsRef = useRef<Record<string, HTMLDivElement | null>>({});

  // 每次打开都从干净状态开始：上一次的勾选/移除意图不能带进这一批候选
  useEffect(() => {
    if (!open) return;
    setQuery('');
    setPicked([]);
    setRemoved([]);
    setActiveLetter(null);
  }, [open]);

  /** 本次从服务商实际拉取到的唯一模型总数 */
  const fetchedTotal = useMemo(() => {
    const seen = new Set<string>();
    for (const m of models) {
      const k = norm(m.id);
      if (k) seen.add(k);
    }
    return seen.size;
  }, [models]);

  /**
   * 行集合 = 候选 + 已添加标记，按模型 id 字母顺序（A → Z）排列。
   * 已在目录里、但这次没被服务商返回的 id 也保留在列表里，状态清晰可见。
   */
  const rows = useMemo<PickerRow[]>(() => {
    const taken = new Set((existingIds || []).map(norm));
    const seen = new Set<string>();
    const out: PickerRow[] = [];
    for (const m of models) {
      const key = norm(m.id);
      if (seen.has(key)) continue;
      seen.add(key);
      out.push({ ...m, added: taken.has(key) });
    }
    for (const id of existingIds || []) {
      const key = norm(id);
      if (!key || seen.has(key)) continue;
      seen.add(key);
      out.push({ id: String(id).trim(), name: String(id).trim(), added: true, missingFromRemote: true });
    }
    out.sort((a, b) => a.id.localeCompare(b.id, 'en', { sensitivity: 'base' }));
    return out;
  }, [models, existingIds]);

  /** 过滤看 id、名称与来源提供商；空查询即全部 */
  const visible = useMemo(() => {
    const q = norm(query);
    if (!q) return rows;
    return rows.filter(m => norm(m.id).includes(q)
      || norm(m.name || '').includes(q)
      || norm(m.provider || '').includes(q)
      || norm(m.providerName || '').includes(q));
  }, [rows, query]);

  /** 当前可见模型包含的字母索引（A–Z，# 放末尾） */
  const availableLetters = useMemo(() => {
    const set = new Set<string>();
    for (const m of visible) {
      set.add(initialLetterOf(m.id));
    }
    return Array.from(set).sort((a, b) => {
      if (a === '#') return 1;
      if (b === '#') return -1;
      return a.localeCompare(b, 'en');
    });
  }, [visible]);

  const jumpToLetter = (letter: string) => {
    setActiveLetter(letter);
    const targetEl = letterAnchorsRef.current[letter];
    const container = listRef.current;
    if (targetEl && container) {
      container.scrollTo({
        top: Math.max(0, targetEl.offsetTop - container.offsetTop),
        behavior: 'smooth',
      });
    } else if (targetEl && typeof targetEl.scrollIntoView === 'function') {
      targetEl.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  };

  /** 未添加项才参与「全选」：已连接的不能被一键勾掉 */
  const selectable = useMemo(() => visible.filter(m => !m.added), [visible]);

  const allVisiblePicked = selectable.length > 0 && selectable.every(m => picked.includes(keyOf(m)));

  const removedSet = useMemo(() => new Set(removed), [removed]);

  /** 已添加项：勾着 = 仍在，取消勾选 = 待移除 */
  const isChecked = (row: PickerRow): boolean => (
    row.added ? !removedSet.has(keyOf(row)) : picked.includes(keyOf(row))
  );

  const toggleAll = () => {
    const keys = selectable.map(keyOf);
    if (keys.length === 0) return;
    setPicked(prev => {
      if (keys.every(k => prev.includes(k))) return prev.filter(k => !keys.includes(k));
      const next = new Set(prev);
      keys.forEach(k => next.add(k));
      return Array.from(next);
    });
  };

  const toggleOne = (row: PickerRow) => {
    const key = keyOf(row);
    if (row.added) {
      setRemoved(prev => (prev.includes(key) ? prev.filter(x => x !== key) : [...prev, key]));
      return;
    }
    setPicked(prev => (prev.includes(key) ? prev.filter(x => x !== key) : [...prev, key]));
  };

  const pickedModels = useMemo(() => {
    const byKey = new Map(rows.map(m => [keyOf(m), m]));
    const out: ModelPickerItem[] = [];
    for (const id of picked) {
      const row = byKey.get(id);
      // 已添加项永远不进「要新增」；这里再兜一层，避免把「已连接」当成「要新增」
      if (!row || row.added) continue;
      const { added: _added, ...item } = row;
      out.push(item as ModelPickerItem);
    }
    return out;
  }, [rows, picked]);

  /** 取消勾选的已添加项 = 待移除（只是意图，落库由调用方的保存链路决定） */
  const removedModels = useMemo(() => {
    const byKey = new Map(rows.map(m => [keyOf(m), m]));
    const out: ModelPickerItem[] = [];
    for (const id of removed) {
      const row = byKey.get(id);
      if (!row || !row.added) continue;
      const { added: _added, ...item } = row;
      out.push(item as ModelPickerItem);
    }
    return out;
  }, [rows, removed]);

  const addCount = pickedModels.length;
  const removeCount = removedModels.length;
  const hasChange = addCount > 0 || removeCount > 0;
  /** 底部按钮文案随状态三态切换：只有新增 / 只有移除 / 两者都有 */
  const confirmLabel = addCount > 0 && removeCount > 0
    ? pickerChangeLabel(addCount, removeCount)
    : removeCount > 0
      ? pickerRemoveLabel(removeCount)
      : addCount > 0
        ? pickerAddLabel(addCount)
        : PICKER_ADD_SELECTED;

  /** 「看不到行」只剩两种原因：这次没返回 / 搜索没命中 */
  const emptyCopy = rows.length === 0 ? PICKER_NO_CANDIDATES : PICKER_NO_MATCH;

  return (
    <Modal
      open={open}
      onCancel={onCancel}
      title={PICKER_TITLE}
      width={520}
      destroyOnHidden
      styles={{ body: { paddingTop: 8 } }}
      footer={[
        <Button key="cancel" onClick={onCancel} data-testid="mm-picker-cancel">
          取消
        </Button>,
        <Button
          key="add"
          type="primary"
          disabled={!hasChange}
          onClick={() => onConfirm(pickedModels, removedModels)}
          data-testid="mm-picker-add"
          data-add-count={String(addCount)}
          data-remove-count={String(removeCount)}
        >
          {confirmLabel}
        </Button>,
      ]}
    >
      <div data-testid="mm-picker">
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 8,
            marginBottom: 8,
            flexWrap: 'wrap',
          }}
        >
          <Text type="secondary" style={{ fontSize: 12 }}>
            {PICKER_HINT}
          </Text>
          <span
            data-testid="mm-picker-total"
            style={{
              fontSize: 11,
              color: 'var(--ds-accent)',
              background: 'var(--ds-surface-selected)',
              padding: '1px 8px',
              borderRadius: 999,
              fontWeight: 500,
              flexShrink: 0,
            }}
          >
            {query.trim()
              ? `匹配 ${visible.length} / 共拉取 ${fetchedTotal} 个模型`
              : `共拉取 ${fetchedTotal} 个可用模型`}
          </span>
        </div>
        {/* 有已添加项时才说明「取消勾选 = 保存时移除」：没有已添加项时这句是空话 */}
        {rows.some(m => m.added) ? (
          <Text
            data-testid="mm-picker-remove-hint"
            type="secondary"
            style={{ fontSize: 11, display: 'block', marginBottom: 10 }}
          >
            {PICKER_REMOVE_HINT}
          </Text>
        ) : null}

        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
          <Input
            data-testid="mm-picker-search"
            allowClear
            size="small"
            prefix={<SearchOutlined />}
            placeholder={PICKER_SEARCH_PLACEHOLDER}
            aria-label={PICKER_SEARCH_PLACEHOLDER}
            value={query}
            onChange={e => setQuery(e.target.value)}
          />
          <Button
            type="link"
            size="small"
            onClick={toggleAll}
            disabled={selectable.length === 0}
            data-testid="mm-picker-selectall"
            style={{ flexShrink: 0, padding: 0 }}
          >
            {allVisiblePicked ? PICKER_UNSELECT_ALL : PICKER_SELECT_ALL}
          </Button>
        </div>

        <div
          style={{
            display: 'flex',
            alignItems: 'stretch',
            borderTop: `1px solid ${token.colorSplit}`,
          }}
        >
          <div
            ref={listRef}
            data-testid="mm-picker-list"
            style={{
              position: 'relative',
              flex: 1,
              minWidth: 0,
              maxHeight: 300,
              overflowY: 'auto',
              paddingBottom: availableLetters.length > 1 ? 220 : 8,
              paddingRight: 4,
            }}
          >
            {(() => {
              letterAnchorsRef.current = {};
              let lastLetter = '';
              return visible.map((m) => {
                const letter = initialLetterOf(m.id);
                const isFirstOfLetter = letter !== lastLetter;
                if (isFirstOfLetter) lastLetter = letter;
                const pendingRemove = m.added && removedSet.has(keyOf(m));
                const isGroupHighlighted = activeLetter === letter;
                return (
                  <React.Fragment key={keyOf(m)}>
                    {isFirstOfLetter && availableLetters.length > 1 && (
                      <div
                        ref={(el) => {
                          letterAnchorsRef.current[letter] = el;
                        }}
                        data-letter-anchor={letter}
                        style={{
                          padding: '4px 4px 2px',
                          fontSize: 11,
                          fontWeight: 700,
                          color: isGroupHighlighted ? 'var(--ds-accent)' : 'var(--ds-text-tertiary)',
                          background: isGroupHighlighted ? 'var(--ds-surface-selected)' : 'var(--ds-surface-hover)',
                          borderBottom: `1px solid ${token.colorSplit}`,
                          letterSpacing: '0.04em',
                        }}
                      >
                        {letter}
                      </div>
                    )}
                    <div
                      data-testid="mm-picker-row"
                      data-model-id={m.id}
                      data-letter={letter}
                      data-provider={m.provider || ''}
                      data-added={m.added ? 'true' : 'false'}
                      data-removed={pendingRemove ? 'true' : 'false'}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: 6,
                        padding: '3px 0',
                        borderBottom: `1px solid ${token.colorSplit}`,
                        opacity: pendingRemove ? 0.55 : 1,
                      }}
                    >
                <Checkbox
                  checked={isChecked(m)}
                  onChange={() => toggleOne(m)}
                  data-testid="mm-picker-check"
                  style={{ flex: 1, minWidth: 0 }}
                >
                  {/* 本体行内容：只写 id，全名放 title 悬停（ModelListEditor :457） */}
                  <span
                    data-testid="mm-picker-id"
                    title={m.name || m.id}
                    style={{
                      fontSize: 12,
                      color: pendingRemove ? token.colorTextTertiary : token.colorText,
                      textDecoration: pendingRemove ? 'line-through' : 'none',
                    }}
                  >
                    {m.id}
                  </span>
                </Checkbox>
                {/* 已连接的那几条：勾着 + 标「已添加」；取消勾选后转「待移除」 */}
                {pendingRemove ? (
                  <Text
                    data-testid="mm-picker-removed"
                    type="secondary"
                    style={{ fontSize: 11, flexShrink: 0 }}
                  >
                    {PICKER_REMOVE_LABEL}
                  </Text>
                ) : m.added ? (
                  <Text
                    data-testid="mm-picker-added"
                    type={m.missingFromRemote ? 'warning' : 'secondary'}
                    title={m.missingFromRemote ? '服务商当前可用列表已不再包含此模型，可能已下线；取消勾选后保存即可移除' : undefined}
                    style={{ fontSize: 11, flexShrink: 0 }}
                  >
                    {m.missingFromRemote ? `${PICKER_ADDED_LABEL} · 已下架` : PICKER_ADDED_LABEL}
                  </Text>
                ) : null}
                {/* 多提供商混合拉取时每行标明来源：同一 model id 可能来自不同商，选错就等于配错地址 */}
                {m.provider ? (
                  <Text
                    data-testid="mm-picker-provider"
                    type="secondary"
                    style={{ fontSize: 11, flexShrink: 0 }}
                  >
                    {m.providerName || m.provider}
                  </Text>
                ) : null}
                    </div>
                  </React.Fragment>
                );
              });
            })()}
            {visible.length === 0 ? (
              <Text
                data-testid="mm-picker-empty"
                type="secondary"
                style={{ fontSize: 12, display: 'block', padding: '10px 0' }}
              >
                {emptyCopy}
              </Text>
            ) : null}
          </div>

          {availableLetters.length > 1 && (
            <div
              data-testid="mm-picker-alpha-bar"
              style={{
                width: 24,
                flexShrink: 0,
                maxHeight: 300,
                overflowY: 'auto',
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                justifyContent: 'center',
                gap: 1,
                padding: '4px 0',
                borderLeft: `1px solid ${token.colorSplit}`,
                background: 'var(--ds-surface)',
              }}
            >
              {availableLetters.map((letter) => {
                const isActive = activeLetter === letter;
                return (
                  <button
                    key={letter}
                    type="button"
                    data-testid={`mm-picker-alpha-${letter}`}
                    onClick={() => jumpToLetter(letter)}
                    title={`跳转到 ${letter} 开头的模型`}
                    style={{
                      width: 18,
                      height: 18,
                      padding: 0,
                      borderRadius: '50%',
                      border: 'none',
                      background: isActive ? 'var(--ds-accent)' : 'transparent',
                      color: isActive ? 'var(--ds-text-inverse)' : 'var(--ds-text-tertiary)',
                      fontSize: 10,
                      fontWeight: 700,
                      lineHeight: '18px',
                      cursor: 'pointer',
                    }}
                  >
                    {letter}
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </Modal>
  );
};

export default ModelPickerModal;
