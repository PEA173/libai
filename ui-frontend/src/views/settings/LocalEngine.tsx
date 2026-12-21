/**
 * 本地推理引擎状态页（T-017）
 *
 * 把三块「已经存在但用户看不见」的能力做成一个可操作界面：
 *   1. 两套独立本地运行时 llama_server(:8080) / ollama(:11434) 的状态
 *      —— 状态灯、端口、PID、运行时长、当前用的是哪套引擎、已加载模型
 *   2. 显存仪表（vram_detector 的显存水位）
 *   3. 按显存档位推荐的 GGUF（model_recommend_engine，带体积与下载入口）
 *
 * 数据只来自 GET /api/ollama/engines 这一条只读快照；页面本身不启动、不停止引擎。
 * 唯一的写操作是 ollama 的两个既有端点（拉起引擎 / 卸载已加载模型），点击后需二次确认，
 * 且 llama-server 目前没有对外启停端点，卡片上如实说明而不是给一个灰按钮。
 *
 * 视觉：颜色一律取 design-system 的 alias / component 层令牌（--ds-bg-* / --ds-text-* /
 * --ds-border-* / --ds-status-*），不写字面量颜色；本页不产生浮层，因此不涉及层级档位。
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Alert,
  App,
  Button,
  Card,
  Collapse,
  Empty,
  Input,
  Progress,
  Segmented,
  Select,
  Skeleton,
  Space,
  Switch,
  Tag,
  Typography,
} from 'antd';
import {
  CloudDownloadOutlined,
  DownOutlined,
  PauseCircleOutlined,
  PlayCircleOutlined,
  PoweroffOutlined,
  ReloadOutlined,
  StopOutlined,
  UpOutlined,
} from '@ant-design/icons';
import {
  fetchLocalEngineSnapshot,
  fetchMoreRecommendations,
  installOllamaGpuRuntime,
  runEngineBenchmark,
  startOllamaEngine,
  unloadOllamaModel,
  type EngineInfo,
  type LocalEngineSnapshot,
  type RecommendedModel,
} from '../../api/localEngine';
import { EngineTelemetry } from './EngineTelemetry';
import { OptionalEnginesSection } from './OptionalEnginesSection';
import { StrataEngineSection } from './StrataEngineSection';
import { SDServerSection } from './SDServerSection';
import { openExternalUrl } from '../../config/appMeta';
import { useDownloadStore } from '../../stores/useDownloadStore';
import { LocalModelManager } from '../ai-tools/LocalModelManager';
import {
  GgufSearchCard,
  GgufZoneRecommendCard,
  HardwareDiagnosticCard,
  VramWaterline,
  formatGb,
} from '../ai-tools/localModelPanels';
import {
  IDLE_BENCHMARK,
  benchmarkFailureText,
  formatBenchmarkSuccess,
  formatLastBenchmark,
  type BenchmarkUiState,
} from './localEngineTelemetry';

const { Text, Paragraph, Title } = Typography;

/* ========== 视觉令牌（只引用，不定义） ========== */
const C = {
  textPrimary: 'var(--ds-text-primary)',
  textSecondary: 'var(--ds-text-secondary)',
  textTertiary: 'var(--ds-text-tertiary)',
  surface: 'var(--ds-bg-surface)',
  surfaceElevated: 'var(--ds-bg-surface-elevated)',
  borderSubtle: 'var(--ds-border-subtle)',
  success: 'var(--ds-status-success-fg)',
  warning: 'var(--ds-status-warning-fg)',
  error: 'var(--ds-status-error-fg)',
  info: 'var(--ds-status-info-fg)',
  mono: 'var(--ds-font-mono)',
} as const;

type Phase = 'loading' | 'ready' | 'error' | 'timeout';

/** 加载超过 2s 才出现的阶段文案（读显卡/端口是串行阻塞探测，慢的时候得告诉用户在等什么） */
const SLOW_STAGES: Array<{ after: number; text: string }> = [
  { after: 2000, text: '正在探测 llama-server 端口 8080…' },
  { after: 6000, text: '正在读取 Ollama 进程与已下载模型清单…' },
  { after: 12000, text: '正在汇总显存水位与显卡推荐（GPU 探测最慢，请再等一下）…' },
];

const formatUptime = (seconds: number | null): string => {
  if (seconds === null || seconds < 0) return '—';
  const total = Math.floor(seconds);
  if (total < 60) return total + ' 秒';
  const secs = total % 60;
  if (total < 3600) {
    const minutes = Math.floor(total / 60);
    return minutes + ' 分 ' + secs + ' 秒';
  }
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  return hours + ' 小时 ' + minutes + ' 分 ' + secs + ' 秒';
};

/** 预热自动重试：只会在这期间静默刷新，不动用户的输入 */
const WARMING_MAX_RETRIES = 6;
const WARMING_RETRY_DELAY_MS = 2500;

const engineDotColor = (engine: EngineInfo): string => {
  if (engine.running || engine.engineState === 'ready') return C.success;
  if (engine.engineState === 'warming_up') return C.warning;
  if (engine.engineState === 'conflict' || engine.portOpen) return C.error;
  return C.textTertiary;
};

/** RuntimeManager 的生命周期枚举 → 人话（后端枚举不外露） */
const RUNTIME_STATE_LABELS: Record<string, string> = {
  NOT_CONFIGURED: '未配置本地模型',
  STOPPED: '未启动',
  STARTING: '启动中',
  LOADING: '模型加载中',
  READY: '就绪',
  RUNNING: '推理中',
  ERROR: '启动失败',
  STOPPING: '停止中',
};

/** 引擎文件来源（后端 binary_source）→ 人话。页面只说事实，不说"内置"这两个字当口号。 */
const BINARY_SOURCE_LABELS: Record<string, string> = {
  embedded: '软件自带',
  downloaded: '已下载的可选引擎',
  system: '系统已安装',
  missing: '尚未下载',
  unknown: '未报告',
};

/** 引擎文件那一行：用的是哪一份必须看得见（内置 / 系统安装），缺失时只说缺失 */
const engineBinaryText = (engine: EngineInfo): string => {
  if (!engine.binaryPresent) {
    return engine.name === 'ollama'
      ? '引擎未下载（见上方「可选引擎」一键下载）'
      : '引擎文件缺失';
  }
  if (engine.binarySource === 'system') return '使用系统已安装的引擎';
  if (engine.binarySource === 'downloaded') return '已下载的可选引擎在位';
  if (engine.binarySource === 'embedded') return '内置引擎在位';
  return '引擎文件在位';
};

/** 「拉起引擎」二次确认文案：说清这次拉的是哪一份，不把"内置"当成永远成立的说法 */
const startConfirmText = (engine: EngineInfo): string => {
  const which = engine.binarySource === 'system'
    ? '系统已安装的 ollama'
    : engine.binarySource === 'downloaded'
      ? '已下载的 ollama.exe'
      : '内置 ollama.exe';
  return '会在本机后台启动' + which + '（端口 ' + engine.port + '），不下载任何模型。';
};

const engineStateLabel = (engine: EngineInfo): string => {
  if (engine.running) return '运行中';
  // 三态：预热中 ≠ 端口冲突（冷启动时端口先开、接口后好）
  if (engine.engineState === 'warming_up') return '启动中（预热）';
  if (engine.engineState === 'conflict') return '端口被占用';
  if (!engine.binaryPresent) return '引擎文件缺失';
  if (engine.runtimeState && engine.runtimeState !== 'STOPPED') {
    return RUNTIME_STATE_LABELS[engine.runtimeState] || '未启动';
  }
  return '未启动';
};

/** 排序档位：正在跑的 > 已就绪的 > 其余；同档保持后端给的原始顺序 */
const engineRank = (engine: EngineInfo): number =>
  engine.running ? 0 : engine.engineState === 'ready' ? 1 : 2;

const orderEngines = (engines: EngineInfo[]): EngineInfo[] =>
  engines
    .map((engine, index) => ({ engine, index }))
    .sort((a, b) => engineRank(a.engine) - engineRank(b.engine) || a.index - b.index)
    .map(({ engine }) => engine);

export const LocalEngine: React.FC = () => {
  const { message, modal } = App.useApp();
  const [phase, setPhase] = useState<Phase>('loading');
  const [snapshot, setSnapshot] = useState<LocalEngineSnapshot | null>(null);
  const [errorMessage, setErrorMessage] = useState('');
  const [errorDetail, setErrorDetail] = useState('');
  const [elapsedMs, setElapsedMs] = useState(0);
  const [acting, setActing] = useState('');
  /** 每套引擎各自的测速 UI 状态（key = engine.name），互不干扰 */
  const [benchStates, setBenchStates] = useState<Record<string, BenchmarkUiState>>({});
  const benchAbortRef = useRef<Record<string, AbortController | null>>({});
  /** 预热自动重试次数（只在 engine_state=warming_up 期间递增，成功就绪后归零） */
  const [warmRetries, setWarmRetries] = useState(0);
  const [recommendZone, setRecommendZone] = useState<string>('all');
  const [recommendFitOnly, setRecommendFitOnly] = useState<boolean>(false);
  const [recommendSort, setRecommendSort] = useState<
    'default' | 'vram_asc' | 'vram_desc' | 'size_asc' | 'size_desc'
  >('default');
  const [recommendQuery, setRecommendQuery] = useState<string>('');
  const [recommendBatch, setRecommendBatch] = useState<number>(0);
  const [extraRecommendations, setExtraRecommendations] = useState<RecommendedModel[]>([]);
  const [liveRecPage, setLiveRecPage] = useState<number>(1);
  const [loadingMoreRecs, setLoadingMoreRecs] = useState<boolean>(false);
  /** 模型池分段：按显存分级（精选）/ 完整模型库（可筛可选）/ 全网检索（站外） */
  const [poolTab, setPoolTab] = useState<'zone' | 'all' | 'search'>('zone');
  /** 引擎卡各自的收起状态（key = engine.name），默认全展开；运行中卡排到上面不改用户收起的选择 */
  const [collapsedEngines, setCollapsedEngines] = useState<Record<string, boolean>>({});
  const [uptimeOffsetSec, setUptimeOffsetSec] = useState<number>(0);
  const recommendRef = useRef<HTMLDivElement | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const requestIdRef = useRef(0);
  const startedAtRef = useRef(Date.now());

  /**
   * 推荐模型的「下载」走应用内下载器（与「模型市场」同一套 useDownloadStore）。
   *
   * 为什么不是 <Button href target="_blank">：桌面壳会把 target=_blank/window.open 一律
   * deny 掉、改成「让渲染层开内置标签」，而设置页没有浏览器标签承接 —— 用户点了彻底没反应
   * （2026-12-11 现场）。为什么也不是「交给系统浏览器」：那样文件落在浏览器下载目录，
   * 软件不会自动入库，用户下载完回来仍然看到「没有已下载模型」，等于又白点一次。
   * 应用内下载有进度、可暂停、完成后自动注册，才是这一页该有的行为。
   */
  const {
    downloads: downloadStates,
    startDownload,
    pauseDownload,
    resumeDownload,
    cancelDownload,
    syncFromBackend,
  } = useDownloadStore();

  /** 进页面先对一次后端任务表：刷新后仍能看到「正在下载的那几个」，也不会重复启动 */
  useEffect(() => {
    void syncFromBackend();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /** 备选通道：镜像慢或文件太大时，用户可能想用自己的下载器 —— 保留一个显式入口 */
  const handleOpenInBrowser = useCallback(
    async (url: string, filename?: string) => {
      const safe = String(url || '').trim();
      if (!safe) {
        message.warning('这条推荐没有给出下载地址，换一条试试');
        return;
      }
      const opened = await openExternalUrl(safe);
      if (!opened) {
        message.error(`没能唤起系统浏览器，请手动复制这个地址下载：${safe}`);
        return;
      }
      message.success(filename ? `已在系统浏览器中开始下载：${filename}` : '已在系统浏览器中打开下载链接');
    },
    [message],
  );

  /**
   * 下载完成后自动静默刷新一次快照：后端会把文件登记进「已下载模型」，
   * 不刷新的话用户刚下完就看见「还没有任何已下载模型」，又是一轮「是不是没下成」。
   */
  const finishedDownloadsRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    const finished = Object.entries(downloadStates)
      .filter(([, state]) => state?.status === 'success')
      .map(([key]) => key);
    if (!finished.length) return;
    const fresh = finished.filter((key) => !finishedDownloadsRef.current.has(key));
    if (!fresh.length) return;
    finished.forEach((key) => finishedDownloadsRef.current.add(key));
    void load(true);
    // load 是 useCallback([]) 里定义的稳定引用，这里故意只跟下载状态走
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [downloadStates]);

  /** silent=true 时不切骨架屏：预热期的自动重试不能把用户眼前的页面刷掉 */
  const load = useCallback(async (silent = false) => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const requestId = requestIdRef.current + 1;
    requestIdRef.current = requestId;
    startedAtRef.current = Date.now();

    if (!silent) {
      setPhase('loading');
      setElapsedMs(0);
      setErrorMessage('');
      setErrorDetail('');
    }

    try {
      const data = await fetchLocalEngineSnapshot({ signal: controller.signal });
      if (requestIdRef.current !== requestId) return;
      setSnapshot(data);
      setUptimeOffsetSec(0);
      setPhase('ready');
      const stillWarming = data.engines.some((e) => !e.running && e.engineState === 'warming_up');
      if (!stillWarming) setWarmRetries(0);
    } catch (err: any) {
      if (requestIdRef.current !== requestId) return;
      if (silent) {
        // 预热期的自动重试用完就安静收手：不要因为一次探测失败把用户眼前的页面换成错误页
        setWarmRetries(WARMING_MAX_RETRIES);
        return;
      }
      const detail = String(err?.message ?? err ?? '未知错误');
      const waited = Math.round((Date.now() - startedAtRef.current) / 1000);
      const cancelled = err?.code === 'ERR_CANCELED' || err?.name === 'AbortError';
      const timedOut = cancelled || err?.code === 'ECONNABORTED' || /timeout|超时/i.test(detail);
      setErrorMessage(
        timedOut
          ? '读取引擎状态超时（已等 ' + waited + ' 秒）。'
          : '没能读到引擎状态。',
      );
      setErrorDetail(detail);
      setPhase(timedOut ? 'timeout' : 'error');
    }
  }, []);

  useEffect(() => {
    load();
    return () => abortRef.current?.abort();
  }, [load]);

  const anyEngineRunning = Boolean(snapshot?.engines.some((e) => e.running));
  useEffect(() => {
    if (phase !== 'ready' || !anyEngineRunning) return;
    const timer = window.setInterval(() => {
      setUptimeOffsetSec((s) => s + 1);
    }, 1000);
    // 每 10 秒静默同步一次后端真实状态，避免引擎停止或重启后前端继续误计时
    const syncTimer = window.setInterval(() => {
      load(true);
    }, 10000);
    return () => {
      window.clearInterval(timer);
      window.clearInterval(syncTimer);
    };
  }, [phase, anyEngineRunning, load]);

  useEffect(() => {
    if (phase !== 'loading') return undefined;
    const timer = window.setInterval(() => {
      setElapsedMs(Date.now() - startedAtRef.current);
    }, 500);
    return () => window.clearInterval(timer);
  }, [phase]);

  const slowStageText = useMemo(() => {
    if (phase !== 'loading' || elapsedMs < 2000) return '';
    let text = SLOW_STAGES[0].text;
    for (const stage of SLOW_STAGES) {
      if (elapsedMs >= stage.after) text = stage.text;
    }
    return text;
  }, [phase, elapsedMs]);

  /* 预热中（engine_state=warming_up）：静默自动重试，最多 WARMING_MAX_RETRIES 次 */
  const warmingCount = useMemo(
    () => (snapshot?.engines ?? []).filter((e) => !e.running && e.engineState === 'warming_up').length,
    [snapshot],
  );

  useEffect(() => {
    if (phase !== 'ready' || warmingCount === 0) return undefined;
    if (warmRetries >= WARMING_MAX_RETRIES) return undefined;
    const timer = window.setTimeout(() => {
      setWarmRetries((n) => n + 1);
      load(true);
    }, WARMING_RETRY_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [phase, warmingCount, warmRetries, load]);

  const runAction = useCallback(
    async (key: string, action: () => Promise<any>, successText: string) => {
      setActing(key);
      try {
        const res: any = await action();
        if (res?.success === false) {
          message.warning(String(res?.message || '操作没有成功：引擎没有响应'));
        } else {
          message.success(successText);
          await load();
        }
      } catch (err: any) {
        message.error(String(err?.message || '操作失败'));
      } finally {
        setActing('');
      }
    },
    [load, message],
  );

  /**
   * 实测 tok/s：只测已在运行的引擎（后端语义如此，不会为测速启动引擎）。
   * 未运行时按钮在 EngineTelemetry 里已 disabled，这里再兜一层，绝不"点了才报错"。
   */
  const runBenchmark = useCallback(
    async (engine: EngineInfo) => {
      if (!engine.running) {
        setBenchStates((prev) => ({
          ...prev,
          [engine.name]: { ...IDLE_BENCHMARK, phase: 'error', errorText: '引擎未运行，测速不会启动引擎' },
        }));
        return;
      }
      const controller = new AbortController();
      benchAbortRef.current[engine.name] = controller;
      const startedAt = Date.now();
      setBenchStates((prev) => ({ ...prev, [engine.name]: { ...IDLE_BENCHMARK, phase: 'running' } }));
      const ticker = window.setInterval(() => {
        const elapsed = Math.round((Date.now() - startedAt) / 1000);
        setBenchStates((prev) => {
          const current = prev[engine.name];
          if (!current || current.phase !== 'running') return prev;
          return { ...prev, [engine.name]: { ...current, elapsedSeconds: elapsed } };
        });
      }, 500);
      try {
        const outcome = await runEngineBenchmark({
          engine: engine.name,
          model: engine.model,
          signal: controller.signal,
        });
        if (outcome.ok) {
          setBenchStates((prev) => ({
            ...prev,
            [engine.name]: { ...IDLE_BENCHMARK, phase: 'success', successText: formatBenchmarkSuccess(outcome.result) },
          }));
          // 成功后静默刷新一次：后端已把本次结果写进 last_benchmark，顺手同步到页面
          await load(true);
        } else {
          setBenchStates((prev) => ({
            ...prev,
            [engine.name]: { ...IDLE_BENCHMARK, phase: 'error', errorText: benchmarkFailureText(outcome) },
          }));
        }
      } finally {
        window.clearInterval(ticker);
        benchAbortRef.current[engine.name] = null;
      }
    },
    [load],
  );

  const cancelBenchmark = useCallback((engine: EngineInfo) => {
    benchAbortRef.current[engine.name]?.abort();
  }, []);

  /* 推荐区折叠状态：null = 跟随引擎是否运行（引擎没跑先折叠），用户点过就以用户为准。
     原来 open 直接绑引擎状态：点 summary 展开后任何一次重渲染又被 prop 掰回去，
     「按我的显卡推荐」还滚进折叠区里的不可见节点 —— 两处都是点了没反应。 */
  const [recommendOpen, setRecommendOpen] = useState<boolean | null>(null);
  /* 「按我的显卡推荐」跳的就是模型池那张卡：先展开、落到精选档（按显存分级），再滚过去 */
  const scrollToRecommendations = useCallback(() => {
    setRecommendOpen(true);
    setPoolTab('zone');
    window.setTimeout(() => {
      recommendRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 60);
  }, []);

  /* ================= 态①：加载（骨架 + >2s 阶段文案） ================= */
  if (phase === 'loading') {
    return (
      <div style={{ padding: '28px 32px 40px', color: C.textPrimary }}>
        <Title level={3} style={{ marginBottom: 4 }}>
          本地推理引擎
        </Title>
        <Text style={{ color: C.textSecondary }}>
          正在读取两套本地运行时、显存水位与推荐模型…
        </Text>
        <div style={{ marginTop: 20 }}>
          <Skeleton active title={{ width: 220 }} paragraph={{ rows: 6 }} />
        </div>
        {slowStageText ? (
          <Alert
            style={{ marginTop: 16 }}
            type="info"
            showIcon
            title={slowStageText}
            description={
              '已等待 ' +
              Math.round(elapsedMs / 1000) +
              ' 秒。端口探测与显卡探测是串行阻塞调用，通常 2–6 秒完成；引擎离线时会等应答超时。'
            }
          />
        ) : null}
        <Button style={{ marginTop: 16 }} icon={<ReloadOutlined />} onClick={() => load()}>
          取消并重试
        </Button>
      </div>
    );
  }

  /* ================= 态④：错误（人话 + 可操作建议 + 原始详情） ================= */
  if (phase === 'error') {
    return (
      <div style={{ padding: '28px 32px 40px', color: C.textPrimary }}>
        <Title level={3} style={{ marginBottom: 12 }}>
          本地推理引擎
        </Title>
        <Alert
          type="error"
          showIcon
          title={errorMessage || '暂时无法读取本地引擎状态'}
          description={
            <Space direction="vertical" size={4} style={{ width: '100%' }}>
              <Text>本地推理服务可能仍在启动中或尚未安装离线引擎，请稍后点击下方「重试」。</Text>
              <Text type="secondary">如暂不使用本地离线模型，可直接前往「模型配置」使用云端模型。</Text>
            </Space>
          }
        />
        <div style={{ marginTop: 16 }}>
          <Collapse
            ghost
            items={[
              {
                key: 'raw',
                label: '原始错误详情',
                children: (
                  <Paragraph
                    style={{
                      whiteSpace: 'pre-wrap',
                      wordBreak: 'break-all',
                      fontFamily: C.mono,
                      color: C.textSecondary,
                      marginBottom: 0,
                    }}
                  >
                    {errorDetail || '（调用方没有拿到异常信息）'}
                  </Paragraph>
                ),
              },
            ]}
          />
        </div>
        <Button style={{ marginTop: 8 }} type="primary" icon={<ReloadOutlined />} onClick={() => load()}>
          重试
        </Button>
      </div>
    );
  }

  /* ================= 态⑥：超时/中断（保留已得信息 + 重试） ================= */
  if (phase === 'timeout') {
    const stale = snapshot;
    return (
      <div style={{ padding: '28px 32px 40px', color: C.textPrimary }}>
        <Title level={3} style={{ marginBottom: 12 }}>
          本地推理引擎
        </Title>
        <Alert
          type="warning"
          showIcon
          title={errorMessage || '读取引擎状态超时'}
          description={
            stale
              ? '下面保留的是上一次成功读到的数据，可能已经过时。显卡被别的程序占满、或引擎卡住时会出现这种超时。'
              : '这次一个字段都没读到。显卡被别的程序占满、或引擎卡住时会出现这种超时；稍等几秒再重试通常就好。'
          }
        />
        <Space style={{ marginTop: 12 }}>
          <Button type="primary" icon={<ReloadOutlined />} onClick={() => load()}>
            重试
          </Button>
          <Text style={{ color: C.textTertiary }}>原始错误：{errorDetail}</Text>
        </Space>
        {stale ? (
          <div style={{ marginTop: 16 }}>
            {orderEngines(stale.engines).map((engine) => renderEngineCard(engine, stale, true))}
            {/* 超时态不挂硬件卡（它会再打一次接口），只把上次读到的显存水位贴出来 */}
            <Card
              style={{ marginTop: 20, background: C.surface, borderColor: C.borderSubtle, borderRadius: 16, boxShadow: 'none' }}
        styles={{ body: { padding: 20 } }}
              title={<span style={{ color: C.textPrimary }}>显存水位</span>}
              extra={<Text style={{ color: C.textTertiary }}>{stale.vram.gpuName || '未检测到独立显卡'}</Text>}
            >
              <VramWaterline vram={stale.vram} ollamaPerf={stale.ollamaPerf} showLabel={false} />
            </Card>
          </div>
        ) : null}
      </div>
    );
  }

  const data = snapshot;
  if (!data) {
    return null;
  }

  /* 清单只认一个判据来源：同一个数组 + 同一个可信度标记。
     空态卡与「已下载模型」卡必须共用这两个值，否则会出现「这边说都是空的、那边说读不到」的自相矛盾。 */
  const hasDownloaded = data.downloadedModels.length > 0;
  const inventoryTrusted = data.modelsScan.listAuthoritative;
  /* 态②的判据：清单可信 + 一条都没有。清单不可信时（引擎离线且磁盘也没有 manifests）不能当空态 */
  const isEmpty = !hasDownloaded && inventoryTrusted;

  return (
    <div style={{ padding: '28px 32px 40px', color: C.textPrimary }}>
      <Space align="start" style={{ width: '100%', justifyContent: 'space-between' }} wrap>
        <div>
          <Title level={3} style={{ marginBottom: 2 }}>
            本地推理引擎
          </Title>
          <Text style={{ color: C.textSecondary }}>
            在这台电脑上跑本地模型，不联网、不花云端额度。
          </Text>
        </div>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={() => load()}>
            刷新本页
          </Button>
          {!isEmpty && (
            <Button onClick={scrollToRecommendations}>按我的显卡推荐</Button>
          )}
        </Space>
      </Space>

      {/* 批3 P1-8：结论先行——能不能跑 + 一句原因，细节在下方卡片 */}
      {(() => {
        const running = data.engines.filter((e) => e.running);
        const canRun = running.length > 0 && hasDownloaded;
        const reason = canRun
          ? `${running.map((e) => e.label).join('、')} 运行中，已下载 ${data.downloadedModels.length} 个模型，可直接用于本地推理。`
          : running.length === 0
            ? '本地引擎还没运行，启动下方任一引擎后才能本地推理（不影响云端模型）。'
            : '引擎已运行，但本机还没有已下载的模型，下一个模型后即可本地推理。';
        return (
          <Alert
            style={{ marginTop: 16, borderRadius: 12 }}
            type={canRun ? 'success' : 'warning'}
            showIcon
            title={canRun ? '这台机器现在能跑本地模型' : '这台机器现在还不能跑本地模型'}
            description={reason}
          />
        );
      })()}

      {/* 本机变压器（硬件 → 引擎 → 模型 → 文件），顺序按用户的实际动作走：
          先确认机器能不能跑，再看引擎在不在，然后选模型、看已下载的文件，
          最后才是「网上还有没有别的」。硬件检测与推荐从「模型配置」迁到这里，
          本地模型相关的东西只在这一页出现，不再两处各半套。 */}
      {/* 可选引擎（Ollama/LibreOffice 按需下载）：入口明示，未下载不假装可用 */}
      <OptionalEnginesSection onInstalled={() => void load(true)} />

      <HardwareDiagnosticCard
        vram={data.vram}
        ollamaPerf={data.ollamaPerf}
        onRefresh={() => {
          void load(true);
        }}
        onModelChanged={() => {
          void load(true);
        }}
      />

      {data.warnings.length ? (
        <Alert
          style={{ marginTop: 20, borderRadius: 12 }}
          type="warning"
          showIcon
          title="部分状态没读到"
          description={data.warnings.join('；')}
        />
      ) : null}

      {/* 态③：正常 / 态⑤：单套引擎未就绪 */}
      <div style={{
        marginTop: 20,
        display: 'grid',
        gridTemplateColumns: 'repeat(auto-fit, minmax(min(520px, 100%), 1fr))',
        gap: 20,
        alignItems: 'start',
      }}>
        {orderEngines(data.engines).map((engine) => renderEngineCard(engine, data, false))}
      </div>

      {/* 可选本地引擎（strata）：没有可用显卡或固定路径里没有引擎文件时，组件自己整块不渲染 */}
      <StrataEngineSection />

      {/* 本地生图引擎（stable-diffusion.cpp / sd-server，Vulkan GPU 加速） */}
      <SDServerSection />

      {/* 已下载模型：列表、空态与文件管理同在一张卡
          —— 空的时候不再另起一张「本机还没有任何模型」，两处说同一件事只会让人多扫一遍。 */}
      <Card
        style={{ marginTop: 20, background: C.surface, borderColor: C.borderSubtle, borderRadius: 16, boxShadow: 'none' }}
        styles={{ body: { padding: 20 } }}
        title={<span style={{ color: C.textPrimary }}>已下载模型</span>}
      >
        {hasDownloaded ? (
          <Space direction="vertical" size={6} style={{ width: '100%' }}>
            {data.downloadedModels.map((model) => (
              <Space key={model.source + ':' + model.filename} size={10} wrap>
                <Text style={{ color: C.textPrimary }}>{model.filename}</Text>
                <Tag>{model.source === 'gguf_file' ? 'GGUF 文件' : 'Ollama'}</Tag>
                <Text style={{ color: C.textTertiary }}>
                  {model.sizeGb !== null
                    ? formatGb(model.sizeGb)
                    : model.source === 'ollama' && !inventoryTrusted
                      ? '体积未知（引擎离线，Ollama 清单不带宽高）'
                      : '体积未知（Ollama 清单只给模型名，不带体积）'}
                </Text>
              </Space>
            ))}
          </Space>
        ) : inventoryTrusted ? (
          /* 态②：空 —— 一个模型都没有，直接把「按我的显卡推荐」放在这里，而不是让用户自己找按钮 */
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={
              <Space direction="vertical" size={4}>
                <Text strong style={{ color: C.textPrimary }}>
                  本机还没有任何已下载的本地模型
                </Text>
                <Text style={{ color: C.textSecondary }}>
                  GGUF 目录与 Ollama 清单都查过了，确实都是空的，引擎就算起来也没东西可加载。
                </Text>
              </Space>
            }
          >
            <Space direction="vertical" size={8} align="center">
              <Text style={{ color: C.textSecondary }}>
                不知道下哪个？按你的显卡显存（{formatGb(data.vram.totalVramGb)}）推荐能跑起来的模型，并给出体积与下载地址。
              </Text>
              <Button type="primary" icon={<CloudDownloadOutlined />} onClick={scrollToRecommendations}>
                按我的显卡推荐
              </Button>
            </Space>
          </Empty>
        ) : (
          <Text style={{ color: C.textSecondary }}>
            清单读不到：Ollama 引擎当前离线，磁盘上也没有解析到 manifests，所以「没有模型」这件事还不能确认。启动引擎后这里会列出已下载模型。
          </Text>
        )}
        {/* 本地模型文件管理（存储路径 / 打开文件夹 / 更改路径 / 注册 / 删除） */}
        <div style={{ borderTop: '1px solid ' + C.borderSubtle, marginTop: 16, paddingTop: 16 }}>
          <LocalModelManager
            isDark={false}
            onRegisterSuccess={() => {
              void load(true);
            }}
            onDeleteSuccess={() => {
              void load(true);
            }}
          />
        </div>
      </Card>

      {/* 模型池：这三块原本是三张卡（按显存分级 / 完整清单 / 全网检索），
          说的都是同一件事「下一个什么模型」，合并成一张卡用分段切换。
          三个面板都保持挂载（只切显示），切走的检索结果与筛选条件不会丢。 */}
      {/* 引擎不可用时推荐区默认折叠（B47）：先把引擎弄好，再看推荐；可用时直接展开 */}
      <details
        open={recommendOpen ?? data.engines.some((e) => e.running)}
        onToggle={(e) => setRecommendOpen((e.currentTarget as HTMLDetailsElement).open)}
        style={{ marginTop: 20 }}
      >
        <summary style={{ fontSize: 13, fontWeight: 600, cursor: 'pointer', color: C.textPrimary }}>
          下载本地模型（按你的显卡推荐）{data.engines.some((e) => e.running) ? '' : '（引擎未运行，先展开看看也可以）'}
        </summary>
      <div ref={recommendRef}>
        <Card
          style={{ marginTop: 20, background: C.surface, borderColor: C.borderSubtle, borderRadius: 16, boxShadow: 'none' }}
        styles={{ body: { padding: 20 } }}
          title={<span style={{ color: C.textPrimary }}>GGUF 模型推荐与检索</span>}
          extra={
            <Text style={{ color: C.textTertiary }}>
              依据：{data.vram.gpuName || '未检测到显卡'} · {formatGb(data.vram.totalVramGb)} 显存 · 模型可用上限{' '}
              {formatGb(data.vram.effectiveFreeVramGb)}
            </Text>
          }
        >
          {/* 批4A：三套推荐收敛为一条路——先按你的显卡推荐（能跑的排前面）；
              完整模型库与全网检索是兜底，折叠在下方，不再让用户先选看哪套。
              三处下载走同一套下载按钮与任务状态。 */}
          <div style={{ marginTop: 4 }}>
            <GgufZoneRecommendCard
              embed
              onModelChanged={() => {
                void load(true);
              }}
            />
          </div>
          <details style={{ marginTop: 16, borderTop: '1px solid ' + C.borderSubtle, paddingTop: 12 }}>
            <summary style={{ cursor: 'pointer', fontSize: 13, fontWeight: 600, color: C.textPrimary }}>
              推荐里没有合适的？看完整模型库 / 全网找
            </summary>
            <div style={{ marginTop: 12 }}>
              <Segmented
                value={poolTab === 'zone' ? 'all' : poolTab}
                onChange={(value) => setPoolTab(value as 'all' | 'search')}
                options={[
                  { value: 'all', label: '完整模型库' },
                  { value: 'search', label: '全网检索' },
                ]}
              />
              <div style={{ marginTop: 16 }}>
                <div style={{ display: poolTab !== 'search' ? 'block' : 'none' }}>{renderRecommendations(data)}</div>
                <div style={{ display: poolTab === 'search' ? 'block' : 'none' }}>
                  <GgufSearchCard
                    embed
                    onModelChanged={() => {
                      void load(true);
                    }}
                  />
                </div>
              </div>
            </div>
          </details>
        </Card>
      </div>
      </details>
    </div>
  );

  /* ================= 卡片渲染（普通函数，不是组件，避免 Hooks 越界） ================= */

  function renderEngineCard(engine: EngineInfo, data: LocalEngineSnapshot, stale: boolean) {
    const loaded = engine.loadedModels;
    const collapsed = Boolean(collapsedEngines[engine.name]);
    const bodyId = 'engine-body-' + engine.name;
    return (
      <Card
        key={engine.name}
        style={{ background: C.surface, borderColor: C.borderSubtle, borderRadius: 16, boxShadow: 'none' }}
        styles={{ body: { padding: 20 } }}
        title={
          <Space size={8} wrap>
            <span
              style={{
                width: 8,
                height: 8,
                borderRadius: 'var(--ds-radius-pill)',
                background: engineDotColor(engine),
                display: 'inline-block',
              }}
            />
            <Text strong style={{ color: C.textPrimary }}>
              {engine.label}
            </Text>
            <Tag>{engineStateLabel(engine)}</Tag>
            {data.active.engine === engine.name ? <Tag>当前使用中</Tag> : null}
            {engine.running ? (
              <Text style={{ color: C.textTertiary }}>
                已运行 {formatUptime((engine.uptimeSeconds ?? 0) + uptimeOffsetSec)}
              </Text>
            ) : null}
            {/* 收起时标题栏仍要能看出是哪套进程、有没有异常，不必展开才知道 */}
            {collapsed ? (
              <Text style={{ color: C.textTertiary, fontSize: 12 }}>
                端口 {engine.port || '—'} · PID {engine.pid ?? '—'} · {loaded.length} 个已加载模型
              </Text>
            ) : null}
            {collapsed && engine.error ? <Tag color="error">有异常</Tag> : null}
          </Space>
        }
        extra={
          <Button
            type="text"
            size="small"
            icon={collapsed ? <DownOutlined /> : <UpOutlined />}
            aria-expanded={!collapsed}
            aria-controls={bodyId}
            onClick={() =>
              setCollapsedEngines((prev) => ({ ...prev, [engine.name]: !prev[engine.name] }))
            }
          >
            {collapsed ? '展开' : '收起'}
          </Button>
        }
      >
        {/* 保持挂载、只切显示：测速与遥测状态不会因为收起而丢 */}
        <div id={bodyId} style={{ display: collapsed ? 'none' : undefined }}>
        <Space size={16} wrap style={{ color: C.textSecondary }}>
          <Text style={{ color: C.textSecondary }}>端口 {engine.port || '—'}</Text>
          <Text style={{ color: C.textSecondary }}>PID {engine.pid ?? '—'}</Text>
          <Text style={{ color: C.textSecondary }}>
            {engine.baseUrl || engine.host + ':' + engine.port}
          </Text>
          <Text style={{ color: engine.binaryPresent ? C.textSecondary : C.warning }}>
            {engineBinaryText(engine)}
          </Text>
          {/* 模型落点：路径原样取自后端字段，前端不拼接、不猜 */}
          {engine.name === 'ollama' && data.modelsScan.ollamaModelsDir ? (
            <Text
              data-testid="ollama-models-dir"
              style={{
                color: data.modelsScan.ollamaModelsDirInAppDir ? C.textSecondary : C.warning,
                wordBreak: 'break-all',
              }}
            >
              {'模型目录 ' +
                data.modelsScan.ollamaModelsDir +
                (data.modelsScan.ollamaModelsDirInAppDir ? '（在软件目录内）' : '（不在软件目录内）')}
            </Text>
          ) : null}
        </Space>

        {/* GPU 层卸载 / Flash Attention 真实状态 / 实测 tok/s（T-026b） */}
        <EngineTelemetry
          engine={engine}
          bench={benchStates[engine.name] ?? IDLE_BENCHMARK}
          lastText={formatLastBenchmark(engine.lastBenchmark)}
          onRun={() => {
            void runBenchmark(engine);
          }}
          onCancel={() => cancelBenchmark(engine)}
        />

        {/* 两阶段 GPU 加速库（Vulkan → CUDA）自动补齐进度与手动入口（系统版已满血 CUDA 时不重复展示） */}
        {engine.name === 'ollama' && data.gpuRuntime && engine.accel?.kind !== 'cuda' && (
          data.gpuRuntime.state === 'downloading_vulkan' ||
          data.gpuRuntime.state === 'downloading_cuda' ||
          data.gpuRuntime.state === 'vulkan_ready' ||
          data.gpuRuntime.state === 'cuda_ready' ||
          data.gpuRuntime.state === 'error' ||
          (engine.accel?.kind === 'cpu' && data.vram.hasGpu && data.gpuRuntime.state !== 'skipped')
        ) ? (
          <div
            style={{
              marginTop: 12,
              padding: '12px 14px',
              borderRadius: 12,
              background: C.surfaceElevated,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8 }}>
              <Text style={{ fontSize: 12.5, color: C.textPrimary }}>
                {data.gpuRuntime.message || '检测到独立显卡，可自动补齐 GPU 加速库（保存在软件目录内）'}
              </Text>
              <Space size={6}>
                {(data.gpuRuntime.state === 'error' || (engine.accel?.kind === 'cpu' && data.gpuRuntime.state === 'idle')) ? (
                  <Button
                    size="small"
                    type="primary"
                    ghost
                    icon={<CloudDownloadOutlined />}
                    loading={acting === 'gpu-runtime:auto'}
                    onClick={() =>
                      runAction(
                        'gpu-runtime:auto',
                        () => installOllamaGpuRuntime('auto'),
                        '已启动 GPU 加速库后台补齐',
                      )
                    }
                  >
                    补齐 GPU 加速库
                  </Button>
                ) : null}
                {data.gpuRuntime.state === 'vulkan_ready' &&
                data.gpuRuntime.recommendedCudaTier &&
                !data.gpuRuntime.installedTiers.includes(data.gpuRuntime.recommendedCudaTier) ? (
                  <Button
                    size="small"
                    icon={<CloudDownloadOutlined />}
                    loading={acting === 'gpu-runtime:cuda'}
                    onClick={() =>
                      runAction(
                        'gpu-runtime:cuda',
                        () => installOllamaGpuRuntime('cuda'),
                        '已启动 CUDA 加速库后台升级',
                      )
                    }
                  >
                    升级满血 CUDA
                  </Button>
                ) : null}
              </Space>
            </div>
            {(data.gpuRuntime.state === 'downloading_vulkan' || data.gpuRuntime.state === 'downloading_cuda') ? (
              <Progress
                percent={Math.round(data.gpuRuntime.percent || 0)}
                size="small"
                status="active"
                style={{ marginTop: 6, marginBottom: 0 }}
              />
            ) : null}
            {engine.accel?.kind === 'cpu' &&
            data.engines.some((e) => e.name === 'llama_server' && e.accel?.kind === 'vulkan') ? (
              <Text style={{ display: 'block', marginTop: 4, fontSize: 12, color: C.textTertiary }}>
                补齐期间，单文件 GGUF 模型可直接使用上方 llama-server（Vulkan 显卡加速）运行。
              </Text>
            ) : null}
          </div>
        ) : null}

        <div style={{ marginTop: 10 }}>
          {loaded.length ? (
            <Space direction="vertical" size={4}>
              <Text style={{ color: C.textPrimary }}>已加载模型：</Text>
              {loaded.map((model) => (
                <Space key={model} size={8}>
                  <Tag>{model}</Tag>
                  {engine.name === 'ollama' ? (
                    <Button
                      size="small"
                      icon={<PoweroffOutlined />}
                      loading={acting === 'unload:' + model}
                      onClick={() =>
                        modal.confirm({
                          title: '卸载模型 ' + model + '？',
                          content: '卸载会释放它占用的显存，下次推理需要重新加载（会慢几秒）。',
                          okText: '卸载',
                          cancelText: '取消',
                          onOk: () =>
                            runAction(
                              'unload:' + model,
                              () => unloadOllamaModel(model),
                              '已请求卸载 ' + model,
                            ),
                        })
                      }
                    >
                      卸载释放显存
                    </Button>
                  ) : null}
                </Space>
              ))}
            </Space>
          ) : (
            <Text style={{ color: C.textTertiary }}>
              {engine.running ? '当前没有模型驻留在显存里。' : '引擎没在运行，所以没有已加载模型。'}
            </Text>
          )}
        </div>

        {/* 态⑤：这套引擎未就绪的具体原因（人话 + 下一步），不提供灰按钮 */}
        {!engine.binaryPresent ? (
          <Alert
            style={{ marginTop: 12 }}
            type="warning"
            showIcon
            title={'找不到 ' + engine.label + ' 的引擎文件'}
            description={
              <Space direction="vertical" size={2}>
                <Text>这套引擎现在用不了，本地推理暂时不可用；云端模型不受影响。</Text>
                <Text>
                  处理建议：重新安装或修复软件本体；如果文件其实在，检查杀毒软件是否把它隔离了，恢复后重启软件。
                </Text>
              </Space>
            }
          />
        ) : null}

        {/* 态⑤-预热：端口有监听但接口没就绪 —— 冷启动正常现象，页面对应地自动重试 */}
        {engine.engineState === 'warming_up' ? (
          <Alert
            style={{ marginTop: 12 }}
            type="info"
            showIcon
            title={engine.label + ' 正在启动（预热中），请稍候'}
            description={
              <Space direction="vertical" size={2}>
                <Text>
                  端口 {engine.port} 已经有监听，但 {engine.baseUrl} 的接口还没就绪。引擎是「先开端口、再加载模型」，
                  这段时间接口会持续超时，属于正常启动过程，<Text strong>不是端口冲突</Text>。
                </Text>
                <Text>
                  {warmRetries >= WARMING_MAX_RETRIES
                    ? '自动重试已用完（仍然没就绪）。点右上角「刷新本页」继续探，或看后端日志里 ' +
                      engine.label +
                      ' 的启动输出。'
                    : '页面已自动重试 ' +
                      warmRetries +
                      '/' +
                      WARMING_MAX_RETRIES +
                      ' 次（每 ' +
                      Math.round(WARMING_RETRY_DELAY_MS / 1000) +
                      ' 秒一次，本次共 HTTP 探测 ' +
                      engine.probeAttempts +
                      ' 次），就绪后会自动变成「运行中」。'}
                </Text>
                {engine.listenerIsEngine === null ? (
                  <Text style={{ color: C.textTertiary }}>
                    暂时读不到监听端口的进程信息，所以还无法确认它就是 {engine.label}；页面会继续重试确认。
                  </Text>
                ) : null}
              </Space>
            }
          />
        ) : null}

        {engine.error ? (
          <Alert
            style={{ marginTop: 12 }}
            type="error"
            showIcon
            title={
              engine.engineState === 'conflict'
                ? engine.label + ' 的端口被其他程序占用'
                : engine.label + ' 这套运行时现在不可用'
            }
            description={
              engine.engineState === 'conflict' ? (
                <Space direction="vertical" size={2}>
                  <Text>{engine.error}</Text>
                  <Text>
                    占用进程：
                    {engine.processName || '未能识别（可能需要管理员权限）'}
                    {engine.pid ? '（PID ' + engine.pid + '）' : ''}，已在 {engine.probeAttempts} 次探测里
                    确认 {engine.baseUrl} 无响应。
                  </Text>
                  <Text>
                    处理建议：先看任务管理器 / 资源监视器里是哪个进程占着 {engine.port} 端口，关掉它再回来重试；
                    如果是残留的旧引擎进程，直接结束那个 PID 即可。
                  </Text>
                </Space>
              ) : (
                <Space direction="vertical" size={2}>
                  <Text>{engine.error}</Text>
                  <Text>处理建议：稍后点右上角「刷新本页」重试；一直这样就重启软件。</Text>
                </Space>
              )
            }
          />
        ) : null}

        {!stale && engine.running === false && engine.binaryPresent && !engine.error
        && engine.engineState !== 'warming_up' ? (
          <Alert
            style={{ marginTop: 12 }}
            type={engine.runtimeState === 'ERROR' ? 'warning' : 'info'}
            showIcon
            title={
              engine.runtimeState === 'NOT_CONFIGURED'
                ? engine.label + ' 还没有指定本地模型'
                : engine.runtimeState === 'ERROR'
                  ? engine.label + ' 上次启动失败了'
                  : engine.label + ' 没有在运行'
            }
            description={
              <Space direction="vertical" size={2}>
                {engine.runtimeState === 'NOT_CONFIGURED' ? (
                  <Text>
                    这套引擎要先在「模型配置」页把某个 GGUF 设为本地模型才会启动。没有模型时它不启动是对的：
                    省着显存，也不干扰云端模型。
                  </Text>
                ) : engine.runtimeState === 'ERROR' ? (
                  <Text>
                    启动过程报错了（端口冲突、显存不足、GGUF 路径失效都会这样）。先看后端日志里 {engine.label}{' '}
                    那几行，再回来重试。
                  </Text>
                ) : (
                  <Text>引擎离线不影响云端模型，但本地推理不可用；此时它占用的显存是 0。</Text>
                )}
                <Text style={{ color: C.textTertiary }}>
                  {engine.label} 采用按需拉起，不常驻后台；本页不主动启动它。
                </Text>
              </Space>
            }
          />
        ) : null}

        <Space style={{ marginTop: 12 }} wrap>
          {engine.name === 'ollama' && engine.binaryPresent && !engine.running ? (
            <>
              <Button
                type="primary"
                icon={<PlayCircleOutlined />}
                disabled={stale}
                loading={acting === 'start:ollama'}
                onClick={() =>
                  modal.confirm({
                    title: '拉起 Ollama 引擎？',
                    content: startConfirmText(engine),
                    okText: '拉起',
                    cancelText: '取消',
                    onOk: () =>
                      runAction('start:ollama', () => startOllamaEngine(), 'Ollama 引擎已拉起'),
                  })
                }
              >
                拉起引擎
              </Button>
            </>
          ) : engine.name === 'ollama' ? null : (
            <Text style={{ color: C.textTertiary }}>
              由模型配置页统一托管运行状态。
            </Text>
          )}
        </Space>

        {/* 诊断：引擎文件路径/来源/探测次数原样取自后端快照（失败文案里不放这些内部信息） */}
        <Collapse
          ghost
          size="small"
          style={{ marginTop: 4 }}
          items={[
            {
              key: 'diag',
              label: <Text style={{ color: C.textTertiary }}>诊断信息</Text>,
              children: (
                <Space direction="vertical" size={2}>
                  <Text style={{ fontFamily: C.mono, color: C.textSecondary }}>
                    引擎文件：{engine.binaryPath || '（后端没有返回路径）'}
                  </Text>
                  <Text style={{ fontFamily: C.mono, color: C.textSecondary }}>
                    文件来源：{BINARY_SOURCE_LABELS[engine.binarySource] || BINARY_SOURCE_LABELS.unknown}
                  </Text>
                  <Text style={{ fontFamily: C.mono, color: C.textSecondary }}>
                    HTTP 探测次数：{engine.probeAttempts}
                  </Text>
                </Space>
              ),
            },
          ]}
        />
        </div>
      </Card>
    );
  }

  /** 下载进度用的二进制体积（GB 用「G」会和「预计显存」混淆，这里只在进度里用） */
  function formatDownloadBytes(bytes: number): string {
    const value = Number(bytes);
    if (!Number.isFinite(value) || value <= 0) return '0 MB';
    const mb = value / 1024 / 1024;
    return mb < 1024 ? `${mb.toFixed(0)} MB` : `${(mb / 1024).toFixed(2)} GB`;
  }

  /**
   * 一个下载位（单文件模型或某一分片）的状态化入口。
   *
   * 未开始 → 下载；下载中 → 进度 + 暂停/取消；暂停 → 继续/取消；
   * 完成 → 已下载；失败 → 重试。点下去必须立刻出现进度 ——
   * 「有反应」是这一页的硬要求，不能只发一个请求就完事（那就是用户说的「点了没反应」）。
   */
  function renderDownloadControl(key: string, url: string, label: string) {
    const ds = downloadStates[key];
    if (!ds || ds.status === 'idle') {
      return (
        <Space size={6} wrap>
          <Button
            size="small"
            type="primary"
            icon={<CloudDownloadOutlined />}
            onClick={() => {
              void startDownload(key, url);
            }}
          >
            {label}
          </Button>
          <Button
            size="small"
            type="link"
            onClick={() => {
              void handleOpenInBrowser(url, key);
            }}
          >
            用浏览器下载
          </Button>
        </Space>
      );
    }
    if (ds.status === 'downloading') {
      const speedText = ds.speed > 0 ? `${(ds.speed / 1024 / 1024).toFixed(1)} MB/s` : '连接中…';
      return (
        <Space size={8} wrap>
          <Progress percent={ds.progress} size="small" style={{ width: 150, margin: 0 }} />
          <Text style={{ fontSize: 12, color: C.textSecondary, fontFamily: C.mono }}>
            {formatDownloadBytes(ds.bytes)} / {ds.total > 0 ? formatDownloadBytes(ds.total) : '?'} · {speedText}
          </Text>
          <Button
            size="small"
            type="link"
            icon={<PauseCircleOutlined />}
            onClick={() => {
              void pauseDownload(key);
            }}
          >
            暂停
          </Button>
          <Button
            size="small"
            type="link"
            danger
            icon={<StopOutlined />}
            onClick={() => {
              void cancelDownload(key);
            }}
          >
            取消
          </Button>
        </Space>
      );
    }
    if (ds.status === 'paused') {
      return (
        <Space size={8} wrap>
          <Progress percent={ds.progress} size="small" status="exception" style={{ width: 150, margin: 0 }} />
          <Text style={{ fontSize: 12, color: C.textSecondary }}>已暂停 {ds.progress}%</Text>
          <Button
            size="small"
            type="link"
            icon={<PlayCircleOutlined />}
            onClick={() => {
              void resumeDownload(key, url);
            }}
          >
            继续
          </Button>
          <Button
            size="small"
            type="link"
            danger
            icon={<StopOutlined />}
            onClick={() => {
              void cancelDownload(key);
            }}
          >
            取消
          </Button>
        </Space>
      );
    }
    if (ds.status === 'success') {
      return <Tag color="success">已下载，点右上角「刷新本页」可看到它</Tag>;
    }
    // failed / cancelled
    return (
      <Space size={6} wrap>
        <Button
          size="small"
          danger
          icon={<ReloadOutlined />}
          onClick={() => {
            void startDownload(key, url);
          }}
        >
          重试
        </Button>
        <Button
          size="small"
          type="link"
          onClick={() => {
            void handleOpenInBrowser(url, key);
          }}
        >
          用浏览器下载
        </Button>
      </Space>
    );
  }

  function renderRecommendations(data: LocalEngineSnapshot) {
    const baseItems: RecommendedModel[] = Array.isArray(data.recommendations)
      ? data.recommendations
      : [];
    const seenRepos = new Set<string>();
    const rawItems: RecommendedModel[] = [];
    for (const item of [...baseItems, ...extraRecommendations]) {
      const key = (item.repoPath || item.name).toLowerCase();
      if (!key || seenRepos.has(key)) continue;
      seenRepos.add(key);
      rawItems.push(item);
    }
    const getModelZones = (m: RecommendedModel) =>
      m.useCases?.length
        ? m.useCases
        : m.zone && m.zoneLabel
          ? [{ key: m.zone, label: m.zoneLabel }]
          : [];
    const zoneOptions = Array.from(
      new Map(
        rawItems.flatMap((m) => getModelZones(m).map((u) => [u.key, u.label] as [string, string])),
      ).entries(),
    );
    const q = recommendQuery.trim().toLowerCase();
    const filteredItems = rawItems.filter((m) => {
      if (recommendZone !== 'all') {
        const keys = getModelZones(m).map((u) => u.key);
        if (!keys.includes(recommendZone)) return false;
      }
      if (recommendFitOnly && !m.fitsFreeVram) return false;
      if (q) {
        const haystack = [
          m.name,
          m.tag,
          m.description,
          m.zoneLabel,
          ...getModelZones(m).map((u) => u.label),
        ]
          .filter(Boolean)
          .join(' ')
          .toLowerCase();
        if (!haystack.includes(q)) return false;
      }
      return true;
    });
    const items =
      recommendSort === 'default'
        ? filteredItems
        : [...filteredItems].sort((a, b) => {
            switch (recommendSort) {
              case 'vram_asc':
                return a.vramEstimateGb - b.vramEstimateGb;
              case 'vram_desc':
                return b.vramEstimateGb - a.vramEstimateGb;
              case 'size_asc':
                return a.sizeGb - b.sizeGb;
              case 'size_desc':
                return b.sizeGb - a.sizeGb;
              default:
                return 0;
            }
          });
    const BATCH_SIZE = 4;
    const totalBatches = Math.max(1, Math.ceil(items.length / BATCH_SIZE));
    const safeBatch = recommendBatch % totalBatches;
    const visibleItems = items.slice(safeBatch * BATCH_SIZE, (safeBatch + 1) * BATCH_SIZE);
    const handleNextBatch = async () => {
      if (safeBatch + 1 < totalBatches) {
        setRecommendBatch(safeBatch + 1);
        return;
      }
      if (loadingMoreRecs) return;
      setLoadingMoreRecs(true);
      try {
        const fetched = await fetchMoreRecommendations({
          query: recommendQuery,
          zone: recommendZone,
          page: liveRecPage,
          limit: 8,
          fitOnly: recommendFitOnly,
          exclude: rawItems.map((m) => m.repoPath).filter(Boolean),
        });
        setLiveRecPage((p) => p + 1);
        const existingKeys = new Set(rawItems.map((m) => (m.repoPath || m.name).toLowerCase()));
        const added = fetched.filter((m) => {
          const k = (m.repoPath || m.name).toLowerCase();
          return k && !existingKeys.has(k);
        });
        if (added.length > 0) {
          setExtraRecommendations((prev) => [...prev, ...added]);
          setRecommendBatch(totalBatches);
        } else {
          setRecommendBatch(0);
          message.info('已拉取当前全部匹配模型，已回到第 1 批');
        }
      } catch {
        setRecommendBatch(0);
        message.warning('暂时无法连接模型库，已回到第 1 批');
      } finally {
        setLoadingMoreRecs(false);
      }
    };
    return (
      <div>
        <div style={{ fontSize: 12, color: C.textSecondary, marginBottom: 8 }}>
          完整清单：可按用途筛选、按显存或体积排序，「换一批」往后翻；一条都不满意就切到「全网检索」。
        </div>
        {rawItems.length > 0 && (
          <div
            style={{
              display: 'flex',
              flexWrap: 'wrap',
              gap: 10,
              alignItems: 'center',
              justifyContent: 'space-between',
              marginBottom: 12,
              paddingBottom: 10,
              borderBottom: '1px solid ' + C.borderSubtle,
            }}
          >
            <Space size={8} wrap>
              <Select
                size="small"
                value={recommendZone}
                onChange={(v) => {
                  setRecommendZone(v);
                  setRecommendBatch(0);
                }}
                style={{ minWidth: 120 }}
                options={[
                  { value: 'all', label: `全部用途 (${rawItems.length})` },
                  ...zoneOptions.map(([value, label]) => ({
                    value,
                    label: `${label} (${rawItems.filter((m) => getModelZones(m).some((u) => u.key === value)).length})`,
                  })),
                ]}
              />
              <Select
                size="small"
                value={recommendSort}
                onChange={(v) => {
                  setRecommendSort(v);
                  setRecommendBatch(0);
                }}
                style={{ minWidth: 160 }}
                options={[
                  { value: 'default', label: '排序：默认推荐' },
                  { value: 'vram_asc', label: '显存需求：从低到高' },
                  { value: 'vram_desc', label: '显存需求：从高到低' },
                  { value: 'size_asc', label: '文件体积：从小到大' },
                  { value: 'size_desc', label: '文件体积：从大到小' },
                ]}
              />
              <Space size={6}>
                <Switch
                  size="small"
                  checked={recommendFitOnly}
                  onChange={(checked) => {
                    setRecommendFitOnly(checked);
                    setRecommendBatch(0);
                  }}
                />
                <Text style={{ fontSize: 12, color: C.textSecondary }}>仅看当前显存可跑</Text>
              </Space>
            </Space>
            <Space size={8} wrap>
              <Input
                size="small"
                allowClear
                placeholder="筛选模型名/标签…"
                value={recommendQuery}
                onChange={(e) => {
                  setRecommendQuery(e.target.value);
                  setRecommendBatch(0);
                }}
                style={{ width: 180 }}
              />
              <Text style={{ fontSize: 12, color: C.textTertiary }}>
                共 {items.length}/{rawItems.length}
              </Text>
              {rawItems.length > 0 && (
                <Button
                  size="small"
                  icon={<ReloadOutlined />}
                  loading={loadingMoreRecs}
                  onClick={handleNextBatch}
                >
                  换一批
                </Button>
              )}
            </Space>
          </div>
        )}
        {visibleItems.length ? (
          <Space direction="vertical" size={10} style={{ width: '100%' }}>
            {visibleItems.map((model) => (
              <div
                key={model.zone + ':' + model.name}
                style={{
                  borderRadius: 12,
                  padding: '14px 16px',
                  background: C.surfaceElevated,
                }}
              >
                <Space size={8} wrap>
                  <Text strong style={{ color: C.textPrimary }}>
                    {model.name}
                  </Text>
                  <Tag>{model.zoneLabel}</Tag>
                  {model.tag ? <Tag>{model.tag}</Tag> : null}
                  <Text style={{ color: C.textSecondary }}>
                    体积 {formatGb(model.sizeGb)} · 预计显存 {formatGb(model.vramEstimateGb)}
                  </Text>
                  {model.fitsFreeVram ? null : (
                    <Tag>显存不足（需 {formatGb(model.vramEstimateGb)}，可用 {formatGb(data.vram.effectiveFreeVramGb)}）</Tag>
                  )}
                </Space>
                {model.description ? (
                  <Paragraph style={{ margin: '6px 0 0', color: C.textSecondary }}>
                    {model.description}
                  </Paragraph>
                ) : null}
                {/* 下载入口：分片模型逐片给入口（ModelScope 按 -0000N-of-0000M 发布，单文件 URL 必 404） */}
                {model.isSharded ? (
                  <div style={{ marginTop: 6 }}>
                    <Space size={8} wrap>
                      <Tag>分片下载（共 {model.shardCount} 片）</Tag>
                      <Text style={{ color: C.textSecondary }}>
                        这个量化版本在 ModelScope 是按 {model.shardCount} 片发布的，必须把{' '}
                        {model.shardCount} 片全部下载到同一目录，再用第 1 片（*00001-of-*）加载。
                      </Text>
                    </Space>
                    <Space direction="vertical" size={6} style={{ width: '100%', marginTop: 6 }}>
                      {model.files.map((file) => (
                        <Space key={file.filename} size={8} wrap>
                          <Text style={{ color: C.textPrimary, fontFamily: C.mono }}>{file.filename}</Text>
                          {renderDownloadControl(
                            file.filename,
                            file.downloadUrl,
                            `下载第 ${file.shardIndex ?? '?'} 片`,
                          )}
                        </Space>
                      ))}
                    </Space>
                  </div>
                ) : (
                  <div style={{ marginTop: 6 }}>
                    {model.downloadUrl ? (
                      renderDownloadControl(
                        model.files?.[0]?.filename || model.name,
                        model.downloadUrl,
                        '下载 GGUF',
                      )
                    ) : (
                      <Text style={{ color: C.textTertiary }}>这条推荐没有给出下载地址</Text>
                    )}
                  </div>
                )}
                {model.repoPath ? (
                  <Text style={{ display: 'block', marginTop: 4, color: C.textTertiary }}>
                    {model.repoPath}
                  </Text>
                ) : null}
              </div>
            ))}
          </Space>
        ) : (
          <Text style={{ color: C.textSecondary }}>
            这次没拿到推荐：可能是显存探测失败（没有可用显卡信息）。先修好显存读取再回来看这里。
          </Text>
        )}
      </div>
    );
  }
};

export default LocalEngine;
