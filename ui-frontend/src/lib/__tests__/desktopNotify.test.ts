// @vitest-environment jsdom
/**
 * 批次 D：回合完成通知。
 * 口径：前台不打扰；后台 + 已授权才发；无权限静默跳过；摘要去 markdown 并截断。
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

import {
  canUseDesktopNotify,
  notifyDesktop,
  summarizeReplyForNotify,
} from '../desktopNotify';

const instances: FakeNotification[] = [];

class FakeNotification {
  static permission: NotificationPermission = 'granted';
  onclick: (() => void) | null = null;
  closed = false;
  title: string;
  options?: NotificationOptions;
  constructor(title: string, options?: NotificationOptions) {
    this.title = title;
    this.options = options;
    instances.push(this);
  }
  close() {
    this.closed = true;
  }
}

const originalHidden = Object.getOwnPropertyDescriptor(document, 'hidden');
let hiddenValue = false;

beforeEach(() => {
  hiddenValue = false;
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => hiddenValue });
  FakeNotification.permission = 'granted';
  instances.length = 0;
  vi.stubGlobal('Notification', FakeNotification);
});

afterEach(() => {
  if (originalHidden) {
    Object.defineProperty(document, 'hidden', originalHidden);
  } else {
    delete (document as unknown as Record<string, unknown>).hidden;
  }
  vi.unstubAllGlobals();
});

describe('notifyDesktop', () => {
  it('页面可见时不打扰用户', () => {
    expect(notifyDesktop({ title: 'AI 回复已完成', body: '你好' })).toBeNull();
    expect(instances).toHaveLength(0);
  });

  it('后台 + 已授权：发系统通知，点击聚焦并关闭', () => {
    hiddenValue = true;
    const n = notifyDesktop({ title: 'AI 回复已完成', body: '第一段', tag: 'turn-1' });
    expect(n).not.toBeNull();
    expect(instances).toHaveLength(1);
    expect(instances[0].title).toBe('AI 回复已完成');
    expect(instances[0].options?.body).toBe('第一段');

    instances[0].onclick?.();
    expect(instances[0].closed).toBe(true);
  });

  it('未授权时静默跳过，不弹权限框', () => {
    hiddenValue = true;
    FakeNotification.permission = 'default';
    expect(canUseDesktopNotify()).toBe(false);
    expect(notifyDesktop({ title: 'AI 回复已完成' })).toBeNull();
    expect(instances).toHaveLength(0);
  });
});

describe('summarizeReplyForNotify', () => {
  it('去掉 markdown 记号并压缩空白', () => {
    expect(summarizeReplyForNotify('## 标题\n\n**重点**：`代码` 与列表\n- 项')).toBe(
      '标题 重点 ： 代码 与列表 项',
    );
  });

  it('超长截断，空正文给兜底文案', () => {
    expect(summarizeReplyForNotify('甲'.repeat(80), 10)).toBe('甲'.repeat(10) + '…');
    expect(summarizeReplyForNotify('   ')).toBe('回复已生成');
  });
});
