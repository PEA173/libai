/**
 * API 通用类型定义
 * 梨最好食小说创作软件 - 前端类型系统
 */

/** 通用 API 响应结构 */
export interface ApiResponse<T = unknown> {
  /** 状态码 */
  code: number;
  /** 响应消息 */
  message: string;
  /** 响应数据 */
  data: T;
  /** 请求时间戳 */
  timestamp: number;
}

/** 分页请求参数 */
export interface PaginationParams {
  /** 当前页码，从1开始 */
  page: number;
  /** 每页数量 */
  page_size: number;
  /** 排序字段 */
  sort_by?: string;
  /** 排序方向 */
  sort_order?: 'asc' | 'desc';
  /** 搜索关键词 */
  keyword?: string;
}

/** 分页响应结构 */
export interface PaginatedResponse<T> {
  /** 数据列表 */
  items: T[];
  /** 总条数 */
  total: number;
  /** 当前页码 */
  page: number;
  /** 每页数量 */
  page_size: number;
  /** 总页数 */
  total_pages: number;
  /** 是否有下一页 */
  has_next: boolean;
  /** 是否有上一页 */
  has_prev: boolean;
}

/** API 错误响应 */
export interface ApiError {
  /** 错误码 */
  code: number;
  /** 错误消息 */
  message: string;
  /** 错误详情 */
  details?: Record<string, string[]>;
  /** 请求路径 */
  path?: string;
  /** 时间戳 */
  timestamp: number;
}

/** HTTP 请求方法 */
export type HttpMethod = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';

/** 请求配置 */
export interface RequestConfig {
  /** 请求方法 */
  method: HttpMethod;
  /** 请求 URL */
  url: string;
  /** 请求参数 */
  params?: Record<string, unknown>;
  /** 请求体 */
  data?: unknown;
  /** 自定义请求头 */
  headers?: Record<string, string>;
  /** 是否显示加载状态 */
  showLoading?: boolean;
  /** 是否显示错误提示 */
  showError?: boolean;
  /** 超时时间（毫秒） */
  timeout?: number;
  /** 是否返回原始响应 */
  rawResponse?: boolean;
}

/** 用户登录请求 */
export interface LoginRequest {
  username: string;
  password: string;
  /** 记住我 */
  remember?: boolean;
}

/** 用户登录响应 */
export interface LoginResponse {
  /** 访问令牌 */
  access_token: string;
  /** 刷新令牌 */
  refresh_token: string;
  /** 令牌类型 */
  token_type: string;
  /** 过期时间（秒） */
  expires_in: number;
  /** 用户信息 */
  user: UserInfo;
}

/** 用户信息 */
export interface UserInfo {
  id: string;
  username: string;
  email: string;
  avatar?: string;
  nickname?: string;
  role: UserRole;
  created_at: string;
  updated_at: string;
}

/** 用户角色 */
export type UserRole = 'admin' | 'editor' | 'viewer';

/** 注册请求 */
export interface RegisterRequest {
  username: string;
  email: string;
  password: string;
  confirm_password: string;
  nickname?: string;
}

/** 修改密码请求 */
export interface ChangePasswordRequest {
  old_password: string;
  new_password: string;
  confirm_password: string;
}

/** 文件上传响应 */
export interface UploadResponse {
  /** 文件 ID */
  file_id: string;
  /** 文件名 */
  filename: string;
  /** 文件 URL */
  url: string;
  /** 文件大小（字节） */
  size: number;
  /** MIME 类型 */
  mime_type: string;
}

/** 导出请求 */
export interface ExportRequest {
  /** 导出格式 */
  format: 'txt' | 'docx' | 'pdf' | 'md' | 'epub';
  /** 小说 ID */
  novel_id: string;
  /** 章节 ID 列表（可选，不传则导出全部） */
  chapter_ids?: string[];
  /** 是否包含元数据 */
  include_metadata?: boolean;
}

/** 导出任务状态 */
export interface ExportTask {
  task_id: string;
  status: 'pending' | 'processing' | 'completed' | 'failed';
  progress: number;
  download_url?: string;
  error?: string;
  created_at: string;
  completed_at?: string;
}

/** 系统配置 */
export interface SystemConfig {
  /** 系统名称 */
  app_name: string;
  /** 系统版本 */
  app_version: string;
  /** 最大文件上传大小（MB） */
  max_upload_size: number;
  /** 支持的导出格式 */
  supported_export_formats: string[];
  /** AI 模型配置 */
  ai_config: {
    default_model: string;
    available_models: string[];
    max_tokens: number;
    temperature: number;
  };
}
