/**
 * V15.0 Agent 前端操作总线 — 页面能力注册表服务（全局单例）
 *
 * 对标 Agent 全功能打通方案 §三：页面能力注册表
 *
 * 核心职责：
 * 1. 管理所有页面的能力注册/注销
 * 2. 提供查询接口：当前页面能力、按能力搜索页面、完整注册表
 * 3. 支持状态快照刷新（页面 Store 数据变化时更新 stateFields）
 * 4. 向 Agent 暴露注册表数据（通过 WebSocket 上行 registry_data）
 *
 * 设计原则：
 * - 全局单例：所有页面共享同一个注册表
 * - 幂等注册：重复注册同一 routePattern 会覆盖旧数据
 * - 自动清理：页面卸载时自动注销
 */

import type {
  PageRegistration,
  PageCapability,
  PageStateField,
  RegistryQueryResult,
  RegistryStats,
  PermissionLevel,
} from '../types/agentCapabilities';

class PageCapabilityRegistryService {
  /** 注册表存储：routePattern → PageRegistration */
  private _registry: Map<string, PageRegistration> = new Map();

  /** 监听器：注册表变化时通知 */
  private _listeners: Set<() => void> = new Set();

  // ============================================================
  // 注册 / 注销
  // ============================================================

  /**
   * 注册页面能力
   * - 幂等：重复注册同一 routePattern 会覆盖
   * - 自动设置 mounted=true 和 registeredAt
   */
  register(registration: Omit<PageRegistration, 'registeredAt' | 'updatedAt'>): void {
    const now = Date.now();
    const existing = this._registry.get(registration.routePattern);

    this._registry.set(registration.routePattern, {
      ...registration,
      mounted: true,
      registeredAt: existing?.registeredAt || now,
      updatedAt: now,
    });

    this._notifyListeners();

    console.info(
      `[PageRegistry] 注册页面: ${registration.pageName} (${registration.routePattern}) ` +
      `能力=${registration.capabilities.length} 状态字段=${registration.stateFields.length}`
    );
  }

  /**
   * 注销页面（页面卸载时调用）
   */
  unregister(routePattern: string): void {
    const existing = this._registry.get(routePattern);
    if (existing) {
      // 标记为未挂载而非直接删除，保留能力声明供 Agent 离线查询
      this._registry.set(routePattern, {
        ...existing,
        mounted: false,
        updatedAt: Date.now(),
      });

      this._notifyListeners();
      console.info(`[PageRegistry] 注销页面: ${existing.pageName} (${routePattern})`);
    }
  }

  // ============================================================
  // 状态刷新
  // ============================================================

  /**
   * 刷新页面状态快照（页面 Store 数据变化时调用）
   */
  updateStateFields(routePattern: string, stateFields: PageStateField[]): void {
    const existing = this._registry.get(routePattern);
    if (existing) {
      this._registry.set(routePattern, {
        ...existing,
        stateFields,
        updatedAt: Date.now(),
      });
      // 状态刷新不触发监听器（高频操作，避免性能问题）
    }
  }

  // ============================================================
  // 查询接口
  // ============================================================

  /**
   * 获取指定路由的注册信息
   */
  getPage(routePattern: string): PageRegistration | undefined {
    return this._registry.get(routePattern);
  }

  /**
   * 获取当前页面（通过路由匹配）
   */
  getCurrentPage(currentPath: string): PageRegistration | undefined {
    // 精确匹配优先
    const exact = this._registry.get(currentPath);
    if (exact && exact.mounted) return exact;

    // 模式匹配：/books/123/detail → /books/:id/detail
    for (const [pattern, reg] of this._registry) {
      if (!reg.mounted) continue;
      if (this._matchRoute(pattern, currentPath)) {
        return reg;
      }
    }
    return undefined;
  }

  /**
   * 获取所有已注册页面
   */
  getAllPages(): PageRegistration[] {
    return Array.from(this._registry.values());
  }

  /**
   * 获取所有已挂载页面
   */
  getMountedPages(): PageRegistration[] {
    return Array.from(this._registry.values()).filter((p) => p.mounted);
  }

  /**
   * 按能力 ID 搜索页面
   */
  searchByCapability(capabilityId: string): PageRegistration[] {
    return Array.from(this._registry.values()).filter((p) =>
      p.capabilities.some((c) => c.id === capabilityId || c.id.startsWith(capabilityId))
    );
  }

  /**
   * 按关键词搜索能力（模糊匹配 description）
   */
  searchCapabilities(keyword: string): PageRegistration[] {
    const lower = keyword.toLowerCase();
    return Array.from(this._registry.values()).filter((p) =>
      p.capabilities.some(
        (c) =>
          c.id.toLowerCase().includes(lower) ||
          c.description.toLowerCase().includes(lower)
      )
    );
  }

  /**
   * 按权限等级筛选能力
   */
  getCapabilitiesByPermission(permission: PermissionLevel): PageCapability[] {
    const result: PageCapability[] = [];
    for (const page of this._registry.values()) {
      for (const cap of page.capabilities) {
        if (cap.permission === permission) {
          result.push(cap);
        }
      }
    }
    return result;
  }

  /**
   * 综合查询（供 Agent 使用）
   */
  query(options: {
    currentPath?: string;
    capabilitySearch?: string;
    includeUnmounted?: boolean;
  }): RegistryQueryResult {
    const pages = Array.from(this._registry.values());
    const mountedPages = pages.filter((p) => p.mounted);

    let currentPage: PageRegistration | null = null;
    if (options.currentPath) {
      currentPage = this.getCurrentPage(options.currentPath) || null;
    }

    let matchedPages: PageRegistration[] = [];
    if (options.capabilitySearch) {
      matchedPages = this.searchCapabilities(options.capabilitySearch);
    } else {
      matchedPages = options.includeUnmounted ? pages : mountedPages;
    }

    return {
      currentPage,
      matchedPages,
      totalRegistered: pages.length,
      totalMounted: mountedPages.length,
    };
  }

  // ============================================================
  // 统计
  // ============================================================

  getStats(): RegistryStats {
    const pages = Array.from(this._registry.values());
    const mounted = pages.filter((p) => p.mounted);
    const byModule: Record<string, number> = {};
    const byPermission: Record<PermissionLevel, number> = { auto: 0, confirm: 0, forbidden: 0 };
    let totalCapabilities = 0;

    for (const page of pages) {
      byModule[page.module] = (byModule[page.module] || 0) + 1;
      for (const cap of page.capabilities) {
        totalCapabilities++;
        byPermission[cap.permission]++;
      }
    }

    return {
      totalPages: pages.length,
      mountedPages: mounted.length,
      totalCapabilities,
      byModule,
      byPermission,
    };
  }

  // ============================================================
  // 监听器（供 WebSocket 桥接使用）
  // ============================================================

  subscribe(listener: () => void): () => void {
    this._listeners.add(listener);
    return () => this._listeners.delete(listener);
  }

  private _notifyListeners(): void {
    for (const listener of this._listeners) {
      try {
        listener();
      } catch (err) {
        console.error('[PageRegistry] 监听器异常:', err);
      }
    }
  }

  // ============================================================
  // 路由匹配工具
  // ============================================================

  /**
   * 简单路由模式匹配
   * /books/:id/detail → /books/123/detail ✓
   */
  private _matchRoute(pattern: string, path: string): boolean {
    const patternParts = pattern.split('/').filter(Boolean);
    const pathParts = path.split('/').filter(Boolean);

    if (patternParts.length !== pathParts.length) return false;

    return patternParts.every((part, i) => {
      if (part.startsWith(':')) return true; // 动态参数
      return part === pathParts[i];
    });
  }

  // ============================================================
  // 序列化（供 WebSocket 上行使用）
  // ============================================================

  /**
   * 序列化为可传输的 JSON 格式（去除函数引用）
   */
  toJSON(): Array<{
    routePattern: string;
    pageName: string;
    module: string;
    capabilities: Array<{ id: string; description: string; type: string; permission: string }>;
    mounted: boolean;
  }> {
    return Array.from(this._registry.values()).map((page) => ({
      routePattern: page.routePattern,
      pageName: page.pageName,
      module: page.module,
      capabilities: page.capabilities.map((c) => ({
        id: c.id,
        description: c.description,
        type: c.type,
        permission: c.permission,
      })),
      mounted: page.mounted,
    }));
  }
}

// 全局单例
export const pageCapabilityRegistry = new PageCapabilityRegistryService();

// 开发环境调试：暴露到 window
if (typeof window !== 'undefined' && import.meta.env.DEV) {
  (window as any).__pageRegistry = pageCapabilityRegistry;
}
