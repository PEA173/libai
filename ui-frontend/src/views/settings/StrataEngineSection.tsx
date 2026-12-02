/**
 * 可选本地引擎（strata）设置块（T-259）
 *
 * 三件事说清楚，不多说一句：
 *   1. 三态如实展示：未检测到 / 已连接（带模型数）/ 连接失败；进程崩了就说「引擎已停止」；
 *   2. 引擎由我们负责启停（已在跑就复用，绝不起第二个），地址与模型都落 runtimeConfig；
 *   3. 模型只认固定目录里真实存在的，一个都没有就让用户自己放进去 —— **没有**下载/安装按钮。
 *
 * 「能用的才展示」：后端算好 available（没有可用显卡、或固定路径里没有引擎文件 ⇒ false），
 * 为 false 时本组件整块不渲染，而不是显示一堆灰按钮再解释为什么不能用。
 *
 * 硬件门槛那句人话只挂在 Tooltip 上（选择/查看时才出现），不做常驻段落。
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Alert, App, Button, Card, Input, Select, Space, Tag, Tooltip, Typography } from 'antd';
import {
  InfoCircleOutlined,
  PlayCircleOutlined,
  PoweroffOutlined,
  ReloadOutlined,
} from '@ant-design/icons';
import {
  fetchStrataEngineStatus,
  saveStrataEngineConfig,
  startStrataEngine,
  stopStrataEngine,
  type StrataEngineStatus,
} from '../../api/localEngine';
import {
  STRATA_ENGINE_ADDRESS_LABEL,
  STRATA_ENGINE_CONNECTED,
  STRATA_ENGINE_DRIVER_OUTDATED,
  STRATA_ENGINE_FAILED,
  STRATA_ENGINE_MODEL_LABEL,
  STRATA_ENGINE_NO_MODELS,
  STRATA_ENGINE_RETRY,
  STRATA_ENGINE_SAVE,
  STRATA_ENGINE_SAVE_FAILED,
  STRATA_ENGINE_SAVED,
  STRATA_ENGINE_SIZE_HINT,
  STRATA_ENGINE_START,
  STRATA_ENGINE_STATE_TEXT,
  STRATA_ENGINE_STOP,
  STRATA_ENGINE_STOPPED,
  STRATA_ENGINE_TITLE,
  strataEnginePutModelsHint,
} from '../../design-system/copy/plainCopy';

const { Text } = Typography;

const C = {
  textPrimary: 'var(--ds-text-primary)',
  textSecondary: 'var(--ds-text-secondary)',
  textTertiary: 'var(--ds-text-tertiary)',
  surface: 'var(--ds-bg-surface)',
  borderSubtle: 'var(--ds-border-subtle)',
  statusOk: 'var(--ds-status-success)',
  statusWarn: 'var(--ds-status-warning)',
  statusError: 'var(--ds-status-danger)',
  mono: 'var(--ds-font-mono)',
};

const dotColor = (status: StrataEngineStatus): string => {
  if (status.probeState === 'connected') return C.statusOk;
  if (status.probeState === 'failed') return C.statusError;
  return C.textTertiary;
};

const formatSize = (gb: number): string => (gb > 0 ? gb.toFixed(1) + ' GB' : '体积未知');

export const StrataEngineSection: React.FC = () => {
  const { message } = App.useApp();
  const [status, setStatus] = useState<StrataEngineStatus | null>(null);
  const [address, setAddress] = useState('');
  const [model, setModel] = useState('');
  const [busy, setBusy] = useState('');
  const aliveRef = useRef(true);
  const abortRef = useRef<AbortController | null>(null);

  const apply = useCallback((next: StrataEngineStatus) => {
    setStatus(next);
    setAddress(next.configuredBaseUrl || next.baseUrl || '');
    setModel(next.selectedModel || '');
  }, []);

  const load = useCallback(async () => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setBusy('load');
    try {
      const next = await fetchStrataEngineStatus({ signal: controller.signal });
      if (aliveRef.current) apply(next);
    } catch (err) {
      // 探测没走通不代表引擎坏了：保留上一次已知状态，页面不擅自改口
      if (aliveRef.current) {
        const code = String((err as any)?.code ?? '');
        if (!code.includes('CANCEL')) console.warn('[Strata] 引擎状态读取失败', err);
      }
    } finally {
      if (aliveRef.current) setBusy('');
    }
  }, [apply]);

  useEffect(() => {
    aliveRef.current = true;
    void load();
    return () => {
      aliveRef.current = false;
      abortRef.current?.abort();
    };
  }, [load]);

  const save = useCallback(
    async (patch: { baseUrl?: string; model?: string }) => {
      setBusy('save');
      try {
        const next = await saveStrataEngineConfig(patch);
        apply(next);
        message.success(STRATA_ENGINE_SAVED);
      } catch (err) {
        console.warn('[Strata] 配置保存失败', err);
        message.error(STRATA_ENGINE_SAVE_FAILED);
      } finally {
        setBusy('');
      }
    },
    [apply, message],
  );

  const start = useCallback(async () => {
    setBusy('start');
    try {
      await startStrataEngine(status?.variant ? { variant: status.variant } : undefined);
      await load();
    } catch (err) {
      console.warn('[Strata] 启动请求失败', err);
      message.error(STRATA_ENGINE_STOPPED);
    } finally {
      setBusy('');
    }
  }, [load, message, status?.variant]);

  const stop = useCallback(async () => {
    setBusy('stop');
    try {
      await stopStrataEngine();
      await load();
    } catch (err) {
      console.warn('[Strata] 停止请求失败', err);
    } finally {
      setBusy('');
    }
  }, [load]);

  const modelOptions = useMemo(
    () =>
      (status?.localModels ?? []).map((item) => ({
        value: item.name,
        label: item.name + ' · ' + formatSize(item.sizeGb),
      })),
    [status?.localModels],
  );

  if (!status) return null;

  // 驱动太老：算「用不了」—— 控件与模型列表整块不出现，只在「想选这台引擎」的位置留一句人话，
  // 不给假按钮（点不动的按钮等于骗人）。
  if (status.probeState === 'unavailable_driver' && status.engineInstalled) {
    return (
      <Text style={{ display: 'block', marginTop: 16, color: C.textTertiary }}>
        {STRATA_ENGINE_DRIVER_OUTDATED}
      </Text>
    );
  }

  // 能用的才展示：没有可用显卡、或固定路径里没有引擎文件 ⇒ 整块不出现
  if (!status.available) return null;

  const probeText = STRATA_ENGINE_STATE_TEXT[status.probeState] ?? STRATA_ENGINE_FAILED;
  const running = status.processState === 'running';
  const crashed = status.processState === 'crashed';

  return (
    <Card
      style={{ marginTop: 16, background: C.surface, borderColor: C.borderSubtle }}
      title={
        <Space size={8} wrap>
          <span style={{ color: C.textPrimary }}>{STRATA_ENGINE_TITLE}</span>
          <Tooltip title={STRATA_ENGINE_SIZE_HINT}>
            <InfoCircleOutlined aria-label="引擎适用范围" style={{ color: C.textTertiary }} />
          </Tooltip>
          {status.variant ? <Tag>{status.variant}</Tag> : null}
        </Space>
      }
      extra={
        <Button
          size="small"
          icon={<ReloadOutlined />}
          loading={busy === 'load'}
          onClick={() => void load()}
        >
          {STRATA_ENGINE_RETRY}
        </Button>
      }
    >
      <Space direction="vertical" size={10} style={{ width: '100%' }}>
        <Space size={8} wrap>
          <span
            aria-hidden
            style={{
              display: 'inline-block',
              width: 8,
              height: 8,
              borderRadius: 4,
              background: dotColor(status),
            }}
          />
          <Text strong style={{ color: C.textPrimary }}>
            {probeText}
          </Text>
          {status.probeState === 'connected' ? (
            <Text style={{ color: C.textSecondary }}>
              {'读到 ' + status.modelCount + ' 个模型'}
            </Text>
          ) : null}
          {running ? <Tag>{STRATA_ENGINE_CONNECTED}</Tag> : null}
        </Space>

        {crashed ? (
          <Alert type="warning" showIcon title={STRATA_ENGINE_STOPPED} />
        ) : null}

        <Space size={8} wrap>
          {running ? (
            <Button
              icon={<PoweroffOutlined />}
              loading={busy === 'stop'}
              onClick={() => void stop()}
            >
              {STRATA_ENGINE_STOP}
            </Button>
          ) : (
            <Button
              type="primary"
              icon={<PlayCircleOutlined />}
              loading={busy === 'start'}
              onClick={() => void start()}
            >
              {STRATA_ENGINE_START}
            </Button>
          )}
          {status.pid ? (
            <Text style={{ color: C.textTertiary, fontFamily: C.mono }}>PID {status.pid}</Text>
          ) : null}
        </Space>

        <div>
          <Text style={{ color: C.textSecondary, display: 'block', marginBottom: 4 }}>
            {STRATA_ENGINE_ADDRESS_LABEL}
          </Text>
          <Space.Compact style={{ width: '100%' }}>
            <Input
              value={address}
              aria-label={STRATA_ENGINE_ADDRESS_LABEL}
              onChange={(event) => setAddress(event.target.value)}
            />
            <Button loading={busy === 'save'} onClick={() => void save({ baseUrl: address })}>
              {STRATA_ENGINE_SAVE}
            </Button>
          </Space.Compact>
        </div>

        <div>
          <Text style={{ color: C.textSecondary, display: 'block', marginBottom: 4 }}>
            {STRATA_ENGINE_MODEL_LABEL}
          </Text>
          {modelOptions.length ? (
            <Select
              style={{ width: '100%' }}
              aria-label={STRATA_ENGINE_MODEL_LABEL}
              value={model || undefined}
              options={modelOptions}
              onChange={(value: string) => void save({ model: value })}
            />
          ) : (
            <Space direction="vertical" size={2}>
              <Text style={{ color: C.textPrimary }}>{STRATA_ENGINE_NO_MODELS}</Text>
              <Text style={{ color: C.textTertiary }}>
                {strataEnginePutModelsHint(status.modelsDir)}
              </Text>
            </Space>
          )}
        </div>
      </Space>
    </Card>
  );
};

export default StrataEngineSection;
