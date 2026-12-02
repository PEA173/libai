/**
 * V15.0 Agent 前端操作总线 — 页面能力注册表类型定义
 *
 * 对标 Agent 全功能打通方案 §三：页面能力注册表（Page Capability Registry）
 *
 * 核心概念：
 * - PageCapability: 页面暴露给 Agent 的单个能力声明
 * - PageStateField: 页面暴露的结构化状态字段（非截图，而是 Store 数据摘要）
 * - PageRegistration: 页面的完整注册信息（能力 + 状态 + 挂载状态）
 *
 * 设计原则：
 * - 能力声明 > 硬编码：页面动态注册能力，Agent 可发现新能力，符合开闭原则
 * - 结构化数据 > 截图：Agent 直接理解 Store 中的数据，避免 OCR 延迟和误差
 */

// ============================================================
// 页面模块枚举（覆盖全部 31 个页面所属模块）
// ============================================================

export type PageModule =
  | 'bookshelf'        // 书架与作品管理
  | 'editor'           // 创作中心
  | 'ai-tools'         // AI 工具箱
  | 'market'           // 市场与数据
  | 'trope'            // 梗库
  | 'workflow'         // 工作流
  | 'settings'         // 系统设置
  | 'ranking';         // 排行榜

// ============================================================
// 能力类型
// ============================================================

export type CapabilityType =
  | 'query'        // 只读查询（绿色 AUTO）
  | 'mutation'     // 数据写入（黄色 CONFIRM）
  | 'navigation'   // 页面导航（绿色 AUTO，受心流保护锁约束）
  | 'ui_control';  // UI 控制（绿色 AUTO）

// ============================================================
// 权限等级（三级安全模型）
// ============================================================

export type PermissionLevel = 'auto' | 'confirm' | 'forbidden';

// ============================================================
// 页面能力声明
// ============================================================

export interface PageCapability {
  /** 能力唯一标识，如 "bookshelf.create_novel" */
  id: string;

  /** 人类可读描述，供 Agent 理解该能力的用途 */
  description: string;

  /** 能力类型 */
  type: CapabilityType;

  /** 安全权限等级 */
  permission: PermissionLevel;

  /** 参数 JSON Schema（供 Agent 构造调用参数） */
  parameters?: Record<string, any>;

  /** 前置条件描述（如 "需要先选中一本小说"） */
  preconditions?: string[];
}

// ============================================================
// 页面状态字段（结构化状态快照）
// ============================================================

export type StateFieldType = 'string' | 'number' | 'boolean' | 'array' | 'object';

export interface PageStateField {
  /** 字段名，如 "currentNovel.title" */
  name: string;

  /** 字段类型 */
  type: StateFieldType;

  /** 字段描述 */
  description: string;

  /** 当前值（序列化后） */
  value: any;
}

// ============================================================
// 页面注册信息
// ============================================================

export interface PageRegistration {
  /** 路由模式，如 "/books/:id/detail" */
  routePattern: string;

  /** 页面名称，如 "NovelDetail" */
  pageName: string;

  /** 所属模块 */
  module: PageModule;

  /** 该页面暴露的能力列表 */
  capabilities: PageCapability[];

  /** 该页面暴露的状态字段（当前快照） */
  stateFields: PageStateField[];

  /** 页面是否已挂载 */
  mounted: boolean;

  /** 注册时间戳 */
  registeredAt?: number;

  /** 最后更新时间戳（状态刷新时更新） */
  updatedAt?: number;
}

// ============================================================
// 注册表查询结果
// ============================================================

export interface RegistryQueryResult {
  /** 当前页面信息 */
  currentPage: PageRegistration | null;

  /** 匹配查询的页面列表 */
  matchedPages: PageRegistration[];

  /** 全部已注册页面数量 */
  totalRegistered: number;

  /** 已挂载页面数量 */
  totalMounted: number;
}

// ============================================================
// 注册表统计
// ============================================================

export interface RegistryStats {
  /** 总注册页面数 */
  totalPages: number;

  /** 已挂载页面数 */
  mountedPages: number;

  /** 总能力数 */
  totalCapabilities: number;

  /** 按模块分组统计 */
  byModule: Record<string, number>;

  /** 按权限等级分组统计 */
  byPermission: Record<PermissionLevel, number>;
}
