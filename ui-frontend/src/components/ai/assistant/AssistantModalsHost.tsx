import React from 'react';
import { message as antdMessage } from 'antd';
import { ApprovalHost } from '@/components/ai/ApprovalHost';
import CustomCommandModals from '../CustomCommandModals';
import SelectionSmartMenu from '../SelectionSmartMenu';
import { AgentActionModal } from '../InlineActionConfirmCard';
import { AgentArtifactCanvasDrawer, type ArtifactDeliverable } from '../AgentArtifactCanvasDrawer';
import { ModelManagerModal } from '@/components/ai/ModelManagerModal';
import { outlineApi } from '@/api/proseforgeApi';
import { createInspiration } from '@/api/inspirationBox';
import type { Message, SelectionAction } from '../../GlobalAIAssistant.types';
import type { CustomSlashCommand } from '@/stores/useSettingsStore';

export interface AssistantModalsHostProps {
  // 自定义指令
  cmdManageVisible: boolean;
  setCmdManageVisible: (visible: boolean) => void;
  cmdEditVisible: boolean;
  setCmdEditVisible: (visible: boolean) => void;
  editingCmd: CustomSlashCommand | null;
  setEditingCmd: (cmd: CustomSlashCommand | null) => void;
  editForm: { label: string; desc: string; prompt: string };
  setEditForm: React.Dispatch<React.SetStateAction<{ label: string; desc: string; prompt: string }>>;
  customSlashCommands: CustomSlashCommand[];
  setCustomSlashCommands: (cmds: CustomSlashCommand[]) => void;

  // 划词菜单
  selectionPopup: any;
  onSelectAction: (action: SelectionAction) => void;

  // 居中交互选择弹窗
  actionModalOpen: boolean;
  setActionModalOpen: (open: boolean) => void;
  latestPendingMsg: Message | null | undefined;
  onConfirmActionCard: (msgId: string, card: any, selectedIds?: (string | number)[]) => void;
  onCancelActionCard: (msgId: string, card: any) => void;
  isDark: boolean;

  // 成果物画布
  artifactCanvasOpen: boolean;
  setArtifactCanvasOpen: (open: boolean) => void;
  artifacts: ArtifactDeliverable[];
  setArtifacts: React.Dispatch<React.SetStateAction<ArtifactDeliverable[]>>;
  activeArtifactId?: string | null;
  currentNovel: { id?: string | number; title?: string } | null;
  onSendToAssistant: (content: string, title?: string) => void;

  // 模型管理
  modelManagerOpen: boolean;
  setModelManagerOpen: (open: boolean) => void;
}

export const AssistantModalsHost: React.FC<AssistantModalsHostProps> = ({
  cmdManageVisible,
  setCmdManageVisible,
  cmdEditVisible,
  setCmdEditVisible,
  editingCmd,
  setEditingCmd,
  editForm,
  setEditForm,
  customSlashCommands,
  setCustomSlashCommands,
  selectionPopup,
  onSelectAction,
  actionModalOpen,
  setActionModalOpen,
  latestPendingMsg,
  onConfirmActionCard,
  onCancelActionCard,
  isDark,
  artifactCanvasOpen,
  setArtifactCanvasOpen,
  artifacts,
  setArtifacts,
  activeArtifactId,
  currentNovel,
  onSendToAssistant,
  modelManagerOpen,
  setModelManagerOpen,
}) => {
  return (
    <>
      {/* T-332/T-471 常驻审批入口 */}
      <ApprovalHost />

      {/* 自定义指令管理与编辑弹窗 */}
      <CustomCommandModals
        cmdManageVisible={cmdManageVisible}
        setCmdManageVisible={setCmdManageVisible}
        cmdEditVisible={cmdEditVisible}
        setCmdEditVisible={setCmdEditVisible}
        editingCmd={editingCmd}
        setEditingCmd={setEditingCmd}
        editForm={editForm}
        setEditForm={setEditForm}
        customSlashCommands={customSlashCommands}
        setCustomSlashCommands={setCustomSlashCommands}
      />

      {/* 划词智能菜单 */}
      <SelectionSmartMenu
        selectionPopup={selectionPopup}
        onSelectAction={onSelectAction}
      />

      {/* 居中交互选择弹窗 */}
      <AgentActionModal
        open={
          actionModalOpen &&
          !!latestPendingMsg?.actionCard &&
          (latestPendingMsg.actionCard.status === 'pending' ||
            latestPendingMsg.actionCard.status === 'submitting')
        }
        card={latestPendingMsg?.actionCard || null}
        isDark={isDark}
        onConfirm={(selectedIds) => {
          if (latestPendingMsg?.actionCard) {
            onConfirmActionCard(latestPendingMsg.id, latestPendingMsg.actionCard, selectedIds);
          }
          setActionModalOpen(false);
        }}
        onCancel={() => {
          if (latestPendingMsg?.actionCard) {
            onCancelActionCard(latestPendingMsg.id, latestPendingMsg.actionCard);
          }
          setActionModalOpen(false);
        }}
      />

      {/* 成果物独立画布抽屉 */}
      <AgentArtifactCanvasDrawer
        open={artifactCanvasOpen}
        artifacts={artifacts}
        activeArtifactId={activeArtifactId || undefined}
        isDark={isDark}
        onClose={() => setArtifactCanvasOpen(false)}
        onUpdateArtifact={(updated) => {
          setArtifacts((prev) => prev.map((a) => (a.id === updated.id ? updated : a)));
        }}
        onApplyToOutline={async (title, content) => {
          const novelId = currentNovel?.id ? Number(currentNovel.id) : 0;
          if (!novelId || Number.isNaN(novelId)) {
            antdMessage.warning('请先在左侧选择或打开一部作品');
            return;
          }
          try {
            await outlineApi.add(novelId, content, title || 'AI成果物分卷大纲');
            antdMessage.success(`大纲「${title}」已成功沉淀为作品大纲新版本！`);
          } catch (err: any) {
            navigator.clipboard.writeText(content).catch(() => {});
            antdMessage.error(`大纲保存失败: ${err?.message || '网络异常'}（已为您复制到剪贴板）`);
          }
        }}
        onSendToAssistant={onSendToAssistant}
        onApplyToChapter={(content) => {
          navigator.clipboard.writeText(content).catch(() => {});
          window.dispatchEvent(
            new CustomEvent('agent-text-insert', { detail: { text: content, mode: 'append' } })
          );
          antdMessage.success('🎉 成果物已插入当前章节编辑器末尾，并同步复制到剪贴板！');
        }}
        onSaveAsCharacter={async (name, desc) => {
          try {
            await createInspiration({
              title: `人物设定：${name}`,
              source_type: 'ai_generated',
              user_note: '通过 Agent 成果物画布一键沉淀人物档案',
              evidence: [{ raw_text: desc }],
            });
            antdMessage.success(`🎉 角色「${name}」已成功保存至设定与灵感库！`);
          } catch {
            navigator.clipboard.writeText(desc);
            antdMessage.info('角色档案已复制到剪贴板');
          }
        }}
        onSaveAsWorldRule={async (title, content) => {
          try {
            await createInspiration({
              title: `世界观法则：${title}`,
              source_type: 'ai_generated',
              user_note: '通过 Agent 成果物画布一键沉淀世界观规则',
              evidence: [{ raw_text: content }],
            });
            antdMessage.success(`🎉 世界观法则「${title}」已成功保存至设定与灵感库！`);
          } catch {
            navigator.clipboard.writeText(content);
            antdMessage.info('法则内容已复制到剪贴板');
          }
        }}
      />

      {/* 模型管理弹窗 */}
      <ModelManagerModal
        open={modelManagerOpen}
        onClose={() => setModelManagerOpen(false)}
        isDark={isDark}
      />
    </>
  );
};
