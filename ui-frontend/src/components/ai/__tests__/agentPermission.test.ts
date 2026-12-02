/**
 * 终端权限与智能体执行权限分级守卫测试（T-346 合并后）
 *
 * 验证：
 * 1. AgentPermissionPicker 是**唯一**的权限控件，四档（仅可查看 / 工作区内修改 / 自动执行 / 完全权限）
 * 2. 四档写入只有一个端点（/settings/ai-write-permission），不再各自写 mutation_gate_mode / allow_terminal
 * 3. 选择完全权限时强制弹出风险确认（App.useApp().modal.confirm），系统保护提示不可关闭
 * 4. AgentActionConfirmModal 中终端指令按钮为「批准执行」，绝对禁止出现「确认彻底删除」
 * 5. 终端指令执行时自动同步 allow_terminal 权限，杜绝误拦截
 * 6. 全局 AI 助手底部工具栏只挂这一个权限控件
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const norm = (s: string) => s.replace(/\r\n/g, '\n');
const ASSISTANT = norm(readFileSync(resolve(__dirname, '../../GlobalAIAssistant.tsx'), 'utf-8'));
const MODAL = norm(readFileSync(resolve(__dirname, '../AgentActionConfirmModal.tsx'), 'utf-8'));
const PICKER = norm(readFileSync(resolve(__dirname, '../AgentPermissionPicker.tsx'), 'utf-8'));
const COPY = norm(readFileSync(
  resolve(__dirname, '../../../design-system/copy/plainCopy.ts'),
  'utf-8',
));

describe('智能体权限与终端指令审查守卫', () => {
  it('四档权限全部来自 plainCopy 的同一张表（不在这里另写一套）', () => {
    expect(PICKER).toContain('PERMISSION_TIER_ORDER');
    expect(PICKER).toContain('PERMISSION_TIER_LABELS');
    expect(PICKER).toContain('PERMISSION_TIER_DESCRIPTIONS');
    expect(COPY).toContain("read_only: '仅可查看'");
    expect(COPY).toContain("workspace_write: '工作区内修改'");
    expect(COPY).toContain("auto: '自动执行'");
    expect(COPY).toContain("full: '完全权限'");
  });

  it('档位只有一个写入口：/settings/ai-write-permission（旧执行字段由后端派生）', () => {
    expect(PICKER).toContain("const SAVE_PATH = '/settings/ai-write-permission'");
    expect(PICKER).toContain("const API_PATH = '/agent/write-permission'");
    // 前端不再自己算 mutation_gate_mode / allow_terminal（那是第二个真源）
    expect(PICKER).not.toContain('mutation_gate_mode');
    expect(PICKER).not.toContain('allow_terminal');
  });

  it('选择完全权限时强制弹出风险确认弹窗，且明示系统强制保护不可关闭', () => {
    expect(PICKER).toContain('App.useApp()');
    expect(PICKER).toContain('modal.confirm');
    expect(PICKER).toContain('⚠️ 开启完全权限');
    expect(PICKER).toContain('我已知悉风险，开启');
    expect(PICKER).toContain('仍被系统强制保护层拦截');
  });

  it('AgentActionConfirmModal 终端指令按钮为「批准执行」，绝非「确认彻底删除」', () => {
    expect(MODAL).toContain("tool === 'terminal'\n              ? '批准执行'");
    expect(MODAL).not.toContain("meta.isDanger ? '确认彻底删除' : '批准并应用'");
    expect(MODAL).toContain("isDeleteAction\n              ? '确认彻底删除'");
  });

  it('终端指令审批时确保自动同步 allow_terminal 策略，防止 Fail-Closed 误拦截', () => {
    expect(MODAL).toContain("if (tool === 'terminal')");
    expect(MODAL).toContain("allow_terminal: true");
    expect(MODAL).toContain("const failMsg = res.error || res.stderr || res.message || '执行操作失败';");
  });

  it('GlobalAIAssistant 底部工具栏只挂一个权限控件', () => {
    expect(ASSISTANT).toContain("import { AgentPermissionPicker } from '@/components/ai/AgentPermissionPicker';");
    expect(ASSISTANT).toContain('<AgentPermissionPicker isDark={isDark} />');
    expect(ASSISTANT).not.toContain('AIWritePermissionPicker');
  });
});
