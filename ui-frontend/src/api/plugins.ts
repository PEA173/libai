/**
 * 插件管理 API 客户端。
 *
 * 后端：`backend/app/api/plugins.py`（/api/plugins/*）；axios baseURL 已含 /api，路径不再带前缀。
 * 字段命名：client.ts 拦截器自动做 snake_case ↔ camelCase 转换，这里一律写 camelCase。
 */
import client from './client';

/** 插件能力形态：MCP 服务器 / Agent Skill / 工具清单 / OpenAPI 文档 / 未声明能力的普通包 */
export type PluginKind = 'mcp' | 'skill' | 'tools' | 'openapi' | 'package';
export type PluginSourceType = 'npm' | 'github' | 'local' | 'remote';

/** 插件会执行的一条本机命令（后端从 manifest 的 mcp.command/args 原样给出） */
export interface PluginSpawnCommand {
  command: string;
  args?: string[];
}

/** 当前权限档是否允许在本机起进程（与 MCP 起进程门同一真源） */
export interface PluginSpawnPolicy {
  policy: string;
  allowed: boolean;
}

export interface PluginManifest {
  id: string;
  name: string;
  displayName?: string;
  version?: string;
  description?: string;
  author?: string;
  homepage?: string;
  kind: PluginKind;
  experimental?: boolean;
  tags?: string[];
  mcp?: Record<string, unknown>;
  skill?: Record<string, unknown>;
  tools?: Array<Record<string, unknown>>;
  /** 这个插件会在本机执行哪条命令（空数组 = 不起进程，例如纯技能插件） */
  spawnCommands?: PluginSpawnCommand[];
  /** 宿主原生插件（依赖别的 agent 宿主私有运行时）：本软件只能登记，无法执行 */
  hostNative?: boolean;
  hostNativeReasons?: string[];
  /** 微插件工作台标识（有 ⇒ 自带界面，按 slots 出现在对应位置） */
  microWorkbenchSlug?: string;
  slots?: string[];
  entry?: string;
  permissions?: string[];
}

export interface PluginRecord {
  id: string;
  name: string;
  displayName: string;
  version: string;
  description: string;
  kind: PluginKind;
  sourceType: PluginSourceType;
  sourceRef: string;
  installPath: string;
  manifest: PluginManifest;
  enabled: boolean;
  experimental: boolean;
  /** installed | active | error | disabled | registered(仅登记，无可接入能力) */
  status: string;
  lastError: string;
  capabilities: string[];
  /** 这个插件会在本机执行哪条命令（后端从 manifest 提取；空数组 = 不起进程） */
  spawnCommands?: PluginSpawnCommand[];
  /** 有命令但当前权限档不允许起进程 —— 界面据此说明「需要本地命令，当前不允许」 */
  spawnBlocked?: boolean;
  /** 已启用且有 Web 挂件（lib/index.js）——后端动态计算，不依赖 capabilities 旧记录 */
  hasWebWidget?: boolean;
  createdAt: number;
  updatedAt: number;
}

/** 内置插件配置项（软件自带子系统，只做「状态 + 配置入口」映射，不是第三方安装物） */
export interface BuiltinPlugin {
  id: string;
  name: string;
  icon: string;
  description: string;
  /** 空字符串=无配置入口（不可点） */
  route: string;
  experimental: boolean;
  configurable: boolean;
  /** 实验性项：去哪里开启（用于禁用开关的说明） */
  hint?: string;
}

export interface PluginStats {
  total: number;
  enabled: number;
  error: number;
  byKind: Record<string, number>;
}

export interface PluginListData {
  installed: PluginRecord[];
  builtins: BuiltinPlugin[];
  stats: PluginStats;
  /** 当前权限档是否允许在本机起进程（旧后端不返回时按允许处理） */
  spawnPolicy?: PluginSpawnPolicy;
}

/** 安装步骤详情（装到哪、跑了什么命令、输出是什么） */
export interface PluginInstallStep {
  /** local | git-clone | npm-install | remote | detect | register | activate */
  step: string;
  label: string;
  /** 已由后端隐藏凭据，可安全展示 */
  command?: string;
  ok: boolean;
  output?: string;
  target?: string;
}

export interface PluginActionResult {
  success: boolean;
  error?: string;
  /** no_capability=已登记但无可用能力（原生宿主插件，非失败） / activation_error=启用报错 */
  reason?: string;
  plugin?: PluginRecord;
  manifest?: PluginManifest;
  sourceType?: PluginSourceType;
  installPath?: string;
  reactivated?: boolean;
  activation?: PluginActionResult;
  /** 安装详情步骤（成功与失败都会返回） */
  steps?: PluginInstallStep[];
  /** 这个插件会在本机执行哪条命令（安装结果与启用结果都带） */
  spawnCommands?: PluginSpawnCommand[];
  spawnPolicy?: PluginSpawnPolicy;
  /** 该插件是否真的可用（宿主原生插件 / 受限权限档未启用时为 false） */
  usable?: boolean;
  advice?: string;
}

interface ApiEnvelope<T> {
  code: number;
  message: string;
  data: T;
}


export const pluginsApi = {
  /** 已安装插件 + 内置插件目录 + 统计 */
  list: () => client.get<any, ApiEnvelope<PluginListData>>('/plugins'),

  /** 单个插件详情 */
  get: (pluginId: string) =>
    client.get<any, ApiEnvelope<{ plugin: PluginRecord }>>(`/plugins/${encodeURIComponent(pluginId)}`),

  /** 安装前预览本地目录清单（不落库、不激活）；同时给出这个权限档允不允许起进程 */
  detect: (path: string) =>
    client.post<any, ApiEnvelope<{ manifest: PluginManifest; spawnPolicy?: PluginSpawnPolicy }>>(
      '/plugins/detect', { path },
    ),

  /** 安装插件；返回业务失败时 code!=0（HTTP 仍 200） */
  install: (params: {
    source: string;
    sourceType?: string;
    installSource?: string;
    enable?: boolean;
  }) => client.post<any, ApiEnvelope<PluginActionResult>>('/plugins/install', params),

  /** 生成插件骨架并立即安装（「造插件」）；kind: skill | mcp | tools | openapi */
  scaffold: (params: {
    name: string;
    kind?: string;
    description?: string;
    whenToUse?: string;
    enable?: boolean;
    overwrite?: boolean;
  }) => client.post<any, ApiEnvelope<PluginActionResult & { path?: string; files?: string[]; kind?: string; installation?: PluginActionResult }>>(
    '/plugins/scaffold', params,
  ),

  enable: (pluginId: string) =>
    client.post<any, ApiEnvelope<PluginActionResult>>(`/plugins/${encodeURIComponent(pluginId)}/enable`),

  /** 原生安装：把 npm 包装进本机插件目录（T-021C）。开关关闭后端返回 409。 */
  nativeStatus: (profile?: string) =>
    client.get<any, ApiEnvelope<NativePluginStatus>>(
      `/plugins/native/status${profile ? `?profile=${encodeURIComponent(profile)}` : ''}`,
    ),

  nativeInstall: (payload: { package: string; profile?: string; check_only?: boolean }) =>
    client.post<any, ApiEnvelope<NativePluginInstallResult>>('/plugins/native/install', payload),

  disable: (pluginId: string) =>
    client.post<any, ApiEnvelope<PluginActionResult>>(`/plugins/${encodeURIComponent(pluginId)}/disable`),

  /** 宿主原生插件 → 等效原生插件（可选项 ④）；data.strategy 区分三种结果 */
  translate: (pluginId: string) =>
    client.post<any, ApiEnvelope<PluginTranslateResult>>(
      `/plugins/${encodeURIComponent(pluginId)}/translate`,
    ),

  uninstall: (pluginId: string) =>
    client.delete<any, ApiEnvelope<{ success: boolean; id: string }>>(`/plugins/${encodeURIComponent(pluginId)}`),
};

/**
 * 宿主原生插件 → 等效原生插件的结果（可选项 ④）。
 * 三种策略都要能如实呈现：能力已覆盖 / 已生成等效技能 / 无法等效。
 */
export interface PluginTranslateResult {
  success: boolean;
  strategy?: 'native-covered' | 'translated' | 'unsupported';
  reason?: string;
  /** strategy=native-covered 时：本软件已有原生实现的位置 */
  native_features?: string[];
  /** strategy=translated 时：新建的等效插件 id */
  created_plugin_id?: string;
  profile?: { files_read?: string[]; bytes_read?: number; truncated?: boolean };
  error?: string;
  advice?: string;
}

/** 原生插件链路状态（GET /plugins/native/status，T-021C） */
export interface NativePluginStatus {
  enabled: boolean;
  switch: string;
  profile: string;
  /** 后端契约字段（界面不渲染，也不往界面回传它的值） */
  dsh_home: string;
  script: string;
  script_exists: boolean;
  exists: boolean;
  dependencies: string[];
  bundles: string[];
}

/** 原生安装结果（POST /plugins/native/install），evidence 三条必须同时为真才算成功 */
export interface NativePluginInstallResult {
  ok: boolean;
  code: number;
  profile?: string;
  package?: string;
  created_profile?: boolean;
  check_only?: boolean;
  evidence?: { dump_config: boolean; dependencies: boolean; bundles: boolean };
  error?: string | null;
  add_output_tail?: string[];
  exit_code?: number;
}

// --------------------------------------------------------------------------
// 「这个插件能不能用」—— 事实驱动的判定（T-044 / T-093）
//
// 只用后端已经给出的可核实字段，不读包内文件（禁止改后端），也不按插件名字猜：
//   ① 有没有服务端工具注册  ← 登记表里的 tool: / mcp: 能力项   ⇒ 本软件的助手能直接调用
//   ② 有没有客户端界面声明  ← hasWebWidget（后端探测 lib/index.js）、web: 能力、原生插件清单 ⇒ 界面装在本软件的窗口里
// 读不到的项一律 unknown（界面显示 —），**不猜成「没有」**。
// 它装在哪个清单里（依赖清单 / 加载清单）不参与判定 —— 那是内部实现，与「能不能用」无关。
// --------------------------------------------------------------------------

/** 单个判定事实的三态：确认有 / 确认没有 / 本页面读不到 */
export type FactState = 'yes' | 'no' | 'unknown';

/** 一个插件条目的判定依据（全部来自接口字段，可逐条核对） */
export interface PluginUsabilityFacts {
  /** 客户端界面声明（有 ⇒ 它自带界面，装好后在本软件的窗口里使用） */
  clientUi: FactState;
  /** 服务端工具注册（本软件的助手能不能调到） */
  serverTools: FactState;
  /** 清单是别的软件的原生插件格式（本软件不能直接跑，但有转换引擎） */
  hostNative: boolean;
  /** 登记的技能条数（capabilities 里的 skill: 前缀；批次 S / P0-2） */
  skillCount: number;
  /** 工作台微插件（自带界面，装完立即按槽位出现，不用重启） */
  microApp?: boolean;
}

/**
 * usable=可用（助手能调它）/ ui=自带界面 / convertible=需转换（先转成等效插件）/ unusable=当前没有可用能力。
 * 注意：unusable 只用于内部判定，页面不展示这类条目（见 filterDisplayableEntries）。
 */
export type PluginScope = 'usable' | 'ui' | 'convertible' | 'unusable';

export interface PluginUsability {
  scope: PluginScope;
  label: string;
  /** 一句话中性原因（只讲当前事实，不讲内部演进史） */
  reason: string;
  facts: PluginUsabilityFacts;
}

export interface PluginUsabilityEntry {
  key: string;
  /** 登记表记录；读不到包内声明的条目没有记录 */
  record: PluginRecord | null;
  packageName: string;
  usability: PluginUsability;
}

// --------------------------------------------------------------------------
// 「这个插件会执行哪条命令」—— 授权可见性（T-079）
//
// 命令行一律来自后端（manifest 里的 mcp.command/args），前端不猜、不拼：
// 没有命令就是空数组，界面不显示这一块。
// --------------------------------------------------------------------------

/** 把一条命令拼成可读命令行（直接上屏，不做术语解释） */
export function formatSpawnCommand(cmd: PluginSpawnCommand): string {
  const args = Array.isArray(cmd?.args) ? cmd.args.map((a) => String(a)) : [];
  return [cmd?.command || '', ...args].join(' ').trim();
}

/** 插件会执行的本机命令：记录字段优先，退回 manifest；都没有 = 空数组 */
export function pluginSpawnCommands(
  source?: { spawnCommands?: PluginSpawnCommand[]; manifest?: PluginManifest } | null,
): PluginSpawnCommand[] {
  const pick = (list?: PluginSpawnCommand[]) =>
    (Array.isArray(list) ? list : []).filter((c) => Boolean(c && c.command));
  const direct = pick(source?.spawnCommands);
  if (direct.length) return direct;
  return pick(source?.manifest?.spawnCommands);
}

/**
 * 有命令但当前权限档不允许起进程。
 * 后端给了 spawnBlocked 就以它为准；旧后端没有该字段时用列表接口的 spawnPolicy 判断。
 */
export function isSpawnBlocked(
  record: PluginRecord | null | undefined,
  spawnAllowed: boolean,
): boolean {
  if (!record || pluginSpawnCommands(record).length === 0) return false;
  if (typeof record.spawnBlocked === 'boolean') return record.spawnBlocked;
  return !spawnAllowed;
}

export const PLUGIN_SCOPE_LABEL: Record<PluginScope, string> = {
  usable: '可用',
  ui: '自带界面',
  convertible: '需转换',
  unusable: '不可用',
};

/**
 * 插件显示名：把历史安装留下的重复来源前缀收干净。
 *
 * 旧安装器按「来源 + owner + 仓库」拼目录名，遇到仓库本身就带 github 前缀时会叠成
 * `github-github-github-mcp-server`（真实案例：github/github-mcp-server）。目录名与登记
 * id 已经落盘，改名要动数据和已注册能力，所以只在**显示**这一层收成一个前缀；
 * 悬停里的「包名」仍是原样，排查时不会认错。
 */
export function prettifyPluginName(name: string): string {
  const raw = (name || '').trim();
  if (!raw) return raw;
  // 只收开头连续重复的同一来源前缀：github-github-github-x → github-x；
  // 正常名（github-mcp-server）只有一段前缀，不会被改。
  return raw.replace(/^(?:github-){2,}/i, 'github-');
}

/** 四类标签的语义色（antd Tag 预设名，不写死颜色值） */
export const PLUGIN_SCOPE_TAG: Record<PluginScope, string> = {
  usable: 'green',
  ui: 'blue',
  convertible: 'gold',
  unusable: 'default',
};

/** 收集判定依据；读不到的写 unknown，不做乐观假设 */
export function buildPluginFacts(record: PluginRecord | null): PluginUsabilityFacts {
  // 只拿到包名、没有登记记录 = 读不到包内声明，两项都标 unknown（不猜成「没有」）
  if (!record) return { clientUi: 'unknown', serverTools: 'unknown', hostNative: false, skillCount: 0 };

  const capabilities = Array.isArray(record.capabilities) ? record.capabilities : [];
  const hasWebCapability = capabilities.some((c) => typeof c === 'string' && c.startsWith('web:'));
  const hasToolCapability = capabilities.some(
    (c) => typeof c === 'string' && (c.startsWith('tool:') || c.startsWith('mcp:')),
  );
  // 批次 S / P0-2：GitHub 技能插件的 capabilities 全是 skill: 前缀（18 条）。
  // 技能是本软件能真实调用的 Agent 能力，不能当成「没有可用能力」过滤掉。
  const skillCount = capabilities.filter(
    (c) => typeof c === 'string' && c.startsWith('skill:'),
  ).length;
  const hostNative = Boolean(record.manifest?.hostNative);
  // 微插件：capabilities 带 micro_app: 前缀或清单声明了工作台标识，都是真界面
  const isMicroApp =
    capabilities.some((c) => typeof c === 'string' && c.startsWith('micro_app:')) ||
    Boolean((record.manifest as any)?.microWorkbenchSlug || (record.manifest as any)?.micro_workbench_slug);

  return {
    clientUi: record.hasWebWidget || hasWebCapability || hostNative || isMicroApp ? 'yes' : 'no',
    serverTools: hasToolCapability ? 'yes' : 'no',
    hostNative,
    skillCount,
    microApp: isMicroApp,
  };
}

/**
 * 判定只看两件事实，先判「能不能被本软件调用」，再判「有没有界面」，其余不展示：
 *
 *   serverTools == yes -> usable       可用（本软件的助手能直接调用它的工具）
 *   hostNative         -> convertible  需转换（别的软件的原生插件，本软件不能直接跑）
 *   clientUi   == yes  -> ui           自带界面（装好后在本软件的窗口里使用，重启生效）
 *   其余               -> unusable     当前没有可用能力（页面不展示）
 */
export function resolvePluginUsability(facts: PluginUsabilityFacts): PluginUsability {
  const label = (scope: PluginScope) => PLUGIN_SCOPE_LABEL[scope];

  if (facts.serverTools === 'yes') {
    return {
      scope: 'usable',
      label: label('usable'),
      reason: facts.clientUi === 'yes'
        ? '已安装；助手可以直接调用它的工具，它也带有自己的界面。'
        : '已安装；助手可以直接调用它的工具。',
      facts,
    };
  }
  // 批次 S / P0-2：纯技能插件（capabilities 全是 skill:）必须可见，
  // 否则「已安装、active、18 个技能」的插件在插件管理里凭空消失。
  // 说清真实形态：这是 Agent 技能，到技能库查看与启用，不谎称「助手已能直接调用」。
  if (facts.skillCount > 0) {
    return {
      scope: 'usable',
      label: label('usable'),
      reason: `已安装；包含 ${facts.skillCount} 项 Agent 技能，可到技能库查看与使用。`,
      facts,
    };
  }
  if (facts.hostNative) {
    return {
      scope: 'convertible',
      label: label('convertible'),
      reason: '它是为别的软件写的插件，本软件不能直接运行 —— 可以转换成等效插件后再用。',
      facts,
    };
  }
  if (facts.clientUi === 'yes') {
    return {
      scope: 'ui',
      label: label('ui'),
      reason: facts.microApp
        ? '已安装；微插件界面已按安装位置出现（导航/编辑器/孵化/命令面板），立即生效。'
        : '已安装；它带有自己的界面，重启后生效。',
      facts,
    };
  }
  // 页面不展示这一档，reason 只留中性事实，供接口调用方排查用
  return {
    scope: 'unusable',
    label: label('unusable'),
    reason: '没有可被本软件调用的工具，也没有界面声明。',
    facts,
  };
}

/**
 * 页面只展示「能用的」条目：可用 / 自带界面 / 需转换。
 * 例外：声明了本机命令的插件即使在受限权限档下没启用，也必须上屏并说清原因 ——
 * 用户装了它、它就摆在那里，藏起来等于让用户以为「装好了、在跑」。
 */
export function filterDisplayableEntries(entries: PluginUsabilityEntry[]): PluginUsabilityEntry[] {
  return (Array.isArray(entries) ? entries : []).filter(
    (e) => e.usability.scope !== 'unusable' || pluginSpawnCommands(e.record).length > 0,
  );
}

/**
 * 合成「每个插件一行」的清单：只来自插件登记表。
 * 只有包名、读不到包内声明的包不上屏 —— 说不出它能提供什么，就不摆出来。
 */
export function buildPluginEntries(
  records: PluginRecord[],
  /** 当前权限档是否允许在本机起进程（未传 = 按允许处理） */
  spawnAllowed = true,
): PluginUsabilityEntry[] {
  return (Array.isArray(records) ? records : []).map((record) => {
    const packageName = record.name || record.sourceRef || record.id;
    const usability = resolvePluginUsability(buildPluginFacts(record));
    // 声明了本机命令的插件：原因换成「它会执行命令 / 当前不允许执行」
    if (pluginSpawnCommands(record).length > 0) {
      usability.reason = isSpawnBlocked(record, spawnAllowed)
        ? '需要在本机运行命令 —— 当前权限档不允许，所以它没有运行。'
        : '会在本机执行下面这条命令来提供能力。';
    }
    return { key: record.id, record, packageName, usability };
  });
}

/** 安装源预设（「安装源」下拉） */
export const NPM_REGISTRY_PRESETS = [
  { key: 'npm', label: 'npm 官方', value: 'https://registry.npmjs.org', hint: 'registry.npmjs.org' },
  { key: 'mirror', label: '中国大陆镜像源', value: 'https://registry.npmmirror.com', hint: 'registry.npmmirror.com' },
  { key: 'custom', label: '自定义地址', value: '', hint: 'https://npm.example.com/' },
] as const;

export default pluginsApi;

// --------------------------------------------------------------------------
// 内置 GitHub 连接器插件（安装 = 启用 + 连接账号；令牌只进后端加密存储）
// --------------------------------------------------------------------------

/**
 * 一键创建令牌：GitHub 官方支持 URL 预填 Fine-grained PAT 表单
 * （name/description/expires_in/权限 read|write），用户只需在页面选仓库→生成→复制。
 * 权限与插件实际用途对齐：Contents/Issues/Pull requests 读写 + Metadata 只读。
 */
export const GITHUB_TOKEN_CREATE_URL = (() => {
  const q = new URLSearchParams({
    name: 'Libai-GitHub',
    description: '梨白 GitHub 插件：查仓库/Issues/PR 与同步稿件',
    expires_in: '90',
    contents: 'write',
    issues: 'write',
    pull_requests: 'write',
    metadata: 'read',
  });
  return `https://github.com/settings/personal-access-tokens/new?${q.toString()}`;
})();

export interface GitHubBinding {
  novelId: string;
  novelTitle: string;
  repo: string;
  branch: string;
  pathPrefix: string;
  boundAt: number;
  lastSyncAt: number;
  lastSyncDetail: string;
}

export interface GitHubRecentCall {
  ts: number;
  tool: string;
  repo: string;
  ok: boolean;
  detail: string;
}

export interface GitHubPluginStatus {
  installed: boolean;
  connected: boolean;
  account: { login?: string; name?: string; avatarUrl?: string; htmlUrl?: string };
  /** oauth | pat | gh | '' */
  authMethod: string;
  scopes: string[];
  connectedAt: number;
  oauthConfigured: boolean;
  gh: { available: boolean; loggedIn: boolean; account: string };
  rateLimit: { limit?: string; remaining?: string; resetAt?: string };
  recentCalls: GitHubRecentCall[];
  bindings: GitHubBinding[];
}

/** 后端返回 snake_case（无全局转换拦截器），在此归一为 camelCase；请求同理转回 snake */
function normalizeGitHubStatus(raw: any): GitHubPluginStatus {
  const d = raw || {};
  return {
    installed: Boolean(d.installed),
    connected: Boolean(d.connected),
    account: {
      login: d.account?.login || '', name: d.account?.name || '',
      avatarUrl: d.account?.avatar_url || d.account?.avatarUrl || '',
      htmlUrl: d.account?.html_url || d.account?.htmlUrl || '',
    },
    authMethod: d.auth_method || d.authMethod || '',
    scopes: Array.isArray(d.scopes) ? d.scopes : [],
    connectedAt: d.connected_at || d.connectedAt || 0,
    oauthConfigured: Boolean(d.oauth_configured ?? d.oauthConfigured),
    gh: {
      available: Boolean(d.gh?.available),
      loggedIn: Boolean(d.gh?.logged_in ?? d.gh?.loggedIn),
      account: d.gh?.account || '',
    },
    rateLimit: {
      limit: d.rate_limit?.limit || '', remaining: d.rate_limit?.remaining || '',
      resetAt: d.rate_limit?.reset_at || '',
    },
    recentCalls: (Array.isArray(d.recent_calls) ? d.recent_calls : []).map((c: any) => ({
      ts: c.ts || 0, tool: c.tool || '', repo: c.repo || '', ok: Boolean(c.ok), detail: c.detail || '',
    })),
    bindings: (Array.isArray(d.bindings) ? d.bindings : []).map((b: any) => ({
      novelId: b.novel_id || b.novelId || '', novelTitle: b.novel_title || b.novelTitle || '',
      repo: b.repo || '', branch: b.branch || '', pathPrefix: b.path_prefix || b.pathPrefix || '',
      boundAt: b.bound_at || 0, lastSyncAt: b.last_sync_at || 0,
      lastSyncDetail: b.last_sync_detail || '',
    })),
  };
}

const ghStatusCall = (p: Promise<any>) =>
  p.then((res: any) => ({ ...res, data: normalizeGitHubStatus(res?.data) }));

export const githubPluginApi = {
  status: () => ghStatusCall(client.get('/plugins/github/status')),
  install: () => ghStatusCall(client.post('/plugins/github/install')),
  uninstall: () => ghStatusCall(client.post('/plugins/github/uninstall')),
  disconnect: () => ghStatusCall(client.post('/plugins/github/disconnect')),
  connectPat: (token: string) => ghStatusCall(client.post('/plugins/github/connect/pat', { token })),
  connectGh: () => ghStatusCall(client.post('/plugins/github/connect/gh')),
  oauthConfig: (clientId: string) =>
    client.post<any, ApiEnvelope<{ oauthConfigured: boolean }>>('/plugins/github/oauth/config', { client_id: clientId })
      .then((res: any) => ({ ...res, data: { oauthConfigured: Boolean(res?.data?.oauth_configured) } })),
  deviceStart: () =>
    client.post('/plugins/github/oauth/device/start')
      .then((res: any) => ({
        ...res,
        data: {
          userCode: res?.data?.user_code || '', verificationUri: res?.data?.verification_uri || '',
          expiresIn: res?.data?.expires_in || 900, interval: res?.data?.interval || 5,
        },
      })),
  devicePoll: () =>
    client.post('/plugins/github/oauth/device/poll')
      .then((res: any) => ({
        ...res,
        data: {
          pending: Boolean(res?.data?.pending), interval: res?.data?.interval,
          status: res?.data?.status ? normalizeGitHubStatus(res.data.status) : undefined,
        },
      })),
  novels: () => client.get<any, ApiEnvelope<Array<{ id: string; title: string }>>>('/plugins/github/novels'),
  bind: (params: { novelId: string; repo: string; branch?: string; pathPrefix?: string }) =>
    client.post('/plugins/github/bindings', {
      novel_id: params.novelId, repo: params.repo,
      branch: params.branch || '', path_prefix: params.pathPrefix || '',
    }),
  unbind: (novelId: string) =>
    client.delete<any, ApiEnvelope<{ removed: boolean }>>(`/plugins/github/bindings/${encodeURIComponent(novelId)}`),
  sync: (novelId: string) =>
    client.post(`/plugins/github/bindings/${encodeURIComponent(novelId)}/sync`)
      .then((res: any) => ({
        ...res,
        data: {
          success: Boolean(res?.data?.success), repo: res?.data?.repo,
          fileCount: res?.data?.file_count, error: res?.data?.error,
        },
      })),
};
