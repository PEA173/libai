import React, { useEffect, useRef, useState } from 'react';
import { App, Button, Input, Space, Typography } from 'antd';
import type { InputRef } from 'antd';
import { FolderOpenOutlined } from '@ant-design/icons';
import { useWorkspaceRoot, type WorkspaceTier } from './useWorkspaceRoot';
import { pickDirectory } from './pickDirectory';
import {
  WORKSPACE_ROOT_NOTE,
  WORKSPACE_ROOT_CHANGE,
  WORKSPACE_ROOT_SAVE,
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
  WORKSPACE_NOVEL_NOTE,
  WORKSPACE_NOVEL_PLACEHOLDER,
  WORKSPACE_NOVEL_SAVE,
} from '../../design-system/copy/plainCopy';

const { Text, Paragraph } = Typography;

interface WorkspaceRootSectionProps {
  /** 工作区策略按档位存储；设置页「通用」用默认的 global */
  tier?: WorkspaceTier;
  /** 小节标题；不传则不画标题（由外层 Card 标题承担），避免同一个标题出现两次 */
  title?: string;
  /** 作品范围（数据结构层围栏）：权限语境里一并展示 */
  showNovel?: boolean;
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
  tier = 'global',
  title,
  showNovel = false,
}) => {
  const { message } = App.useApp();
  const { root, novelId, defaultRoot, loading, saving, unavailable, saveRoot, saveNovelId } =
    useWorkspaceRoot(tier);
  const [draft, setDraft] = useState<string>(root);
  const [novelDraft, setNovelDraft] = useState<string>(novelId);
  const inputRef = useRef<InputRef>(null);

  useEffect(() => {
    setDraft(root);
  }, [root]);
  useEffect(() => {
    setNovelDraft(novelId);
  }, [novelId]);

  const busy = loading || saving;
  const dirty = draft.trim() !== root.trim();
  const novelDirty = novelDraft.trim() !== novelId.trim();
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

  /** 「更改…」：有目录选择器就回填选中的目录；没有的话就把这个输入框交给用户直接编辑 */
  const handleChange = async () => {
    const picked = await pickDirectory();
    if (picked) setDraft(picked);
    inputRef.current?.focus();
    inputRef.current?.select();
  };

  const handleSaveNovel = async () => {
    try {
      await saveNovelId(novelDraft);
      message.success(WORKSPACE_ROOT_SAVED);
    } catch {
      message.error(WORKSPACE_ROOT_SAVE_FAILED);
    }
  };

  return (
    <div data-testid="workspace-root-section">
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
          <Button
            data-testid="workspace-root-save"
            type="primary"
            loading={saving}
            disabled={busy || !dirty}
            onClick={() => { void handleSave(); }}
          >
            {WORKSPACE_ROOT_SAVE}
          </Button>
          <Button
            data-testid="workspace-root-default"
            disabled={busy}
            onClick={() => { void handleRestoreDefault(); }}
          >
            {WORKSPACE_ROOT_RESTORE}
          </Button>
          <Button
            data-testid="workspace-root-copy"
            disabled={!root}
            onClick={() => { void handleCopy(); }}
          >
            {WORKSPACE_ROOT_COPY}
          </Button>
        </Space>
      </div>
      {showNovel ? (
        <div style={{ marginTop: 12 }}>
          <Text strong style={{ fontSize: 13 }}>{WORKSPACE_NOVEL_TITLE}</Text>
          <Paragraph type="secondary" style={{ fontSize: 12, margin: '4px 0 8px 0' }}>
            {WORKSPACE_NOVEL_NOTE}
          </Paragraph>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
            <Input
              data-testid="workspace-novel-input"
              value={novelDraft}
              onChange={(e) => setNovelDraft(e.target.value)}
              onPressEnter={() => {
                if (novelDirty && !busy) void handleSaveNovel();
              }}
              placeholder={WORKSPACE_NOVEL_PLACEHOLDER}
              style={{
                width: 220,
                fontFamily: 'monospace',
                fontSize: 12,
                background: novelDirty ? 'var(--ds-surface)' : 'var(--ds-canvas-secondary)',
              }}
              disabled={busy}
              allowClear
            />
            <Button
              data-testid="workspace-novel-save"
              loading={saving}
              disabled={busy || !novelDirty}
              onClick={() => { void handleSaveNovel(); }}
            >
              {WORKSPACE_NOVEL_SAVE}
            </Button>
          </div>
        </div>
      ) : null}
    </div>
  );
};

export default WorkspaceRootSection;