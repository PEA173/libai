/**
 * T-458：复制到剪贴板的**唯一实现**（消息级 / 整段会话）。
 *
 * 用户原话：「复制消息无法完整复制」。
 * 原来那一版（GlobalAIAssistant.tsx:3217）有两个毛病：
 *   ① 回退分支不看 document.execCommand('copy') 的返回值，剪贴板里其实还是上一份内容，
 *      界面却照样弹「已复制到剪贴板」—— 用户粘贴出来是残缺的旧文本，正是「不完整」；
 *   ② 回退用的 textarea 没做离屏/只读处理，焦点还在按钮上时 execCommand 常常失败。
 *
 * 这里把「取什么文本」和「怎么写进剪贴板」分开：
 *   · copyTextOf / copyConversationText —— 纯函数，不碰 DOM，逐字返回原文（含代码块围栏、
 *     行内代码、换行、表格竖线、列表符号），不 trim、不截断、不转义、不加省略号；
 *   · writeClipboardText —— 先 navigator.clipboard.writeText，失败才回退 execCommand，
 *     并且**如实返回成功与否**，由调用方决定给「已复制」还是「复制失败，请手动选择文本」。
 */

/** 复制只需要这两个字段；刻意不收窄到 Message，便于单测与其它面板复用 */
export interface CopyableMessageLike {
  role?: string;
  content?: string;
  /** 失败前已生成的部分正文：content 为空时仍可完整复制 */
  partialContent?: string;
  /** 预置任务消息的显示文案：只有在 content 为空时才顶上（不覆盖原文） */
  display?: string;
  /** 流式时间线里的正文段兜底（当 content 为空但 timeline 已有正文时提取完整原文） */
  timeline?: ReadonlyArray<{ kind?: string; text?: string; type?: string; content?: string }>;
  timestamp?: string | number;
}

/** 一条消息要复制出去的原文（逐字，不含任何加工） */
export function copyTextOf(message: CopyableMessageLike | null | undefined): string {
  if (!message) return '';
  const content = typeof message.content === 'string' ? message.content : '';
  if (content.length > 0) return content;
  const partial = typeof message.partialContent === 'string' ? message.partialContent : '';
  if (partial.length > 0) return partial;
  if (Array.isArray(message.timeline) && message.timeline.length > 0) {
    const timelineText = message.timeline
      .map((item) => {
        if (!item) return '';
        if (item.kind === 'text' && typeof item.text === 'string') return item.text;
        if (item.type === 'text' && typeof item.content === 'string') return item.content;
        return '';
      })
      .filter((chunk) => chunk.length > 0)
      .join('');
    if (timelineText.length > 0) return timelineText;
  }
  return typeof message.display === 'string' ? message.display : '';
}

export interface ConversationCopyOptions {
  /** 角色名（与导出共用口径：我 / AI / 系统） */
  roleLabels?: { user?: string; assistant?: string; system?: string };
  /** 每条消息带上时间（默认带；拿不到时间就不写） */
  withTime?: boolean;
}

const DEFAULT_ROLE_LABELS = { user: '我', assistant: 'AI', system: '系统' } as const;

function stampOf(timestamp?: string | number, withTime = true): string {
  if (!withTime || timestamp == null) return '';
  if (typeof timestamp === 'number') {
    const d = new Date(timestamp);
    return Number.isNaN(d.getTime()) ? '' : d.toLocaleString('zh-CN');
  }
  const d = new Date(timestamp);
  return Number.isNaN(d.getTime()) ? String(timestamp) : d.toLocaleString('zh-CN');
}

/**
 * 整段会话的纯文本：逐条「【角色】时间 + 原文」，用空行分隔。
 * 与消息级复制共用 copyTextOf —— 正文一个字都不改。
 */
export function copyConversationText(
  messages: readonly CopyableMessageLike[] | null | undefined,
  options: ConversationCopyOptions = {},
): string {
  const list = Array.isArray(messages) ? messages : [];
  const labels = { ...DEFAULT_ROLE_LABELS, ...(options.roleLabels || {}) };
  return list
    .map((m) => {
      const role = m?.role === 'assistant' ? labels.assistant : m?.role === 'user' ? labels.user : labels.system;
      const stamp = stampOf(m?.timestamp, options.withTime !== false);
      const head = stamp ? `【${role}】${stamp}` : `【${role}】`;
      return `${head}\n${copyTextOf(m)}`;
    })
    .join('\n\n');
}

/**
 * 老路子：隐藏 textarea + execCommand('copy')。
 * Electron 里没有剪贴板权限、或 navigator.clipboard 在非安全上下文下不存在时走这里。
 * 返回 execCommand 的**真实结果**（旧实现丢了这个返回值）。
 */
export function legacyCopyText(text: string): boolean {
  if (typeof document === 'undefined' || typeof text !== 'string') return false;
  const previousActive = typeof document.activeElement === 'object'
    ? (document.activeElement as HTMLElement | null)
    : null;
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.setAttribute('readonly', '');
  // 离屏 + 不可见 + 不参与命中测试：select() 才稳定，也不会把面板顶出滚动位置
  ta.style.cssText =
    'position:fixed;top:0;left:0;width:1px;height:1px;padding:0;border:0;margin:0;opacity:0;pointer-events:none;';
  document.body.appendChild(ta);
  let copied = false;
  try {
    ta.focus();
    ta.select();
    // 长文本（几百行脚本）要显式给范围，否则部分环境只选中可见区
    ta.setSelectionRange(0, text.length);
    copied = typeof document.execCommand === 'function' ? document.execCommand('copy') : false;
  } catch (err) {
    console.warn('[messageClipboard] execCommand 复制失败:', err);
    copied = false;
  } finally {
    document.body.removeChild(ta);
    if (previousActive && typeof previousActive.focus === 'function') previousActive.focus();
  }
  return copied === true;
}

/** 把文本写进剪贴板：API 优先，失败回退，返回**真实**成败 */
export async function writeClipboardText(text: string): Promise<boolean> {
  if (typeof text !== 'string' || text.length === 0) return false;
  const clip = typeof navigator !== 'undefined' ? navigator.clipboard : undefined;
  if (clip && typeof clip.writeText === 'function') {
    try {
      await clip.writeText(text);
      return true;
    } catch (err) {
      // 无权限 / 非安全上下文 / Electron 未授权：不算错误，走回退
      console.warn('[messageClipboard] clipboard API 不可用，改用回退复制:', err);
    }
  }
  return legacyCopyText(text);
}
