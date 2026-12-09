/**
 * 批次 D：回合完成后的系统通知（只在页面不可见时发）。
 *
 * 不主动申请权限：浏览器/Electron 没授权就静默跳过，
 * 避免第一次发消息就弹权限框打断创作。
 */

export interface DesktopNotifyOptions {
  title: string;
  body?: string;
  tag?: string;
  onClick?: () => void;
}

export function canUseDesktopNotify(): boolean {
  return (
    typeof window !== 'undefined' &&
    typeof Notification !== 'undefined' &&
    Notification.permission === 'granted'
  );
}

/** 页面可见时一律不打扰；只有后台完成才发通知。返回 null 表示未发送。 */
export function notifyDesktop(opts: DesktopNotifyOptions): Notification | null {
  if (typeof document === 'undefined' || !document.hidden) return null;
  if (!canUseDesktopNotify()) return null;
  try {
    const n = new Notification(opts.title, {
      body: String(opts.body || '').slice(0, 120),
      tag: opts.tag,
    });
    n.onclick = () => {
      try {
        window.focus();
      } catch {
        // 窗口可能已关闭
      }
      try {
        opts.onClick?.();
      } catch {
        // 回调失败不影响通知关闭
      }
      try {
        n.close();
      } catch {
        // 已关闭
      }
    };
    return n;
  } catch {
    return null;
  }
}

/** 回复正文 → 单行通知摘要（去 markdown 记号、压空白、截断）。 */
export function summarizeReplyForNotify(text: string, max = 60): string {
  const plain = String(text || '')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/[#>*_`~\-]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
  if (!plain) return '回复已生成';
  return plain.length > max ? plain.slice(0, max) + '…' : plain;
}
