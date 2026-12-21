/**
 * 40簇小体量批·线C：世界地图层级回滚（地理页签单一入口）。
 * 后端快照：GET /reader/novels/{id}/world-structure/hierarchy-versions
 *          POST .../hierarchy-rollback?version=N（回滚生成新版本，不删旧版）
 * novelId 为创作库 id，快照键是拆书库 bridge-{id}，与其它桥接同口径。
 * 无快照时明示，不假装可回滚。
 */
import { useCallback, useEffect, useState } from 'react';
import { Alert, App, Button, Card, Select, Space, Typography } from 'antd';
import client from '@/api/client';

const { Text } = Typography;

interface HierarchyVersion {
  version: number;
  tag?: string;
  created_at?: string;
  metrics?: { total_locations?: number; root_count?: number };
}

export function HierarchyRollbackCard({ novelId }: { novelId: string }) {
  const { message: msg, modal } = App.useApp();
  const [versions, setVersions] = useState<HierarchyVersion[] | null>(null);
  const [error, setError] = useState('');
  const [target, setTarget] = useState<number | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const readerId = novelId.startsWith('bridge-') ? novelId : `bridge-${novelId}`;

  const load = useCallback(async () => {
    setError('');
    try {
      const res: any = await client.get(
        `/reader/novels/${encodeURIComponent(readerId)}/world-structure/hierarchy-versions`,
        { headers: { 'X-Silent-Error': '1' } },
      );
      const list: HierarchyVersion[] = res?.versions ?? res?.data?.versions ?? [];
      setVersions(list);
      if (list.length > 1) setTarget(list[list.length - 2].version);
    } catch {
      setVersions([]);
      setError('层级版本没查到（后台未响应），不代表没有快照，可稍后重试。');
    }
  }, [readerId]);

  useEffect(() => { void load(); }, [load]);

  const rollback = () => {
    if (target === undefined) return;
    modal.confirm({
      title: `把地图层级回滚到第 ${target} 版？`,
      content: '回滚会把该版层级设为当前版并生成一个新版本，旧版本都保留，可再回滚回来；不改章节正文。',
      okText: '确认回滚',
      cancelText: '取消',
      onOk: async () => {
        setBusy(true);
        try {
          const res: any = await client.post(
            `/reader/novels/${encodeURIComponent(readerId)}/world-structure/hierarchy-rollback`,
            null,
            { params: { version: target } },
          );
          if (res?.status === 'ok') {
            msg.success(`已回滚到第 ${target} 版（新版本 v${res.new_version ?? '?'}）`);
            await load();
          } else {
            msg.error('回滚未完成，后台未返回成功');
          }
        } catch (e) {
          msg.error(`回滚失败：${e instanceof Error ? e.message : '请求异常'}`);
        } finally {
          setBusy(false);
        }
      },
    });
  };

  return (
    <Card size="small" title="地图层级版本" style={{ marginTop: 12 }} data-testid="hierarchy-rollback">
      {error ? <Alert type="warning" showIcon message={error} style={{ marginBottom: 8 }} /> : null}
      {versions === null ? (
        <Text type="secondary" style={{ fontSize: 12 }}>正在查层级版本…</Text>
      ) : versions.length === 0 ? (
        <Text type="secondary" style={{ fontSize: 12 }}>
          还没有层级快照（拆书重建层级后才会产生版本），暂时无可回滚的版本。
        </Text>
      ) : (
        <Space wrap>
          <Text type="secondary" style={{ fontSize: 12 }}>
            共 {versions.length} 版，当前 v{versions[versions.length - 1].version}
            {versions[versions.length - 1].metrics?.total_locations !== undefined
              ? `（${versions[versions.length - 1].metrics?.total_locations} 个地点）` : ''}
          </Text>
          <Select
            size="small"
            style={{ width: 220 }}
            placeholder="选择要回滚到的版本"
            value={target}
            onChange={setTarget}
            options={versions.slice(0, -1).map((v) => ({
              value: v.version,
              label: `v${v.version}${v.tag ? ` · ${v.tag}` : ''}${v.created_at ? ` · ${String(v.created_at).slice(0, 16)}` : ''}`,
            }))}
          />
          <Button size="small" disabled={target === undefined} loading={busy} onClick={rollback}>
            回滚到该版
          </Button>
          <Button size="small" type="link" onClick={() => void load()}>刷新版本</Button>
        </Space>
      )}
    </Card>
  );
}

export default HierarchyRollbackCard;
