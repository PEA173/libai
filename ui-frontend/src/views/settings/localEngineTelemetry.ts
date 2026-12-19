/**
 * 本地引擎遥测文案（T-026b）
 *
 * 把后端三个新字段（gpu_layers / flash_attn / last_benchmark）的展示口径集中成纯函数：
 * 文案与判据只有一份，组件只管摆放，测试直接打这些函数。
 *
 * 口径红线：
 * - gpu_layers 为 null 时如实说「由 Ollama 自行分派」，不显示空白也不显示 0；
 * - flash_attn = unsupported 不美化：显卡架构低于 SM7.0，这一项在本机就是不生效；
 * - 测速未运行时按钮 disabled 并在 tooltip 里说清「测速不会启动引擎」。
 */
import type {
  BenchmarkResult,
  BenchmarkRecord,
  BenchmarkOutcome,
  EngineInfo,
  FlashAttnState,
  GpuLayersInfo,
} from '../../api/localEngine';

/** 引擎层数不由本项目决定时的说明（ollama） */
export const GPU_LAYERS_DISPATCHED_TEXT = '由 Ollama 自行分派';

/** 「已卸载 N/M 层」+ 来源标注；null 时如实说明由引擎自行分派 */
export function gpuLayersText(gpu: GpuLayersInfo | null): { main: string; note: string } {
  if (!gpu) {
    return {
      main: GPU_LAYERS_DISPATCHED_TEXT,
      note: '层数由 Ollama 自己决定，本项目不参与分派，所以这里不给数字',
    };
  }
  if (gpu.total <= 0) {
    return { main: '层数未能读取', note: '后端这次没给出可用的总层数' };
  }
  /* 999/999 是后端「全部层」哨兵值，无显卡时直出就是假状态（B46） */
  if (gpu.offloaded >= 999 || gpu.total >= 999) {
    return { main: '未检测到可用显卡', note: '当前按 CPU 运行，层数不适用' };
  }
  return {
    main: '已卸载 ' + gpu.offloaded + '/' + gpu.total + ' 层',
    note: gpu.estimated ? '按显存估算' : '配置指定',
  };
}

/** Flash Attention 三态文案：on / off / unsupported（+ 旧后端 unknown） */
export const FLASH_ATTN_TEXT: Record<FlashAttnState, { label: string; note: string }> = {
  on: { label: '已开启', note: '本机这项确实生效' },
  off: { label: '未开启', note: '这一项由软件按显卡自动决定、没有手动开关；当前没启用多半是引擎启动参数关掉了它，重启引擎后仍未开启请看诊断信息' },
  unsupported: {
    label: '不支持',
    note: '这台机器的显卡不支持这一项加速，开启也不会生效',
  },
  unknown: { label: '未知（后端未提供此字段）', note: '后端版本较旧，重启后端后再看这一项' },
};

export function flashAttnText(state: FlashAttnState): { label: string; note: string } {
  return FLASH_ATTN_TEXT[state] ?? FLASH_ATTN_TEXT.unknown;
}

/**
 * 测速按钮的禁用原因；返回 null 表示可点。
 * 后端只测已在运行的引擎，不会为测速启动引擎 —— 所以未运行必须提前拦住。
 */
export function benchmarkDisabledReason(engine: EngineInfo): string | null {
  if (!engine.running) return '引擎未运行，测速不会启动引擎';
  return null;
}

/** 本轮实测成功的展示文案：实测 13.25 tok/s（24 tokens / 1.81s） */
export function formatBenchmarkSuccess(result: BenchmarkResult): string {
  const base =
    '实测 ' +
    result.tokensPerSecond.toFixed(2) +
    ' tok/s（' +
    result.tokens +
    ' tokens / ' +
    result.seconds.toFixed(2) +
    's）';
  return result.tokensEstimated ? base + ' · tokens 为估算值' : base;
}

/** 进页面时直接显示上次结果（后端 last_benchmark），没有就返回 null */
export function formatLastBenchmark(record: BenchmarkRecord | null): string | null {
  if (!record) return null;
  const at = record.at ? record.at.replace('T', ' ') : '';
  const parts = ['上次实测 ' + record.tokensPerSecond.toFixed(2) + ' tok/s'];
  if (record.model) parts.push('模型 ' + record.model);
  if (at) parts.push('时间 ' + at);
  return parts.join(' · ');
}

/** 测速失败的人话：未运行 / 超时 / 取消分开讲，不退化成一句「失败了」 */
export function benchmarkFailureText(outcome: Extract<BenchmarkOutcome, { ok: false }>): string {
  switch (outcome.kind) {
    case 'not_running':
      return '引擎未运行，所以没测成：测速不会替你把引擎启动起来。先让引擎跑起来（Ollama 可点卡片上的「拉起引擎」），再回来测。后端原话：' + outcome.message;
    case 'timeout':
      return '测速超时，已由后端取消：引擎可能还在加载模型，首 token 之前会一直很慢。等它把模型加载完再测一次。后端原话：' + outcome.message;
    case 'cancelled':
      return '已取消本次测速（引擎本身没有被中断，仍在正常运行）。';
    case 'unknown_engine':
      return '后端不认识这个引擎名，属于前后端版本不匹配：重启后端再试。后端原话：' + outcome.message;
    default:
      return '测速失败：' + outcome.message;
  }
}

/** 测速中已等待多久（秒），配合「后端 60 秒会自动取消」的提示 */
export function benchmarkWaitingText(seconds: number): string {
  const waited = Math.max(0, Math.round(seconds));
  return '测速中…已等待 ' + waited + ' 秒（后端最多 60 秒，超时会自动取消并说明原因）';
}

/** 每次测速最多等多久（与后端 60s 上限对齐，供 UI 说明用） */
export const BENCHMARK_SERVER_TIMEOUT_SECONDS = 60;

/* ===================== 测速 UI 状态（组件与测试共用） ===================== */

export type BenchmarkPhase = 'idle' | 'running' | 'success' | 'error';

export interface BenchmarkUiState {
  phase: BenchmarkPhase;
  /** 本轮成功时的展示文案 */
  successText: string;
  /** 本轮失败时的展示文案（人话） */
  errorText: string;
  /** 测速中已等待秒数 */
  elapsedSeconds: number;
}

export const IDLE_BENCHMARK: BenchmarkUiState = {
  phase: 'idle',
  successText: '',
  errorText: '',
  elapsedSeconds: 0,
};
