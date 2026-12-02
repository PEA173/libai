import client from './client';

export interface MCPServerInfo {
  name: string;
  transportType?: 'stdio' | 'sse' | 'streamable_http' | 'websocket';
  transport_type?: 'stdio' | 'sse' | 'streamable_http' | 'websocket';
  command?: string;
  args?: string[];
  url?: string;
  headers?: Record<string, string>;
  env?: Record<string, string>;
  autoReconnect?: boolean;
  auto_reconnect?: boolean;
  timeout?: number;
  state: 'connected' | 'connecting' | 'disconnected' | 'reconnecting' | 'error';
  toolsCount?: number;
  tools_count?: number;
  resourcesCount?: number;
  resources_count?: number;
  resourceTemplatesCount?: number;
  resource_templates_count?: number;
  promptsCount?: number;
  prompts_count?: number;
  lastError?: string;
  last_error?: string;
  connectedAt?: number;
  connected_at?: number;
}

export interface MCPToolItem {
  name: string;
  description: string;
  category: string;
  parameters?: Record<string, any>;
}

export interface MCPSyncResult {
  changed: boolean;
  reload: 'next_turn' | 'none' | string;
  message: string;
  changed_profiles?: string[];
  profiles?: Record<string, string>;
}

export interface MCPPresetItem {
  id: string;
  name: string;
  title: string;
  category: string;
  description: string;
  transport_type: 'stdio' | 'sse' | 'streamable_http' | 'websocket';
  command: string;
  args: string[];
  tools: string[];
  available: boolean;
  unavailable_reason: string;
  installed: boolean;
}

export interface MCPResourceItem {
  uri: string;
  name: string;
  description: string;
  mime_type: string;
}

export interface MCPResourceTemplateItem {
  uri_template: string;
  name: string;
  description: string;
  mime_type: string;
}

export interface MCPResourceDocument {
  uri: string;
  mime_type: string;
  text: string;
  truncated: boolean;
  chars: number;
  is_binary: boolean;
  bytes: number;
}

export interface MCPResourceReadView {
  ok: boolean;
  uri: string;
  message: string;
  documents: MCPResourceDocument[];
}

export interface CreateMCPServerParams {
  name: string;
  transport_type: 'stdio' | 'sse' | 'streamable_http' | 'websocket';
  command?: string;
  args?: string[];
  url?: string;
  headers?: Record<string, string>;
  env?: Record<string, string>;
  auto_reconnect?: boolean;
  timeout?: number;
}

export const mcpApi = {
  /** 获取所有 MCP 服务器及其状态 */
  listServers: () =>
    client.get<any, { code: number; message: string; data: { servers: MCPServerInfo[]; stats: any } }>('/mcp/servers'),

  /** 添加或更新 MCP 服务器 */
  addServer: (params: CreateMCPServerParams) =>
    client.post<any, { code: number; message: string; data: any }>('/mcp/servers', params),

  /** 删除 MCP 服务器 */
  deleteServer: (name: string) =>
    client.delete<any, { code: number; message: string; data?: any }>(`/mcp/servers/${encodeURIComponent(name)}`),

  /** 手动连接服务器 */
  connectServer: (name: string) =>
    client.post<any, { code: number; message: string; data: any }>(`/mcp/servers/${encodeURIComponent(name)}/connect`),

  /** 手动断开服务器连接 */
  disconnectServer: (name: string) =>
    client.post<any, { code: number; message: string; data: any }>(`/mcp/servers/${encodeURIComponent(name)}/disconnect`),

  /** 刷新服务器工具 */
  refreshTools: (name: string) =>
    client.post<any, { code: number; message: string; data: any }>(`/mcp/servers/${encodeURIComponent(name)}/refresh`),

  /** 获取已挂载的 MCP 工具（可选按 server_name 过滤） */
  listTools: (serverName?: string) => {
    type Response = { code: number; message: string; data: { total: number; tools: MCPToolItem[] } };
    // 无过滤条件时完全省略 config 参数；避免 axios 拦截器/测试桩收到 params: undefined。
    return serverName
      ? client.get<any, Response>('/mcp/tools', { params: { server_name: serverName } })
      : client.get<any, Response>('/mcp/tools');
  },

  /** 测试 MCP 服务器连通性并探测工具 */
  testConnection: (params: CreateMCPServerParams) =>
    client.post<any, { code: number; success: boolean; message: string; data: { connected: boolean; tools_count: number; tools?: any[] } }>('/mcp/test-connection', params),

  /** 官方预设目录（available=false 表示当前安装包未提供该服务端） */
  listPresets: () =>
    client.get<any, { code: number; message: string; data: { success: boolean; count: number; presets: MCPPresetItem[] } }>('/mcp/presets'),

  /** 列出一台 MCP 服务器声明的资源 */
  listResources: (serverName: string) =>
    client.get<any, { code: number; message: string; data: { server_name: string; resources: MCPResourceItem[] } }>(
      `/mcp/servers/${encodeURIComponent(serverName)}/resources`,
    ),

  /** 列出一台 MCP 服务器声明的资源模板 */
  listResourceTemplates: (serverName: string) =>
    client.get<any, { code: number; message: string; data: { server_name: string; templates: MCPResourceTemplateItem[] } }>(
      `/mcp/servers/${encodeURIComponent(serverName)}/resource-templates`,
    ),

  /** 读取一条资源（后端返回结构化文档视图，不是原始 JSON） */
  readResource: (serverName: string, uri: string) =>
    client.post<any, { code: number; message: string; data: { server_name: string; uri: string; ok: boolean; documents: MCPResourceDocument[] } }>(
      `/mcp/servers/${encodeURIComponent(serverName)}/resources/read`,
      { uri },
    ),
};
