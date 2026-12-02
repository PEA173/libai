/**
 * 助手模式：列出当前可用模式（标准 / 定制模式 / 精简）、各自能用的工具数量与适用场景，
 * 并记住用户的选择 —— 切换之后新开的对话按这个模式走。
 *
 * 纪律：还没打通能力的模式不上屏为可选（只标一句「暂不可用」，不解释内部原因）；
 * 工具数量由后端按允许清单现算，前端不存数字、不猜。
 */
import { useCallback, useEffect, useState } from 'react';
import { Alert, App as AntApp, Button, Card, Empty, Space, Spin, Tag, Typography } from 'antd';
import { assistantHubApi } from '../../api/assistantHub';
import type { AssistantMode } from '../../api/assistantHub';

const { Text, Paragraph } = Typography;

export function AssistantModeSettings() {
  const { message } = AntApp.useApp();
  const [modes, setModes] = useState<AssistantMode[]>([]);
  const [current, setCurrent] = useState('');
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [switching, setSwitching] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setFailed(false);
    try {
      const data = await assistantHubApi.listModes();
      setModes(data.modes);
      setCurrent(data.current);
    } catch {
      setModes([]);
      setFailed(true);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const select = useCallback(async (mode: AssistantMode) => {
    if (!mode.available || mode.id === current) return;
    setSwitching(mode.id);
    try {
      const data = await assistantHubApi.setCurrentMode(mode.id);
      setModes(data.modes);
      setCurrent(data.current);
      message.success('已切换到「' + mode.name + '」，新开的对话按这个模式走');
    } catch {
      message.error('没能切换，请稍后再试');
    } finally {
      setSwitching('');
    }
  }, [current, message]);

  const currentName = modes.find((m) => m.id === current)?.name ?? '';

  if (loading) {
    return (
      <div style={{ padding: '32px 0', textAlign: 'center' }} data-testid="mode-loading">
        <Spin />
      </div>
    );
  }

  if (failed) {
    return (
      <Alert
        type="error"
        showIcon
        description="模式列表暂时读不出来，请稍后再试"
        action={<Button size="small" onClick={() => void load()}>重试</Button>}
      />
    );
  }

  if (modes.length === 0) {
    return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="还没有可用的模式" />;
  }

  return (
    <div data-testid="assistant-modes">
      <Space size={8} style={{ marginBottom: 12 }} wrap>
        <Text style={{ color: 'var(--ds-text-primary)' }}>当前模式</Text>
        <Tag color="blue" data-testid="mode-current">{currentName || '智能自适应'}</Tag>
        <Text type="secondary" style={{ fontSize: 12 }}>
          {current === 'auto' ? '每轮对话按你的意图自动匹配工具范围' : '已手动锁定该模式，新开与后续对话均按此装配'}
        </Text>
      </Space>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        {modes.filter((mode) => mode.available).map((mode, idx) => {
          const isCurrent = mode.id === current;
          const isAuto = mode.id === 'auto';
          return (
            <div key={mode.id}>
              {idx === 1 && modes[0]?.id === 'auto' && (
                <Text type="secondary" style={{ display: 'block', fontSize: 12, margin: '4px 0 8px' }}>
                  或手动锁定单一档位：
                </Text>
              )}
              <Card
                size="small"
                data-testid={'mode-row-' + mode.id}
                style={{
                  borderColor: isCurrent ? 'var(--ds-accent)' : 'var(--ds-border)',
                  background: isAuto && isCurrent ? 'var(--ds-primary-bg)' : 'var(--ds-surface)',
                }}
                styles={{ body: { padding: 14 } }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
                  <div style={{ minWidth: 0 }}>
                    <Space size={8} wrap>
                      <Text style={{ color: 'var(--ds-text-primary)', fontWeight: 600 }}>{mode.name}</Text>
                      {isAuto ? (
                        <Tag color="green" data-testid={'mode-tools-' + mode.id}>自动动态装配</Tag>
                      ) : (
                        <Tag data-testid={'mode-tools-' + mode.id}>{'工具 ' + mode.toolCount + ' 项'}</Tag>
                      )}
                      {isCurrent ? <Tag color="blue">当前使用</Tag> : null}
                    </Space>
                    <Paragraph style={{ margin: '6px 0 0', fontSize: 12, color: 'var(--ds-text-secondary)' }}>
                      {mode.description}
                    </Paragraph>
                  </div>
                  <Button
                    type={isCurrent ? 'default' : 'primary'}
                    size="small"
                    data-testid={'mode-select-' + mode.id}
                    disabled={isCurrent}
                    loading={switching === mode.id}
                    onClick={() => void select(mode)}
                  >
                    {isCurrent ? '正在使用' : (isAuto ? '开启自适应' : '锁定此模式')}
                  </Button>
                </div>
              </Card>
            </div>
          );
        })}
      </div>
    </div>
  );
}

export default AssistantModeSettings;
