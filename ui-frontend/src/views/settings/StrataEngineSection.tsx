/**
 * 可选本地引擎（strata）设置块（T-259）
 *
 * 三件事说清楚，不多说一句：
 *   1. 三态如实展示：未检测到 / 已连接（带模型数）/ 连接失败；进程崩了就说「引擎已停止」；
 *   2. 引擎由我们负责启停（已在跑就复用，绝不起第二个），地址与模型都落 runtimeConfig；
 *   3. 模型只认固定目录里真实存在的，一个都没有就让用户自己放进去 —— **没有**下载/安装按钮。
 *
 * A3（功能漏修复）：不可用/探测失败不再整块消失——入口常驻明示卡：
 * 原因（无显卡/缺引擎文件/驱动太老）+ 模型固定目录路径 + 重新检测；
 * 读取失败单独说并给重试，与「不可用」严格区分。可用态控件仍只在 available 时出现。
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
  STRATA_ENGINE_CHECKING,
  STRATA_ENGINE_CONNECTED,
  STRATA_ENGINE_DRIVER_OUTDATED,
  STRATA_ENGINE_FAILED,
  STRATA_ENGINE_LOAD_FAILED,
  STRATA_ENGINE_MODEL_LABEL,
  STRATA_ENGINE_NO_GPU,
  STRATA_ENGINE_NO_MODELS,
  STRATA_ENGINE_NOT_INSTALLED,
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
  const [loadFailed, setLoadFailed] = useState(false);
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
      if (aliveRef.current) {
        setLoadFailed(false);
        apply(next);
      }
    } catch (err) {
      // A3：读取失败明示+重试（保留上一次已知状态时也标失败，不与不可用同形）
      if (aliveRef.current) {
        const code = String((err as any)?.code ?? '');
        if (!code.includes('CANCEL')) {
          console.warn('[Strata] 引擎状态读取失败', err);
          setLoadFailed(true);
        }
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

  // A3：入口常驻——检测中/读取失败/不可用都渲染明示卡（原因+路径+重试），不静默消失
  if (!status || loadFailed || !status.available) {
    const reason = loadFailed
      ? STRATA_ENGINE_LOAD_FAILED
      : !status
        ? STRATA_ENGINE_CHECKING
        : status.probeState === 'unavailable_driver'
          ? STRATA_ENGINE_DRIVER_OUTDATED
          : status.probeState === 'unavailable_no_gpu' || status.gpuAvailable === false
            ? STRATA_ENGINE_NO_GPU
            : !status.engineInstalled
              ? STRATA_ENGINE_NOT_INSTALLED
              : status.message || STRATA_ENGINE_FAILED;
    return (
      <Card
        data-testid="strata-engine-unavailable"
        style={{ marginTop: 16, background: C.surface, borderColor: C.borderSubtle }}
        title={<span style={{ color: C.textPrimary }}>{STRATA_ENGINE_TITLE}</span>}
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
        <Space direction="vertical" size={8} style={{ width: '100%' }}>
          <Alert
            type={loadFailed ? 'error' : 'warning'}
            showIcon
            title={reason}
          />
          {status?.modelsDir ? (
            <Text style={{ color: C.textTertiary }}>
              {strataEnginePutModelsHint(status.modelsDir)}
              {'；引擎文件与模型都只认软件固定目录，放好后点「重新检测」。'}
            </Text>
          ) : (
            <Text style={{ color: C.textTertiary }}>
              引擎文件与模型都只认软件固定目录；状态读到后这里会给出模型目录路径。
            </Text>
          )}
        </Space>
      </Card>
    );
  }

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
