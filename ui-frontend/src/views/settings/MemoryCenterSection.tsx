/**
 * Aris 记住的事（2026-12-19 瘦身合并）
 *
 * 原「作者档案 / 记忆胶囊」两页签 + 注册表两套说法合并为一个列表：
 * 一条记忆一行，可搜索、按类型/状态筛、不再使用（可恢复）。
 * 自动整理的摘要（原胶囊）折在列表下方，不再单独成页。
 * 精选（策展）记忆可彻底删除（删源+注册表）；其余停用即不再召回、可恢复。
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Alert, App, Button, Card, Input, Select, Space, Spin, Tag, Typography, message } from 'antd';
import client from '@/api/client';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { EmptyState } from '@/design-system/feedback';
import {
  memoryCenterApi,
  type MemoryCapsule,
  type MemoryCenterOverview,
  type RegistryEntry,
} from '@/api/memoryCenter';

const { Text, Paragraph } = Typography;

const KIND_LABEL: Record<string, string> = {
  preference: '偏好',
  curated: '整理',
  episodic: '对话记录',
  decision: '决定',
  capsule: '摘要',
  profile: '档案',
  method: '方法',
};

const STATUS_LABEL: Record<string, string> = {
  active: '生效中',
  candidate: '待确认',
  superseded: '已被新版取代',
  expired: '已过期',
  rejected: '已停用',
  hypothesis: '待确认',
};

const SUMMARY_KIND_LABEL: Record<string, string> = {
  global: '关于你的摘要',
  project: '孵化项目摘要',
  novel: '作品摘要',
  fusion: '熔炼摘要',
};

const SOURCE_LABEL: Record<string, string> = {
  chat: '对话',
  manual: '手动填写',
  import: '导入',
  system: '自动整理',
  curated_memory: '整理',
};

/* 摘要正文清洗：内部模板注释/scope ID 不直出，连续「暂无记录」段合并（B28） */
export function cleanCapsuleContent(content: string): string {
  const lines = content
    .replace(/<!--[^]*?-->/g, '')
    .replace(/\b(?:novel|project|fusion):[\w-]+/g, '')
    .replace(/^(情节|偏好|策展|决策)[·:：]\s*(user|assistant)[:：]\s*/gm, '')
    .replace(/·global\b/g, '')
    .split('\n');
  const out: string[] = [];
  let emptyRun = 0;
  for (const line of lines) {
    const t = line.trim();
    if (/^[-*]?\s*暂无记录[。.]?$/.test(t) || t === '暂无内容') {
      emptyRun += 1;
      continue;
    }
    if (emptyRun > 0 && out.length && t) {
      out.push('- 暂无记录');
      emptyRun = 0;
    }
    out.push(line);
  }
  const cleaned = out.join('\n').replace(/\n{3,}/g, '\n\n').trim();
  return cleaned;
}

export function capsuleIsEmpty(content: string): boolean {
  const cleaned = cleanCapsuleContent(content)
    .replace(/^【[^】]*】.*$/gm, '')
    .replace(/^#+.*$/gm, '')
    .replace(/^(当前目标|已拍板|否掉方案及原因|未决问题|下一步|核心设定|人物状态|伏笔|资源|时间线)[:：]?\s*$/gm, '')
    .replace(/[-*]?\s*暂无记录/g, '')
    .trim();
  return cleaned.length === 0;
}

/** 摘要正文展示版：再去掉模板头行，黑话不直出 */
function summaryDisplay(content: string): string {
  return cleanCapsuleContent(content).replace(/^【[^】]*】.*$/gm, '').trim();
}

function scopeLabel(scopeKey: string): string {
  if (scopeKey === 'global') return '全局';
  const [kind] = scopeKey.split(':', 2);
  return { project: '孵化项目', novel: '作品', fusion: '熔炼' }[kind] || '记忆';
}

function entryTitle(entry: RegistryEntry): string {
  if (/^(情节|偏好|策展|决策)·(user|assistant)$/.test(entry.title || '')) return '对话记录';
  return entry.title || '记忆条目';
}

export default function MemoryCenterSection({
  kindPreset = '',
}: {
  kindPreset?: string;
} = {}) {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [overview, setOverview] = useState<MemoryCenterOverview | null>(null);
  const [entries, setEntries] = useState<RegistryEntry[]>([]);
  const [query, setQuery] = useState('');
  const [kindFilter, setKindFilter] = useState(kindPreset);
  const [statusFilter, setStatusFilter] = useState('');
  const [editing, setEditing] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [ov, reg] = await Promise.all([
        memoryCenterApi.overview(),
        memoryCenterApi.registry(kindPreset ? { kind: kindPreset } : {}),
      ]);
      setOverview(ov);
      setEntries(reg.entries || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : '记忆加载失败');
    } finally {
      setLoading(false);
    }
  }, [kindPreset]);

  useEffect(() => {
    void load();
  }, [load]);

  const search = useCallback(async () => {
    try {
      const reg = await memoryCenterApi.registry({
        q: query, kind: kindFilter, status: statusFilter,
      });
      setEntries(reg.entries || []);
    } catch (e) {
      message.error(e instanceof Error ? e.message : '搜索失败');
    }
  }, [query, kindFilter, statusFilter]);

  /* 筛选即时生效（B27）：改搜索/类型/状态自动查，不再多点一次「筛选」 */
  const firstFilterRef = useMemo(() => ({ current: true }), []);
  useEffect(() => {
    if (firstFilterRef.current) { firstFilterRef.current = false; return; }
    const t = setTimeout(() => void search(), 300);
    return () => clearTimeout(t);
  }, [search, firstFilterRef]);

  const summaries = useMemo(
    () => (overview?.capsules || []).filter((c) => !capsuleIsEmpty(c.content)),
    [overview],
  );

  const saveSummary = async (capsule: MemoryCapsule) => {
    const content = editing[capsule.scope_key];
    if (content === undefined) return;
    setBusy(capsule.scope_key);
    try {
      await memoryCenterApi.saveCapsule(capsule.scope_key, content);
      setEditing((prev) => {
        const next = { ...prev };
        delete next[capsule.scope_key];
        return next;
      });
      message.success('摘要已保存，自动整理不会覆盖你改的版本');
      await load();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '保存失败');
    } finally {
      setBusy('');
    }
  };

  const rederive = async (scopeKey: string) => {
    setBusy(scopeKey);
    try {
      await memoryCenterApi.rederiveCapsule(scopeKey);
      message.success('已重新整理');
      await load();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '重新整理失败');
    } finally {
      setBusy('');
    }
  };

  const { modal } = App.useApp();
  // 40簇线C：精选（策展）记忆彻底删除——删源条目+注册表行，不可恢复；
  // 其它类型只有「不再使用」（停用可恢复），不冒充删除。
  const deleteCurated = (entry: RegistryEntry) => {
    modal.confirm({
      title: '彻底删除这条精选记忆？',
      content: `「${entryTitle(entry)}」将被永久删除，Aris 不再使用，也无法恢复。只想暂时不用请选「不再使用」。`,
      okText: '彻底删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          const res: any = await client.delete(
            `/ai/curated-memory/${encodeURIComponent(entry.source_ref)}`);
          if (res?.deleted) {
            message.success('已彻底删除这条精选记忆');
            await load();
          } else {
            message.warning('这条记忆已不存在，列表已刷新');
            await load();
          }
        } catch (e) {
          message.error(e instanceof Error ? `删除失败：${e.message}` : '删除失败');
        }
      },
    });
  };

  const toggleEntry = async (entry: RegistryEntry) => {
    const next = entry.status === 'rejected' ? 'active' : 'rejected';
    try {
      await memoryCenterApi.setStatus(entry.id, next);
      setEntries((prev) => prev.map((e) => (e.id === entry.id ? { ...e, status: next } : e)));
      message.success(next === 'rejected' ? '已停用，Aris 不再用这条' : '已恢复使用');
    } catch (e) {
      message.error(e instanceof Error ? e.message : '操作失败');
    }
  };

  if (loading) {
    return (
      <div style={{ padding: 24, textAlign: 'center' }}>
        <Spin /> <Text type="secondary">正在加载记忆…</Text>
      </div>
    );
  }

  return (
    <div>
      {error ? <Alert type="warning" showIcon message={error} style={{ marginBottom: 12 }} /> : null}
      {overview && !overview.enabled ? (
        <Alert
          type="info"
          showIcon
          message="记忆注入已关闭（LZH_ARIS_P0=0），现在用旧方式召回；下面的记录都还在。"
          style={{ marginBottom: 12 }}
        />
      ) : null}

      <Space wrap style={{ marginBottom: 12 }}>
        <Input.Search
          placeholder="搜索记忆"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onSearch={() => void search()}
          style={{ width: 240 }}
          allowClear
        />
        <Select
          placeholder="类型"
          allowClear
          value={kindFilter || undefined}
          onChange={(v) => setKindFilter(v || '')}
          style={{ width: 120 }}
          options={Object.entries(KIND_LABEL).map(([value, label]) => ({ value, label }))}
        />
        <Select
          placeholder="状态"
          allowClear
          value={statusFilter || undefined}
          onChange={(v) => setStatusFilter(v || '')}
          style={{ width: 120 }}
          options={Object.entries(STATUS_LABEL).map(([value, label]) => ({ value, label }))}
        />
        {overview ? (
          <Text type="secondary">共 {overview.registry.total} 条</Text>
        ) : null}
      </Space>

      {entries.length === 0 ? (
        query || kindFilter || statusFilter ? (
          <Text type="secondary">没有符合条件的记忆，清空筛选可看全部。</Text>
        ) : (
          <EmptyState icon="brain" title="还没有记忆" description="聊起来、或明确说「记住」，Aris 就会在这里记下。" size="compact" />
        )
      ) : (
        <Space direction="vertical" size={8} style={{ width: '100%' }}>
          {entries.map((entry) => (
            <Card key={entry.id} size="small">
              <Space wrap>
                <Tag color="blue">{KIND_LABEL[entry.kind] || '其他'}</Tag>
                <Tag>{scopeLabel(entry.scope_key)}</Tag>
                {entry.status !== 'active' ? (
                  <Tag color={entry.status === 'rejected' ? 'default' : 'orange'}>
                    {STATUS_LABEL[entry.status] || entry.status}
                  </Tag>
                ) : null}
                {entry.author_confirmed ? <Tag color="gold">你确认过</Tag> : null}
                <Text strong>{entryTitle(entry)}</Text>
                <Text type="secondary">
                  来源 {SOURCE_LABEL[entry.source_type] || '自动整理'}
                  {entry.author_confirmed ? ' · 你明确说过/确认过' : ''}
                  {entry.updated_at
                    ? ` · 更新于 ${new Date(entry.updated_at * 1000).toLocaleDateString()}`
                    : ''}
                </Text>
                <Button size="small" type="link" onClick={() => void toggleEntry(entry)}>
                  {entry.status === 'rejected' ? '恢复使用' : '不再使用'}
                </Button>
                {entry.source_type === 'curated_memory' && entry.source_ref ? (
                  <Button size="small" type="link" danger onClick={() => deleteCurated(entry)}>
                    彻底删除
                  </Button>
                ) : null}
              </Space>
              <Paragraph type="secondary" style={{ margin: '6px 0 0' }} ellipsis={{ rows: 2 }}>
                {entry.excerpt}
              </Paragraph>
            </Card>
          ))}
        </Space>
      )}

      {summaries.length > 0 ? (
        <details style={{ marginTop: 16 }}>
          <summary style={{ fontSize: 13, cursor: 'pointer', color: 'var(--ds-text-secondary)' }}>
            自动整理的摘要（{summaries.length} 份）
          </summary>
          <Space direction="vertical" size={12} style={{ width: '100%', marginTop: 12 }}>
            {summaries.map((capsule) => {
              const draft = editing[capsule.scope_key];
              return (
                <Card
                  key={capsule.scope_key}
                  size="small"
                  title={
                    <Space wrap>
                      <span>{SUMMARY_KIND_LABEL[capsule.kind] || '摘要'}</span>
                      <Tag>{scopeLabel(capsule.scope_key)}</Tag>
                      <Tag color={capsule.locked ? 'gold' : 'blue'}>
                        {capsule.locked ? '你改过并锁定' : '自动整理'}
                      </Tag>
                    </Space>
                  }
                  extra={
                    <Space>
                      {draft === undefined ? (
                        <Button
                          size="small"
                          onClick={() =>
                            setEditing((prev) => ({ ...prev, [capsule.scope_key]: capsule.content }))
                          }
                        >
                          编辑
                        </Button>
                      ) : (
                        <>
                          <Button
                            size="small"
                            type="primary"
                            loading={busy === capsule.scope_key}
                            onClick={() => void saveSummary(capsule)}
                          >
                            保存
                          </Button>
                          <Button
                            size="small"
                            onClick={() =>
                              setEditing((prev) => {
                                const next = { ...prev };
                                delete next[capsule.scope_key];
                                return next;
                              })
                            }
                          >
                            取消
                          </Button>
                        </>
                      )}
                      <Button
                        size="small"
                        loading={busy === capsule.scope_key}
                        onClick={() => void rederive(capsule.scope_key)}
                      >
                        重新整理
                      </Button>
                    </Space>
                  }
                >
                  {draft === undefined ? (
                    <div
                      className="ds-capsule-markdown"
                      style={{
                        fontSize: 13, lineHeight: 1.7, wordBreak: 'break-word',
                        color: 'var(--ds-text-primary)',
                      }}
                    >
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>{summaryDisplay(capsule.content)}</ReactMarkdown>
                    </div>
                  ) : (
                    <Input.TextArea
                      value={draft}
                      rows={10}
                      maxLength={capsule.budget}
                      showCount
                      onChange={(e) =>
                        setEditing((prev) => ({ ...prev, [capsule.scope_key]: e.target.value }))
                      }
                    />
                  )}
                </Card>
              );
            })}
          </Space>
        </details>
      ) : null}
    </div>
  );
}
