import React, { useState, useMemo, useEffect } from 'react';
import { Modal, Button, Tag, Typography, Alert, Checkbox, message as antdMessage } from 'antd';
import {
  CheckOutlined,
  EditOutlined,
  UserOutlined,
  BookOutlined,
  DeleteOutlined,
  FileTextOutlined,
  AimOutlined,
  GlobalOutlined,
  CodeOutlined,
  ApiOutlined,
} from '@ant-design/icons';
import client from '../../api/client';
import { executeAgentTool, hasToolConfirmToken } from '../../api/ai';
import { useNovelStore } from '../../stores/useNovelStore';

const { Text, Title } = Typography;

export interface TargetNovelItem {
  id: string | number;
  title: string;
  word_count?: number;
  chapter_count?: number;
}

export interface AgentActionRequest {
  id?: string;
  tool: string;
  arguments: Record<string, any>;
  title?: string;
  description?: string;
  novels?: TargetNovelItem[]; // 针对批量清理/删除
  proposalToken?: string;
  proposalIds?: string[];
  /** confirm 卡 id：拒绝时回写卡面（双通道状态一致） */
  cardId?: string;
  /** 外部操控能力确认：非空时出「临时允许 / 总是允许 / 拒绝」 */
  capability?: string;
  capabilityLabel?: string;
}

interface AgentActionConfirmModalProps {
  open: boolean;
  request: AgentActionRequest | null;
  onClose: () => void;
  onConfirm?: (result: any) => void;
  onReject?: () => void;
}

/** 获取工具的操作语义和图标 */
function getActionMeta(tool: string) {
  switch (tool) {
    case 'terminal':
      return {
        label: '执行系统终端指令',
        color: 'var(--ds-accent)',
        icon: <CodeOutlined />,
        badge: '终端指令',
        isDanger: true,
        summary: 'Agent 提议在系统终端受限沙箱中执行命令，请仔细核对命令与工作目录。',
      };
    case 'mcp_deploy_custom_server':
      return {
        label: '部署自定义外部服务',
        color: 'var(--ds-accent)',
        icon: <ApiOutlined />,
        badge: '外部服务',
        isDanger: false,
        summary: 'Agent 提议在本机部署一个独立的外部服务，完成后会把它的工具集接入助手。',
      };
    case 'mcp_add_server':
      return {
        label: '连接外部服务',
        color: 'var(--ds-info)',
        icon: <ApiOutlined />,
        badge: '外部服务配置',
        isDanger: false,
        summary: 'Agent 提议连接并登记一个外部服务。',
      };
    case 'file_write':
      return {
        label: '写入/创建项目代码文件',
        color: 'var(--ds-info)',
        icon: <CodeOutlined />,
        badge: '代码/文件写入',
        isDanger: false,
        summary: 'Agent 提议向项目工作区写入或更新文件内容，请仔细审查文件路径与代码。',
      };
    case 'save_chapter_content':
      return {
        label: '修改并保存章节正文',
        color: 'var(--ds-info)',
        icon: <EditOutlined />,
        badge: '章节正文',
        isDanger: false,
        summary: 'Agent 提议更新当前章节的正文内容，批准后将写入数据库。',
      };
    case 'character.create':
    case 'character.update':
    case 'update_character':
      return {
        label: tool.includes('create') ? '创建小说新角色' : '更新角色设定档案',
        color: 'var(--ds-accent)',
        icon: <UserOutlined />,
        badge: '角色管理',
        isDanger: false,
        summary: 'Agent 提议对小说人物设定进行修改，批准后将写入角色库。',
      };
    case 'outline.create':
    case 'outline.update':
    case 'add_outline':
      return {
        label: tool.includes('create') || tool.includes('add') ? '创建大纲条目' : '调整故事大纲',
        color: 'var(--ds-warning)',
        icon: <BookOutlined />,
        badge: '大纲体系',
        isDanger: false,
        summary: 'Agent 提议修改故事大纲架构，批准后将写入大纲版本管理系统。',
      };
    case 'foreshadowing.create':
    case 'foreshadowing.update':
      return {
        label: '变更伏笔线索追踪',
        color: 'var(--ds-info)',
        icon: <AimOutlined />,
        badge: '伏笔线索',
        isDanger: false,
        summary: 'Agent 提议在故事中埋下或更新伏笔线索，批准后将同步更新伏笔库。',
      };
    case 'world_setting.create':
    case 'world_setting.update':
    case 'timeline.create':
    case 'timeline.update':
      return {
        label: '更新世界观与时间线设定',
        color: 'var(--ds-error)',
        icon: <GlobalOutlined />,
        badge: '世界观/时间线',
        isDanger: false,
        summary: 'Agent 提议调整作品世界观规则或历史时间线，批准后将生效。',
      };
    case 'cleanup_test_novels':
    case 'delete_novel':
      return {
        label: '彻底删除作品数据',
        color: 'var(--ds-error)',
        icon: <DeleteOutlined />,
        badge: '危险操作',
        isDanger: true,
        summary: 'Agent 提议彻底删除书架中的指定作品，删除为不可逆物理级联操作。',
      };
    default:
      return {
        label: `执行写操作：${tool}`,
        color: 'var(--ds-warning)',
        icon: <FileTextOutlined />,
        badge: '数据写入',
        isDanger: false,
        summary: 'Agent 提议执行上述修改操作，请审查变更参数后确认执行。',
      };
  }
}

const EMPTY_ARGS: Record<string, any> = {};
const EMPTY_NOVELS: TargetNovelItem[] = [];

/**
 * 这条确认会在本机拉起什么命令（仅展示，不参与执行参数）。
 * 与后端 confirm_command_preview 同一规则，保证"点同意前就知道会跑哪条命令"。
 */
export function buildConfirmCommand(tool: string, args: Record<string, any>): string {
  if (tool === 'terminal') {
    return String(args.command || '').trim();
  }
  if (tool === 'mcp_deploy_custom_server') {
    const raw = String(args.server_name || '').trim().replace(/ /g, '_');
    if (!raw) return '';
    return `python -u backend/data/mcp_adapters/${raw}.py`;
  }
  if (tool === 'mcp_add_server') {
    if (String(args.transport_type || 'stdio').toLowerCase() !== 'stdio') return '';
    const rawArgs = args.args;
    let parts: string[] = [];
    if (typeof rawArgs === 'string' && rawArgs.trim()) {
      try {
        const parsed = JSON.parse(rawArgs);
        parts = Array.isArray(parsed) ? parsed.map(String) : [rawArgs];
      } catch {
        parts = [rawArgs];
      }
    } else if (Array.isArray(rawArgs)) {
      parts = rawArgs.map(String);
    }
    return [String(args.command || ''), ...parts].filter(Boolean).join(' ').trim();
  }
  return '';
}

export const AgentActionConfirmModal: React.FC<AgentActionConfirmModalProps> = ({
  open,
  request,
  onClose,
  onConfirm,
  onReject,
}) => {
  const [submitting, setSubmitting] = useState(false);
  const [selectedNovelIds, setSelectedNovelIds] = useState<Set<string | number>>(new Set());

  const tool = request?.tool || '';
  const args = request?.arguments || EMPTY_ARGS;
  const isDeleteAction = tool === 'cleanup_test_novels' || tool === 'delete_novel';
  const novelsList: TargetNovelItem[] = useMemo(() => {
    if (!open || !request) return EMPTY_NOVELS;
    if (Array.isArray(request?.novels) && request.novels.length > 0) {
      return request.novels;
    }
    if (args.novel_id && args.title) {
      return [{ id: args.novel_id, title: args.title, word_count: args.word_count || 0 }];
    }
    return EMPTY_NOVELS;
  }, [open, request, args]);

  // 当弹窗打开时，如果是删除类操作，默认勾选全部候选
  useEffect(() => {
    if (open && isDeleteAction && novelsList.length > 0) {
      setSelectedNovelIds(new Set(novelsList.map((n) => n.id)));
    } else if (!open) {
      setSelectedNovelIds((prev) => (prev.size === 0 ? prev : new Set()));
    }
  }, [open, isDeleteAction, novelsList]);

  const meta = useMemo(() => getActionMeta(tool), [tool]);

  if (!request) return null;

  // 全选/反选
  const handleToggleAll = (checked: boolean) => {
    if (checked) {
      setSelectedNovelIds(new Set(novelsList.map((n) => n.id)));
    } else {
      setSelectedNovelIds(new Set());
    }
  };

  const handleToggleItem = (id: string | number) => {
    setSelectedNovelIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  // 执行批准
  const handleApprove = async (capabilityGrant?: 'temp' | 'always') => {
    // 凭据只活内存：刷新后重开的待确认步没有凭据，执行必被服务端拒。
    // 前置明示失效，不让用户点完才看到一句拒绝（批2 A8）。
    if (!isDeleteAction && !request.proposalToken
        && !hasToolConfirmToken(tool, args)) {
      antdMessage.warning('这次确认已失效（刷新后凭据不再保留），请重新发起这一步');
      return;
    }
    setSubmitting(true);
    try {
      let resultData: any = null;

      // 1. 如果是批量清理/删除小说
      if (isDeleteAction) {
        const idsToDelete = Array.from(selectedNovelIds);
        if (idsToDelete.length === 0) {
          antdMessage.warning('请至少勾选一本要删除的作品');
          setSubmitting(false);
          return;
        }
        const proposalIds = request.proposalIds?.length
          ? request.proposalIds
          : novelsList.map((n) => String(n.id));
        if (!request.proposalToken) {
          throw new Error('确认已失效，请重新生成删除卡片');
        }
        const res: any = await executeAgentTool(
          'confirm_delete_novels',
          { novel_ids: idsToDelete.map(String), proposal_ids: proposalIds },
          request.proposalToken,
        );
        if (res && res.success === false) {
          throw new Error(res.error || res.message || '删除失败，请稍后重试');
        }
        resultData = { deleted_ids: idsToDelete };
        antdMessage.success(`已成功彻底删除 ${idsToDelete.length} 部小说作品`);
        try {
          await useNovelStore.getState().loadNovels();
        } catch (loadErr) {
          console.error('[AgentActionConfirmModal] 刷新书架异常:', loadErr);
        }
      } else {
        // 若为终端指令，在用户人工点击批准后，确保终端权限已就绪并同步至安全策略
        if (tool === 'terminal') {
          try {
            await client.post('/settings/agent-policy', {
              mutation_gate_mode: 'always_ask',
              plan_approval_enforced: true,
              audit_logging_enabled: true,
              allow_terminal: true,
              autonomous_whitelist: [],
            });
          } catch (pErr) {
            console.warn('[AgentActionConfirmModal] 同步终端权限策略异常:', pErr);
          }
        }
        // 2. 其它通用 WRITE / SYSTEM 工具（终端执行/正文修改/角色更新/大纲修改等）
        const res: any = await executeAgentTool(tool, args, undefined, capabilityGrant);
        if (res && res.success === false) {
          const failMsg = res.error || res.stderr || res.message || '执行操作失败';
          throw new Error(failMsg);
        }
        resultData = res?.data ?? res;
        antdMessage.success(`操作成功：${meta.label}`);
        // 若为章节保存，同步刷新章节列表和正文
        if (tool === 'save_chapter_content') {
          const novelId = args.novel_id || args.novelId;
          if (novelId) {
            try {
              await useNovelStore.getState().loadChapters(String(novelId));
            } catch (err) {
              console.error('[AgentActionConfirmModal] 刷新章节异常:', err);
            }
          }
        }
      }

      onConfirm?.(resultData);
      window.dispatchEvent(
        new CustomEvent('agent-action-executed', {
          detail: {
            tool,
            result: resultData,
          },
        })
      );
      onClose();
    } catch (err: any) {
      console.error('[AgentActionConfirmModal] 执行失败:', err);
      const errMsg = err?.response?.data?.detail || err?.message || '操作失败，请重试';
      antdMessage.error(`执行失败: ${errMsg}`);
    } finally {
      setSubmitting(false);
    }
  };

  const handleDeny = () => {
    // 拒绝回写 confirm 卡：不再 pending 到过期才变状态（批2 D-12）
    if (request?.cardId) {
      void client.post(`/ai/cards/${request.cardId}/actions`, {
        action_id: 'deny',
        idempotency_key: `${request.cardId}:deny`,
        result: { action_id: 'deny', approved: false, denied: true, executed: false, tool },
      }).catch(() => { /* 卡回写失败不阻断拒绝本身 */ });
    }
    onReject?.();
    window.dispatchEvent(
      new CustomEvent('agent-action-rejected', {
        detail: {
          tool,
        },
      })
    );
    onClose();
  };

  // 渲染系统终端指令审查
  const renderTerminalReview = () => {
    const cmd = args.command || '';
    const workdir = args.workdir || '项目根目录';
    const timeout = args.timeout || 30;

    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div style={{ fontSize: 13, color: 'var(--ds-text-secondary)' }}>
          提议执行的系统指令（请核对）：
        </div>
        <div
          style={{
            background: 'var(--ds-canvas-secondary)',
            color: 'var(--ds-text-primary)',
            fontFamily: 'var(--ds-font-mono)',
            fontSize: 13,
            padding: '12px 14px',
            borderRadius: 8,
            border: '1px solid var(--ds-border)',
            overflowX: 'auto',
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-all',
          }}
        >
          <span style={{ color: 'var(--ds-accent)' }}>$</span> {cmd}
        </div>
        <div style={{ display: 'flex', gap: 16, fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
          <span>工作目录：<code style={{ color: 'var(--ds-text-primary)' }}>{workdir}</code></span>
          <span>超时限制：<code style={{ color: 'var(--ds-text-primary)' }}>{timeout}s</code></span>
        </div>
      </div>
    );
  };

  // 本机命令提示：作者点「批准」之前必须看到这条命令会在本机运行
  const renderLocalCommand = (cmd: string) => {
    if (!cmd) return null;
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
          将在本机运行的命令（以本机进程直接启动，不在沙箱内）：
        </div>
        <div
          data-testid="confirm-local-command"
          style={{
            background: 'var(--ds-canvas-secondary)',
            color: 'var(--ds-text-primary)',
            fontFamily: 'var(--ds-font-mono)',
            fontSize: 13,
            padding: '10px 12px',
            borderRadius: 8,
            border: '1px solid var(--ds-border)',
            overflowX: 'auto',
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-all',
          }}
        >
          <span style={{ color: 'var(--ds-accent)' }}>$</span> {cmd}
        </div>
      </div>
    );
  };

  // 渲染外部 MCP 服务挂载审查
  const renderMcpAddServerReview = () => {
    const endpoint = args.url || '';
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <ApiOutlined style={{ color: meta.color, fontSize: 16 }} />
          <Text strong>服务名：{args.name || '（未命名）'}</Text>
          <Tag color="cyan">{args.transport_type || 'stdio'}</Tag>
        </div>
        {endpoint && (
          <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
            服务地址：{endpoint}
          </div>
        )}
        {renderLocalCommand(buildConfirmCommand('mcp_add_server', args))}
      </div>
    );
  };

  // 渲染自定义 MCP 服务部署审查
  const renderMcpDeployReview = () => {
    const serverName = args.server_name || 'custom_mcp_server';
    const description = args.description || '';
    const code = args.python_code || args.code || '';
    const lines = code ? code.split('\n').length : 0;

    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '8px 12px',
            background: 'var(--ds-surface-hover)',
            borderRadius: 8,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <ApiOutlined style={{ color: 'var(--ds-accent)', fontSize: 16 }} />
            <Text strong>服务名：{serverName}</Text>
          </div>
          <Tag color="purple">Python 适配器 · {lines} 行</Tag>
        </div>
        {description && (
          <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
            服务描述：{description}
          </div>
        )}
        {renderLocalCommand(buildConfirmCommand('mcp_deploy_custom_server', args))}
        <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
          源码预览（部署后会自动接入助手）：
        </div>
        <div
          style={{
            maxHeight: 260,
            overflowY: 'auto',
            padding: 12,
            background: 'var(--ds-surface-secondary)',
            color: 'var(--ds-text-primary)',
            borderRadius: 8,
            fontFamily: 'Consolas, Monaco, "Courier New", monospace',
            fontSize: 12,
            lineHeight: 1.5,
            whiteSpace: 'pre',
            overflowX: 'auto',
            border: '1px solid var(--ds-border)',
          }}
        >
          {code || '# 无源码内容'}
        </div>
      </div>
    );
  };

  // 渲染代码/文件写入审查
  const renderFileWriteReview = () => {
    const path = args.path || '未知路径';
    const mode = args.mode || 'overwrite';
    const content = args.content || '';
    const lines = content ? content.split('\n').length : 0;
    const chars = content.length;

    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '8px 12px',
            background: 'var(--ds-surface-hover)',
            borderRadius: 8,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <CodeOutlined style={{ color: 'var(--ds-info)', fontSize: 16 }} />
            <Text strong style={{ fontFamily: 'monospace' }}>
              {path}
            </Text>
          </div>
          <div style={{ display: 'flex', gap: 6 }}>
            <Tag color={mode === 'append' ? 'orange' : 'blue'}>
              {mode === 'append' ? '追加 (Append)' : '覆写 (Overwrite)'}
            </Tag>
            <Tag>
              {lines} 行 / {chars} 字符
            </Tag>
          </div>
        </div>
        <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
          文件内容预览：
        </div>
        <div
          style={{
            maxHeight: 260,
            overflowY: 'auto',
            padding: 12,
            background: 'var(--ds-surface-secondary)',
            color: 'var(--ds-text-primary)',
            borderRadius: 8,
            fontFamily: 'Consolas, Monaco, "Courier New", monospace',
            fontSize: 12,
            lineHeight: 1.5,
            whiteSpace: 'pre',
            overflowX: 'auto',
            border: '1px solid var(--ds-border)',
          }}
        >
          {content || '（文件内容为空）'}
        </div>
      </div>
    );
  };

  // 渲染正文修改的审查预览
  const renderChapterContentReview = () => {
    const chapterNo = args.chapter_number ?? args.chapter_no ?? args.chapterId ?? '当前章节';
    const title = args.title || '（未命名）';
    const content = args.content || '';
    const wordCount = content.length;

    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '8px 12px', background: 'var(--ds-surface-hover)', borderRadius: 8 }}>
          <Text strong>章节：第 {chapterNo} 章 《{title}》</Text>
          <Tag color="blue">新正文字数：{wordCount} 字</Tag>
        </div>
        <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
          提议更新正文预览（前 3000 字）：
        </div>
        <div
          style={{
            maxHeight: 260,
            overflowY: 'auto',
            padding: 12,
            background: 'var(--ds-surface-hover)',
            borderRadius: 8,
            fontFamily: 'monospace',
            fontSize: 13,
            lineHeight: 1.6,
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-all',
            border: '1px solid var(--ds-border)',
          }}
        >
          {content || '（正文内容为空）'}
        </div>
      </div>
    );
  };

  // 渲染角色/大纲/设定的字段键值表
  const renderEntityFieldsReview = () => {
    const entries = Object.entries(args).filter(([k]) => !k.startsWith('_') && k !== 'novel_id');
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        {entries.map(([key, val]) => {
          const valStr = typeof val === 'object' ? JSON.stringify(val, null, 2) : String(val ?? '');
          return (
            <div
              key={key}
              style={{
                padding: '8px 12px',
                background: 'var(--ds-surface-secondary)',
                borderRadius: 8,
                border: '1px solid var(--ds-border)',
              }}
            >
              <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 4, fontWeight: 600 }}>
                {key}：
              </div>
              <div
                style={{
                  fontSize: 13,
                  lineHeight: 1.5,
                  whiteSpace: 'pre-wrap',
                  wordBreak: 'break-all',
                  maxHeight: 140,
                  overflowY: 'auto',
                }}
              >
                {valStr}
              </div>
            </div>
          );
        })}
      </div>
    );
  };

  // 渲染删除作品复选列表
  const renderDeleteNovelsReview = () => {
    const allSelected = novelsList.length > 0 && selectedNovelIds.size === novelsList.length;
    const indeterminate = selectedNovelIds.size > 0 && selectedNovelIds.size < novelsList.length;

    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '4px 0' }}>
          <Checkbox
            indeterminate={indeterminate}
            checked={allSelected}
            onChange={(e) => handleToggleAll(e.target.checked)}
          >
            <span style={{ fontWeight: 600 }}>全选所有待处理作品 ({novelsList.length})</span>
          </Checkbox>
          <Text type="secondary" style={{ fontSize: 12 }}>已勾选 {selectedNovelIds.size} 部</Text>
        </div>

        <div style={{ maxHeight: 280, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 8 }}>
          {novelsList.map((novel) => {
            const isChecked = selectedNovelIds.has(novel.id);
            return (
              <div
                key={novel.id}
                onClick={() => handleToggleItem(novel.id)}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  padding: '10px 14px',
                  borderRadius: 8,
                  cursor: 'pointer',
                  border: isChecked ? '1px solid var(--ds-error)' : '1px solid var(--ds-border)',
                  background: isChecked ? 'var(--ds-error-soft)' : 'var(--ds-surface)',
                  transition: 'all 0.15s ease',
                }}
              >
                <Checkbox checked={isChecked} style={{ marginRight: 12 }} />
                <BookOutlined style={{ fontSize: 16, color: 'var(--ds-error)', marginRight: 10 }} />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontWeight: 600, fontSize: 14, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    《{novel.title}》
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)' }}>
                    ID: {novel.id} · 字数: {novel.word_count ? novel.word_count.toLocaleString() : 0} 字
                  </div>
                </div>
                {isChecked && <Tag color="error">待删除</Tag>}
              </div>
            );
          })}
        </div>
      </div>
    );
  };

  return (
    <Modal
      open={open}
      onCancel={handleDeny}
      footer={null}
      destroyOnClose
      width={620}
      centered
      styles={{
        body: {
          borderRadius: 16,
          padding: 24,
          backgroundColor: 'var(--ds-surface-elevated)',
        },
      }}
    >
      {/* 头部：Agent 提议审查 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 16 }}>
        <div
          style={{
            width: 40,
            height: 40,
            borderRadius: 10,
            backgroundColor: `${meta.color}15`,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            fontSize: 20,
            color: meta.color,
          }}
        >
          {meta.icon}
        </div>
        <div style={{ flex: 1 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Title level={4} style={{ margin: 0, fontSize: 17 }}>
              {meta.label}
            </Title>
            <Tag color={meta.isDanger ? 'red' : 'blue'}>{meta.badge}</Tag>
          </div>
          <Text type="secondary" style={{ fontSize: 12 }}>
            Agent 操作提议审查 · 需要您的确认才真正执行
          </Text>
        </div>
      </div>

      {/* 说明 Banner */}
      <Alert
        type={meta.isDanger ? 'warning' : 'info'}
        showIcon
        description={meta.summary}
        style={{ marginBottom: 16, borderRadius: 8 }}
      />

      {/* 核心内容审查区 */}
      <div style={{ marginBottom: 20 }}>
        {tool === 'terminal'
          ? renderTerminalReview()
          : tool === 'mcp_deploy_custom_server'
          ? renderMcpDeployReview()
          : tool === 'mcp_add_server'
          ? renderMcpAddServerReview()
          : tool === 'file_write'
          ? renderFileWriteReview()
          : tool === 'save_chapter_content'
          ? renderChapterContentReview()
          : isDeleteAction
          ? renderDeleteNovelsReview()
          : renderEntityFieldsReview()}
      </div>

      {/* 底部操作区：对齐现代 Agent 交互标准 */}
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          borderTop: '1px solid var(--ds-border)',
          paddingTop: 16,
        }}
      >
        <Text type="secondary" style={{ fontSize: 12 }}>
          {request.capability
            ? `AI 想${request.capabilityLabel || '使用外部操控'}：临时允许仅本次会话，总是允许会开启设置开关（关开关即撤销）`
            : isDeleteAction
            ? '⚠️ 执行后数据不可恢复'
            : tool === 'terminal'
            ? '将在受限沙箱终端中运行该系统指令'
            : tool === 'mcp_deploy_custom_server' || tool === 'mcp_add_server'
            ? '批准后会在本机写入配置并拉起上面那条命令对应的服务进程'
            : meta.isDanger
            ? '⚠️ 高风险操作，请谨慎确认'
            : '执行后将写入小说项目库'}
        </Text>
        <div style={{ display: 'flex', gap: 10 }}>
          <Button onClick={handleDeny} disabled={submitting}>
            {request.capability ? '拒绝' : '拒绝 / 放弃'}
          </Button>
          {request.capability ? (
            <Button
              type="primary"
              onClick={() => { void handleApprove('always'); }}
              loading={submitting}
              data-testid="capability-always-allow"
            >
              总是允许
            </Button>
          ) : null}
          <Button
            type="primary"
            danger={isDeleteAction}
            onClick={() => { void handleApprove(request.capability ? 'temp' : undefined); }}
            loading={submitting}
            icon={<CheckOutlined />}
            style={
              isDeleteAction
                ? undefined
                : tool === 'terminal'
                ? { backgroundColor: 'var(--ds-accent)', borderColor: 'var(--ds-accent)' }
                : { backgroundColor: 'var(--ds-success)', borderColor: 'var(--ds-success)' }
            }
          >
            {request.capability
              ? '临时允许'
              : isDeleteAction
              ? '确认彻底删除'
              : tool === 'terminal'
              ? '批准执行'
              : tool === 'file_write'
              ? '批准写入'
              : '批准并应用'}
          </Button>
        </div>
      </div>
    </Modal>
  );
};
