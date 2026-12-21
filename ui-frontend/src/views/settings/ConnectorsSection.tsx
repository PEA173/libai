/**
 * Aris P3/P4 · 连接器（设置「模型与 Agent › 人设与记忆 › 连接器」）
 *
 * Obsidian / 本地 Markdown 绑定归属、同步方向与信任等级展示、增量
 * 扫描、受管投影导出、双向导入、冲突裁决、墓碑确认。亮色对齐
 * MemoryCenterSection（antd Card/Tag，不硬编码暗色）。
 * 口径：外部笔记默认资料非指令；未绑定笔记只进外部知识检索；
 * 两边同时改不静默覆盖；外部删除只打墓碑待确认。
 */
import { useCallback, useEffect, useState } from 'react';
import { EmptyState } from '@/design-system/feedback';
import {
  Alert, Button, Card, Input, Select, Space, Spin, Tag,
  Typography, message,
} from 'antd';
import {
  connectorsCenterApi,
  type ConnectorBinding,
  type ConnectorConflict,
  type ConnectorDirection,
  type ConnectorTombstone,
} from '@/api/connectorsCenter';
import { useNovelStore } from '@/stores/useNovelStore';
import { pickDirectory } from '@/components/settings/pickDirectory';

const { Text, Paragraph } = Typography;

const DIRECTION_LABEL: Record<string, string> = {
  read_only: '只读检索',
  export_only: '只投影导出',
  bidirectional: '双向同步',
};

const TRUST_LABEL: Record<string, string> = {
  external_data: '只作资料',
  managed: '梨白导出',
  author_rule: '作者规则（待确认）',
};

function scopeLabel(scopeKey: string): string {
  if (scopeKey === 'global') return '作者全局';
  const [kind] = scopeKey.split(':', 2);
  return { project: '孵化项目', novel: '作品', fusion: '熔炼' }[kind] || '记忆';
}

export default function ConnectorsSection() {
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [bindings, setBindings] = useState<ConnectorBinding[]>([]);
  const [conflicts, setConflicts] = useState<ConnectorConflict[]>([]);
  const [tombstones, setTombstones] = useState<ConnectorTombstone[]>([]);
  const [busy, setBusy] = useState('');
  const [rootPath, setRootPath] = useState('');
  const [scopeKey, setScopeKey] = useState('global');
  const [reassignTarget, setReassignTarget] = useState<Record<string, string>>({});
  const [direction, setDirection] = useState<ConnectorDirection>('read_only');
  const novels = useNovelStore((st) => st.novels);
  const loadNovels = useNovelStore((st) => st.loadNovels);
  useEffect(() => { if (novels.length === 0) void loadNovels(); }, [novels.length, loadNovels]);
  const canPickDir = typeof window !== 'undefined'
    && typeof (window as unknown as { __LIZUI_SHELL__?: { pickDirectory?: unknown } }).__LIZUI_SHELL__?.pickDirectory === 'function';

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [ov, cf, tb] = await Promise.all([
        connectorsCenterApi.overview(),
        connectorsCenterApi.conflicts(),
        connectorsCenterApi.tombstones(),
      ]);
      setBindings(ov.bindings || []);
      setConflicts(cf.conflicts || []);
      setTombstones(tb.tombstones || []);
    } catch (e) {
      setError(e instanceof Error ? e.message : '连接加载失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const run = async (key: string, fn: () => Promise<string>) => {
    setBusy(key);
    try {
      message.success(await fn());
      await load();
    } catch (e) {
      message.error(e instanceof Error ? e.message : '操作失败');
    } finally {
      setBusy('');
    }
  };

  if (loading) return <Spin />;
  if (error) return <Alert type="error" message={error} showIcon />;

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      <Alert
        type="info"
        showIcon
        message="把 Obsidian / 本地 Markdown 笔记接进来当资料库"
        description="绑定后立即扫描建索引，AI 对话可通过外部笔记检索引用（只作资料、标注来源，不会自动变成长期记忆）；两边同时改会先让你确认，不会静默覆盖。"
      />

      <Card title="选择笔记文件夹" size="small">
        <Space wrap>
          <Input
            placeholder="Vault 路径，如 D:\\Obsidian\\我的库"
            value={rootPath}
            onChange={(e) => setRootPath(e.target.value)}
            style={{ width: 320 }}
          />
          {canPickDir ? (
            <Button onClick={() => void pickDirectory().then((picked) => { if (picked) setRootPath(picked); })}>
              选择文件夹
            </Button>
          ) : null}
          <Select
            value={scopeKey}
            onChange={setScopeKey}
            style={{ width: 220 }}
            aria-label="归属"
            options={[
              { value: 'global', label: '作者全局' },
              ...novels.map((n) => ({ value: `novel:${n.id}`, label: `作品《${n.title || '未命名'}》` })),
            ]}
          />
          <Select<ConnectorDirection>
            value={direction}
            onChange={setDirection}
            style={{ width: 150 }}
            options={Object.entries(DIRECTION_LABEL).map(([value, label]) => ({
              value: value as ConnectorDirection,
              label,
            }))}
          />
          <Button
            type="primary"
            loading={busy === 'bind'}
            disabled={!rootPath.trim()}
            onClick={() =>
              run('bind', async () => {
                const r: any = await connectorsCenterApi.bind({
                  root_path: rootPath.trim(),
                  scope_key: scopeKey || 'global',
                  direction,
                });
                setRootPath('');
                if (!r?.ok || !r?.scan) {
                  throw new Error(r?.scan_error
                    ? `已绑定但扫描失败：${r.scan_error}，请点「立即扫描」重试`
                    : '已绑定但扫描未完成，请点「立即扫描」');
                }
                return `已绑定并扫描：索引变化 ${r.scan.changed}，未变 ${r.scan.unchanged}，拒绝 ${r.scan.rejected}`;
              })
            }
          >
            绑定
          </Button>
        </Space>
      </Card>

      {bindings.length === 0 ? (
        <EmptyState icon="library" title="还没有连接任何笔记文件夹" size="compact" />
      ) : (
        bindings.map((b) => (
          <Card
            key={b.id}
            size="small"
            title={
              <Space wrap>
                <Text strong>{b.label || b.root_path}</Text>
                <Tag color={b.health?.ok ? 'green' : 'red'}>
                  {b.health?.ok ? '健康' : '路径不可达'}
                </Tag>
                {b.health?.detail?.is_obsidian_vault && <Tag>Obsidian Vault</Tag>}
                {!b.enabled && <Tag>已解绑</Tag>}
              </Space>
            }
            extra={
              <Space>
                <Button
                  size="small"
                  loading={busy === `scan-${b.id}`}
                  onClick={() =>
                    run(`scan-${b.id}`, async () => {
                      const r = await connectorsCenterApi.scan(b.id);
                      return `扫描完成：变化 ${r.changed.length}，未变 ${r.unchanged}，删除 ${r.deleted.length}，拒绝 ${r.rejected.length}`;
                    })
                  }
                >
                  立即扫描
                </Button>
                <Button
                  size="small"
                  disabled={b.direction === 'read_only'}
                  loading={busy === `export-${b.id}`}
                  onClick={() =>
                    run(`export-${b.id}`, async () => {
                      const r = await connectorsCenterApi.exportProjection(b.id, {
                        kind: 'capsule',
                        scope_key: b.scope_key,
                      });
                      if (!r.ok) throw new Error(r.reason || '导出失败');
                      return '已导出到笔记文件夹';
                    })
                  }
                >
                  导出摘要
                </Button>
                <Button
                  size="small"
                  disabled={b.direction !== 'bidirectional'}
                  loading={busy === `import-${b.id}`}
                  onClick={() =>
                    run(`import-${b.id}`, async () => {
                      const r = await connectorsCenterApi.importChanges(b.id);
                      if (!r.ok) throw new Error(r.reason || '导入失败');
                      return `导入候选 ${r.imported?.length || 0}，待确认草稿 ${r.drafts?.length || 0}，冲突 ${r.conflicts?.length || 0}，外部删除 ${r.tombstones?.length || 0}`;
                    })
                  }
                >
                  导入外部变化
                </Button>
                {b.enabled ? (
                  <Button
                    size="small"
                    danger
                    loading={busy === `unbind-${b.id}`}
                    onClick={() =>
                      run(`unbind-${b.id}`, async () => {
                        await connectorsCenterApi.unbind(b.id);
                        return '已解绑（梨白记忆保留）';
                      })
                    }
                  >
                    解绑
                  </Button>
                ) : null}
              </Space>
            }
          >
            <Space wrap>
              <Tag>归属：{scopeLabel(b.scope_key)}</Tag>
              <Tag color="blue">方向：{DIRECTION_LABEL[b.direction] || b.direction}</Tag>
              <Tag>信任：{TRUST_LABEL[b.trust_level] || b.trust_level}</Tag>
              <Tag>可读{b.permissions?.can_read ? '✓' : '✗'}</Tag>
              <Tag>可写{b.permissions?.can_write ? '✓' : '✗'}</Tag>
              {b.open_conflicts > 0 && (
                <Tag color="orange">冲突 {b.open_conflicts}</Tag>
              )}
              {b.tombstones_pending > 0 && (
                <Tag color="red">外部已删除待确认 {b.tombstones_pending}</Tag>
              )}
              <Text type="secondary">
                最近同步：
                {b.last_synced_at
                  ? new Date(b.last_synced_at * 1000).toLocaleString()
                  : '尚未同步'}
              </Text>
            </Space>
            <Paragraph type="secondary" style={{ marginTop: 8, marginBottom: 0 }}>
              {b.root_path}
            </Paragraph>
            {b.scope_key !== 'global' ? (
              <Space wrap style={{ marginTop: 8 }}>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  孵化转正式作品后，把笔记改挂到作品（文件随之迁移，内容不变）：
                </Text>
                <Select
                  size="small"
                  style={{ width: 220 }}
                  placeholder="改挂到作品"
                  aria-label="改挂目标作品"
                  value={reassignTarget[b.id]}
                  onChange={(v) => setReassignTarget((prev) => ({ ...prev, [b.id]: v }))}
                  options={novels
                    .filter((n) => `novel:${n.id}` !== b.scope_key)
                    .map((n) => ({ value: `novel:${n.id}`, label: `作品《${n.title || '未命名'}》` }))}
                />
                <Button
                  size="small"
                  disabled={!reassignTarget[b.id]}
                  loading={busy === `reassign-${b.id}`}
                  onClick={() =>
                    run(`reassign-${b.id}`, async () => {
                      const to = reassignTarget[b.id];
                      const label = novels.find((n) => `novel:${n.id}` === to)?.title || '';
                      const r = await connectorsCenterApi.reassignScope(
                        b.id, b.scope_key, to, label);
                      if (!r.ok) throw new Error(
                        r.reason === 'invalid_scope_pair'
                          ? '该归属不能这样改挂（全局归属不参与改挂）'
                          : `改挂失败：${r.reason || '后台未返回成功'}`);
                      return `已改挂到作品，迁移笔记 ${r.moved?.length || 0} 篇`;
                    })
                  }
                >
                  改挂归属
                </Button>
              </Space>
            ) : (
              <Text type="secondary" style={{ display: 'block', marginTop: 8, fontSize: 12 }}>
                作者全局归属不参与改挂；要挂到某部作品请按作品归属重新绑定该文件夹。
              </Text>
            )}
          </Card>
        ))
      )}

      {conflicts.length > 0 ? (
      <Card title={`两边同时改了（${conflicts.length}）`} size="small">
        {(
          conflicts.map((c) => (
            <Card key={c.id} size="small" style={{ marginBottom: 8 }}>
              <Space direction="vertical" style={{ width: '100%' }}>
                <Space wrap>
                  <Tag color="orange">
                    {c.kind === 'external_deleted' ? '外部删除' : '两边同时改'}
                  </Tag>
                  <Text>{c.external_id}</Text>
                </Space>
                {c.kind !== 'external_deleted' && (
                  <>
                    <Text type="secondary">梨白版：{c.local_body.slice(0, 200)}</Text>
                    <Text type="secondary">外部版：{c.external_body.slice(0, 200)}</Text>
                    <Space>
                      <Button
                        size="small"
                        loading={busy === `cf-${c.id}`}
                        onClick={() =>
                          run(`cf-${c.id}`, async () => {
                            const r = await connectorsCenterApi.resolveConflict(
                              c.id, 'keep_external');
                            if (!r.ok) throw new Error(r.reason || '裁决失败');
                            return '已采用外部版（生成待确认候选）';
                          })
                        }
                      >
                        采用外部版
                      </Button>
                      <Button
                        size="small"
                        loading={busy === `cf-${c.id}`}
                        onClick={() =>
                          run(`cf-${c.id}`, async () => {
                            const r = await connectorsCenterApi.resolveConflict(
                              c.id, 'keep_local');
                            if (!r.ok) throw new Error(r.reason || '裁决失败');
                            return '已采用梨白版并写回受管区';
                          })
                        }
                      >
                        采用梨白版
                      </Button>
                    </Space>
                  </>
                )}
              </Space>
            </Card>
          ))
        )}
      </Card>
      ) : null}

      {tombstones.length > 0 ? (
      <Card title={`外部已删除，待确认（${tombstones.length}）`} size="small">
        {(
          tombstones.map((t) => (
            <Space key={t.id} wrap style={{ marginBottom: 8 }}>
              <Tag color="red">外部已删除</Tag>
              <Text>{t.path || t.external_id}</Text>
              <Text type="secondary">归属 {scopeLabel(t.scope_key)}</Text>
              <Button
                size="small"
                loading={busy === `tb-${t.id}`}
                onClick={() =>
                  run(`tb-${t.id}`, async () => {
                    await connectorsCenterApi.confirmTombstone(t.id, false);
                    return '已确认，梨白记忆保留';
                  })
                }
              >
                确认并保留记忆
              </Button>
              <Button
                size="small"
                danger
                loading={busy === `tb-${t.id}`}
                onClick={() =>
                  run(`tb-${t.id}`, async () => {
                    await connectorsCenterApi.confirmTombstone(t.id, true);
                    return '已确认并禁用对应记忆条目';
                  })
                }
              >
                确认并禁用记忆
              </Button>
            </Space>
          ))
        )}
      </Card>
      ) : null}
    </Space>
  );
}
