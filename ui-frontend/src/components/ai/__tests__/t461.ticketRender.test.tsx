// @vitest-environment jsdom
/**
 * T-461：确认卡片渲得出**真工单**（不是只有后端有这张单）。
 *
 * 证据来源：隔离实例（8112，LIZUI_ISOLATION=strict）上真跑一张越界写工单，
 * 这里用的就是 /api/agent/write-permission/pending 原样返回的那条 payload
 * （工单号 / 目标路径 / 「工作区之外」标记都是真的）。
 *
 * 断言四件事：
 *   a. 卡片上屏（testid 存在），
 *   b. 工单号可见（用户点允许之后能跟后端日志里那一行对上号），
 *   c. 目标路径与"新增/修改"可见（看得懂要批什么），
 *   d. 点「允许这一次」把**这张工单的号**交给宿主（不是别的单）。
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom/vitest';

import { AIWriteApprovalStack } from '../AIWriteApprovalHost';
import type { AIWriteTicket } from '../AIWriteApprovalCard';

const REAL_TICKET = {
 "ticket_id": "wt-7be159db49ea4fbb",
 "tool": "write",
 "tool_label": "write: file_path: F:/Temp/t461iso/outside/wechat_group_mcp.py",
 "summary": [
  "file_path: F:/Temp/t461iso/outside/wechat_group_mcp.py"
 ],
 "target_path": "F:/Temp/t461iso/outside/wechat_group_mcp.py",
 "tier": "global",
 "profile": "lzh-assistant",
 "session_id": "",
 "status": "pending",
 "status_text": "等你确认",
 "created_at": 1793798342.5194664,
 "expires_at": 1793798642.5194664,
 "decided_at": 0,
 "single_use": true,
 "action_kind": "write",
 "command": "",
 "cwd": null,
 "target_exists": false,
 "touches_outside_workspace": true,
 "arguments": {
  "file_path": "F:/Temp/t461iso/outside/wechat_group_mcp.py"
 },
 "arguments_truncated": false,
 "arguments_original_length": 60,
 "expires_in_s": 299.9
} as AIWriteTicket;

describe('T-461 确认卡片（真工单）', () => {
  it('a-c: 卡片上屏、工单号与目标路径都能看见', () => {
    render(
      <AIWriteApprovalStack
        tickets={[REAL_TICKET]}
        onAllow={() => {}}
        onDeny={() => {}}
        onAllowTool={() => {}}
      />,
    );
    expect(screen.getByTestId('ai-write-approval-card')).toBeInTheDocument();
    expect(screen.getByTestId('ai-write-ticket-id')).toHaveTextContent(REAL_TICKET.ticket_id);
    expect(document.body.textContent).toContain(REAL_TICKET.target_path);
  });

  it('d: 允许时交出的是这张工单的号', () => {
    const onAllow = vi.fn();
    render(
      <AIWriteApprovalStack
        tickets={[REAL_TICKET]}
        onAllow={onAllow}
        onDeny={() => {}}
        onAllowTool={() => {}}
      />,
    );
    fireEvent.click(screen.getByTestId('ai-write-allow'));
    expect(onAllow).toHaveBeenCalledWith(REAL_TICKET.ticket_id);
  });
});
