/* ========================================
 * SettingsTransferSection — 设置导出 / 导入 / 撤销（T-476 · 审计 D1-8）
 *
 * 用户在「通用」里多一个区块：把偏好落成一个 JSON 文件带走；换机后导回来。
 * 挑字段、脱敏、校验、比对、备份全部在 utils/settingsPortable.ts（纯函数，用例直接钉），
 * 这里只做三件事：读文件、把差异摆出来、用户点确认之后才写 store。
 *
 * 为什么「确认前一个 setState 都不做」要当纪律写在这里：导入是覆盖动作，
 * 一旦写入才发现文件不对，用户原来的设置已经被冲掉了——预览态留在内存里就是保险丝。
 * ======================================== */
import { useCallback, useEffect, useRef, useState } from 'react';
import { Button, Typography, message } from 'antd';
import { DownloadOutlined, UploadOutlined, UndoOutlined } from '@ant-design/icons';
import { useSettingsStore } from '../../stores/useSettingsStore';
import {
  asStringMap,
  buildPortableDoc,
  clearSettingsBackup,
  diffPortable,
  downloadJsonFile,
  exportPortableJson,
  parsePortableDoc,
  portableFileName,
  projectPortableSettings,
  readSettingsBackup,
  readWebSearchMode,
  writeSettingsBackup,
  writeWebSearchMode,
  type PortableChange,
  type PortableDoc,
} from '../../utils/settingsPortable';
import {
  SETTINGS_PORTABLE_APPLIED,
  SETTINGS_PORTABLE_BACKUP_SAVED,
  SETTINGS_PORTABLE_CANCEL,
  SETTINGS_PORTABLE_CHANGE_COUNT,
  SETTINGS_PORTABLE_CONFIRM,
  SETTINGS_PORTABLE_EXPORT,
  SETTINGS_PORTABLE_EXPORTED,
  SETTINGS_PORTABLE_EXPORT_FAILED,
  SETTINGS_PORTABLE_HINT,
  SETTINGS_PORTABLE_IMPORT,
  SETTINGS_PORTABLE_IMPORT_FAILED,
  SETTINGS_PORTABLE_IMPORT_SHAPE,
  SETTINGS_PORTABLE_IMPORT_VERSION,
  SETTINGS_PORTABLE_NO_CHANGES,
  SETTINGS_PORTABLE_PREVIEW_HINT,
  SETTINGS_PORTABLE_PREVIEW_TITLE,
  SETTINGS_PORTABLE_UNDO,
  SETTINGS_PORTABLE_UNDO_HINT,
  SETTINGS_PORTABLE_UNDO_MISSING,
  SETTINGS_PORTABLE_UNDONE,
} from '../../design-system/copy/plainCopy';

const { Text } = Typography;

/** 版本号取构建期注入；没有注入就老实写 dev（不编一个假版本号进用户的文件里） */
function resolveAppVersion(): string {
  const injected = import.meta.env.VITE_APP_VERSION;
  return typeof injected === 'string' && injected.trim() ? injected.trim() : 'dev';
}

function readFileText(file: File): Promise<string> {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ''));
    reader.onerror = () => reject(reader.error ?? new Error('read failed'));
    reader.readAsText(file);
  });
}

/** 当前设置 → 可比对的投影（导出与备份共用，避免两份「当前值」口径） */
function currentProjection(webSearchMode = readWebSearchMode()) {
  const state = useSettingsStore.getState();
  return {
    settings: projectPortableSettings(state, webSearchMode),
    overrides: asStringMap(state.shortcutOverrides),
  };
}

/**
 * 应用一份文件。只写文件里写了的字段：缺省项保持现值（别的机器上的老文件 /
 * 只带快捷键的文件都能用，不会把没提到的项重置成默认）。
 */
function applyPortableDoc(doc: PortableDoc): void {
  const store = useSettingsStore.getState();
  const s = doc.settings;
  if (s.themeMode) store.setThemeMode(s.themeMode);
  if (s.language) store.setLanguage(s.language);
  if (typeof s.sidebarCollapsed === 'boolean') store.setSidebarCollapsed(s.sidebarCollapsed);
  if (typeof s.editorFontFamily === 'string') store.setEditorFontFamily(s.editorFontFamily);
  if (typeof s.autoSave === 'boolean') store.setAutoSave(s.autoSave);
  if (typeof s.autoSaveInterval === 'number') store.setAutoSaveInterval(s.autoSaveInterval);
  if (typeof s.autoAnalyzeUpTo === 'number') store.setAutoAnalyzeUpTo(s.autoAnalyzeUpTo);
  if (typeof s.autoAnalyzeCloud === 'boolean') store.setAutoAnalyzeCloud(s.autoAnalyzeCloud);
  if (s.featureModelMapping) useSettingsStore.setState({ featureModelMapping: { ...s.featureModelMapping } });
  if (doc.shortcuts?.overrides) {
    useSettingsStore.setState({ shortcutOverrides: { ...doc.shortcuts.overrides } });
  }
  if (s.webSearchMode) writeWebSearchMode(s.webSearchMode);
}

const rowStyle: React.CSSProperties = {
  display: 'flex',
  gap: 8,
  alignItems: 'baseline',
  fontSize: 12,
  padding: '2px 0',
};

export function SettingsTransferSection() {
  const [preview, setPreview] = useState<{ doc: PortableDoc; changes: PortableChange[] } | null>(null);
  const [error, setError] = useState('');
  const [backupSavedAt, setBackupSavedAt] = useState<string>('');
  const inputRef = useRef<HTMLInputElement | null>(null);

  // 备份是跨会话的（localStorage 里留着），所以进页面就要按「有没有」决定撤销入口是否出现
  useEffect(() => {
    const backup = readSettingsBackup();
    setBackupSavedAt(backup ? backup.savedAt : '');
  }, []);

  const handleExport = useCallback(() => {
    const doc = buildPortableDoc(
      useSettingsStore.getState(),
      readWebSearchMode(),
      resolveAppVersion(),
    );
    const ok = downloadJsonFile(portableFileName(), exportPortableJson(doc));
    if (ok) message.success(SETTINGS_PORTABLE_EXPORTED);
    else message.error(SETTINGS_PORTABLE_EXPORT_FAILED);
  }, []);

  const handlePickFile = useCallback(async (file: File | undefined) => {
    if (!file) return;
    let text = '';
    try {
      text = await readFileText(file);
    } catch (e) {
      console.warn('[SettingsTransferSection] 读取设置文件失败:', e);
      setPreview(null);
      setError(SETTINGS_PORTABLE_IMPORT_FAILED);
      return;
    }
    const parsed = parsePortableDoc(text);
    if (!parsed.ok) {
      // 校验失败一律不写：连预览都不留，避免用户以为「已经导进去了」
      setPreview(null);
      setError(
        parsed.reason === 'unsupported-version'
          ? SETTINGS_PORTABLE_IMPORT_VERSION
          : parsed.reason === 'bad-shape' || parsed.reason === 'bad-settings'
            ? SETTINGS_PORTABLE_IMPORT_SHAPE
            : SETTINGS_PORTABLE_IMPORT_FAILED,
      );
      return;
    }
    setError('');
    setPreview({ doc: parsed.doc, changes: diffPortable(currentProjection(), parsed.doc) });
  }, []);

  const handleConfirm = useCallback(() => {
    if (!preview) return;
    // 备份必须在写入之前：writeSettingsBackup 失败也不拦导入（宁可少一条撤销，也别把人卡在这）
    const backup = writeSettingsBackup(
      buildPortableDoc(useSettingsStore.getState(), readWebSearchMode(), resolveAppVersion()),
    );
    applyPortableDoc(preview.doc);
    setBackupSavedAt(backup ? backup.savedAt : '');
    setPreview(null);
    message.success(SETTINGS_PORTABLE_APPLIED(preview.changes.length));
    if (backup) message.info(SETTINGS_PORTABLE_BACKUP_SAVED);
  }, [preview]);

  const handleUndo = useCallback(() => {
    const backup = readSettingsBackup();
    if (!backup) {
      setBackupSavedAt('');
      message.warning(SETTINGS_PORTABLE_UNDO_MISSING);
      return;
    }
    applyPortableDoc(backup.doc);
    // 撤销后清掉备份：否则「撤销」变成可以来回拨的开关，用户自己也分不清哪份是哪份
    clearSettingsBackup();
    setBackupSavedAt('');
    setPreview(null);
    message.success(SETTINGS_PORTABLE_UNDONE);
  }, []);

  return (
    <div data-testid="settings-portable-section">
      <Text
        type="secondary"
        style={{ fontSize: 12, display: 'block', marginBottom: 12, lineHeight: 1.7 }}
        data-testid="settings-portable-hint"
      >
        {SETTINGS_PORTABLE_HINT}
      </Text>
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
        <Button icon={<DownloadOutlined />} onClick={handleExport} data-testid="settings-portable-export">
          {SETTINGS_PORTABLE_EXPORT}
        </Button>
        <Button
          icon={<UploadOutlined />}
          onClick={() => inputRef.current?.click()}
          data-testid="settings-portable-import"
        >
          {SETTINGS_PORTABLE_IMPORT}
        </Button>
        <input
          ref={inputRef}
          type="file"
          accept="application/json,.json"
          style={{ display: 'none' }}
          data-testid="settings-portable-import-input"
          onChange={(e) => {
            const file = e.target.files?.[0];
            // 同一个文件选第二次也要触发 change，否则「重选一次」看起来像没反应
            e.target.value = '';
            void handlePickFile(file);
          }}
        />
        {backupSavedAt ? (
          <Button icon={<UndoOutlined />} onClick={handleUndo} data-testid="settings-portable-undo">
            {SETTINGS_PORTABLE_UNDO}
          </Button>
        ) : null}
      </div>

      {error ? (
        <Text style={{ fontSize: 12, display: 'block', marginTop: 12, color: 'var(--ds-text-secondary)' }} data-testid="settings-portable-error">
          {error}
        </Text>
      ) : null}

      {preview ? (
        <div
          data-testid="settings-portable-preview"
          style={{
            marginTop: 12,
            padding: 12,
            border: '1px solid var(--ds-border)',
            borderRadius: 8,
            background: 'var(--ds-surface-secondary)',
          }}
        >
          <Text style={{ fontSize: 13, display: 'block', marginBottom: 4 }}>{SETTINGS_PORTABLE_PREVIEW_TITLE}</Text>
          <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 8 }}>
            {SETTINGS_PORTABLE_PREVIEW_HINT}
          </Text>
          <Text style={{ fontSize: 13, fontWeight: 500 }} data-testid="settings-portable-change-count">
            {preview.changes.length === 0
              ? SETTINGS_PORTABLE_NO_CHANGES
              : SETTINGS_PORTABLE_CHANGE_COUNT(preview.changes.length)}
          </Text>
          <div style={{ margin: '8px 0 12px' }}>
            {preview.changes.map((change) => (
              <div key={change.key} style={rowStyle} data-testid={'settings-portable-change-' + change.key}>
                <Text style={{ fontSize: 12, color: 'var(--ds-text-primary)' }}>{change.label}</Text>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  {change.from} → {change.to}
                </Text>
              </div>
            ))}
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            <Button
              type="primary"
              onClick={handleConfirm}
              disabled={preview.changes.length === 0}
              data-testid="settings-portable-confirm"
            >
              {SETTINGS_PORTABLE_CONFIRM}
            </Button>
            <Button onClick={() => setPreview(null)} data-testid="settings-portable-cancel">
              {SETTINGS_PORTABLE_CANCEL}
            </Button>
          </div>
        </div>
      ) : null}

      <Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 12 }}>
        {SETTINGS_PORTABLE_UNDO_HINT}
      </Text>
    </div>
  );
}

export default SettingsTransferSection;
