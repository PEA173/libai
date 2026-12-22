import { pinyinFilterOption } from '@/utils/pinyinSearch';
import React, { useEffect, useRef, useState } from 'react';
import { App, Button, Input, Select, Space, Typography } from 'antd';
import type { InputRef } from 'antd';
import { FolderOpenOutlined } from '@ant-design/icons';
import { useWorkspaceRoot } from './useWorkspaceRoot';
import { useNovelStore } from '../../stores/useNovelStore';
import { pickDirectory } from './pickDirectory';
import {
  WORKSPACE_ROOT_NOTE,
  WORKSPACE_ROOT_CHANGE,
  WORKSPACE_ROOT_RESTORE,
  WORKSPACE_ROOT_COPY,
  WORKSPACE_ROOT_COPIED,
  WORKSPACE_ROOT_COPY_FAILED,
  WORKSPACE_ROOT_UNSET,
  WORKSPACE_ROOT_PLACEHOLDER,
  WORKSPACE_ROOT_UNAVAILABLE,
  WORKSPACE_ROOT_SAVED,
  WORKSPACE_ROOT_SAVE_FAILED,
  WORKSPACE_ROOT_DEFAULT_MISSING,
  WORKSPACE_ROOT_TITLE,
  WORKSPACE_NOVEL_TITLE,
} from '../../design-system/copy/plainCopy';

const { Text, Paragraph } = Typography;

interface WorkspaceRootSectionProps {
  /** 小节标题；不传则不画标题（由外层 Card 标题承担），避免同一个标题出现两次 */
  title?: string;
  /** 作品范围（数据结构层围栏）：权限语境里一并展示 */
  showNovel?: boolean;
  /** 只显示作品范围，不重复显示工作区目录（B11：目录只在「通用」一处可改） */
  hideRoot?: boolean;
}

/**
 * 工作区目录一节（T-362 / T-367）。
 *
 * 设置页「通用」与「智能体安全与权限」两处**引用同一个组件、同一份数据源**
 * （useWorkspaceRoot 的模块级缓存）：改一处两处同时变，不允许各写一份。
 *
 * T-367：路径只有**一个**输入框 —— 它同时是「当前值的显示」与「可编辑值」。
 * 未改动时用灰底表达「这就是当前值」，改动后用正常底色 + 可用「保存」；
 * 不再另画一个只读长条框（那会和输入框叠成两条一样的路径，看着像坏了）。
 */
export const WorkspaceRootSection: React.FC<WorkspaceRootSectionProps> = ({
  title,
  showNovel = false,
  hideRoot = false,
}) => {
  const { message } = App.useApp();
  const { root, novelId, defaultRoot, loading, saving, unavailable, saveRoot, saveNovelId } =
    useWorkspaceRoot();
  const [draft, setDraft] = useState<string>(root);
  const inputRef = useRef<InputRef>(null);

  useEffect(() => {
    setDraft(root);
  }, [root]);

  const novels = useNovelStore((st) => st.novels);
  const loadNovels = useNovelStore((st) => st.loadNovels);
  useEffect(() => { if (showNovel && novels.length === 0) void loadNovels(); }, [showNovel, novels.length, loadNovels]);
  const busy = loading || saving;
  const dirty = draft.trim() !== root.trim();
  const placeholder = unavailable
    ? WORKSPACE_ROOT_UNAVAILABLE
    : root
      ? WORKSPACE_ROOT_PLACEHOLDER
      : WORKSPACE_ROOT_UNSET;

  const handleCopy = async () => {
    if (!root) return;
    try {
      await navigator.clipboard?.writeText(root);
      message.success(WORKSPACE_ROOT_COPIED);
    } catch {
      message.warning(WORKSPACE_ROOT_COPY_FAILED);
    }
  };

  const handleSave = async () => {
    try {
      await saveRoot(draft);
      message.success(WORKSPACE_ROOT_SAVED);
    } catch {
      message.error(WORKSPACE_ROOT_SAVE_FAILED);
    }
  };

  const handleRestoreDefault = async () => {
    if (!defaultRoot) {
      message.warning(WORKSPACE_ROOT_DEFAULT_MISSING);
      return;
    }
    try {
      await saveRoot(defaultRoot);
      message.success(WORKSPACE_ROOT_SAVED);
    } catch {
      message.error(WORKSPACE_ROOT_SAVE_FAILED);
    }
  };

  /** 「更改…」：选完即保存（B60 即时保存）；没有选择器时把输入框交给用户编辑，失焦/回车即存 */
  const handleChange = async () => {
    const picked = await pickDirectory();
    if (picked) {
      setDraft(picked);
      try {
        await saveRoot(picked);
        message.success(WORKSPACE_ROOT_SAVED);
      } catch {
        message.error(WORKSPACE_ROOT_SAVE_FAILED);
      }
      return;
    }
    inputRef.current?.focus();
    inputRef.current?.select();
  };


  return (
    <div data-testid="workspace-root-section">
      {!hideRoot && (<>
      {title ? (
        <Space size={6} style={{ marginBottom: 8 }}>
          <FolderOpenOutlined style={{ color: 'var(--ds-accent)' }} />
          <Text strong style={{ color: 'var(--ds-text-primary)' }}>
            {title}
          </Text>
        </Space>
      ) : null}
      <Paragraph type="secondary" style={{ fontSize: 12, margin: '0 0 8px 0' }}>
        {WORKSPACE_ROOT_NOTE}
      </Paragraph>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        <Input
          ref={inputRef}
          data-testid="workspace-root-input"
          aria-label={WORKSPACE_ROOT_TITLE}
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onPressEnter={() => {
            if (dirty && !busy) void handleSave();
          }}
          onBlur={() => {
            if (dirty && !busy) void handleSave();
          }}
          placeholder={placeholder}
          disabled={busy}
          allowClear
          style={{
            width: '100%',
            fontFamily: 'monospace',
            fontSize: 12,
            borderRadius: 6,
            background: dirty ? 'var(--ds-surface)' : 'var(--ds-canvas-secondary)',
          }}
        />
        <Space size={8} wrap>
          <Button
            data-testid="workspace-root-change"
            disabled={busy}
            onClick={() => { void handleChange(); }}
          >
            {WORKSPACE_ROOT_CHANGE}
          </Button>
          <Text type="secondary" style={{ fontSize: 12 }} data-testid="workspace-root-save-status">
            {saving ? '保存中…' : dirty ? '改完失焦即保存' : '已保存'}
          </Text>
          {defaultRoot && root.trim() !== defaultRoot.trim() ? (
            <Button
              data-testid="workspace-root-default"
              disabled={busy}
              onClick={() => { void handleRestoreDefault(); }}
            >
              {WORKSPACE_ROOT_RESTORE}
            </Button>
          ) : null}
          {root ? (
            <Button
              data-testid="workspace-root-copy"
              onClick={() => { void handleCopy(); }}
            >
              {WORKSPACE_ROOT_COPY}
            </Button>
          ) : null}
        </Space>
      </div>
      </>)}
      {showNovel ? (
        <div style={{ marginTop: 12 }}>
          <Text strong style={{ fontSize: 13 }}>{WORKSPACE_NOVEL_TITLE}</Text>
          <Paragraph type="secondary" style={{ fontSize: 12, margin: '4px 0 8px 0' }}>
            {'选定后 AI 读写只限这部作品；不选则不限。'}
          </Paragraph>
          <Select
            data-testid="workspace-novel-select"
            value={novelId || ''}
            onChange={(v) => {
              void (async () => {
                try {
                  await saveNovelId(v);
                  message.success(WORKSPACE_ROOT_SAVED);
                } catch {
                  message.error(WORKSPACE_ROOT_SAVE_FAILED);
                }
              })();
            }}
            style={{ width: 280 }}
            disabled={busy}
            showSearch
            filterOption={pinyinFilterOption}
            options={[
              { value: '', label: '不限（全部作品）' },
              ...novels.map((n) => ({ value: String(n.id), label: n.title || '未命名作品' })),
            ]}
            aria-label="作品范围"
          />
        </div>
      ) : null}
    </div>
  );
};

export default WorkspaceRootSection;