import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Button, Card, Space, Tag, Typography } from 'antd';
import {
  CheckCircleOutlined,
  CloseCircleOutlined,
  QuestionCircleOutlined,
  ReloadOutlined,
  WarningOutlined,
} from '@ant-design/icons';
import client from '@/api/client';
import { STATUS_PROBES, type ProbeDef, type ProbeSummary, type ProbeTone } from './statusProbes';

const { Text } = Typography;

type ProbeState =
  | { kind: 'idle' }
  | { kind: 'loading' }
  | { kind: 'done'; summary: ProbeSummary }
  | { kind: 'failed'; message: string };

const TONE_TAG: Record<ProbeTone, { color: string; label: string; icon: React.ReactNode }> = {
  ok: { color: 'success', label: '正常', icon: <CheckCircleOutlined style={{ marginInlineEnd: 4 }} /> },
  warning: { color: 'warning', label: '注意', icon: <WarningOutlined style={{ marginInlineEnd: 4 }} /> },
  error: { color: 'error', label: '异常', icon: <CloseCircleOutlined style={{ marginInlineEnd: 4 }} /> },
  unknown: { color: 'default', label: '未查清', icon: <QuestionCircleOutlined style={{ marginInlineEnd: 4 }} /> },
};

/**
 * 功能漏修复批2：此前无入口的状态端点只读展示（反封/字体映射/模型目录/
 * GPU 加速库/联网渠道/技能库体检）。失败逐项明示，不静默隐藏、不冒充正常；
 * 字体映射后端要联网抓样本，手动触发，避免拖慢健康页。
 */
export const StatusProbesCard: React.FC = () => {
  const [states, setStates] = useState<Record<string, ProbeState>>(() =>
    Object.fromEntries(STATUS_PROBES.map((p) => [p.id, { kind: 'idle' } as ProbeState])),
  );
  const mountedRef = useRef(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const runProbe = useCallback(async (probe: ProbeDef) => {
    setStates((prev) => ({ ...prev, [probe.id]: { kind: 'loading' } }));
    try {
      const payload: unknown = await client.get(probe.path, {
        timeout: probe.timeoutMs,
        headers: { 'X-Silent-Error': '1' },
      });
      if (!mountedRef.current) return;
      setStates((prev) => ({ ...prev, [probe.id]: { kind: 'done', summary: probe.format(payload) } }));
    } catch {
      if (!mountedRef.current) return;
      setStates((prev) => ({
        ...prev,
        [probe.id]: { kind: 'failed', message: '这次没查到（后台未响应或超时），不代表该项正常，可点「重新检查」重试。' },
      }));
    }
  }, []);

  const runAuto = useCallback(() => {
    STATUS_PROBES.filter((p) => p.auto).forEach((p) => void runProbe(p));
  }, [runProbe]);

  useEffect(() => {
    runAuto();
  }, [runAuto]);

  const anyLoading = STATUS_PROBES.some((p) => states[p.id]?.kind === 'loading');

  return (
    <Card
      size="small"
      title="专项状态（只读）"
      style={{ marginBottom: 20 }}
      extra={
        <Button size="small" icon={<ReloadOutlined />} loading={anyLoading} onClick={runAuto}>
          重新检查
        </Button>
      }
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        {STATUS_PROBES.map((probe) => {
          const state = states[probe.id] ?? { kind: 'idle' as const };
          return (
            <div
              key={probe.id}
              style={{ display: 'flex', alignItems: 'flex-start', gap: 10, flexWrap: 'wrap' }}
              data-probe-id={probe.id}
            >
              <Text strong style={{ fontSize: 13, minWidth: 96 }}>
                {probe.title}
              </Text>
              {state.kind === 'loading' && (
                <Text type="secondary" style={{ fontSize: 12 }}>
                  正在检查…
                </Text>
              )}
              {state.kind === 'idle' && (
                <Space size={8}>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    尚未检查（需联网抓样本，可能较慢）
                  </Text>
                  <Button size="small" onClick={() => void runProbe(probe)}>
                    检查
                  </Button>
                </Space>
              )}
              {state.kind === 'failed' && (
                <Space size={8} wrap>
                  <Tag color="error" style={{ marginInlineEnd: 0 }}>
                    <CloseCircleOutlined style={{ marginInlineEnd: 4 }} />
                    没查到
                  </Tag>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    {state.message}
                  </Text>
                  <Button size="small" type="link" onClick={() => void runProbe(probe)}>
                    重试
                  </Button>
                </Space>
              )}
              {state.kind === 'done' && (
                <div style={{ flex: 1, minWidth: 240 }}>
                  <Space size={8} wrap>
                    <Tag color={TONE_TAG[state.summary.tone].color} style={{ marginInlineEnd: 0 }}>
                      {TONE_TAG[state.summary.tone].icon}
                      {TONE_TAG[state.summary.tone].label}
                    </Tag>
                    <Text style={{ fontSize: 13 }}>{state.summary.headline}</Text>
                    {!probe.auto && (
                      <Button size="small" type="link" onClick={() => void runProbe(probe)}>
                        重新检查
                      </Button>
                    )}
                  </Space>
                  <div>
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      {state.summary.detail}
                    </Text>
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>
      <div style={{ marginTop: 12, borderTop: '1px solid var(--ds-border)', paddingTop: 10 }}>
        <Text type="secondary" style={{ fontSize: 12 }}>
          Obsidian 旧接口已弃用：现行入口在设置的连接器里连接 Obsidian；旧域保留兼容（笔记导入已接通到作品世界模型），新功能不要再走旧接口。
        </Text>
      </div>
    </Card>
  );
};

export default StatusProbesCard;
