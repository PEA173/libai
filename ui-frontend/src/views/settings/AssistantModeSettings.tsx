/**
 * 助手模式：只保留「智能自适应」一档（2026-12-19 用户拍板删手动锁定）。
 * 每轮对话按意图自动匹配可用能力；后端恒为 auto，旧手动存量值读时迁移，
 * 这里只做一行回显，不再有可选卡片与切换入口。
 */
import { useEffect, useState } from 'react';
import { Space, Switch, Tag, Typography, message } from 'antd';
import client from '@/api/client';

const { Text } = Typography;

export function AssistantModeSettings() {
  return (
    <div data-testid="assistant-modes">
    <div
      style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}
    >
      <div style={{ minWidth: 0 }}>
        <Space size={8} wrap>
          <Text style={{ color: 'var(--ds-text-primary)', fontWeight: 600 }}>智能自适应</Text>
          <Tag color="blue">当前使用</Tag>
        </Space>
        <Text type="secondary" style={{ display: 'block', fontSize: 12, marginTop: 4 }}>
          按每句话的意图自动匹配可用能力，无需手动切换。
        </Text>
      </div>
    </div>
    </div>
  );
}

/** 40簇线C · RAG 资料库开关（单一入口，助手与权限页常驻可见，不埋折叠区） */
export function RagSwitchSettings() {
  // 40簇线C · RAG 资料库开关（单一入口）：后端 rag_enabled，默认关（保持现行为）。
  // 开：续写/大纲优化/助手对话前自动查拆书资料库（长记忆）并注入；
  // 关：真不查不注入。用户显式勾选的参考作品不受此开关影响。
  const [ragEnabled, setRagEnabled] = useState<boolean | null>(null);
  const [ragBusy, setRagBusy] = useState(false);
  const [ragError, setRagError] = useState('');
  useEffect(() => {
    let cancelled = false;
    client.get('/reader/settings/rag', { headers: { 'X-Silent-Error': '1' } })
      .then((res: any) => { if (!cancelled) setRagEnabled(Boolean(res?.enabled)); })
      .catch(() => { if (!cancelled) setRagError('开关状态没查到（后台未响应），当前按关闭处理，可刷新重试'); });
    return () => { cancelled = true; };
  }, []);
  const toggleRag = async (next: boolean) => {
    setRagBusy(true);
    try {
      const res: any = await client.put('/reader/settings/rag', { enabled: next });
      if (res?.success) {
        setRagEnabled(next);
        setRagError('');
        message.success(next
          ? '已开启：续写前会自动查拆书资料库'
          : '已关闭：续写前不再查拆书资料库、不注入');
      } else {
        message.error('开关保存失败，状态未改变');
      }
    } catch {
      message.error('开关保存失败，状态未改变');
    } finally {
      setRagBusy(false);
    }
  };
  return (
    <div
      data-testid="rag-switch"
      style={{
        display: 'flex', alignItems: 'center', justifyContent: 'space-between',
        gap: 12,
      }}
    >
      <div style={{ minWidth: 0 }}>
        <Space size={8} wrap>
          <Text style={{ color: 'var(--ds-text-primary)', fontWeight: 600 }}>
            续写前查拆书资料库
          </Text>
          <Tag color={ragEnabled ? 'green' : 'default'}>
            {ragEnabled === null ? '状态未知' : ragEnabled ? '已开启' : '已关闭'}
          </Tag>
        </Space>
        <Text type="secondary" style={{ display: 'block', fontSize: 12, marginTop: 4 }}>
          开启后，续写、大纲优化和助手对话前会自动检索拆书资料库（长记忆）并注入参考；
          关闭则不查、不注入，省 token、防无关资料污染。你手动勾选的参考作品不受影响。
          {ragError ? ` ${ragError}` : ''}
        </Text>
      </div>
      <Switch
        checked={Boolean(ragEnabled)}
        loading={ragBusy || ragEnabled === null}
        onChange={(v) => void toggleRag(v)}
        aria-label="续写前查拆书资料库开关"
      />
    </div>
  );
}

export default AssistantModeSettings;
