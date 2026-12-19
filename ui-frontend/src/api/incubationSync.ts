/**
 * 孵化项目云端同步 API（V26 方案 A：后端 SQLite 为唯一数据源）
 *
 * 协议：项目体以 JSON 字符串透传（data 字段），前端负责序列化/反序列化，
 * 后端不解析不转换字段名——防止任何 axios 拦截器 key 转换破坏数据结构。
 * 多页面/多浏览器同步：轮询 /sync/version，版本变化即全量拉取。
 */
import client from './client';

export interface SyncVersionResp {
  version: number;
}

export interface SyncProjectsResp {
  version: number;
  /** project_id → 服务端修订号（CAS base_rev） */
  revs?: Record<string, number>;
  /** 每个元素是孵化项目 JSON 字符串 */
  projects: string[];
  /**
   * 墓碑清单：服务端**明确删过**哪些项目。前端据此精确删除本地副本——
   * 没有它，"远端没提到"就会被当成"该删掉"，一次后端被清空会顺着镜像抹掉
   * 每个浏览器的本地副本（2026-10-04 实测事故）。老后端没这个字段 → 可选。
   */
  deleted?: Array<{ project_id: string; deleted_at?: string } | string>;
}

export interface SyncWriteResp {
  version: number;
  ok: boolean;
  /** 本次写入后的服务端修订号 */
  rev?: number;
  /** base_rev 过期时服务端字段级合并后的项目 JSON（客户端须应用） */
  merged?: string;
  conflict?: boolean;
  ignored?: string;
}

/** 项目 JSON 是否可安全同步（结构防御：必须是对象且带 project_id） */
export function isValidProjectJson(dataJson: string): boolean {
  try {
    const obj = JSON.parse(dataJson);
    return !!(obj && typeof obj === 'object' && typeof obj.project_id === 'string' && obj.project_id);
  } catch {
    return false;
  }
}

export const incubationSyncApi = {
  /** 全局版本号（轻量轮询端点） */
  async getVersion(): Promise<SyncVersionResp> {
    return (await client.get('/incubate/sync/version')) as SyncVersionResp;
  },

  /** 全量拉取所有未删除项目（JSON 字符串数组，调用方自行 JSON.parse） */
  async getProjects(): Promise<SyncProjectsResp> {
    return (await client.get('/incubate/sync/projects')) as SyncProjectsResp;
  },

  /** upsert 单个项目（带 base_rev 做 CAS；冲突时服务端字段级合并并回 merged） */
  async putProject(projectId: string, dataJson: string, baseRev?: number): Promise<SyncWriteResp> {
    return (await client.put(
      `/incubate/sync/projects/${encodeURIComponent(projectId)}`,
      { data: dataJson, base_rev: baseRev ?? null },
    )) as SyncWriteResp;
  },

  /** 墓碑删除（其它页面轮询后即消失） */
  async deleteProject(projectId: string): Promise<SyncWriteResp> {
    return (await client.delete(
      `/incubate/sync/projects/${encodeURIComponent(projectId)}`,
    )) as SyncWriteResp;
  },
};
