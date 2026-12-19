import client from './client';

/** 后端技能数据结构 */
export interface BackendSkill {
  id: string;
  name: string;
  description: string;
  when_to_use: string;
  /** builtin=产品自带（不能删，只能停用）/ curator=我的（可删）/ gepa=自动学习 */
  type: 'builtin' | 'curator' | 'gepa';
  /** 来源归一：builtin / mine / learned（面板标签只认它） */
  origin?: 'builtin' | 'mine' | 'learned';
  source: string;
  active: boolean;
  /** 内置技能是否已存了「我的覆盖版」 */
  modified?: boolean;
  modified_at?: string;
  modified_by?: string;
  /** 能不能彻底删除（内置一律 false） */
  deletable?: boolean;
  editable?: boolean;
  /** 有覆盖层才能「恢复默认」 */
  restorable?: boolean;
  archived?: boolean;
  slug?: string;
  display_name?: string;
  keywords?: string[];
  /** P0-1 分层：product=面向作者的创作技能 / system=底层系统规则（只读保护） */
  tier?: 'product' | 'system';
  /** 业务分组标签（封面创作 / 扫榜与市场 / 拆书与熔书等） */
  category?: string;
  agent_visible?: boolean;
  /** 对话可用：已进 DSH 目录白名单，启停即时改变对话里能加载的技能集；
   *  false = 内部流水线技能（后端按名直读，启停不影响运行） */
  dialogue_available?: boolean;
  confidence?: number;
  success_rate?: number;
  usage_count?: number;
  path?: string;
}

/** 技能存储目录信息（固定为软件根目录 skills/） */
export interface SkillStorageInfo {
  root: string;
  exists: boolean;
  writable: boolean;
  env_override: boolean;
  stats: {
    builtin: number;
    custom: number;
    learned: number;
    total_bytes: number;
    product_bytes?: number;
    system_bytes?: number;
  };
  layout: Array<{ pattern: string; desc: string; count: number }>;
}

/** 技能详情（内置 / 我的 / 自动学习同一套结构） */
export interface BuiltinSkillDetail {
  id: string;
  /** builtin=产品自带 / mine=我的 / learned=自动学习（只读） */
  kind?: 'builtin' | 'mine' | 'learned';
  meta: Record<string, any>;
  /** 当前生效正文（内置技能：有覆盖层就是覆盖版） */
  content: string;
  /** 出厂原版正文（内置技能原文件，从不被改写） */
  original_content?: string;
  path: string;
  original_path?: string;
  original_sha256?: string;
  /** P0-1 分层：product / system */
  tier?: 'product' | 'system';
  category?: string;
  /** P0-3：含结构化 JSON 输出契约时的必填字段名清单 */
  contract_fields?: string[];
  editable: boolean;
  edits: number;
  has_default: boolean;
  /** 是否已存覆盖版 */
  modified?: boolean;
  override?: Record<string, any>;
  archived?: boolean;
  can_delete?: boolean;
  can_disable?: boolean;
  can_restore?: boolean;
}

/** 已停用（归档）的技能：带正文与台账，可一键恢复 */
export interface ArchivedSkill {
  id: string;
  name: string;
  display_name: string;
  description: string;
  archived_at: string;
  actor: string;
  reason: string;
  sha256: string;
  content: string;
  path: string;
  modified: boolean;
}

/** 技能使用地图条目：功能 → 技能 */
export interface SkillUsageEntry {
  key: string;
  page: string;
  path: string;
  skills: Array<{ id: string; display_name: string }>;
}

/** 提示词面板条目（扫榜/排行榜分析/拆书解构） */
export interface SkillPromptPanelItem {
  key: string;
  skill_id: string;
  title: string;
  desc: string;
  content: string;
  default_content: string;
  modified: boolean;
  edits: number;
  path: string;
  exists: boolean;
  display_name: string;
  source: string;
  agent_visible: boolean;
  size: number;
  last_edit_at: string;
}

/** 内置技能修改记录 */
export interface BuiltinSkillEdit {
  id: number;
  action: string;
  actor: string;
  created_at: string;
  diff: string;
  before_len: number;
  after_len: number;
}

/** 技能版本条目（版本层：effective_version + 历史） */
export interface SkillVersionItem {
  version: number;
  content_len: number;
  content_hash: string;
  summary: string;
  author: string;
  origin: 'builtin' | 'derived' | 'restore' | 'rollback' | string;
  origin_label: string;
  derived_from: string;
  created_at: string;
  is_effective: boolean;
}

/** 技能版本历史 + 当前生效版本 */
export interface SkillVersionList {
  skill_id: string;
  effective_version: number;
  source: 'builtin' | 'user_copy' | string;
  derived_from: string;
  items: SkillVersionItem[];
}

/** 逐行 diff 的一行（header/hunk/add/remove/context） */
export interface SkillVersionDiffLine {
  type: 'header' | 'hunk' | 'add' | 'remove' | 'context';
  text: string;
}

/** 两版逐行 diff（统一格式 + 分类行） */
export interface SkillVersionDiff {
  skill_id: string;
  base_version: number;
  target_version: number;
  base_content_hash: string;
  target_content_hash: string;
  diff: string;
  lines: SkillVersionDiffLine[];
  added: number;
  removed: number;
}

/** 回滚结果 */
export interface SkillRollbackResult {
  changed: boolean;
  target_version: number;
  from_version: number;
  effective_version: number;
  version: number;
  content_len: number;
}

/** 创建/更新技能参数 */
export interface SaveSkillParams {
  name: string;
  description?: string;
  when_to_use?: string;
  prompt: string;
  source?: string;
}

export const skillApi = {
  /** 获取所有技能列表（内置 skills/ + skill_curator + GEPA） */
  list: () =>
    client.get<any, {
      code: number;
      message?: string;
      data: {
        skills: BackendSkill[];
        total: number;
        skills_root?: string;
        full_permission?: boolean;
        stats?: Record<string, number>;
        archived?: ArchivedSkill[];
      };
    }>('/skills/list'),

  /** 技能使用地图：功能 → 该功能消费的技能 */
  usage: () =>
    client.get<any, { code: number; message?: string; data: { usage: SkillUsageEntry[] } }>('/skills/usage'),

  /** 技能存储目录（软件根目录 skills/） */
  storage: () =>
    client.get<any, { code: number; message?: string; data: SkillStorageInfo }>('/skills/storage'),

  /** 在文件管理器中打开技能目录 */
  openStorage: () =>
    client.post<any, { code: number; message?: string; data?: { root: string } }>('/skills/storage/open'),

  /** 重新扫描技能目录（清缓存并重统计） */
  rescanStorage: () =>
    client.post<any, { code: number; message?: string; data: { root: string; stats: SkillStorageInfo['stats'] } }>('/skills/storage/rescan'),

  /** 扫榜/排行榜分析/拆书解构 三提示词面板 */
  promptPanel: () =>
    client.get<any, { code: number; message?: string; data: { items: SkillPromptPanelItem[]; full_permission: boolean; skills_root: string } }>('/skills/prompt-panel'),

  /** 技能详情（内置 / 我的 / 自动学习都能查，正文取当前生效那一份） */
  builtinDetail: (skillId: string) =>
    client.get<any, { code: number; data: BuiltinSkillDetail; message?: string }>(`/skills/builtin/${skillId}`),

  /** 停用一个内置技能（可恢复；内置技能不能删除，只能停用） */
  disableBuiltin: (skillId: string, actor = 'settings_user') =>
    client.post<any, { code: number; message?: string; data?: Record<string, any> }>(
      `/skills/builtin/${skillId}/disable`, { actor },
    ),

  /** 恢复一个停用的内置技能 */
  enableBuiltin: (skillId: string, actor = 'settings_user') =>
    client.post<any, { code: number; message?: string; data?: Record<string, any> }>(
      `/skills/builtin/${skillId}/enable`, { actor },
    ),

  /** 已停用的内置技能列表（「已停用」区） */
  archived: () =>
    client.get<any, { code: number; message?: string; data: { items: ArchivedSkill[]; total: number } }>('/skills/archived'),

  /** 内置技能修改记录 */
  builtinHistory: (skillId: string) =>
    client.get<any, { code: number; message?: string; data: { items: BuiltinSkillEdit[] } }>(`/skills/builtin/${skillId}/history`),

  /** 保存内置技能正文（需完全权限） */
  saveBuiltin: (skillId: string, content: string, actor = 'settings_user') =>
    client.put<any, { code: number; message?: string; data?: { changed: boolean } }>(`/skills/builtin/${skillId}`, { content, actor }),

  /** 恢复内置技能默认（回到默认快照） */
  restoreBuiltin: (skillId: string) =>
    client.post<any, { code: number; message?: string }>(`/skills/builtin/${skillId}/restore`),

  /** 把当前正文设为默认快照 */
  setBuiltinDefault: (skillId: string) =>
    client.post<any, { code: number; message?: string }>(`/skills/builtin/${skillId}/set-default`),

  /** 把某条修改记录的版本应用为当前正文并设为默认 */
  setHistoryDefault: (skillId: string, editId: number) =>
    client.post<any, { code: number; message?: string }>(`/skills/builtin/${skillId}/history/${editId}/set-default`),

  /** 技能版本历史（含当前生效版本；老技能首次访问惰性播种 v1） */
  versions: (skillId: string) =>
    client.get<any, { code: number; message?: string; data: SkillVersionList }>(
      `/skills/${skillId}/versions`,
    ),

  /** 两版逐行 diff（base 缺省 = 目标版本的前一版；非法版本号后端回 400） */
  versionDiff: (skillId: string, version: number | string, base?: number | string) =>
    client.get<any, { code: number; message?: string; data: SkillVersionDiff }>(
      `/skills/${skillId}/versions/${version}/diff`,
      { params: base === undefined ? undefined : { base } },
    ),

  /** 回滚到指定版本（追加新版本，历史一版不删） */
  rollbackVersion: (skillId: string, version: number | string, actor = 'settings_panel', reason = '回滚到历史版本') =>
    client.post<any, { code: number; message?: string; data: SkillRollbackResult }>(
      `/skills/${skillId}/versions/${version}/rollback`,
      { actor, reason },
    ),

  /** 获取当前激活的技能 ID 列表及配置状态 */
  getActive: () =>
    client.get<any, { code: number; message?: string; data: { active_skill_ids: string[]; is_configured?: boolean } }>('/skills/active'),

  /** 设置激活的技能 ID 列表。code=2：已保存但对话侧目录同步失败（看 data.dsh_catalog） */
  setActive: (skillIds: string[]) =>
    client.put<any, {
      code: number; message?: string;
      data?: { active_skill_ids?: string[]; dsh_catalog_ok?: boolean; dsh_catalog?: string };
    }>('/skills/active', { skill_ids: skillIds }),

  /** 切换单个技能的激活状态。code=2 同 setActive */
  toggleActive: (skillId: string, active: boolean) =>
    client.put<any, {
      code: number; message?: string;
      data?: { active_skill_ids?: string[]; dsh_catalog_ok?: boolean; dsh_catalog?: string };
    }>(`/skills/active/${skillId}`, null, {
      params: { active },
    }),

  /** 创建或更新技能 */
  save: (params: SaveSkillParams) =>
    client.post<any, { code: number; message?: string }>('/skills/save', params),

  /** 删除技能 */
  delete: (skillName: string) =>
    client.delete<any, { code: number; message?: string }>(`/skills/${skillName}`),

  /** 导出技能为 zip */
  exportUrl: (skillName: string) => `/api/skills/export/${skillName}`,

  /** 导入技能 zip（5 重安全校验） */
  import: (file: File, force?: boolean) => {
    const formData = new FormData();
    formData.append('file', file);
    return client.post<any, { code: number; message?: string; data?: { skill_name?: string; existing?: boolean } }>(
      '/skills/import',
      formData,
      {
        headers: { 'Content-Type': 'multipart/form-data' },
        params: force ? { force: true } : undefined,
      },
    );
  },
};
