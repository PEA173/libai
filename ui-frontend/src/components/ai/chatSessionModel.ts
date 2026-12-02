/**
 * chatSessionModel — 会话列表的三个面板共用的叶子规则
 *
 * 为什么单独成文件：标题怎么来、时间怎么显示，原来在
 * `GlobalAIAssistant.types.ts:generateSimpleTitle` 里写了一份；孵化/创作两个面板
 * 要加会话层时如果再抄一份，就会出现「同一条对话在两个面板叫不同名字」，
 * 而这类漂移没有任何报错。所以规则只放这里，三边都从这里取。
 */

/** 会话标题的最大字数（与原全局面板一致：取第一行、截 15 字） */
const TITLE_MAX = 15;

/**
 * 从首条用户消息派生标题。
 * 先剥掉两类机器前缀再截断：预置任务发出去的是完整 prompt，
 * 直接截 15 字会让每条会话都长成「【系统感知环境】…」，列表等于没有信息。
 */
export function deriveChatTitle(messages: Array<{ role?: string; content?: string; display?: string }>): string {
  const firstUser = messages.find((m) => m?.role === 'user');
  if (!firstUser) return '新对话';
  // display 是面板给"完整 prompt + 短文案"准备的字段，有就优先用它
  const raw = (firstUser.display || firstUser.content || '').trim();
  if (!raw) return '新对话';
  const stripped = raw
    .replace(/^【系统感知环境】[\s\S]*?根据上述上下文，请回答用户的指令：/, '')
    .replace(/^【引用[^】]*】\s*/, '')
    .trim();
  const firstLine = stripped.split('\n')[0].trim();
  return firstLine ? `${firstLine.slice(0, TITLE_MAX)}${firstLine.length > TITLE_MAX ? '…' : ''}` : '新对话';
}

/** 列表里的时间：今年只显示「月日 时:分」，跨年补年份（跨年时省略年份会看不出先后） */
export function formatSessionTime(iso: string | undefined | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const sameYear = d.getFullYear() === new Date().getFullYear();
  return d.toLocaleString('zh-CN', {
    ...(sameYear ? {} : { year: 'numeric' }),
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

/** 会话排序：最近更新在前（新建但还没说话的会话 updated_at 也是新的，会排在最上） */
export function sortSessionsByUpdated<T extends { updated_at?: string; updatedAt?: string }>(sessions: T[]): T[] {
  const time = (s: T) => Date.parse(s.updated_at ?? s.updatedAt ?? '') || 0;
  return [...sessions].sort((a, b) => time(b) - time(a));
}
