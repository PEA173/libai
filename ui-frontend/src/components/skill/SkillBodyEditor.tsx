/**
 * 共享技能正文编辑器（SkillManagerPro 与 SkillSettingPanelHost 共用）。
 *
 * 统一能力：
 * - 自动暂存草稿到 sessionStorage（防切页/误关丢失）
 * - 结构化输出字段保护提示
 * - 保存 / 放弃改动 / 恢复默认 / 停用或删除
 * - 单一折叠态版本历史（SkillVersionHistoryPanel）
 */
import { Alert, Button, Input, Space, Typography } from 'antd';
import {
  CheckOutlined,
  DeleteOutlined,
  EditOutlined,
  RollbackOutlined,
  StopOutlined,
} from '@ant-design/icons';
import {
  SKILL_ACTION_DELETE,
  SKILL_ACTION_DISABLE,
  SKILL_ACTION_DISCARD,
  SKILL_ACTION_RESTORE_DEFAULT,
  SKILL_ACTION_SAVE_BODY,
  SKILL_MODIFIED_HINT,
  SKILL_ORIGINAL_KEPT_HINT,
} from '@/design-system/copy/plainCopy';
import SkillVersionHistoryPanel from './SkillVersionHistoryPanel';

const { Text } = Typography;

export function skillDraftKey(skillId: string): string {
  return `skill_draft_${skillId}`;
}

export function readSkillDraft(skillId: string): string | null {
  try {
    return typeof window !== 'undefined' && skillId
      ? sessionStorage.getItem(skillDraftKey(skillId))
      : null;
  } catch (err) {
    console.warn('[SkillBodyEditor] 读取草稿失败:', err);
    return null;
  }
}

export function writeSkillDraft(skillId: string, val: string): void {
  try {
    if (typeof window !== 'undefined' && skillId) {
      sessionStorage.setItem(skillDraftKey(skillId), val);
    }
  } catch (err) {
    console.warn('[SkillBodyEditor] 保存草稿失败:', err);
  }
}

export function clearSkillDraft(skillId: string): void {
  try {
    if (typeof window !== 'undefined' && skillId) {
      sessionStorage.removeItem(skillDraftKey(skillId));
    }
  } catch (err) {
    console.warn('[SkillBodyEditor] 清理草稿失败:', err);
  }
}

export interface SkillBodyEditorProps {
  skillId: string;
  kind: 'builtin' | 'mine' | 'learned';
  editable: boolean;
  modified: boolean;
  dirty: boolean;
  saving: boolean;
  content: string;
  contractFields?: string[];
  saveLabel?: string;
  showDisableOrDelete?: boolean;
  showVersionHistory?: boolean;
  onChange: (nextVal: string) => void;
  onSave: () => void;
  onDiscard: () => void;
  onRestore?: () => void;
  onDisable?: () => void;
  onDelete?: () => void;
  onRolledBack?: () => void;
  extraFooter?: React.ReactNode;
}

export default function SkillBodyEditor({
  skillId,
  kind,
  editable,
  modified,
  dirty,
  saving,
  content,
  contractFields = [],
  saveLabel = SKILL_ACTION_SAVE_BODY,
  showDisableOrDelete = false,
  showVersionHistory = true,
  onChange,
  onSave,
  onDiscard,
  onRestore,
  onDisable,
  onDelete,
  onRolledBack,
  extraFooter,
}: SkillBodyEditorProps) {
  if (kind === 'learned') {
    return (
      <Alert
        type="info"
        showIcon
        description="自动学习到的技能为只读记录，不支持手动编辑；若已过期可直接删除。"
      />
    );
  }

  if (!editable) {
    return (
      <>
        <Alert
          type="info"
          showIcon
          description="该项属于系统底层规则，为保障软件稳定运行已设为只读保护。"
          style={{ marginBottom: 8 }}
        />
        <Input.TextArea
          data-testid="skill-content-editor"
          value={content}
          readOnly
          rows={16}
          style={{ fontFamily: 'var(--ds-font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)', fontSize: 12 }}
        />
      </>
    );
  }

  return (
    <>
      {contractFields.length > 0 && (
        <Alert
          type="warning"
          showIcon
          description={`本技能包含结构化输出字段（${contractFields.slice(0, 5).join('、')}${contractFields.length > 5 ? ' 等' : ''}），请保留字段名不变，仅调整风格与写作要求。`}
          style={{ marginBottom: 8 }}
        />
      )}
      {kind === 'builtin' && (
        <Text type="secondary" style={{ display: 'block', fontSize: 11, marginBottom: 6 }}>
          {modified ? SKILL_MODIFIED_HINT : SKILL_ORIGINAL_KEPT_HINT}
        </Text>
      )}
      <Input.TextArea
        data-testid="skill-content-editor"
        value={content}
        onChange={(e) => {
          const val = e.target.value;
          writeSkillDraft(skillId, val);
          onChange(val);
        }}
        rows={14}
        style={{
          fontFamily: 'var(--ds-font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
          fontSize: 12,
          lineHeight: 1.65,
        }}
      />
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 10, flexWrap: 'wrap' }}>
        <Space wrap>
          <Button
            type="primary"
            size="small"
            icon={<EditOutlined />}
            loading={saving}
            disabled={!dirty}
            onClick={onSave}
          >
            {saveLabel}
          </Button>
          <Button size="small" icon={<CheckOutlined />} disabled={!dirty} onClick={onDiscard}>
            {SKILL_ACTION_DISCARD}
          </Button>
          {kind === 'builtin' && onRestore && (
            <Button size="small" icon={<RollbackOutlined />} loading={saving} disabled={!modified} onClick={onRestore}>
              {SKILL_ACTION_RESTORE_DEFAULT}
            </Button>
          )}
          {showDisableOrDelete && kind === 'builtin' && onDisable && (
            <Button size="small" icon={<StopOutlined />} danger onClick={onDisable}>
              {SKILL_ACTION_DISABLE}
            </Button>
          )}
          {showDisableOrDelete && kind !== 'builtin' && onDelete && (
            <Button size="small" icon={<DeleteOutlined />} danger onClick={onDelete}>
              {SKILL_ACTION_DELETE}
            </Button>
          )}
        </Space>
        {extraFooter}
      </div>

      {showVersionHistory && kind === 'builtin' && (
        <details style={{ marginTop: 14, borderTop: '1px solid var(--ds-border-subtle)', paddingTop: 10 }}>
          <summary style={{ fontSize: 12.5, fontWeight: 600, cursor: 'pointer' }}>版本历史与回滚</summary>
          <SkillVersionHistoryPanel
            skillId={skillId}
            onRolledBack={onRolledBack}
          />
        </details>
      )}
    </>
  );
}
