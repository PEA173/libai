/**
 * CreativeAIPanels.tsx
 * 创作 AI Drawer 内嵌选项卡面板（灵感/人物/世界观/大纲/融合）
 *
 * 统一底座约束：
 *  - 全部就地展开，不跳转独立页面（作者不离场）
 *  - 直接读取既有数据源：灵感资产层 / creative 角色·世界观·大纲 / FusionSession
 *  - 禁止重建平行数据库：人物/世界观/大纲读 creative 表，融合读 FusionSession
 */
import { useCallback, useEffect, useState } from 'react';
import { Button, Empty, List, Spin, Tag, Typography, message } from 'antd';
import {
  BulbOutlined,
  TeamOutlined,
  GlobalOutlined,
  UnorderedListOutlined,
  MergeCellsOutlined,
  PlusOutlined,
  SendOutlined,
  ReloadOutlined,
} from '@ant-design/icons';
import { listInspirations, type InspirationObject } from '../../api/inspirationBox';
import { charactersApi, worldApi, outlinesApi } from '../../api/creative';
import { listFusionSessions, createFusionSession, type FusionSession } from '../../api/fusion';
import { zhErr } from '../../api/client';
import type { ThemeColors } from './editorTypes';

const { Text } = Typography;

/* ========== 通用工具 ========== */

const excerpt = (t: string, max = 90): string => {
  const s = (t || '').replace(/\s+/g, ' ').trim();
  return s.length > max ? `${s.slice(0, max)}…` : s;
};

const SOURCE_TYPE_LABEL: Record<string, string> = {
  manual: '手动',
  imported_work: '作品导入',
  ai_generated: 'AI 生成',
  analysis_result: '分析结果',
  reading: '阅读收藏',
  ai_reader: 'AI 阅读',
  ranking: '扫榜对标',
  book_analysis: '拆书分析',
  fusion_result: '融合产物',
  mixed: '混合',
};

/* ========== 面板外壳：统一滚动区 + 顶部操作行 ========== */

interface PanelShellProps {
  theme: ThemeColors;
  loading: boolean;
  onRefresh: () => void;
  extra?: React.ReactNode;
  children: React.ReactNode;
}

function PanelShell({ theme, loading, onRefresh, extra, children }: PanelShellProps) {
  return (
    <div style={{ flex: 1, overflow: 'auto', padding: '12px', display: 'flex', flexDirection: 'column', gap: 8 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexShrink: 0 }}>
        <Text style={{ fontSize: 11, color: theme.textTertiary }}>就地查看 · 不离开编辑器</Text>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          {extra}
          <Button size="small" type="text" icon={<ReloadOutlined />} onClick={onRefresh} style={{ color: theme.textSecondary }} />
        </div>
      </div>
      <Spin spinning={loading}>
        {children}
      </Spin>
    </div>
  );
}

/* ========== 灵感 Tab ========== */

export interface InspirationTabProps {
  theme: ThemeColors;
  isDark: boolean;
  /** 将灵感内容注入对话输入框 */
  onSendToChat: (text: string) => void;
  /** 将灵感资产加入融合工作台（FusionSession） */
  onAddToFusion: (inspiration: InspirationObject) => void;
}

export function InspirationTab({ theme, isDark: _isDark, onSendToChat, onAddToFusion }: InspirationTabProps) {
  const [items, setItems] = useState<InspirationObject[]>([]);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await listInspirations({ limit: 20 });
      const list = Array.isArray(res?.items) ? res.items : [];
      // 优先展示与当前作品相关的灵感（按更新时间倒序）
      const sorted = [...list].sort((a, b) => String(b.updated_at || '').localeCompare(String(a.updated_at || '')));
      setItems(sorted);
    } catch (e) {
      message.warning(`灵感加载失败：${zhErr(e)}`);
      setItems([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  return (
    <PanelShell theme={theme} loading={loading} onRefresh={load}>
      {items.length === 0 ? (
        <Empty description="暂无灵感资产" style={{ padding: '32px 0' }} />
      ) : (
        <List
          dataSource={items}
          split={false}
          renderItem={it => (
            <div
              style={{
                padding: '8px 10px',
                marginBottom: 6,
                borderRadius: 8,
                border: `1px solid ${theme.border}`,
                background: 'var(--ds-surface-secondary)',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
                <BulbOutlined style={{ color: 'var(--ds-warning)', fontSize: 12 }} />
                <Text style={{ fontSize: 12, color: theme.textPrimary, flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {it.title}
                </Text>
                <Tag style={{ margin: 0, fontSize: 10, lineHeight: '16px' }} color="gold">
                  {SOURCE_TYPE_LABEL[it.source_type] || it.source_type || '灵感'}
                </Tag>
              </div>
              {it.user_note && (
                <Text style={{ fontSize: 11, color: theme.textSecondary, display: 'block', marginBottom: 6 }}>
                  {excerpt(it.user_note, 70)}
                </Text>
              )}
              <div style={{ display: 'flex', gap: 4, justifyContent: 'flex-end' }}>
                <Button
                  size="small"
                  type="text"
                  icon={<SendOutlined style={{ fontSize: 10 }} />}
                  onClick={() => onSendToChat(`${it.title}\n${it.user_note || ''}`.trim())}
                  style={{ fontSize: 11, color: theme.textSecondary, padding: '0 6px' }}
                >
                  引用到对话
                </Button>
                <Button
                  size="small"
                  type="text"
                  icon={<MergeCellsOutlined style={{ fontSize: 10 }} />}
                  onClick={() => onAddToFusion(it)}
                  style={{ fontSize: 11, color: 'var(--ds-primary)', padding: '0 6px' }}
                >
                  加入融合
                </Button>
              </div>
            </div>
          )}
        />
      )}
    </PanelShell>
  );
}

/* ========== 人物 Tab（读 creative 角色表，非平行数据库） ========== */

export interface CreativeListTabProps {
  theme: ThemeColors;
  isDark: boolean;
  novelId?: string;
  kind: 'characters' | 'world' | 'outline';
  onSendToChat: (text: string) => void;
}

const KIND_META: Record<string, { label: string; icon: React.ReactNode; color: string; empty: string }> = {
  characters: { label: '人物', icon: <TeamOutlined style={{ fontSize: 12 }} />, color: 'var(--ds-accent)', empty: '暂无人物设定' },
  world: { label: '世界观', icon: <GlobalOutlined style={{ fontSize: 12 }} />, color: 'var(--ds-info)', empty: '暂无世界观设定' },
  outline: { label: '大纲', icon: <UnorderedListOutlined style={{ fontSize: 12 }} />, color: 'var(--ds-primary)', empty: '暂无大纲' },
};

export function CreativeListTab({ theme, isDark: _isDark, novelId, kind, onSendToChat }: CreativeListTabProps) {
  const [items, setItems] = useState<Array<{ id: string; title: string; content: string; [k: string]: any }>>([]);
  const [loading, setLoading] = useState(false);
  const meta = KIND_META[kind];

  const load = useCallback(async () => {
    if (!novelId) {
      setItems([]);
      return;
    }
    setLoading(true);
    try {
      let res: any;
      if (kind === 'characters') res = await charactersApi.list(novelId);
      else if (kind === 'world') res = await worldApi.list(novelId);
      else res = await outlinesApi.list(novelId);
      const list = res?.code === 0 ? (Array.isArray(res.data) ? res.data : []) : [];
      setItems(list);
    } catch (e) {
      message.warning(`${meta.label}加载失败：${zhErr(e)}`);
      setItems([]);
    } finally {
      setLoading(false);
    }
  }, [novelId, kind, meta.label]);

  useEffect(() => { void load(); }, [load]);

  return (
    <PanelShell theme={theme} loading={loading} onRefresh={load}>
      {items.length === 0 ? (
        <Empty description={meta.empty} style={{ padding: '32px 0' }} />
      ) : (
        <List
          dataSource={items}
          split={false}
          renderItem={it => (
            <div
              style={{
                padding: '8px 10px',
                marginBottom: 6,
                borderRadius: 8,
                border: `1px solid ${theme.border}`,
                background: 'var(--ds-surface-secondary)',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
                <span style={{ color: meta.color }}>{meta.icon}</span>
                <Text style={{ fontSize: 12, color: theme.textPrimary, flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {it.title || '未命名'}
                </Text>
              </div>
              {it.content && (
                <Text style={{ fontSize: 11, color: theme.textSecondary, display: 'block', marginBottom: 6 }}>
                  {excerpt(it.content, 70)}
                </Text>
              )}
              <div style={{ display: 'flex', gap: 4, justifyContent: 'flex-end' }}>
                <Button
                  size="small"
                  type="text"
                  icon={<SendOutlined style={{ fontSize: 10 }} />}
                  onClick={() => onSendToChat(`${it.title || ''}\n${it.content || ''}`.trim())}
                  style={{ fontSize: 11, color: theme.textSecondary, padding: '0 6px' }}
                >
                  引用到对话
                </Button>
              </div>
            </div>
          )}
        />
      )}
    </PanelShell>
  );
}

/* ========== 融合工作台 Tab（复用 FusionSession，不重建融合系统） ========== */

export interface FusionTabProps {
  theme: ThemeColors;
  isDark: boolean;
  /** 将融合方案引用到对话输入框 */
  onSendToChat: (text: string) => void;
  /** 新建会话后切换到融合工作台页面（仅当作者明确要求进入完整工作台时） */
  onOpenWorkspace: (sessionId?: string) => void;
}

export function FusionTab({ theme, isDark: _isDark, onSendToChat, onOpenWorkspace }: FusionTabProps) {
  const [sessions, setSessions] = useState<FusionSession[]>([]);
  const [loading, setLoading] = useState(false);
  const [creating, setCreating] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const list = await listFusionSessions(undefined, 20);
      setSessions(Array.isArray(list) ? list : []);
    } catch (e) {
      message.warning(`融合会话加载失败：${zhErr(e)}`);
      setSessions([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const createNew = async () => {
    setCreating(true);
    try {
      const session = await createFusionSession({ name: `融合会话 ${new Date().toLocaleString('zh-CN')}` });
      if (session?.id) {
        message.success('已创建融合会话');
        onOpenWorkspace(session.id);
      }
    } catch (e) {
      message.error(`创建融合会话失败：${zhErr(e)}`);
    } finally {
      setCreating(false);
    }
  };

  const statusColor: Record<string, string> = {
    draft: 'default',
    active: 'processing',
    completed: 'success',
    archived: 'default',
  };

  return (
    <PanelShell
      theme={theme}
      loading={loading}
      onRefresh={load}
      extra={
        <Button
          size="small"
          type="primary"
          ghost
          icon={<PlusOutlined style={{ fontSize: 10 }} />}
          loading={creating}
          onClick={createNew}
          style={{ fontSize: 11, padding: '0 8px' }}
        >
          新建会话
        </Button>
      }
    >
      {sessions.length === 0 ? (
        <Empty description="暂无融合会话（可在灵感 Tab 将资产加入融合）" style={{ padding: '32px 0' }} />
      ) : (
        <List
          dataSource={sessions}
          split={false}
          renderItem={s => (
            <div
              style={{
                padding: '8px 10px',
                marginBottom: 6,
                borderRadius: 8,
                border: `1px solid ${theme.border}`,
                background: 'var(--ds-surface-secondary)',
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
                <MergeCellsOutlined style={{ color: 'var(--ds-primary)', fontSize: 12 }} />
                <Text style={{ fontSize: 12, color: theme.textPrimary, flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {s.name || '未命名会话'}
                </Text>
                <Tag style={{ margin: 0, fontSize: 10, lineHeight: '16px' }} color={statusColor[s.status] || 'default'}>
                  {s.status}
                </Tag>
              </div>
              <Text style={{ fontSize: 11, color: theme.textTertiary, display: 'block', marginBottom: 6 }}>
                {Array.isArray(s.assets) ? `${s.assets.length} 项资产` : '0 项资产'} · 更新于 {String(s.updated_at || '').slice(0, 16)}
              </Text>
              <div style={{ display: 'flex', gap: 4, justifyContent: 'flex-end' }}>
                <Button
                  size="small"
                  type="text"
                  icon={<SendOutlined style={{ fontSize: 10 }} />}
                  onClick={() => onSendToChat(`【融合方案引用】${s.name || ''}\n${s.current_draft || ''}`.trim())}
                  style={{ fontSize: 11, color: theme.textSecondary, padding: '0 6px' }}
                >
                  引用方案到对话
                </Button>
                <Button
                  size="small"
                  type="text"
                  onClick={() => onOpenWorkspace(s.id)}
                  style={{ fontSize: 11, color: 'var(--ds-primary)', padding: '0 6px' }}
                >
                  进入工作台
                </Button>
              </div>
            </div>
          )}
        />
      )}
    </PanelShell>
  );
}
