/**
 * 功能漏修复批2：此前无前端消费的状态端点，只读展示的纯格式化层。
 *
 * 六项探针（健康诊断页 StatusProbesCard 消费）：
 * - 扫榜反封状态   GET /ranking/anti-ban-status
 * - 番茄字体映射   GET /ranking/font-health（后端要联网抓样本，慢，手动触发）
 * - 模型目录状态   GET /ai/models/catalog-status
 * - GPU 加速库     GET /ollama/gpu-runtime/status
 * - 联网渠道体检   GET /ai/agent-reach/status
 * - 技能库体检     GET /ai-caps/skills/health
 *
 * 纪律：只展示计数/状态，不展示本机路径（gpu runtime_dir、agent-reach
 * vendor_dir 一律不透传到界面）；拿不到/形状不对一律明示失败，不冒充正常。
 */

export type ProbeTone = 'ok' | 'warning' | 'error' | 'unknown';

export interface ProbeSummary {
  tone: ProbeTone;
  headline: string;
  detail: string;
}

export interface ProbeDef {
  id: string;
  title: string;
  /** client baseURL 已是 /api，这里写相对路径 */
  path: string;
  /** true=打开页面自动查；false=手动点（慢探针不拖健康页） */
  auto: boolean;
  timeoutMs: number;
  format: (payload: unknown) => ProbeSummary;
}

function asRecord(v: unknown): Record<string, any> | null {
  return v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, any>) : null;
}

function num(v: unknown): number | null {
  const n = typeof v === 'number' ? v : Number(v);
  return Number.isFinite(n) ? n : null;
}

export function formatAntiBan(payload: unknown): ProbeSummary {
  const d = asRecord(payload);
  if (!d || d.success !== true) return { tone: 'error', headline: '状态读取失败', detail: '反封状态接口未返回有效结果，扫榜被限流时这里也看不到原因，请稍后重试。' };
  const breakers = asRecord(d.circuitBreakers) ?? {};
  const names = Object.keys(breakers);
  const count = num(d.activeBreakersCount) ?? names.length;
  const mode = typeof d.protectionMode === 'string' && d.protectionMode ? d.protectionMode : '本地防刷保护';
  const checked = typeof d.checkedAt === 'string' && d.checkedAt ? ` · 检查于 ${d.checkedAt}` : '';
  if (count > 0) {
    const detail = names
      .map((name) => {
        const remain = num(breakers[name]?.remainingSeconds);
        return remain != null && remain > 0 ? `${name} 还需等约 ${Math.ceil(remain / 60)} 分钟` : name;
      })
      .join('；');
    return { tone: 'warning', headline: `${count} 个平台正在防刷熔断`, detail: `${detail}。熔断期间扫榜会失败或走旧数据，属主动保护。${checked}` };
  }
  return { tone: 'ok', headline: '无平台熔断', detail: `${mode}${d.proxyTunnelActive ? '（代理隧道已配置）' : ''}${checked}` };
}

export function formatFontHealth(payload: unknown): ProbeSummary {
  const d = asRecord(payload);
  if (!d || typeof d.isHealthy !== 'boolean') return { tone: 'error', headline: '状态读取失败', detail: '字体映射检查未返回有效结果，番茄榜单若出现乱码先重试本项。' };
  if (d.sampleEmpty || d.mappingHealth == null) {
    return { tone: 'unknown', headline: '暂无样本，无法评估', detail: '这次没抓到可对照的番茄页面样本，映射覆盖率不可评估，不代表正常也不代表损坏。' };
  }
  const health = num(d.mappingHealth);
  const pct = health != null ? `${Math.round(health * 100)}%` : '未知';
  const unmapped = num(d.unmappedPua) ?? 0;
  const changed = d.fontChanged ? '检测到字体已变更，映射可能需要重建。' : '';
  if (!d.isHealthy || unmapped > 0) {
    return { tone: 'warning', headline: `映射覆盖率 ${pct}，${unmapped} 个字符未映射`, detail: `${changed}未映射字符在榜单里会显示为乱码或缺字。` };
  }
  return { tone: 'ok', headline: `映射覆盖率 ${pct}`, detail: changed || '番茄字体映射完整，榜单文字可正常还原。' };
}

export function formatCatalogStatus(payload: unknown): ProbeSummary {
  const d = asRecord(payload);
  const data = d ? asRecord(d.data) : null;
  if (!d || d.code !== 0 || !data) {
    return { tone: 'error', headline: '状态读取失败', detail: '模型目录状态接口未返回有效结果，拉取模型列表时目录新鲜度未知。' };
  }
  const providers = num(data.provider_count);
  const models = num(data.model_count);
  const counts = providers != null && models != null ? `${providers} 家供应商 · ${models} 个模型` : '目录规模未知';
  const hint = typeof data.hint === 'string' && data.hint ? data.hint : '';
  if (data.stale) {
    return { tone: 'warning', headline: '内置模型目录可能过期', detail: `${counts}。${hint || '新模型可能还没进目录，可手动填写模型名。'}` };
  }
  if (!data.verified) {
    return { tone: 'unknown', headline: '目录未完成校验', detail: `${counts}。${hint || '本次没能确认目录与当前版本对齐。'}` };
  }
  return { tone: 'ok', headline: '模型目录与当前版本对齐', detail: counts };
}

const GPU_STATE_LABEL: Record<string, string> = {
  idle: '未开始补齐',
  checking: '正在检查',
  downloading_vulkan: '正在下载 Vulkan 加速库',
  vulkan_ready: 'Vulkan 加速库已就绪',
  downloading_cuda: '正在下载 CUDA 加速库',
  cuda_ready: 'CUDA 加速库已就绪',
  skipped: '已跳过补齐',
  error: '补齐失败',
};

export function formatGpuRuntime(payload: unknown): ProbeSummary {
  const d = asRecord(payload);
  const data = d ? asRecord(d.data) : null;
  if (!d || d.code !== 0 || !data || typeof data.state !== 'string') {
    return { tone: 'error', headline: '状态读取失败', detail: 'GPU 加速库状态接口未返回有效结果，本地模型是否在用 GPU 加速未知。' };
  }
  const tiers = Array.isArray(data.installed_tiers) ? data.installed_tiers.filter((t) => typeof t === 'string') : [];
  const tierText = tiers.length ? `已安装：${tiers.join('、')}` : '尚未安装任何加速层级';
  const message = typeof data.message === 'string' && data.message ? data.message : '';
  const percent = num(data.percent);
  const progress = percent != null && percent > 0 && percent < 100 ? `（${Math.round(percent)}%）` : '';
  const headline = `${GPU_STATE_LABEL[data.state] ?? '状态未知'}${progress}`;
  if (data.state === 'error') return { tone: 'error', headline, detail: `${message || '加速库补齐失败。'}${tierText}。可在本地引擎设置里重试。` };
  if (data.state === 'cuda_ready' || data.state === 'vulkan_ready') return { tone: 'ok', headline, detail: tierText };
  if (data.state === 'skipped' || data.state === 'idle') return { tone: 'unknown', headline, detail: `${message ? `${message}。` : ''}${tierText}。` };
  return { tone: 'warning', headline, detail: `${message ? `${message}。` : ''}${tierText}。` };
}

export function formatAgentReach(payload: unknown): ProbeSummary {
  const d = asRecord(payload);
  if (!d || d.success !== true || !Array.isArray(d.channels)) {
    return { tone: 'error', headline: '状态读取失败', detail: '联网渠道体检未返回有效结果，各渠道当前是否可用未知。' };
  }
  const channels = d.channels as Array<Record<string, any>>;
  if (channels.length === 0) {
    return { tone: 'unknown', headline: '未返回任何渠道', detail: '渠道体检没有给出结果（组件可能未就绪），不代表渠道正常。' };
  }
  const ok = channels.filter((c) => c.status === 'ok').length;
  const warn = channels.filter((c) => c.status === 'warn').length;
  const bad = channels.length - ok - warn;
  const badNames = channels
    .filter((c) => c.status !== 'ok' && c.status !== 'warn')
    .map((c) => String(c.name || '未知渠道'))
    .slice(0, 6)
    .join('、');
  const counts = `共 ${channels.length} 个渠道：可用 ${ok}${warn ? ` · 降级 ${warn}` : ''}${bad ? ` · 不可用 ${bad}` : ''}`;
  if (bad > 0) return { tone: 'warning', headline: counts, detail: `不可用：${badNames}。用到这些渠道的联网能力会失败或降级。` };
  if (warn > 0) return { tone: 'warning', headline: counts, detail: '部分渠道处于降级状态，结果可能不完整。' };
  return { tone: 'ok', headline: counts, detail: '联网渠道全部可用。' };
}

export function formatSkillsHealth(payload: unknown): ProbeSummary {
  const d = asRecord(payload);
  if (!d || num(d.total) == null || !Array.isArray(d.issues) || !Array.isArray(d.trigger_overlaps)) {
    return { tone: 'error', headline: '状态读取失败', detail: '技能库体检未返回有效结果，技能元数据是否完整未知。' };
  }
  const total = num(d.total) ?? 0;
  const issues = (d.issues as unknown[]).length;
  const overlaps = (d.trigger_overlaps as unknown[]).length;
  const author = Array.isArray(d.author) ? d.author.length : null;
  const internal = Array.isArray(d.internal) ? d.internal.length : null;
  const counts = author != null && internal != null ? `共 ${total} 个技能（作者技能 ${author} · 内部技能 ${internal}）` : `共 ${total} 个技能`;
  if (issues > 0 || overlaps > 0) {
    const parts = [issues ? `${issues} 处元数据待补` : '', overlaps ? `${overlaps} 个触发词被多个技能共用` : ''].filter(Boolean).join('，');
    return { tone: 'warning', headline: counts, detail: `${parts}。触发词共用可能让技能误触发，元数据缺失会影响按需加载。` };
  }
  return { tone: 'ok', headline: counts, detail: '技能元数据完整，无触发词重叠。' };
}

export const STATUS_PROBES: ProbeDef[] = [
  { id: 'anti-ban', title: '扫榜反封状态', path: '/ranking/anti-ban-status', auto: true, timeoutMs: 15000, format: formatAntiBan },
  { id: 'font-health', title: '番茄字体映射', path: '/ranking/font-health', auto: false, timeoutMs: 45000, format: formatFontHealth },
  { id: 'catalog', title: '模型目录状态', path: '/ai/models/catalog-status', auto: true, timeoutMs: 15000, format: formatCatalogStatus },
  { id: 'gpu-runtime', title: 'GPU 加速库', path: '/ollama/gpu-runtime/status', auto: true, timeoutMs: 15000, format: formatGpuRuntime },
  { id: 'agent-reach', title: '联网渠道体检', path: '/ai/agent-reach/status', auto: true, timeoutMs: 30000, format: formatAgentReach },
  { id: 'skills-health', title: '技能库体检', path: '/ai-caps/skills/health', auto: true, timeoutMs: 30000, format: formatSkillsHealth },
];
