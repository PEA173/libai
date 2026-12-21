/**
 * 40簇小体量批·线C：健康诊断页的维护工具（单一入口，不在别处重复摆）。
 * - 搜索索引重建：搜不到旧章时一键修复（POST /search/reindex）
 * - 数据库维护：先预演将清多少行旧日志，确认后才真清+收缩；
 *   只清四张日志表的过期行，绝不删正文/作品数据（后端同口径+鉴权）
 * - 联网渠道组件更新：渠道坏了手动更新（POST /ai/agent-reach/update，鉴权）
 * 失败一律明示，不假成功。
 */
import { useState } from 'react';
import { Alert, App, Button, Card, Space, Typography } from 'antd';
import client from '@/api/client';

const { Text } = Typography;

const LOG_TABLE_LABEL: Record<string, string> = {
  cloud_usage_logs: '云端用量日志',
  local_inference_logs: '本地推理日志',
  llm_token_logs: '模型用量日志',
  llm_learn_task_logs: '学习任务日志',
};

interface DbStats {
  total_deleted?: number;
  deleted_rows?: Record<string, number | string>;
}

function describeRows(stats?: DbStats): string {
  const rows = stats?.deleted_rows || {};
  const parts = Object.entries(rows).map(([k, v]) =>
    typeof v === 'number'
      ? `${LOG_TABLE_LABEL[k] || k} ${v} 条`
      : `${LOG_TABLE_LABEL[k] || k} 失败（${String(v).replace(/^ERROR:\s*/, '')}）`,
  );
  return parts.length ? parts.join('、') : '没有超过保留期的旧日志';
}

export function MaintenanceToolsCard() {
  const { message: msg, modal } = App.useApp();
  const [busy, setBusy] = useState('');
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);

  const rebuildIndex = async () => {
    setBusy('reindex');
    setResult(null);
    try {
      const res: any = await client.post('/search/reindex', {});
      const data = res?.data ?? res;
      if (data?.success) {
        const text = `搜索索引重建完成，共索引 ${data.indexed_count ?? 0} 条章节记录`;
        setResult({ ok: true, text });
        msg.success(text);
      } else {
        const text = `搜索索引重建未完成：${data?.message || '后台未返回成功'}`;
        setResult({ ok: false, text });
        msg.error(text);
      }
    } catch (e) {
      const text = `搜索索引重建失败：${e instanceof Error ? e.message : '请求异常'}`;
      setResult({ ok: false, text });
      msg.error(text);
    } finally {
      setBusy('');
    }
  };

  const dbMaintenance = async () => {
    setBusy('db-preview');
    setResult(null);
    let preview: any;
    try {
      const res: any = await client.post('/health/db/maintenance', {
        retention_days: 30, vacuum: true, dry_run: true,
      });
      preview = res?.data ?? res;
      if (!preview || preview.success === false) {
        throw new Error('预演未成功，未执行任何清理');
      }
    } catch (e) {
      const text = `数据库维护预演失败，未清理任何数据：${e instanceof Error ? e.message : '请求异常'}`;
      setResult({ ok: false, text });
      msg.error(text);
      setBusy('');
      return;
    }
    setBusy('');
    const stats: DbStats = preview.rotate_stats || {};
    modal.confirm({
      title: '确认清理旧日志并收缩数据库？',
      content: (
        <div style={{ fontSize: 13 }}>
          <p>将清理 30 天前的旧日志，共 {stats.total_deleted ?? 0} 条：{describeRows(stats)}。</p>
          <p>随后收缩数据库文件释放空间。<b>不会删除正文、作品、章节等任何创作数据。</b></p>
        </div>
      ),
      okText: '确认清理',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        setBusy('db-run');
        try {
          const res: any = await client.post('/health/db/maintenance', {
            retention_days: 30, vacuum: true, dry_run: false, confirm: true,
          });
          const data = res?.data ?? res;
          const done: DbStats = data?.rotate_stats || {};
          if (data?.success) {
            const text = `数据库维护完成：清理旧日志 ${done.total_deleted ?? 0} 条（${describeRows(done)}），已收缩数据库`;
            setResult({ ok: true, text });
            msg.success(text);
          } else {
            const text = `数据库维护未完全成功：已清理 ${done.total_deleted ?? 0} 条（${describeRows(done)}）${data?.vacuum_stats && !data.vacuum_stats.success ? '，收缩失败' : ''}，请稍后重试`;
            setResult({ ok: false, text });
            msg.warning(text);
          }
        } catch (e) {
          const text = `数据库维护失败：${e instanceof Error ? e.message : '请求异常'}`;
          setResult({ ok: false, text });
          msg.error(text);
        } finally {
          setBusy('');
        }
      },
    });
  };

  const updateChannels = async () => {
    setBusy('channels');
    setResult(null);
    try {
      const res: any = await client.post('/ai/agent-reach/update', {});
      if (res?.success) {
        const text = res?.status === 'up_to_date'
          ? '联网渠道组件已是最新，无需更新'
          : `联网渠道组件更新完成（${res?.new_commits ?? 0} 个新提交）`;
        setResult({ ok: true, text });
        msg.success(text);
      } else {
        const text = `联网渠道组件更新未成功：${res?.message || res?.error || '后台未返回成功'}`;
        setResult({ ok: false, text });
        msg.error(text);
      }
    } catch (e) {
      const text = `联网渠道组件更新失败：${e instanceof Error ? e.message : '请求异常'}`;
      setResult({ ok: false, text });
      msg.error(text);
    } finally {
      setBusy('');
    }
  };

  const row = (title: string, desc: string, btn: React.ReactNode) => (
    <div style={{
      display: 'flex', justifyContent: 'space-between', alignItems: 'center',
      gap: 16, flexWrap: 'wrap', padding: '8px 0',
    }}>
      <div style={{ minWidth: 0 }}>
        <Text style={{ fontWeight: 500, fontSize: 13 }}>{title}</Text>
        <Text type="secondary" style={{ display: 'block', fontSize: 12 }}>{desc}</Text>
      </div>
      {btn}
    </div>
  );

  return (
    <Card size="small" title="维护工具" style={{ marginBottom: 20 }} data-testid="maintenance-tools">
      {row(
        '重建搜索索引',
        '搜不到旧章节时用：重新索引全部章节正文，不改动正文内容。',
        <Button size="small" loading={busy === 'reindex'} disabled={!!busy && busy !== 'reindex'}
          onClick={() => void rebuildIndex()}>
          重建索引
        </Button>,
      )}
      {row(
        '数据库维护（清旧日志 + 收缩）',
        '软件用久变卡、占盘时用：先预演将清多少行，确认后才清 30 天前旧日志并收缩；不删正文与作品数据。',
        <Button size="small" loading={busy === 'db-preview' || busy === 'db-run'}
          disabled={!!busy && !busy.startsWith('db')} onClick={() => void dbMaintenance()}>
          预演并清理
        </Button>,
      )}
      {row(
        '更新联网渠道组件',
        '联网搜索渠道坏了时手动更新组件；更新需要联网，失败会明示原因。',
        <Button size="small" loading={busy === 'channels'} disabled={!!busy && busy !== 'channels'}
          onClick={() => void updateChannels()}>
          更新渠道组件
        </Button>,
      )}
      {result ? (
        <Alert
          type={result.ok ? 'success' : 'warning'}
          showIcon
          message={result.text}
          style={{ marginTop: 8 }}
        />
      ) : null}
      <Space />
    </Card>
  );
}

export default MaintenanceToolsCard;
