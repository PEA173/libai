/**
 * 历史对话：列出 / 搜索 / 点开继续对话 / 重命名 / 删除 / 清空。
 *
 * 数据来源：本软件自己的会话库（软件目录内）。既有会话记录只读展示 ——
 * 不迁移、不改它、不搬它；新写入一律进本软件自己的库。
 * 没有数据就说没有：空态只显示一句「还没有对话」，不渲染任何假行。
 */
import { searchMatch } from '@/utils/pinyinSearch';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { InlineSplitPanel } from '@/components/layout/InlineSplitPanel';
import {
  Alert,
  App as AntApp,
  Button,
  Input,
  List,
  Modal,
  Popconfirm,
  Space,
  Spin,
  Tag,
  Tooltip,
  Typography,
} from 'antd';
import { assistantHubApi } from '../../api/assistantHub';
import { EmptyState } from '../../design-system/feedback';
import type { HistoryMessage, HistorySession, HistoryStorage } from '../../api/assistantHub';
import { aiChatWithUsage } from '../../api/ai';
import { Icon } from '../../design-system/icons';
import { loadSessions, saveSessions, type ChatSession } from '../../components/GlobalAIAssistant.types';

const LOCAL_PREFIX = 'local-chat:';

/** 三路去重指纹：与后端 session_fingerprint 逐字同口径（首条用户消息归一化前 120 字） */
export function sessionFingerprint(firstUserText: string): string {
  return String(firstUserText || '').replace(/\s+/g, ' ').trim().slice(0, 120);
}

/**
 * 同一段对话可能同时出现在本软件会话库、内核只读文件、前端 localStorage 三处，
 * 三处 id 互不相同（批2D 前合并时不去重，列表里同一段对话出现两三遍）。
 * 按指纹认亲只留一条：优先能继续写的，其次消息更多的；指纹为空不参与去重（宁可重复不误删）。
 */
export function dedupeHistorySessions(list: HistorySession[]): { sessions: HistorySession[]; merged: number } {
  const byFingerprint = new Map<string, HistorySession>();
  const out: HistorySession[] = [];
  let merged = 0;
  const score = (s: HistorySession) =>
    (s.readOnly ? 0 : 100000) + (s.messageCount || 0) * 10 + (isLocalSessionId(s.id) ? 1 : 0);
  for (const item of list) {
    const fp = (item.fingerprint || '').trim();
    if (!fp) { out.push(item); continue; }
    const prev = byFingerprint.get(fp);
    if (!prev) { byFingerprint.set(fp, item); out.push(item); continue; }
    merged += 1;
    if (score(item) > score(prev)) {
      out[out.indexOf(prev)] = item;
      byFingerprint.set(fp, item);
    }
  }
  return { sessions: out, merged };
}

function isLocalSessionId(id: string): boolean {
  return id.startsWith(LOCAL_PREFIX);
}

function toHistorySession(s: ChatSession): HistorySession {
  const msgs: HistoryMessage[] = (s.messages || []).map((m, idx) => ({
    id: m.id || `${s.id}-m-${idx}`,
    seq: idx + 1,
    role: m.role === 'assistant' ? 'assistant' : m.role === 'system' ? 'system' : 'user',
    content: String(m.content || ''),
    createdAt: m.timestamp || s.updatedAt || s.createdAt || '',
  }));
  const rawScope = (s as unknown as { contextScope?: string; scope?: string }).contextScope
    ?? (s as unknown as { scope?: string }).scope;
  const scopeLabel =
    rawScope === 'editor'
      ? '作品对话'
      : rawScope === 'incubation'
        ? '孵化对话'
        : 'AI 助手';
  const lastAssistant = [...(s.messages || [])]
    .reverse()
    .find((m) => m.role === 'assistant' && Boolean((m as unknown as { modelName?: string }).modelName));
  const lastModel = (lastAssistant as unknown as { modelName?: string } | undefined)?.modelName;
  return {
    id: `${LOCAL_PREFIX}${s.id}`,
    title: s.summaryTitle || s.title || '未命名对话',
    mode: '',
    model: lastModel || scopeLabel,
    createdAt: s.createdAt || s.updatedAt || '',
    updatedAt: s.updatedAt || s.createdAt || '',
    messageCount: msgs.length,
    readOnly: false,
    fingerprint: sessionFingerprint(
      (s.messages || []).find((m) => m.role === 'user')?.content || '',
    ),
    messages: msgs,
  } as HistorySession;
}

function listLocalHistorySessions(keyword = ''): HistorySession[] {
  const kw = keyword.trim().toLowerCase();
  const raw = loadSessions().filter((s) => Array.isArray(s.messages) && s.messages.length > 0);
  const filtered = kw
    ? raw.filter((s) => {
        if (searchMatch([s.summaryTitle || '', s.title || ''], kw)) return true;
        return (s.messages || []).some((m) => String(m.content || '').toLowerCase().includes(kw));
      })
    : raw;
  return filtered.map(toHistorySession);
}

const { Title, Text, Paragraph } = Typography;

const ROLE_LABELS: Record<string, string> = { user: '我', assistant: 'AI', system: '系统' };

function formatTime(value: string): string {
  if (!value) return '—';
  const num = Number(value);
  const date = Number.isFinite(num) && String(num) === value.trim() ? new Date(num) : new Date(value);
  if (Number.isNaN(date.getTime())) return '—';
  return date.toLocaleString('zh-CN', { hour12: false });
}

export default function HistoryConsole() {
  const { message } = AntApp.useApp();
  const [sessions, setSessions] = useState<HistorySession[]>([]);
  const [storage, setStorage] = useState<HistoryStorage | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [query, setQuery] = useState('');
  const [active, setActive] = useState<HistorySession | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [loadingSession, setLoadingSession] = useState(false);
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const [renaming, setRenaming] = useState<HistorySession | null>(null);
  const [renameText, setRenameText] = useState('');
  const [busyId, setBusyId] = useState('');
  /** 本次合并时认亲合并掉的重复条数（同一段对话在三处各存一份） */
  const [mergedDuplicates, setMergedDuplicates] = useState(0);
  /** 当前助手模式：续聊这条新建路径把它带进请求（切换后新开对话就按新模式走） */
  const [currentMode, setMode] = useState('');

  const load = useCallback(async (keyword = '') => {
    setLoading(true);
    setFailed(false);
    try {
      const data = await assistantHubApi.listSessions({ query: keyword });
      const remoteSessions = Array.isArray(data.sessions) ? data.sessions : [];
      const localSessions = listLocalHistorySessions(keyword);
      const { sessions: deduped, merged: mergedCount } = dedupeHistorySessions(
        [...remoteSessions, ...localSessions],
      );
      deduped.sort((a, b) => {
        const ta = new Date(a.updatedAt || a.createdAt || 0).getTime() || 0;
        const tb = new Date(b.updatedAt || b.createdAt || 0).getTime() || 0;
        return tb - ta;
      });
      setMergedDuplicates(mergedCount);
      setSessions(deduped);
      setStorage(data.storage);
    } catch {
      const localSessions = listLocalHistorySessions(keyword);
      if (localSessions.length > 0) {
        setSessions(localSessions);
      } else {
        setSessions([]);
        setFailed(true);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load('');
  }, [load]);

  useEffect(() => {
    // 模式读不到不影响看历史：拿不到就当没有，不发假模式
    assistantHubApi.listModes()
      .then((data) => setMode(data.current))
      .catch(() => setMode(''));
  }, []);

  const localCount = useMemo(
    () => sessions.filter((s) => !s.readOnly).length,
    [sessions],
  );

  const openSession = useCallback(async (session: HistorySession) => {
    setDrawerOpen(true);
    if (isLocalSessionId(session.id)) {
      const rawId = session.id.slice(LOCAL_PREFIX.length);
      const found = loadSessions().find((s) => s.id === rawId);
      setLoadingSession(false);
      if (found) {
        setActive(toHistorySession(found));
      } else {
        setActive(session);
      }
      return;
    }
    setLoadingSession(true);
    setActive(null);
    try {
      const data = await assistantHubApi.openSession(session.id);
      setActive(data.session);
    } catch {
      message.error('这条记录暂时打不开，请稍后再试');
      setDrawerOpen(false);
    } finally {
      setLoadingSession(false);
    }
  }, [message]);

  /**
   * 接着说一句话。
   * 关键语义：先新建一条会话并把旧消息回填进去（继续对话），新消息写进**新会话**；
   * 旧会话一条都不动 —— 历史是账本，不是草稿纸。
   */
  const sendMessage = useCallback(async () => {
    const text = draft.trim();
    if (!text || !active || sending) return;
    setSending(true);
    try {
      if (isLocalSessionId(active.id)) {
        const rawId = active.id.slice(LOCAL_PREFIX.length);
        const now = new Date().toISOString();
        const userEntry = { id: `u-${Date.now()}`, role: 'user' as const, content: text, timestamp: now, status: 'done' as const };
        const allLocal = loadSessions();
        const target = allLocal.find((s) => s.id === rawId);
        if (target) {
          const updatedMsgs = [...(target.messages || []), userEntry];
          const updatedLocal = allLocal.map((s) =>
            s.id === rawId ? { ...s, messages: updatedMsgs, updatedAt: now } : s,
          );
          saveSessions(updatedLocal);
          setActive(toHistorySession({ ...target, messages: updatedMsgs, updatedAt: now }));
          setDraft('');
          try {
            const history = updatedMsgs
              .filter((m) => m.role === 'user' || m.role === 'assistant')
              .map((m) => ({ role: m.role, content: m.content }));
            const reply = await aiChatWithUsage(history);
            if (reply && reply.content) {
              const replyNow = new Date().toISOString();
              const aiEntry = { id: `a-${Date.now()}`, role: 'assistant' as const, content: reply.content, timestamp: replyNow, status: 'done' as const };
              const finalMsgs = [...updatedMsgs, aiEntry];
              const finalLocal = loadSessions().map((s) =>
                s.id === rawId ? { ...s, messages: finalMsgs, updatedAt: replyNow } : s,
              );
              saveSessions(finalLocal);
              setActive(toHistorySession({ ...target, messages: finalMsgs, updatedAt: replyNow }));
            }
          } catch {
            message.error('AI 服务暂时不可用，请稍后再试');
          }
          await load(query);
        }
        return;
      }
      const forked = await assistantHubApi.continueSession(active.id, currentMode);
      let next = await assistantHubApi.appendMessage(forked.id, 'user', text);
      setActive(next);
      setDraft('');
      try {
        const history: Array<{ role: string; content: string }> = (next.messages ?? [])
          .filter((m: HistoryMessage) => m.role === 'user' || m.role === 'assistant')
          .map((m: HistoryMessage) => ({ role: m.role, content: m.content }));
        const reply = await aiChatWithUsage(history);
        if (reply && reply.content) {
          next = await assistantHubApi.appendMessage(next.id, 'assistant', reply.content);
          setActive(next);
        }
      } catch {
        message.error('AI 服务暂时不可用，请稍后再试');
      }
      await load(query);
    } catch {
      message.error('没能接上这段对话，请稍后再试');
    } finally {
      setSending(false);
    }
  }, [active, draft, sending, message, load, query, currentMode]);

  const commitRename = useCallback(async () => {
    if (!renaming) return;
    const title = renameText.trim();
    if (!title) {
      message.warning('标题不能为空');
      return;
    }
    setBusyId(renaming.id);
    try {
      if (isLocalSessionId(renaming.id)) {
        const rawId = renaming.id.slice(LOCAL_PREFIX.length);
        const updated = loadSessions().map((s) =>
          s.id === rawId ? { ...s, title, summaryTitle: title } : s,
        );
        saveSessions(updated);
      } else {
        await assistantHubApi.renameSession(renaming.id, title);
      }
      setRenaming(null);
      message.success('已改名');
      await load(query);
    } catch {
      message.error('没能改名，请稍后再试');
    } finally {
      setBusyId('');
    }
  }, [renaming, renameText, message, load, query]);

  const remove = useCallback(async (session: HistorySession) => {
    setBusyId(session.id);
    try {
      if (isLocalSessionId(session.id)) {
        const rawId = session.id.slice(LOCAL_PREFIX.length);
        saveSessions(loadSessions().filter((s) => s.id !== rawId));
      } else {
        await assistantHubApi.deleteSession(session.id);
      }
      message.success('已删除');
      await load(query);
    } catch {
      message.error('没能删除，请稍后再试');
    } finally {
      setBusyId('');
    }
  }, [message, load, query]);

  const clearAll = useCallback(async () => {
    try {
      const result = await assistantHubApi.clearSessions();
      saveSessions([]);
      await load(query);
      if (result.kernelRemaining > 0) {
        message.warning(
          `本软件记录已清空；内核只读记录 ${result.kernelRemaining} 条仍保留（不可在此删除）`,
        );
      } else {
        message.success('已清空');
      }
    } catch {
      message.error('没能清空，请稍后再试');
    }
  }, [message, load, query]);

  const messages = active?.messages ?? [];

  return (
    <div style={{ padding: '20px 24px 40px' }}>
      <div style={{ marginBottom: 16 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Title level={4} style={{ margin: 0, color: 'var(--ds-text-primary)' }}>历史对话</Title>
          <Tooltip title="只读记录只能看；能继续写的对话点开后可接着说，新内容记在新对话里">
            <span style={{ color: 'var(--ds-text-tertiary)', display: 'inline-flex', cursor: 'help' }}>
              <Icon name="info" size={14} />
            </span>
          </Tooltip>
        </div>
        <Text type="secondary" style={{ fontSize: 13 }}>
          过去的对话都在这里：可以搜索、接着上次继续说、改名或删除
        </Text>
      </div>

      <Space style={{ marginBottom: 12, width: '100%' }} wrap>
        <Input.Search
          data-testid="history-search"
          allowClear
          placeholder="搜索标题或对话内容"
          style={{ width: 280 }}
          onSearch={(value) => { setQuery(value); void load(value); }}
          onChange={(e) => { if (!e.target.value) { setQuery(''); void load(''); } }}
        />
        <Button autoInsertSpace={false} onClick={() => void load(query)} data-testid="history-refresh">刷新</Button>
        <Popconfirm
          title="清空全部对话？"
          okText="清空"
          cancelText="取消"
          disabled={localCount === 0}
          onConfirm={() => void clearAll()}
        >
          <Button autoInsertSpace={false} danger disabled={localCount === 0} data-testid="history-clear">清空</Button>
        </Popconfirm>
        <Text
          type="secondary"
          style={{ fontSize: 12 }}
          data-testid="history-storage"
          title={storage ? `数据位置：${storage.dataDir}` : undefined}
        >
          {storage?.dataDir
            ? `共 ${sessions.length} 段对话，保存在本机软件目录内`
              + (mergedDuplicates > 0 ? `（已合并 ${mergedDuplicates} 条重复记录）` : '')
            : `共 ${sessions.length} 段对话（本机浏览器记录；软件会话库暂时读不到）`}
        </Text>
      </Space>

      <InlineSplitPanel
        testId="history-console-split"
        detailOpen={drawerOpen}
        detailTitle={active?.title || '对话'}
        onCloseDetail={() => { setDrawerOpen(false); setActive(null); setDraft(''); }}
        detailWidth="min(560px, 48%)"
        detailContent={
          loadingSession ? (
            <div style={{ padding: '32px 0', textAlign: 'center' }}><Spin /></div>
          ) : (
            <>
              <div data-testid="history-messages" style={{ maxHeight: 420, overflowY: 'auto', marginBottom: 16 }}>
                {messages.length === 0 ? (
                  <EmptyState icon="library" size="compact" title="这条对话还没有内容" />
                ) : (
                  messages.map((m) => (
                    <div key={m.seq} data-testid="history-msg" style={{ marginBottom: 12 }}>
                      <Text style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                        {ROLE_LABELS[m.role] || '我'} · {formatTime(m.createdAt)}
                      </Text>
                      <Paragraph style={{ margin: '4px 0 0', color: 'var(--ds-text-primary)', whiteSpace: 'pre-wrap' }}>
                        {m.content}
                      </Paragraph>
                    </div>
                  ))
                )}
              </div>
              {active?.readOnly ? (
                <Alert type="info" showIcon description="这条记录只能看，不能接着写" />
              ) : (
                <Space.Compact style={{ width: '100%' }}>
                  <Input.TextArea
                    data-testid="history-draft"
                    value={draft}
                    autoSize={{ minRows: 2, maxRows: 5 }}
                    placeholder="接着说……新内容会记在一条新对话里，原来的记录不动"
                    onChange={(e) => setDraft(e.target.value)}
                  />
                  <Button
                    type="primary"
                    data-testid="history-send"
                    loading={sending}
                    disabled={!draft.trim()}
                    onClick={() => void sendMessage()}
                  >
                    发送
                  </Button>
                </Space.Compact>
              )}
            </>
          )
        }
      >
      {loading ? (
        <div style={{ padding: '48px 0', textAlign: 'center' }} data-testid="history-loading">
          <Spin />
        </div>
      ) : failed ? (
        <Alert
          type="error"
          showIcon
          description="历史对话暂时读不出来，请稍后再试"
          action={<Button size="small" onClick={() => void load(query)}>重试</Button>}
        />
      ) : sessions.length === 0 ? (
        <div data-testid="history-empty">
          <EmptyState icon="library" title="还没有对话" description="在 AI 助手中开始一段对话后，会记录在这里" />
        </div>
      ) : (
        <List
          data-testid="history-list"
          bordered
          dataSource={sessions}
          style={{ background: 'var(--ds-surface)', borderRadius: 8 }}
          renderItem={(item) => (
            <List.Item
              data-testid="history-row"
              style={{ contentVisibility: 'auto', containIntrinsicSize: 'auto 72px' }}
              actions={[
                <Button key="open" type="link" size="small" onClick={() => void openSession(item)}>
                  继续对话
                </Button>,
                item.readOnly ? null : (
                  <Button
                    key="rename"
                    type="link"
                    size="small"
                    onClick={() => { setRenaming(item); setRenameText(item.title); }}
                  >
                    重命名
                  </Button>
                ),
                item.readOnly ? null : (
                  <Popconfirm
                    key="delete"
                    title="删除这条对话？"
                    okText="删除"
                    cancelText="取消"
                    onConfirm={() => void remove(item)}
                  >
                    <Button type="link" size="small" danger loading={busyId === item.id}>删除</Button>
                  </Popconfirm>
                ),
              ].filter(Boolean)}
            >
              <List.Item.Meta
                title={(
                  <Space size={6} style={{ maxWidth: '100%', minWidth: 0 }}>
                    <span
                      title={item.title || '未命名对话'}
                      style={{
                        color: 'var(--ds-text-primary)', display: 'block', minWidth: 0,
                        overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
                      }}
                    >
                      {item.title || '未命名对话'}
                    </span>
                    {item.readOnly ? <Tag>只读</Tag> : null}
                  </Space>
                )}
                description={(
                  <Space size={12} wrap style={{ fontSize: 12 }}>
                    <span data-testid="history-time">{formatTime(item.updatedAt)}</span>
                    <span data-testid="history-count">{item.messageCount} 条消息</span>
                    <span data-testid="history-model">{item.model || '未记录模型'}</span>
                  </Space>
                )}
              />
            </List.Item>
          )}
        />
      )}
      </InlineSplitPanel>

      <Modal
        open={Boolean(renaming)}
        title="重命名对话"
        okText="保存"
        cancelText="取消"
        confirmLoading={Boolean(busyId)}
        onOk={() => void commitRename()}
        onCancel={() => setRenaming(null)}
      >
        <Input
          value={renameText}
          maxLength={120}
          onChange={(e) => setRenameText(e.target.value)}
          aria-label="对话标题"
        />
      </Modal>
    </div>
  );
}
