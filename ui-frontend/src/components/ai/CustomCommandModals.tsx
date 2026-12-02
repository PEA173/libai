import React from 'react';
import { DEFAULT_CUSTOM_SLASH_COMMANDS } from '../../stores/useSettingsStore';

export interface CustomSlashCommandItem {
  key: string;
  label: string;
  desc: string;
  prompt: string;
}

export interface CustomCommandModalsProps {
  cmdManageVisible: boolean;
  setCmdManageVisible: (visible: boolean) => void;
  cmdEditVisible: boolean;
  setCmdEditVisible: (visible: boolean) => void;
  editingCmd: CustomSlashCommandItem | null;
  setEditingCmd: (cmd: CustomSlashCommandItem | null) => void;
  editForm: { label: string; desc: string; prompt: string };
  setEditForm: React.Dispatch<React.SetStateAction<{ label: string; desc: string; prompt: string }>>;
  customSlashCommands: CustomSlashCommandItem[];
  setCustomSlashCommands: (commands: CustomSlashCommandItem[]) => void;
}

export const CustomCommandModals: React.FC<CustomCommandModalsProps> = ({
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
}) => {
  return (
    <>
      {/* ===== 自定义指令管理弹窗 ===== */}
      {cmdManageVisible && (
        <div className="ai-modal-overlay" onClick={() => setCmdManageVisible(false)}>
          <div className="ai-modal" onClick={(e) => e.stopPropagation()}>
            <div className="ai-modal-header">
              <span className="ai-modal-title">⚙️ 自定义写作指令管理</span>
              <button className="ai-modal-close" onClick={() => setCmdManageVisible(false)}>✕</button>
            </div>
            <div className="ai-modal-body">
              <div className="ai-modal-desc">在此管理您的专属写作指令，新增、编辑或删除后自动保存。</div>
              <button
                className="ai-modal-add-btn"
                onClick={() => {
                  setEditingCmd(null);
                  setEditForm({ label: '', desc: '', prompt: '' });
                  setCmdEditVisible(true);
                }}
              >
                + 新增独家写作指令
              </button>
              <div className="ai-modal-list">
                {(customSlashCommands || DEFAULT_CUSTOM_SLASH_COMMANDS).map((cmd) => (
                  <div key={cmd.key} className="ai-modal-list-item">
                    <div className="ai-modal-list-item-info">
                      <strong>/{cmd.label}</strong>
                      <span>{cmd.desc}</span>
                    </div>
                    <div className="ai-modal-list-item-actions">
                      <button
                        className="ai-modal-action-btn ai-modal-action-edit"
                        onClick={() => {
                          setEditingCmd(cmd);
                          setEditForm({ label: cmd.label, desc: cmd.desc, prompt: cmd.prompt });
                          setCmdEditVisible(true);
                        }}
                      >编辑</button>
                      <button
                        className="ai-modal-action-btn ai-modal-action-delete"
                        onClick={() => {
                          const updated = (customSlashCommands || DEFAULT_CUSTOM_SLASH_COMMANDS).filter((c) => c.key !== cmd.key);
                          setCustomSlashCommands(updated);
                        }}
                      >删除</button>
                    </div>
                  </div>
                ))}
              </div>
              <button
                className="ai-modal-reset-btn"
                onClick={() => {
                  setCustomSlashCommands(DEFAULT_CUSTOM_SLASH_COMMANDS);
                }}
              >恢复系统出厂预设</button>
            </div>
          </div>
        </div>
      )}

      {/* ===== 编辑/新增指令弹窗 ===== */}
      {cmdEditVisible && (
        <div className="ai-modal-overlay" onClick={() => setCmdEditVisible(false)}>
          <div className="ai-modal ai-modal-edit" onClick={(e) => e.stopPropagation()}>
            <div className="ai-modal-header">
              <span className="ai-modal-title">{editingCmd ? '📝 修改写作指令' : '🚀 创建专属写作指令'}</span>
              <button className="ai-modal-close" onClick={() => setCmdEditVisible(false)}>✕</button>
            </div>
            <div className="ai-modal-body">
              <div className="ai-modal-field">
                <label>指令名称 (Label)</label>
                <input
                  className="ai-modal-input"
                  value={editForm.label}
                  onChange={(e) => setEditForm((f) => ({ ...f, label: e.target.value }))}
                  placeholder="例如：高燃打斗"
                  maxLength={15}
                />
                <span className="ai-modal-field-hint">用户在输入框中键入斜杠后的匹配词（无须带 / 符号）</span>
              </div>
              <div className="ai-modal-field">
                <label>简短说明 (Description)</label>
                <input
                  className="ai-modal-input"
                  value={editForm.desc}
                  onChange={(e) => setEditForm((f) => ({ ...f, desc: e.target.value }))}
                  placeholder="例如：生成具有高张力的打斗场景..."
                  maxLength={40}
                />
              </div>
              <div className="ai-modal-field">
                <label>自定义指令提示词</label>
                <textarea
                  className="ai-modal-textarea"
                  value={editForm.prompt}
                  onChange={(e) => setEditForm((f) => ({ ...f, prompt: e.target.value }))}
                  placeholder="请输入高水准提示词。建议使用'你是一个精通...'开头..."
                  rows={5}
                />
                <span className="ai-modal-field-hint">当您在输入框选中它时，该长提示词将自动注入到输入框头部</span>
              </div>
            </div>
            <div className="ai-modal-footer">
              <button className="ai-modal-cancel-btn" onClick={() => setCmdEditVisible(false)}>取消</button>
              <button
                className="ai-modal-save-btn"
                disabled={!editForm.label.trim() || !editForm.desc.trim() || !editForm.prompt.trim()}
                onClick={() => {
                  const list = customSlashCommands || DEFAULT_CUSTOM_SLASH_COMMANDS;
                  if (editingCmd) {
                    const updated = list.map((c) =>
                      c.key === editingCmd.key
                        ? { ...c, label: editForm.label, desc: editForm.desc, prompt: editForm.prompt }
                        : c
                    );
                    setCustomSlashCommands(updated);
                  } else {
                    const newKey = `custom_${Date.now()}`;
                    setCustomSlashCommands([...list, { key: newKey, ...editForm }]);
                  }
                  setCmdEditVisible(false);
                }}
              >保存并应用</button>
            </div>
          </div>
        </div>
      )}
    </>
  );
};

export default CustomCommandModals;
