/**
 * 导出对话 —— 三处 AI 面板共用。
 *
 * 从 GlobalAIAssistant 的 handleExportChat 搬出来，输出口径保持一致
 * （「## 角色 (时间)」分节 + `---` 分隔），只把可选项参数化：
 * 标题、副标题行、角色名映射、导出时间。
 *
 * 纯函数 buildConversationMarkdown 不碰 DOM，可单测；
 * 落盘动作集中在 downloadMarkdownFile / ExportConversationButton。
 */
import React from 'react';
import { AssistantHeaderIconButton } from './MemoryCapsule';
import { getDownloadSettings, saveExportTextFile } from '@/api/downloader';

export interface ExportableToolCall {
  id?: string;
  name?: string;
  tool?: string;
  arguments?: unknown;
  args?: unknown;
  input?: unknown;
  status?: string;
  result?: unknown;
  output?: unknown;
  summary?: string;
  error?: string;
  durationMs?: number;
  duration_ms?: number;
}

export interface ExportableStep {
  id?: string;
  kind?: string;
  title?: string;
  tool?: string;
  name?: string;
  arguments?: unknown;
  input?: unknown;
  status?: string;
  result?: unknown;
  summary?: string;
  error?: string;
  durationMs?: number;
  duration_ms?: number;
  toolCalls?: readonly ExportableToolCall[];
}

export interface ExportableMessage {
  id?: string;
  role?: string;
  content?: string;
  /** 预置任务生成的显示文案（有则优先导出它，和气泡上看到的一致） */
  display?: string;
  timestamp?: string | number;
  thinking?: string;
  reasoning?: string;
  toolCalls?: readonly ExportableToolCall[];
  steps?: readonly ExportableStep[];
  sources?: ReadonlyArray<{ title?: string; url?: string }>;
}

export interface ConversationExportOptions {
  /** 文档标题（默认「对话记录」） */
  title?: string;
  /** 标题下的说明行（如「所属作品：xx」） */
  subtitleLines?: string[];
  /** 导出时间（默认当前时间） */
  exportedAt?: Date | string;
  /** 角色名映射，默认 AI / 我 / 系统 */
  roleLabels?: { user?: string; assistant?: string; system?: string };
  /** 有 display 时是否导出 display（默认 true） */
  preferDisplay?: boolean;
  /** 角色为 system 的消息是否跳过（默认 false） */
  skipSystem?: boolean;
  /** 是否导出思考过程（默认 false：思考是内部草稿，与正文重复且含未核实推测） */
  includeThinking?: boolean;
}

const DEFAULT_ROLE_LABELS = { user: '我', assistant: 'AI', system: '系统' } as const;

function formatStamp(at: Date | string): string {
  if (at instanceof Date) return at.toLocaleString('zh-CN');
  return String(at);
}

function formatTime(timestamp?: string | number): string {
  if (timestamp == null) return '';
  const d = new Date(timestamp);
  // ISO/UTC 时间戳统一转本地时间，不把 2026-12-17T20:39Z 原样导出
  return Number.isNaN(d.getTime()) ? String(timestamp) : d.toLocaleString('zh-CN', { hour12: false });
}

function formatExportValue(val: unknown, maxLen = 1500): string {
  if (val == null || val === '') return '';
  let text = '';
  if (typeof val === 'string') {
    text = val.trim();
  } else {
    try {
      text = JSON.stringify(val, null, 2);
    } catch {
      text = String(val);
    }
  }
  if (text.length > maxLen) {
    return `${text.slice(0, maxLen)}\n...（已截断，共 ${text.length} 字）`;
  }
  return text;
}

function collectExportToolCalls(m: ExportableMessage): ExportableToolCall[] {
  const out: ExportableToolCall[] = [];
  const seen = new Set<string>();
  const pushOne = (tc: ExportableToolCall) => {
    const name = String(tc.tool || tc.name || '').trim();
    if (!name) return;
    const key = tc.id ? `id:${tc.id}` : `${name}:${formatExportValue(tc.arguments ?? tc.args ?? tc.input, 120)}`;
    if (seen.has(key)) return;
    seen.add(key);
    out.push(tc);
  };
  if (Array.isArray(m.toolCalls)) {
    for (const tc of m.toolCalls) {
      if (tc && typeof tc === 'object') pushOne(tc);
    }
  }
  if (Array.isArray(m.steps)) {
    for (const st of m.steps) {
      if (!st || typeof st !== 'object') continue;
      if (Array.isArray(st.toolCalls)) {
        for (const tc of st.toolCalls) {
          if (tc && typeof tc === 'object') pushOne(tc);
        }
      }
      if (st.tool || st.kind === 'tool' || st.kind === 'code') {
        pushOne({
          id: st.id,
          tool: st.tool || st.name || st.title,
          arguments: st.arguments ?? st.input,
          status: st.status,
          result: st.result,
          summary: st.summary,
          error: st.error,
          durationMs: st.durationMs ?? st.duration_ms,
        });
      }
    }
  }
  return out;
}

function formatToolCallsMarkdown(calls: readonly ExportableToolCall[]): string {
  if (!calls.length) return '';
  const blocks = calls.map((tc, idx) => {
    const name = String(tc.tool || tc.name || '未知工具').trim();
    const status = tc.status ? ` · 状态：${tc.status}` : '';
    const dur = tc.durationMs ?? tc.duration_ms;
    const durText = typeof dur === 'number' && Number.isFinite(dur) ? ` · 耗时：${Math.round(dur)}ms` : '';
    const lines: string[] = [`${idx + 1}. **\`${name}\`**${status}${durText}`];
    const argsStr = formatExportValue(tc.arguments ?? tc.args ?? tc.input, 8000);
    if (argsStr && argsStr !== '{}') {
      lines.push(`   - 参数：\n\`\`\`json\n${argsStr}\n\`\`\``);
    }
    const errStr = formatExportValue(tc.error, 800);
    if (errStr) {
      lines.push(`   - 错误：${errStr}`);
    }
    const resStr = formatExportValue(tc.result ?? tc.output ?? tc.summary, 1500);
    if (resStr) {
      lines.push(`   - 结果：\n\`\`\`text\n${resStr}\n\`\`\``);
    }
    return lines.join('\n');
  });
  return `### 工具调用记录（共 ${calls.length} 次）\n\n${blocks.join('\n\n')}`;
}

export function buildConversationMarkdown(
  messages: readonly ExportableMessage[] | null | undefined,
  options: ConversationExportOptions = {},
): string {
  const list = Array.isArray(messages) ? messages : [];
  const {
    title = '对话记录',
    subtitleLines = [],
    exportedAt = new Date(),
    roleLabels = {},
    preferDisplay = true,
    skipSystem = false,
    includeThinking = false,
  } = options;
  const labels = { ...DEFAULT_ROLE_LABELS, ...roleLabels };

  const body = list
    .filter((m) => !(skipSystem && m.role === 'system'))
    .map((m) => {
      const label = m.role === 'assistant' ? labels.assistant : m.role === 'user' ? labels.user : labels.system;
      const time = formatTime(m.timestamp);
      const text = preferDisplay && m.display ? m.display : (m.content ?? '');
      const sections: string[] = [`## ${label}${time ? ` (${time})` : ''}`];
      const thought = String(m.thinking || m.reasoning || '').trim();
      if (includeThinking && m.role === 'assistant' && thought) {
        sections.push(`### 思考过程\n\n${thought}`);
      }
      const calls = m.role === 'assistant' ? collectExportToolCalls(m) : [];
      if (calls.length > 0) {
        sections.push(formatToolCallsMarkdown(calls));
      }
      if (text) {
        sections.push(text);
      }
      if (m.role === 'assistant' && Array.isArray(m.sources) && m.sources.length > 0) {
        const srcLines = m.sources
          .filter((s: { title?: string; url?: string }) => Boolean(s && (s.url || s.title)))
          .map((s: { title?: string; url?: string }, i: number) => `${i + 1}. ${s.title ? `[${s.title}](${s.url || ''})` : s.url}`);
        if (srcLines.length > 0) {
          sections.push(`### 参考来源\n\n${srcLines.join('\n')}`);
        }
      }
      return `${sections.join('\n\n')}\n`;
    });

  const head = subtitleLines.length > 0 ? `${subtitleLines.join('\n')}\n` : '';
  return `# ${title}\n\n${head}导出时间：${formatStamp(exportedAt)}\n\n---\n\n${body.join('\n---\n\n')}`;
}

/** 触发浏览器下载；返回是否成功（无 DOM/被拦截时 false，调用方自己提示） */
export function downloadMarkdownFile(filename: string, markdown: string): boolean {
  try {
    const blob = new Blob([markdown], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
    return true;
  } catch (err) {
    console.error('[ConversationExport] 导出 Markdown 失败:', err);
    return false;
  }
}

export interface SaveMarkdownResult {
  ok: boolean;
  canceled?: boolean;
  savedPath?: string;
}

type ShellSaveTextFn = (payload: {
  filename: string;
  content: string;
  filters?: Array<{ name: string; extensions: string[] }>;
}) => Promise<{ ok?: boolean; canceled?: boolean; filePath?: string; error?: string }>;

type ShowSaveFilePickerFn = (options?: {
  suggestedName?: string;
  types?: Array<{ description?: string; accept: Record<string, string[]> }>;
}) => Promise<{
  name?: string;
  createWritable: () => Promise<{ write: (data: string) => Promise<void>; close: () => Promise<void> }>;
}>;

/**
 * 保存 Markdown 导出文件：
 * 1. Electron 桌面端：走主进程 `lizui:save-text-file`（遵循「设置 → 下载与导出」里的默认导出目录与「另存为」开关）；
 * 2. 浏览器端：若开启「另存为」且支持 File System Access API，弹出系统「另存为」；若关闭「另存为」，直接通过后端写到默认导出目录（默认位于软件根目录 exports）；
 * 3. 以上均不可用时回退到浏览器原生 `<a download>`。
 */
export async function saveMarkdownFile(filename: string, markdown: string): Promise<SaveMarkdownResult> {
  const win = typeof window !== 'undefined' ? (window as unknown as {
    __LIZUI_SHELL__?: { saveTextFile?: ShellSaveTextFn };
    showSaveFilePicker?: ShowSaveFilePickerFn;
  }) : undefined;

  // 1) 桌面端原生保存 / 另存为
  if (win?.__LIZUI_SHELL__?.saveTextFile) {
    try {
      const res = await win.__LIZUI_SHELL__.saveTextFile({
        filename,
        content: markdown,
        filters: [
          { name: 'Markdown 文档', extensions: ['md'] },
          { name: '所有文件', extensions: ['*'] },
        ],
      });
      if (res?.canceled) return { ok: false, canceled: true };
      if (res?.ok) return { ok: true, savedPath: res.filePath || filename };
      return { ok: false };
    } catch (err) {
      console.error('[ConversationExport] 桌面端导出 Markdown 失败:', err);
      return { ok: false };
    }
  }

  // 2) 浏览器端：读取导出偏好（另存为开关 / 默认导出目录）
  let askSavePath = true;
  let exportDir = '';
  try {
    const prefs = await getDownloadSettings();
    if (typeof prefs?.export_ask_save_path === 'boolean') {
      askSavePath = prefs.export_ask_save_path;
    }
    if (typeof prefs?.export_dir === 'string') {
      exportDir = prefs.export_dir.trim();
    }
  } catch (err) {
    console.warn('[ConversationExport] 读取导出设置失败，按默认另存为处理:', err);
  }

  if (askSavePath && typeof win?.showSaveFilePicker === 'function') {
    try {
      const handle = await win.showSaveFilePicker({
        suggestedName: filename,
        types: [{ description: 'Markdown 文档', accept: { 'text/markdown': ['.md'] } }],
      });
      const writable = await handle.createWritable();
      await writable.write(markdown);
      await writable.close();
      return { ok: true, savedPath: handle.name || filename };
    } catch (err) {
      if ((err as { name?: string })?.name === 'AbortError') {
        return { ok: false, canceled: true };
      }
      console.warn('[ConversationExport] 浏览器另存为失败，回退默认下载:', err);
    }
  } else if (!askSavePath) {
    try {
      const res = await saveExportTextFile(filename, markdown, exportDir || undefined);
      if (res?.success) {
        return { ok: true, savedPath: res.file_path || filename };
      }
    } catch (err) {
      console.warn('[ConversationExport] 后端直存导出目录失败，回退浏览器下载:', err);
    }
  }

  // 3) 兜底回退浏览器原生下载
  const ok = downloadMarkdownFile(filename, markdown);
  return { ok, savedPath: ok ? filename : undefined };
}

/** 文件名：前缀 + 日期（yyyy-mm-dd） */
export function conversationExportFilename(prefix: string, at: Date = new Date()): string {
  // 本地日期：toISOString 是 UTC，凌晨导出会差一天（实测 12-18 导出文件名写 12-17）
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${prefix}_${at.getFullYear()}-${pad(at.getMonth() + 1)}-${pad(at.getDate())}.md`;
}

export interface ExportConversationButtonProps {
  messages: readonly ExportableMessage[] | null | undefined;
  /** 文档标题 */
  title?: string;
  subtitleLines?: string[];
  /** 文件名前缀（默认「AI对话记录」） */
  filenamePrefix?: string;
  /** 导出成功后的回调（面板自己弹提示） */
  onExported?: (filename: string) => void;
  /** 导出失败（浏览器拦截 / 空对话）时的回调 */
  onFailed?: (reason: 'empty' | 'download') => void;
  disabled?: boolean;
  triggerTitle?: string;
  testId?: string;
  /** menu = 收进头部「…」菜单的文字行（Aris 面板优化：头部只留一行，低频入口进菜单） */
  variant?: 'icon' | 'menu';
}

export const ExportConversationButton: React.FC<ExportConversationButtonProps> = ({
  messages,
  title,
  subtitleLines,
  filenamePrefix = 'AI对话记录',
  onExported,
  onFailed,
  disabled = false,
  triggerTitle = '导出对话 (Markdown)',
  testId = 'conversation-export-trigger',
  variant = 'icon',
}) => {
  const count = Array.isArray(messages) ? messages.length : 0;
  const handleClick = () => {
    if (count === 0) {
      onFailed?.('empty');
      return;
    }
    const md = buildConversationMarkdown(messages, { title, subtitleLines });
    const filename = conversationExportFilename(filenamePrefix);
    const hasRichSave =
      typeof window !== 'undefined' &&
      (Boolean(
        (window as unknown as { __LIZUI_SHELL__?: { saveTextFile?: unknown } }).__LIZUI_SHELL__?.saveTextFile
      ) ||
        'showSaveFilePicker' in window);
    if (!hasRichSave) {
      if (downloadMarkdownFile(filename, md)) onExported?.(filename);
      else onFailed?.('download');
      return;
    }
    void saveMarkdownFile(filename, md).then((res) => {
      if (res.canceled) return;
      if (res.ok) onExported?.(res.savedPath || filename);
      else onFailed?.('download');
    });
  };
  if (variant === 'menu') {
    return (
      <button
        type="button"
        data-testid={testId}
        title={triggerTitle}
        disabled={disabled || count === 0}
        onClick={handleClick}
        style={{
          display: 'block',
          width: '100%',
          padding: 0,
          border: 'none',
          background: 'transparent',
          color: 'inherit',
          font: 'inherit',
          textAlign: 'left',
          cursor: disabled || count === 0 ? 'not-allowed' : 'pointer',
          opacity: disabled || count === 0 ? 0.45 : 1,
        }}
      >
        导出对话
      </button>
    );
  }
  return (
    <AssistantHeaderIconButton
      onClick={handleClick}
      title={triggerTitle}
      disabled={disabled || count === 0}
      testId={testId}
    >
      <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
        <polyline points="7 10 12 15 17 10" />
        <line x1="12" y1="15" x2="12" y2="3" />
      </svg>
    </AssistantHeaderIconButton>
  );
};

export default ExportConversationButton;
