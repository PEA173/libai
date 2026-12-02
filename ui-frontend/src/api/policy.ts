/**
 * Enhancement Policy API 客户端
 * 小说增强策略的增删改查
 */
import client from './client';
import type { ApiResponse } from '../types/api';

/** 增强策略数据模型 */
export interface EnhancementPolicy {
  /** 小说ID */
  novel_id: string;
  /** 章节标题格式 */
  chapter_title_format: string;
  /** 人称视角: first/third */
  point_of_view: 'first' | 'third';
  /** 禁用词列表 */
  forbidden_phrases: string[];
  /** 偏好文风 */
  preferred_style: string;
  /** AI辅助级别: polish/continue/ghostwrite */
  max_ai_assist_level: 'polish' | 'continue' | 'ghostwrite';
  /** 题材 */
  genre: string;
  /** 语气: light/serious/humorous/balanced */
  tone: 'light' | 'serious' | 'humorous' | 'balanced';
  /** 创建时间 */
  created_at?: string | null;
  /** 更新时间 */
  updated_at?: string | null;
}

/** System Prompt 响应 */
export interface SystemPromptResponse {
  /** 转换后的 system prompt */
  system_prompt: string;
  /** 是否存在策略 */
  has_policy: boolean;
  /** 原始策略数据 */
  policy?: EnhancementPolicy;
}

export const policyApi = {
  /**
   * 获取小说增强策略
   * @param novelId 小说ID
   */
  get: (novelId: string) =>
    client.get<any, ApiResponse<EnhancementPolicy>>(`/policy/${novelId}`),

  /**
   * 创建或更新小说增强策略
   * @param data 策略数据
   */
  save: (data: EnhancementPolicy) =>
    client.post<any, ApiResponse<EnhancementPolicy>>('/policy', data),

  /**
   * 删除小说增强策略
   * @param novelId 小说ID
   */
  delete: (novelId: string) =>
    client.delete<any, ApiResponse<{ deleted: boolean; novel_id: string }>>(`/policy/${novelId}`),

  /**
   * 获取策略转换后的 System Prompt
   * @param novelId 小说ID
   */
  getSystemPrompt: (novelId: string) =>
    client.get<any, ApiResponse<SystemPromptResponse>>(`/policy/${novelId}/system-prompt`),
};

// Type already exported above
