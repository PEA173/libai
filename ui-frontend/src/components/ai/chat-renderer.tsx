/**
 * AI 对话共享渲染包（P1 统一对话基座 · 极简现代化任务流升级）
 *
 * 针对三个对话面板（全局 AI 助手 / 创作 AI 助手 / 孵化 AI 助手）共用：
 * 1. ExecutionProcessBlock: 一体化任务执行流程（仿 Trae / WorkBuddy 极简胶囊与步骤树，告别机械重复卡片）
 * 2. ThinkingBlock: 深度思考折叠块（支持流式计时、全中文提示、微动效与优雅排版）
 * 3. ToolCallCard & ToolProgressIndicator: 保持向下兼容，均自动享受中文语义化
 * 4. renderMessageContent: 统一 Markdown 与代码块渲染管线
 */
import React, { useState, useCallback, useMemo } from 'react';
import { createPortal } from 'react-dom';
import { DS_Z } from '../../design-system/tokens/layers';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { Highlight, themes } from 'prism-react-renderer';
import { useSettingsStore } from '../../stores/useSettingsStore';
import { Icon } from '../../design-system/icons';
import type { IconName } from '../../design-system/icons';
import type { MessageTimelineItem } from '../../api/ai';
import { sanitizeForRender, TOOL_CALLING_HINT } from './toolProtocolSanitizer';
import { TaskTodoListBlock } from './TaskTodoListBlock';
// T-460：markdown 排版对齐层（尺寸覆盖，无颜色）。import 即生效，见文件头注释。
import './markdown-typography';
import {
  ASSISTANT_STEPS,
  ASSISTANT_STEPS_HIDE,
  ASSISTANT_STEPS_SHOW,
  ASSISTANT_STEP_ARGS,
  ASSISTANT_STEP_RUNNING,
  ASSISTANT_STEP_THINKING,
  ASSISTANT_STEP_FAILURE_DETAIL,
  assistantThinkingElapsed,
  assistantFailedSteps,
  assistantStepExitCode,
  assistantStepErrorCode,
  assistantTurnElapsed,
  assistantWaitingElapsed,
  ASSISTANT_WAITING_HINT,
} from '../../design-system/copy/plainCopy';
import {
  useElapsedSeconds,
  liveRunningText,
  useStallSeconds,
  STALL_NOTICE_AFTER_S,
} from './streamPresentation';
import { countFailedSteps, stepFailureOf } from './stepFailure';
import {
  STEP_ICON,
  mergeStepTexts,
  stepKindFromToolName,
  type StepPhase,
} from './stepProcess';

/** 工具调用条目的结构形状 */
export interface ChatToolCallEntry {
  id: string;
  name: string;
  arguments: Record<string, unknown>;
  /** 后端或快轨给出的友好执行描述 */
  message?: string;
  result?: string;
  error?: string;
  status: 'running' | 'success' | 'error' | 'pending_confirm';
  duration_ms?: number;
  permission_level?: 'READ' | 'WRITE' | 'DELETE' | 'SYSTEM';
  /** DSH 元数据：退出码、呈现形式等 */
  meta?: Record<string, unknown>;
  exitCode?: number;
}

/** 语义化元数据映射表 */
export interface ToolSemanticInfo {
  label: string;
  category: string;
  emoji: string;
  iconName?: string;
  themeColor: string;
}

export const TOOL_SEMANTIC_MAP: Record<string, ToolSemanticInfo> = {
  // 书架与作品管理
  'query_novels': { label: '检索书架作品', category: '检索', emoji: '🔍', iconName: 'search', themeColor: 'var(--ds-info)' },
  'cleanup_test_novels': { label: '筛选清理测试作品', category: '清理', emoji: '🧹', iconName: 'delete', themeColor: 'var(--ds-warning)' },
  'delete_novel': { label: '删除小说作品', category: '删除', emoji: '🗑️', iconName: 'delete', themeColor: 'var(--ds-error)' },
  'query_chapters': { label: '读取章节目录', category: '检索', emoji: '📚', iconName: 'scroll', themeColor: 'var(--ds-info)' },
  'read_chapter_content': { label: '读取章节正文', category: '阅读', emoji: '📖', iconName: 'scroll', themeColor: 'var(--ds-success)' },
  'open_chapter_in_editor': { label: '定位至编辑器', category: '界面', emoji: '🚀', iconName: 'edit', themeColor: 'var(--ds-accent)' },
  'save_chapter_content': { label: '保存章节正文', category: '保存', emoji: '💾', iconName: 'settings', themeColor: 'var(--ds-primary)' },

  // 质检与审读
  'run_guards': { label: '执行质量检查', category: '质检', emoji: '🛡️', iconName: 'flask', themeColor: 'var(--ds-info)' },
  'review_chapter': { label: '多维度章节审读', category: '审读', emoji: '✨', iconName: 'flask', themeColor: 'var(--ds-accent)' },
  'story.arc_check': { label: '检查故事弧线', category: '弧线', emoji: '📈', iconName: 'trending', themeColor: 'var(--ds-success)' },
  'narrative.yagni_check': { label: '剧情冗余度筛查', category: '审读', emoji: '⚖️', iconName: 'ruler', themeColor: 'var(--ds-warning)' },
  'narrative.refactor_plan': { label: '生成重构方案', category: '规划', emoji: '💡', iconName: 'ruler', themeColor: 'var(--ds-accent)' },

  // 角色、伏笔、因果与世界观
  'query_characters': { label: '检索角色设定', category: '角色', emoji: '👤', iconName: 'user', themeColor: 'var(--ds-accent)' },
  'character.create': { label: '建立角色档案', category: '角色', emoji: '👤', iconName: 'user', themeColor: 'var(--ds-accent)' },
  'character.update': { label: '更新角色设定', category: '角色', emoji: '👤', iconName: 'user', themeColor: 'var(--ds-accent)' },
  'character.delete': { label: '移除角色档案', category: '角色', emoji: '🗑️', iconName: 'delete', themeColor: 'var(--ds-error)' },
  'query_foreshadows': { label: '检索伏笔脉络', category: '伏笔', emoji: '🚩', iconName: 'flag', themeColor: 'var(--ds-warning)' },
  'foreshadowing.create': { label: '埋设剧情伏笔', category: '伏笔', emoji: '🚩', iconName: 'flag', themeColor: 'var(--ds-warning)' },
  'foreshadowing.update': { label: '推进/回收伏笔', category: '伏笔', emoji: '🚩', iconName: 'flag', themeColor: 'var(--ds-warning)' },
  'foreshadowing.delete': { label: '删除伏笔记录', category: '伏笔', emoji: '🗑️', iconName: 'delete', themeColor: 'var(--ds-error)' },
  'query_causality': { label: '梳理剧情因果链', category: '因果', emoji: '🔗', iconName: 'link', themeColor: 'var(--ds-success)' },
  'timeline.create': { label: '记录时间线事件', category: '时间', emoji: '📅', iconName: 'calendar', themeColor: 'var(--ds-info)' },
  'world_setting.create': { label: '新增世界观法则', category: '设定', emoji: '🌐', iconName: 'globe', themeColor: 'var(--ds-accent)' },
  'add_outline': { label: '追加大纲构思', category: '大纲', emoji: '📑', iconName: 'scroll', themeColor: 'var(--ds-primary)' },
  'list_outline_versions': { label: '检索大纲版本', category: '大纲', emoji: '📑', iconName: 'scroll', themeColor: 'var(--ds-primary)' },

  // 脑洞、策略与孵化
  'brainstorm': { label: '头脑风暴创意', category: '灵感', emoji: '💡', iconName: 'flask', themeColor: 'var(--ds-warning)' },
  'generate_daily_strategy': { label: '定制创作策略', category: '策略', emoji: '🎯', iconName: 'target', themeColor: 'var(--ds-accent)' },
  'extract_entities': { label: '智能提取实体', category: '分析', emoji: '🔬', iconName: 'search', themeColor: 'var(--ds-info)' },
  'get_incubation_progress': { label: '获取孵化进度', category: '孵化', emoji: '🌱', iconName: 'appstore', themeColor: 'var(--ds-success)' },
  'generate_chapter_draft_proposal': { label: '起草章节方案', category: '起草', emoji: '✍️', iconName: 'edit', themeColor: 'var(--ds-primary)' },
  'incubate_analyze': { label: '题材深度分析', category: '分析', emoji: '🔍', iconName: 'search', themeColor: 'var(--ds-info)' },
  'incubate_problems': { label: '剧情硬伤排查', category: '审读', emoji: '⚠️', iconName: 'ruler', themeColor: 'var(--ds-warning)' },
  'incubate_suggest': { label: '多维度创意建议', category: '建议', emoji: '💡', iconName: 'flask', themeColor: 'var(--ds-accent)' },
  'incubate_improve': { label: '设定推演与完善', category: '推演', emoji: '📝', iconName: 'edit', themeColor: 'var(--ds-primary)' },
  'incubate_regenerate': { label: '多视角重写构思', category: '重写', emoji: '🔄', iconName: 'history', themeColor: 'var(--ds-info)' },
  'incubate_draft': { label: '起草阶段设定草案', category: '起草', emoji: '✍️', iconName: 'edit', themeColor: 'var(--ds-success)' },
  'incubate_editorial_thinking': { label: '主编深度推演', category: '构思', emoji: '🧠', iconName: 'brain', themeColor: 'var(--ds-accent)' },

  // 技能库与方法卡
  'skill_list': { label: '检索创作技能库', category: '技能', emoji: '🧰', iconName: 'wrench', themeColor: 'var(--ds-accent)' },
  'skill_load': { label: '加载创作技能', category: '技能', emoji: '🧰', iconName: 'wrench', themeColor: 'var(--ds-accent)' },
  'skill_save': { label: '沉淀创作技能', category: '技能', emoji: '💾', iconName: 'wrench', themeColor: 'var(--ds-accent)' },
  'query_learning_method_cards': { label: '检索名作方法卡', category: '学习', emoji: '📇', iconName: 'messages', themeColor: 'var(--ds-success)' },
  'run_learn_pipeline': { label: '执行拆书学习流程', category: '拆书', emoji: '🧪', iconName: 'flask', themeColor: 'var(--ds-accent)' },

  // 联网与浏览器
  'web_search': { label: '全网资料搜索', category: '搜索', emoji: '🌐', iconName: 'search', themeColor: 'var(--ds-info)' },
  'hybrid_search': { label: '混合检索资料', category: '检索', emoji: '📚', iconName: 'search', themeColor: 'var(--ds-info)' },
  'browser.open_url': { label: '访问目标网页', category: '网页', emoji: '🔗', iconName: 'link', themeColor: 'var(--ds-info)' },
  'browser.read_page': { label: '提取网页正文', category: '阅读', emoji: '📄', iconName: 'scroll', themeColor: 'var(--ds-success)' },
  // 梨侧助手走的是点号工具名；不映射就会在工具卡上直接露出 `browser.interact` 这类内部名。
  'browser.list_tabs': { label: '查看浏览器标签', category: '网页', emoji: '🗂️', iconName: 'appstore', themeColor: 'var(--ds-info)' },
  'browser.close_tab': { label: '关闭网页', category: '网页', emoji: '✖️', iconName: 'delete', themeColor: 'var(--ds-text-tertiary)' },
  'browser.snapshot': { label: '查看页面可点元素', category: '网页', emoji: '🧭', iconName: 'target', themeColor: 'var(--ds-info)' },
  'browser.interact': { label: '操作网页', category: '网页', emoji: '🖱️', iconName: 'target', themeColor: 'var(--ds-warning)' },
  'browser.assert': { label: '核对页面结果', category: '网页', emoji: '✅', iconName: 'check-circle', themeColor: 'var(--ds-success)' },
  // P1-6：自动化四动作
  'browser.observe': { label: '查看页面状态', category: '网页', emoji: '👀', iconName: 'eye', themeColor: 'var(--ds-info)' },
  'browser.act': { label: '操作网页', category: '网页', emoji: '🖱️', iconName: 'target', themeColor: 'var(--ds-warning)' },
  'browser.extract': { label: '提取页面数据', category: '网页', emoji: '🧲', iconName: 'database', themeColor: 'var(--ds-success)' },
  'browser.screenshot': { label: '网页截图', category: '网页', emoji: '📸', iconName: 'image', themeColor: 'var(--ds-accent)' },

  // 认知记忆与系统
  'episodic_recall': { label: '调取创作记忆', category: '记忆', emoji: '🧠', iconName: 'brain', themeColor: 'var(--ds-accent)' },
  'episodic_record': { label: '沉淀创作记忆', category: '记忆', emoji: '🧠', iconName: 'brain', themeColor: 'var(--ds-accent)' },
  'navigate_to_page': { label: '导航工作区页面', category: '导航', emoji: '🧭', iconName: 'appstore', themeColor: 'var(--ds-text-tertiary)' },
  'terminal': { label: '系统安全指令', category: '系统', emoji: '⚙️', iconName: 'settings', themeColor: 'var(--ds-text-tertiary)' },

  // P1-3：DSH 原生工具（以前落到原始名 bash/read/write/...，用户看不懂）
  'bash': { label: '执行命令', category: '命令', emoji: '⌨️', iconName: 'terminal', themeColor: 'var(--ds-text-tertiary)' },
  'pwsh': { label: '执行命令', category: '命令', emoji: '⌨️', iconName: 'terminal', themeColor: 'var(--ds-text-tertiary)' },
  'shell': { label: '执行命令', category: '命令', emoji: '⌨️', iconName: 'terminal', themeColor: 'var(--ds-text-tertiary)' },
  'read': { label: '读取文件', category: '文件', emoji: '📄', iconName: 'scroll', themeColor: 'var(--ds-success)' },
  'read_file': { label: '读取文件', category: '文件', emoji: '📄', iconName: 'scroll', themeColor: 'var(--ds-success)' },
  'read_many_files': { label: '批量读取文件', category: '文件', emoji: '📚', iconName: 'scroll', themeColor: 'var(--ds-success)' },
  'write': { label: '写入文件', category: '文件', emoji: '💾', iconName: 'settings', themeColor: 'var(--ds-primary)' },
  'write_file': { label: '写入文件', category: '文件', emoji: '💾', iconName: 'settings', themeColor: 'var(--ds-primary)' },
  'edit': { label: '编辑文件', category: '文件', emoji: '📝', iconName: 'edit', themeColor: 'var(--ds-primary)' },
  'apply_patch': { label: '应用补丁', category: '文件', emoji: '🩹', iconName: 'edit', themeColor: 'var(--ds-primary)' },
  'grep': { label: '内容搜索', category: '检索', emoji: '🔍', iconName: 'search', themeColor: 'var(--ds-info)' },
  'glob': { label: '文件查找', category: '检索', emoji: '🗂️', iconName: 'search', themeColor: 'var(--ds-info)' },
  'search_files': { label: '文件查找', category: '检索', emoji: '🗂️', iconName: 'search', themeColor: 'var(--ds-info)' },
  'subagent': { label: '派生子代理', category: '子代理', emoji: '🧑‍💻', iconName: 'user', themeColor: 'var(--ds-accent)' },
  'subagent_fork': { label: '分叉子代理', category: '子代理', emoji: '🧬', iconName: 'user', themeColor: 'var(--ds-accent)' },
  'list_agents': { label: '查看子代理', category: '子代理', emoji: '👥', iconName: 'user', themeColor: 'var(--ds-accent)' },
  'subagent_list_agents': { label: '查看子代理', category: '子代理', emoji: '👥', iconName: 'user', themeColor: 'var(--ds-accent)' },
  'todo_write': { label: '更新任务清单', category: '任务', emoji: '✅', iconName: 'appstore', themeColor: 'var(--ds-success)' },
  'create_goal': { label: '建立目标', category: '目标', emoji: '🎯', iconName: 'target', themeColor: 'var(--ds-warning)' },
  'get_goal': { label: '查看目标', category: '目标', emoji: '🎯', iconName: 'target', themeColor: 'var(--ds-warning)' },
  'update_goal': { label: '更新目标', category: '目标', emoji: '🎯', iconName: 'target', themeColor: 'var(--ds-warning)' },
  'schedule_create': { label: '新建提醒', category: '提醒', emoji: '⏰', iconName: 'calendar', themeColor: 'var(--ds-info)' },
  'schedule_list': { label: '查看提醒', category: '提醒', emoji: '⏰', iconName: 'calendar', themeColor: 'var(--ds-info)' },
  'schedule_update': { label: '修改提醒', category: '提醒', emoji: '⏰', iconName: 'calendar', themeColor: 'var(--ds-info)' },
  'schedule_delete': { label: '删除提醒', category: '提醒', emoji: '🗑️', iconName: 'delete', themeColor: 'var(--ds-error)' },
  'workflow': { label: '运行工作流', category: '工作流', emoji: '🧭', iconName: 'appstore', themeColor: 'var(--ds-success)' },
  'present': { label: '投递成果物', category: '成果', emoji: '📦', iconName: 'appstore', themeColor: 'var(--ds-accent)' },
  'ask_user_question': { label: '向你提问', category: '交互', emoji: '❓', iconName: 'messages', themeColor: 'var(--ds-warning)' },
  'exit_plan_mode': { label: '计划审批', category: '计划', emoji: '🗺️', iconName: 'scroll', themeColor: 'var(--ds-accent)' },
  'run_code': { label: '运行代码', category: '代码', emoji: '#', iconName: 'terminal', themeColor: 'var(--ds-text-tertiary)' },

  // P0-1：梨最好食工具面（DSH 二开内核直接挂的 13 个 lzh_* 工具）
  // 不映射就会在工具卡上出现 `lzh_tools_call` 这类原始名，用户看不懂发生了什么。
  'lzh_query_novels': { label: '检索作品', category: '检索', emoji: '📚', iconName: 'search', themeColor: 'var(--ds-info)' },
  'lzh_list_chapters': { label: '读取章节目录', category: '检索', emoji: '📑', iconName: 'scroll', themeColor: 'var(--ds-info)' },
  'lzh_read_chapter': { label: '读取章节正文', category: '阅读', emoji: '📖', iconName: 'scroll', themeColor: 'var(--ds-success)' },
  'lzh_read_outline': { label: '读取大纲', category: '大纲', emoji: '🗂️', iconName: 'scroll', themeColor: 'var(--ds-primary)' },
  'lzh_list_characters': { label: '检索人物设定', category: '角色', emoji: '👤', iconName: 'user', themeColor: 'var(--ds-accent)' },
  'lzh_save_chapter_content': { label: '保存章节正文', category: '保存', emoji: '💾', iconName: 'settings', themeColor: 'var(--ds-primary)' },
  'lzh_update_outline': { label: '更新大纲', category: '大纲', emoji: '📝', iconName: 'edit', themeColor: 'var(--ds-primary)' },
  'lzh_browser_open': { label: '打开网页', category: '网页', emoji: '🔗', iconName: 'link', themeColor: 'var(--ds-info)' },
  'lzh_browser_read': { label: '读取网页正文', category: '阅读', emoji: '📄', iconName: 'scroll', themeColor: 'var(--ds-success)' },
  'lzh_browser_tabs': { label: '查看浏览器标签', category: '网页', emoji: '🗂️', iconName: 'appstore', themeColor: 'var(--ds-info)' },
  'lzh_browser_close': { label: '关闭网页', category: '网页', emoji: '✖️', iconName: 'delete', themeColor: 'var(--ds-text-tertiary)' },
  // P1-6：浏览器自动化四动作。不映射就会在工具卡上露 `lzh_browser_act` 这种内部名。
  'lzh_browser_observe': { label: '查看页面状态', category: '网页', emoji: '👀', iconName: 'eye', themeColor: 'var(--ds-info)' },
  'lzh_browser_act': { label: '操作网页', category: '网页', emoji: '🖱️', iconName: 'target', themeColor: 'var(--ds-warning)' },
  'lzh_browser_extract': { label: '提取页面数据', category: '网页', emoji: '🧲', iconName: 'database', themeColor: 'var(--ds-success)' },
  'lzh_browser_screenshot': { label: '网页截图', category: '网页', emoji: '📸', iconName: 'image', themeColor: 'var(--ds-accent)' },
  'lzh_tools_search': { label: '检索创作工具', category: '工具', emoji: '🧰', iconName: 'search', themeColor: 'var(--ds-accent)' },
  'lzh_tools_call': { label: '调用创作工具', category: '工具', emoji: '⚙️', iconName: 'settings', themeColor: 'var(--ds-accent)' },
  'skill': { label: '加载技能', category: '技能', emoji: '🧩', iconName: 'appstore', themeColor: 'var(--ds-accent)' },
};

/** 解析工具的友好语义化信息 */
export function getToolSemanticInfo(toolName: string): ToolSemanticInfo {
  const normalized = (toolName || '').trim();
  if (TOOL_SEMANTIC_MAP[normalized]) {
    return TOOL_SEMANTIC_MAP[normalized];
  }
  const dotNormalized = normalized.replace(/_/g, '.');
  if (TOOL_SEMANTIC_MAP[dotNormalized]) {
    return TOOL_SEMANTIC_MAP[dotNormalized];
  }
  const snakeNormalized = normalized.replace(/\./g, '_');
  if (TOOL_SEMANTIC_MAP[snakeNormalized]) {
    return TOOL_SEMANTIC_MAP[snakeNormalized];
  }

  // 规则化推导
  if (normalized.startsWith('query_') || normalized.startsWith('list_') || normalized.startsWith('get_')) {
    const rawTarget = normalized.replace(/^(query_|list_|get_)/, '').replace(/_/g, ' ');
    return { label: `查询${rawTarget}`, category: '检索', emoji: '🔍', iconName: 'search', themeColor: 'var(--ds-info)' };
  }
  if (normalized.startsWith('save_') || normalized.startsWith('update_') || normalized.includes('create')) {
    return { label: `写入${normalized.replace(/_/g, ' ')}`, category: '编辑', emoji: '📝', iconName: 'edit', themeColor: 'var(--ds-primary)' };
  }
  if (normalized.includes('delete') || normalized.includes('cleanup')) {
    return { label: `清理${normalized.replace(/_/g, ' ')}`, category: '清理', emoji: '🗑️', iconName: 'delete', themeColor: 'var(--ds-error)' };
  }
  return { label: normalized, category: '操作', emoji: '⚙️', iconName: 'settings', themeColor: 'var(--ds-text-tertiary)' };
}

/** 后端/内核给的 summary 偶尔是原始参数串（arguments={...} / name=deconstruct /
 * fusion read_x search_y），直接上屏很难看。命中原始形态就不用它，回落人话摘要。 */
export function isRawStepSummary(summary: string | undefined): boolean {
  if (!summary) return true;
  const t = summary.trim();
  if (!t) return true;
  if (/\barguments\s*=/.test(t)) return true;
  if (/^[a-z_]+=\[/.test(t)) return true;
  if (/=\[\{/.test(t)) return true;
  if (/'[a-z_]+':/.test(t)) return true;
  if (/^[a-z_]+=[^\s]+$/.test(t)) return true;
  if (/^[a-z][a-z0-9_]*(\s+[a-z][a-z0-9_]*(_[a-z0-9]+)+)+$/.test(t)) return true;
  if (/^\{/.test(t)) return true;
  return false;
}

/** 网关元工具的人话摘要：内层工具名映射 + 书名，不露原始参数 */
export function gatewayCallSummary(
  args: Record<string, unknown> | undefined,
): string {
  if (!args) return '';
  const inner = (args.name || args.tool || args.tool_name) as string | undefined;
  const innerArgs = (args.arguments && typeof args.arguments === 'object'
    ? (args.arguments as Record<string, unknown>)
    : args) as Record<string, unknown>;
  const book = (innerArgs.book_title || innerArgs.title) as string | undefined;
  const innerLabel = inner ? getToolSemanticInfo(String(inner)).label : '';
  const usableLabel = innerLabel && innerLabel !== String(inner) ? innerLabel : '';
  if (usableLabel && book) return `${usableLabel}《${book}》`;
  if (book) return `《${book}》`;
  if (usableLabel) return usableLabel;
  const skillName = (args.name && !innerArgs.book_title) ? String(args.name) : '';
  if (skillName && /^[a-z][a-z0-9_-]*$/.test(skillName)) return skillName;
  return '';
}

/** 智能推导步骤的精简人话总结，拒绝机械化冗余 */
export function getFriendlySummary(
  info: ToolSemanticInfo,
  tc: { arguments?: Record<string, unknown>; message?: string; result?: string; status?: string }
): string {
  if (tc.message && !isRawStepSummary(tc.message) && tc.message !== tc.result && !tc.message.includes('完成') && !tc.message.endsWith('…')) {
    // 后端偶尔把「原始工具名 + 状态词」当 message 抛过来（实测："navigate_to_page 失败"）。
    // 那既不人话、又和右侧状态微标**重复显示失败**。这里逐条剔掉：原始 snake_case 工具名、
    // 纯状态词；剔完还剩内容才用它，否则往下走（由状态微标表达结果）。
    const cleaned = tc.message
      .replace(/\b[a-z][a-z0-9]*(?:_[a-z0-9]+){1,}\b/gi, '')      // navigate_to_page 这类原始工具名
      .replace(/^(失败|成功|完成|异常|错误|error|failed)$/i, '')     // 整句只是状态词
      .replace(/\s{2,}/g, ' ')
      .trim();
    if (cleaned) return cleaned;
  }
  if (tc.status === 'running') {
    return info.label === '向你提问' ? '等你回答' : '执行中…';
  }
  if (tc.status === 'error') {
    // 有真实错误详情就显示详情；没有就**返回空**——状态微标已经写着「失败」，
    // 再补一句「执行失败」就是同一行里说两遍。
    const detail = typeof (tc as { error?: unknown }).error === 'string' ? String((tc as { error?: unknown }).error).trim() : '';
    return detail ? detail.slice(0, 80) : '';
  }

  const rawRes = tc.result;
  if (!rawRes) {
    if (tc.arguments && Object.keys(tc.arguments).length > 0) {
      if (tc.arguments.keyword) return `检索关键字：“${tc.arguments.keyword}”`;
      if (tc.arguments.title) return `目标：《${tc.arguments.title}》`;
      if (tc.arguments.chapter_number) return `定位第 ${tc.arguments.chapter_number} 章`;
    }
    return `${info.label}完成`;
  }

  // 若结果为 JSON 结构，提取人类友好的关键指标
  try {
    const parsed = typeof rawRes === 'string' && (rawRes.startsWith('{') || rawRes.startsWith('[')) ? JSON.parse(rawRes) : rawRes;
    if (Array.isArray(parsed)) {
      return `已读取 ${parsed.length} 项数据`;
    }
    const payload = (parsed && typeof parsed === 'object' && typeof parsed.data === 'object' && parsed.data !== null) ? parsed.data : parsed;
    if (payload && typeof payload === 'object') {
      if (payload.action === 'a2ui' && payload.a2ui_type === 'confirm_delete_novels') {
        const targetTitle = payload.novels?.[0]?.title;
        return targetTitle ? `已弹出《${targetTitle}》删除确认面板` : '已弹出删除确认面板';
      }
      if (payload.message && typeof payload.message === 'string' && !payload.message.startsWith('{')) return payload.message;
      if (payload.notification_message && typeof payload.notification_message === 'string') return payload.notification_message;
      if (payload.direct_response && typeof payload.direct_response === 'string') {
        const firstLine = payload.direct_response.split('\n')[0].trim();
        if (firstLine.length > 50) return firstLine.slice(0, 50) + '…';
        return firstLine;
      }
      if (payload.total !== undefined) return `已检索到 ${payload.total} 项内容`;
      if (payload.count !== undefined) return `共检索到 ${payload.count} 项`;
      if (payload.novels && Array.isArray(payload.novels)) return `匹配到 ${payload.novels.length} 部小说作品`;
      if (payload.chapters && Array.isArray(payload.chapters)) return `已读取 ${payload.chapters.length} 个章节`;
    }
  } catch {
    // 忽略解析错误，回退文本截断
  }

  if (typeof rawRes === 'string') {
    const clean = rawRes.replace(/[\r\n]+/g, ' ').trim();
    // 严禁将原始 JSON 暴露在操作摘要中
    if (clean.startsWith('{') || clean.startsWith('[')) {
      return `${info.label}已执行`;
    }
    if (clean.length > 60) return clean.slice(0, 60) + '…';
    if (clean) return clean;
  }
  return `${info.label}已完成`;
}

export const TOOL_ICONS: Record<string, string> = {
  'character': 'user', 'outline': 'scroll', 'foreshadowing': 'flag',
  'world': 'globe', 'timeline': 'calendar', 'relationship': 'link',
  'story': 'flask', 'revision': 'wrench', 'meme': 'messages',
  'narrative': 'ruler', 'style': 'search', 'strategy': 'target',
  'search': 'search', 'memory': 'brain', 'emotion': 'trending',
  'frontend': 'appstore', 'default': 'settings',
};

export const PERMISSION_COLORS: Record<string, string> = {
  READ: 'var(--ds-success)', WRITE: 'var(--ds-info)', DELETE: 'var(--ds-error)', SYSTEM: 'var(--ds-accent)',
};

export interface WebSearchResultItem {
  title?: string;
  url?: string;
  snippet?: string;
  domain?: string;
}

/**
 * 网页检索结果卡片（仿 Kimi: 🔍 搜索网页 (N 个结果) ∨）
 * 包含 Favicon、标题链接、右对齐域名与极简折叠交互
 */
export function WebSearchResultsBlock({
  results = [],
  query,
  isDark: _isDark,
  defaultExpanded = false,
}: {
  results: WebSearchResultItem[];
  query?: string;
  isDark: boolean;
  defaultExpanded?: boolean;
}) {
  const [expanded, setExpanded] = useState(defaultExpanded);

  if (!results || results.length === 0) return null;

  return (
    <div
      style={{
        margin: '6px 0',
        borderRadius: 8,
        background: 'var(--ds-surface-hover)',
        border: '1px solid var(--ds-border)',
        overflow: 'hidden',
        fontSize: 12,
        transition: 'all 0.2s ease',
      }}
    >
      {/* 折叠触发栏（仿 Kimi: 🔍 搜索网页 (N 个结果) ∨） */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '6px 10px',
          cursor: 'pointer',
          userSelect: 'none',
          background: 'var(--ds-surface-selected)',
        }}
        onClick={() => setExpanded((p) => !p)}
        title={expanded ? '点击收起搜索结果' : '点击展开搜索结果'}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, flex: 1 }}>
          <span style={{ fontSize: 13, color: 'var(--ds-info)' }}>🔍</span>
          <span style={{ fontWeight: 600, color: 'var(--ds-info)', fontSize: 12 }}>
            搜索网页
          </span>
          {query && (
            <span
              style={{
                fontSize: 11,
                color: 'var(--ds-text-secondary)',
                maxWidth: 180,
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
            >
              “{query}”
            </span>
          )}
          <span
            style={{
              fontSize: 10.5,
              padding: '1px 6px',
              borderRadius: 4,
              background: 'var(--ds-surface-selected)',
              color: 'var(--ds-info)',
              fontWeight: 500,
            }}
          >
            {results.length} 个结果
          </span>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
          <span style={{ fontSize: 11, color: 'var(--ds-info)' }}>
            {expanded ? '收起 ↑' : '展开列表 ↓'}
          </span>
        </div>
      </div>

      {/* 展开态：Kimi 风格列表项（Favicon + 标题 + 右对齐域名） */}
      {expanded && (
        <div
          style={{
            padding: '6px 8px',
            display: 'flex',
            flexDirection: 'column',
            gap: 4,
            maxHeight: 280,
            overflowY: 'auto',
          }}
        >
          {results.map((item, idx) => {
            let domain = item.domain || '';
            if (!domain && item.url) {
              try {
                domain = new URL(item.url).hostname.replace(/^www\./, '');
              } catch {
                domain = '';
              }
            }
            const title = item.title || item.url || `网页来源 ${idx + 1}`;
            const faviconUrl = domain ? `https://www.google.com/s2/favicons?domain=${domain}&sz=32` : null;

            return (
              <a
                key={idx}
                href={item.url || '#'}
                target="_blank"
                rel="noopener noreferrer"
                onClick={(e) => {
                  if (!item.url) e.preventDefault();
                }}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 8,
                  padding: '5px 8px',
                  borderRadius: 6,
                  textDecoration: 'none',
                  color: 'inherit',
                  background: 'var(--ds-surface-hover)',
                  border: '1px solid var(--ds-border)',
                  transition: 'background 0.15s ease',
                }}
                onMouseEnter={(e) => {
                  (e.currentTarget as HTMLElement).style.background = 'var(--ds-surface-selected)';
                }}
                onMouseLeave={(e) => {
                  (e.currentTarget as HTMLElement).style.background = 'var(--ds-surface-hover)';
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, flex: 1 }}>
                  {faviconUrl ? (
                    <img
                      src={faviconUrl}
                      alt=""
                      style={{ width: 14, height: 14, borderRadius: 2, flexShrink: 0 }}
                      onError={(e) => {
                        (e.currentTarget as HTMLElement).style.display = 'none';
                      }}
                    />
                  ) : (
                    <span style={{ fontSize: 12, flexShrink: 0 }}>🌐</span>
                  )}
                  <span
                    style={{
                      fontSize: 11.5,
                      fontWeight: 500,
                      color: 'var(--ds-text-primary)',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                    }}
                    title={title}
                  >
                    {title}
                  </span>
                </div>

                {domain && (
                  <span
                    style={{
                      fontSize: 10,
                      color: 'var(--ds-text-tertiary)',
                      flexShrink: 0,
                      fontFamily: 'Consolas, monospace',
                    }}
                  >
                    {domain}
                  </span>
                )}
              </a>
            );
          })}
        </div>
      )}
    </div>
  );
}

/**
 * 代码与脚本调用呈现（仿 Kimi: Request 高亮代码块 + Response 紧凑输出）
 * 彻底消除 raw JSON 裸露
 */
export function CodeExecutionBlock({
  requestContent,
  responseContent,
  language = 'python',
  status = 'success',
  isDark = false,
}: {
  requestContent: string;
  responseContent?: string;
  language?: string;
  status?: string;
  isDark?: boolean;
}) {
  const [reqCopied, setReqCopied] = useState(false);
  const [resCopied, setResCopied] = useState(false);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginTop: 4 }}>
      {/* Request 区域 */}
      <div
        style={{
          borderRadius: 6,
          background: 'var(--ds-surface)',
          border: '1px solid var(--ds-border)',
          overflow: 'hidden',
          fontFamily: 'Consolas, Monaco, "Courier New", monospace',
        }}
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '4px 10px',
            background: 'var(--ds-surface-secondary)',
            borderBottom: '1px solid var(--ds-border)',
            fontSize: 11,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <span
              style={{
                fontSize: 10,
                fontWeight: 600,
                padding: '1px 5px',
                borderRadius: 3,
                background: 'var(--ds-surface-selected)',
                color: 'var(--ds-info)',
              }}
            >
              Request
            </span>
            <span style={{ color: 'var(--ds-text-tertiary)', fontSize: 10.5 }}>{language}</span>
          </div>
          <button
            type="button"
            style={{
              border: 'none',
              background: 'transparent',
              color: 'var(--ds-text-tertiary)',
              cursor: 'pointer',
              fontSize: 10.5,
            }}
            onClick={(e) => {
              e.stopPropagation();
              navigator.clipboard.writeText(requestContent);
              setReqCopied(true);
              setTimeout(() => setReqCopied(false), 1500);
            }}
          >
            {reqCopied ? '✓ 已复制' : '复制'}
          </button>
        </div>
        <div style={{ padding: '8px 10px', fontSize: 11.5, maxHeight: 220, overflowY: 'auto' }}>
          <Highlight theme={isDark ? themes.vsDark : themes.vsLight} code={requestContent.trimEnd()} language={language || 'text'}>
            {({ tokens, getLineProps, getTokenProps }) => (
              <pre style={{ margin: 0, color: 'var(--ds-text-primary)', whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>
                <code>
                  {tokens.map((line, i) => (
                    <div key={i} {...getLineProps({ line })}>
                      {line.map((token, key) => (
                        <span key={key} {...getTokenProps({ token })} />
                      ))}
                    </div>
                  ))}
                </code>
              </pre>
            )}
          </Highlight>
        </div>
      </div>

      {/* Response 区域 */}
      {responseContent && (
        <div
          style={{
            borderRadius: 6,
            background: 'var(--ds-surface)',
            border: '1px solid var(--ds-border)',
            overflow: 'hidden',
            fontFamily: 'Consolas, Monaco, "Courier New", monospace',
          }}
        >
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              padding: '4px 10px',
              background: 'var(--ds-surface-secondary)',
              borderBottom: '1px solid var(--ds-border)',
              fontSize: 11,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <span
                style={{
                  fontSize: 10,
                  fontWeight: 600,
                  padding: '1px 5px',
                  borderRadius: 3,
                  background: 'var(--ds-surface-hover)',
                  color: status === 'error' ? 'var(--ds-error)' : 'var(--ds-success)',
                }}
              >
                Response
              </span>
              <span style={{ color: 'var(--ds-text-tertiary)', fontSize: 10.5 }}>
                {status === 'error' ? 'Error' : '200 OK'}
              </span>
            </div>
            <button
              type="button"
              style={{
                border: 'none',
                background: 'transparent',
                color: 'var(--ds-text-tertiary)',
                cursor: 'pointer',
                fontSize: 10.5,
              }}
              onClick={(e) => {
                e.stopPropagation();
                navigator.clipboard.writeText(responseContent);
                setResCopied(true);
                setTimeout(() => setResCopied(false), 1500);
              }}
            >
              {resCopied ? '✓ 已复制' : '复制'}
            </button>
          </div>
          <div style={{ padding: '8px 10px', fontSize: 11.5, maxHeight: 200, overflowY: 'auto' }}>
            <pre style={{ margin: 0, color: status === 'error' ? 'var(--ds-error)' : 'var(--ds-text-primary)', whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>
              {responseContent}
            </pre>
          </div>
        </div>
      )}
    </div>
  );
}

/**
 * 业务数据结构化展示卡片（告别 raw JSON 裸露）
 */
export function StructuredCrudBlock({
  st,
  isDark: _isDark,
}: {
  st: ChatToolCallEntry;
  isDark: boolean;
}) {
  const [showRawJson, setShowRawJson] = useState(false);
  const [resultExpanded, setResultExpanded] = useState(false);
  const args = st.arguments || {};
  const argKeys = Object.keys(args);
  const argEntries = argKeys.filter((k) => args[k] !== undefined && args[k] !== null && args[k] !== '');

  let parsedResult: any = null;
  let isJsonResult = false;
  if (st.result) {
    try {
      parsedResult = typeof st.result === 'string' && (st.result.startsWith('{') || st.result.startsWith('['))
        ? JSON.parse(st.result)
        : st.result;
      isJsonResult = typeof parsedResult === 'object' && parsedResult !== null;
    } catch {
      parsedResult = st.result;
    }
  }

  return (
    <div
      style={{
        padding: '6px 8px',
        borderRadius: 6,
        background: 'var(--ds-surface)',
        border: '1px solid var(--ds-border)',
        fontSize: 11,
      }}
    >
      {/* 结构化参数胶囊 */}
      {argEntries.length > 0 && (
        <div style={{ marginBottom: 6 }}>
          <div style={{ fontSize: 10, color: 'var(--ds-text-tertiary)', marginBottom: 3, fontWeight: 500 }}>
            执行参数
          </div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
            {argEntries.map((k) => {
              const val = args[k];
              const valStr = typeof val === 'object' ? JSON.stringify(val) : String(val);
              return (
                <span
                  key={k}
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 3,
                    padding: '2px 6px',
                    borderRadius: 4,
                    background: 'var(--ds-surface-hover)',
                    border: '1px solid var(--ds-border)',
                    fontSize: 10.5,
                  }}
                >
                  <span style={{ color: 'var(--ds-text-secondary)', fontWeight: 600 }}>{k}:</span>
                  <span
                    style={{
                      color: 'var(--ds-text-primary)',
                      maxWidth: 160,
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                    }}
                    title={valStr}
                  >
                    {valStr}
                  </span>
                </span>
              );
            })}
          </div>
        </div>
      )}

      {/* 结构化返回数据 */}
      {st.result && (
        <div style={{ marginTop: 4 }}>
          <div style={{ fontSize: 10, color: 'var(--ds-text-tertiary)', marginBottom: 2, fontWeight: 500 }}>
            返回结果
          </div>
          {Array.isArray(parsedResult) ? (
            <div
              style={{
                padding: '4px 8px',
                borderRadius: 4,
                background: 'var(--ds-surface-hover)',
                color: 'var(--ds-success)',
                fontSize: 11,
              }}
            >
              共包含 {parsedResult.length} 项数据记录
            </div>
          ) : isJsonResult && parsedResult.message ? (
            <div
              style={{
                padding: '4px 8px',
                borderRadius: 4,
                background: 'var(--ds-surface-hover)',
                color: 'var(--ds-text-primary)',
                fontSize: 11,
              }}
            >
              {parsedResult.message}
            </div>
          ) : (
            <div>
              <div
                style={{
                  padding: '4px 8px',
                  borderRadius: 4,
                  background: 'var(--ds-surface-hover)',
                  color: 'var(--ds-text-secondary)',
                  fontSize: 11,
                  maxHeight: resultExpanded ? 400 : 140,
                  overflowY: 'auto',
                  whiteSpace: 'pre-wrap',
                  wordBreak: 'break-all',
                }}
              >
                {typeof st.result === 'string' && st.result.length > 500 && !resultExpanded
                  ? `${st.result.slice(0, 500)}...`
                  : st.result}
              </div>
              {typeof st.result === 'string' && st.result.length > 500 && (
                <div style={{ marginTop: 2, display: 'flex', justifyContent: 'flex-end' }}>
                  <button
                    type="button"
                    style={{
                      border: 'none',
                      background: 'transparent',
                      color: 'var(--ds-primary)',
                      cursor: 'pointer',
                      fontSize: 10,
                      padding: '1px 4px',
                    }}
                    onClick={(e) => {
                      e.stopPropagation();
                      setResultExpanded((prev) => !prev);
                    }}
                  >
                    {resultExpanded ? '收起长文本 ↑' : `展开完整结果 (共 ${st.result.length} 字) ↓`}
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* 异常信息 */}
      {st.error && (
        <div
          style={{
            marginTop: 4,
            padding: '4px 8px',
            borderRadius: 4,
            background: 'var(--ds-surface-hover)',
            border: '1px solid var(--ds-border)',
            color: 'var(--ds-error)',
            fontSize: 11,
          }}
        >
          <strong>执行异常：</strong>{st.error}
        </div>
      )}

      {/* 开发者底层调试折叠开关 */}
      <div style={{ marginTop: 6, display: 'flex', justifyContent: 'flex-end' }}>
        <button
          type="button"
          style={{
            border: 'none',
            background: 'transparent',
            color: 'var(--ds-text-tertiary)',
            cursor: 'pointer',
            fontSize: 10,
            padding: '1px 4px',
          }}
          onClick={(e) => {
            e.stopPropagation();
            setShowRawJson((prev) => !prev);
          }}
        >
          {showRawJson ? '收起底层调试 JSON ↑' : '查看底层调试 JSON ↓'}
        </button>
      </div>

      {showRawJson && (
        <div
          style={{
            marginTop: 4,
            padding: 6,
            borderRadius: 4,
            background: 'var(--ds-surface-hover)',
            fontSize: 10,
            fontFamily: 'Consolas, monospace',
            maxHeight: 160,
            overflowY: 'auto',
          }}
        >
          <pre style={{ margin: 0, whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>
            {JSON.stringify({ arguments: st.arguments, result: st.result, error: st.error }, null, 2)}
          </pre>
        </div>
      )}
    </div>
  );
}

/**
 * 产出物卡片（仿 Antigravity / Canvas Artifacts: 独立版本卡片与操作）
 */
export function ArtifactDeliverableBlock({
  title,
  fileType = '文件',
  versionText = '1 / 1',
  summary,
  content,
  isDark: _isDark,
  onOpenCanvas,
}: {
  title: string;
  fileType?: string;
  versionText?: string;
  summary?: string;
  content?: string;
  isDark: boolean;
  onOpenCanvas?: () => void;
}) {
  const [copied, setCopied] = useState(false);

  return (
    <div
      style={{
        margin: '6px 0',
        padding: '8px 12px',
        borderRadius: 8,
        background: 'var(--ds-surface-hover)',
        border: '1px solid var(--ds-border)',
        fontSize: 12,
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'space-between',
        gap: 8,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0, flex: 1 }}>
        <span style={{ fontSize: 16 }}>📦</span>
        <div style={{ minWidth: 0, flex: 1 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <span style={{ fontWeight: 600, color: 'var(--ds-text-primary)', fontSize: 12.5 }}>
              {title}
            </span>
            <span
              style={{
                fontSize: 10,
                padding: '1px 5px',
                borderRadius: 3,
                background: 'var(--ds-surface-selected)',
                color: 'var(--ds-accent)',
                fontWeight: 500,
              }}
            >
              {fileType}
            </span>
            <span style={{ fontSize: 10, color: 'var(--ds-text-tertiary)' }}>
              &lt; {versionText} &gt;
            </span>
          </div>
          {summary && (
            <div
              style={{
                fontSize: 11,
                color: 'var(--ds-text-tertiary)',
                marginTop: 2,
                overflow: 'hidden',
                textOverflow: 'ellipsis',
                whiteSpace: 'nowrap',
              }}
            >
              {summary}
            </div>
          )}
        </div>
      </div>

      <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
        {content && (
          <button
            type="button"
            style={{
              padding: '2px 8px',
              borderRadius: 4,
              border: '1px solid var(--ds-border)',
              background: 'var(--ds-surface)',
              color: 'var(--ds-text-primary)',
              fontSize: 11,
              cursor: 'pointer',
            }}
            onClick={() => {
              navigator.clipboard.writeText(content);
              setCopied(true);
              setTimeout(() => setCopied(false), 1500);
            }}
          >
            {copied ? '✓ 已复制' : '复制全文'}
          </button>
        )}
        {onOpenCanvas && (
          <button
            type="button"
            style={{
              padding: '2px 8px',
              borderRadius: 4,
              border: 'none',
              background: 'var(--ds-accent)',
              color: 'var(--ds-text-inverse)',
              fontSize: 11,
              cursor: 'pointer',
              fontWeight: 500,
            }}
            onClick={onOpenCanvas}
          >
            在画布中打开
          </button>
        )}
      </div>
    </div>
  );
}

/**
 * 自适应步骤详情分发器：Terminal / Search / Code-Script / Structured-CRUD
 */
export function AdaptiveStepDetail({
  st,
  isDark,
}: {
  st: ChatToolCallEntry;
  isDark: boolean;
}) {
  const isTerminal =
    st.name === 'terminal' ||
    st.name === 'bash' ||
    st.name === 'pwsh' ||
    st.name === 'cmd' ||
    st.name === 'shell' ||
    st.name.startsWith('terminal_') ||
    st.name.endsWith('.terminal') ||
    st.name.endsWith('_terminal');
  const isSearch = st.name === 'web_search' || st.name === 'hybrid_search' || st.name.startsWith('reach_') || st.name.startsWith('browser.');

  const args = st.arguments || {};
  const codeContent = typeof args.code === 'string' ? args.code
    : typeof args.script === 'string' ? args.script
    : typeof args.python_code === 'string' ? args.python_code
    : typeof args.content === 'string' && (args.content.includes('def ') || args.content.includes('import ') || args.content.includes('class ') || args.content.includes('function ') || args.content.includes('const ')) ? args.content
    : null;

  const isCodeOrScript = !isTerminal && (!!codeContent || st.name.includes('python') || st.name.includes('script') || st.name.includes('code') || st.name.includes('mcp'));

  // 1. 终端指令（Mini-Terminal 控制台）
  if (isTerminal) {
    let termData: { stdout?: string; stderr?: string; returncode?: number; command?: string } | null = null;
    if (st.result) {
      try {
        termData = typeof st.result === 'string' ? JSON.parse(st.result) : st.result;
      } catch {
        termData = { stdout: String(st.result) };
      }
    }
    if (termData && termData.returncode === undefined) {
      const metaCode = (st.meta as any)?.exitCode ?? (st.meta as any)?.returncode ?? st.exitCode;
      if (typeof metaCode === 'number') {
        termData.returncode = metaCode;
      }
    }
    return (
      <div
        style={{
          marginTop: 6,
          borderRadius: 6,
          background: 'var(--ds-surface)',
          border: '1px solid var(--ds-border)',
          overflow: 'hidden',
          fontFamily: 'var(--ds-font-mono)',
        }}
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '4px 10px',
            background: 'var(--ds-canvas-secondary)',
            borderBottom: '1px solid var(--ds-border)',
            fontSize: 11,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, color: 'var(--ds-text-secondary)' }}>
            <span style={{ color: 'var(--ds-accent)' }}>$</span>
            <span style={{ color: 'var(--ds-text-primary)' }}>
              {String(args.command || args.script || termData?.command || st.name)}
            </span>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            {termData?.returncode !== undefined && (
              <span
                style={{
                  fontSize: 10,
                  padding: '1px 5px',
                  borderRadius: 3,
                  background: termData.returncode === 0 ? 'var(--ds-success-soft)' : 'var(--ds-error-soft)',
                  color: termData.returncode === 0 ? 'var(--ds-success)' : 'var(--ds-error)',
                }}
              >
                exit: {termData.returncode}
              </span>
            )}
            <button
              type="button"
              style={{
                border: 'none',
                background: 'transparent',
                color: 'var(--ds-text-secondary)',
                cursor: 'pointer',
                fontSize: 10.5,
              }}
              onClick={(e) => {
                e.stopPropagation();
                navigator.clipboard.writeText(termData?.stdout || termData?.stderr || '');
              }}
            >
              复制
            </button>
          </div>
        </div>
        <div style={{ padding: '8px 10px', fontSize: 11.5, maxHeight: 200, overflowY: 'auto' }}>
          {termData?.stdout && (
            <pre style={{ margin: 0, color: 'var(--ds-text-primary)', whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>
              {termData.stdout}
            </pre>
          )}
          {termData?.stderr && (
            <pre style={{ margin: 0, color: 'var(--ds-error)', whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>
              {termData.stderr}
            </pre>
          )}
          {!termData?.stdout && !termData?.stderr && (
            <span style={{ color: 'var(--ds-text-tertiary)' }}>(命令已执行完成，无输出)</span>
          )}
        </div>
      </div>
    );
  }

  // 2. 联网搜索结果
  if (isSearch) {
    let searchItems: WebSearchResultItem[] = [];
    if (st.result) {
      try {
        const parsed = typeof st.result === 'string' ? JSON.parse(st.result) : st.result;
        if (Array.isArray(parsed)) {
          searchItems = parsed.map((item: any) => ({
            title: item.title || item.name || item.text,
            url: item.url || item.link,
            snippet: item.snippet || item.desc,
          }));
        } else if (parsed && Array.isArray(parsed.results)) {
          searchItems = parsed.results.map((item: any) => ({
            title: item.title || item.name,
            url: item.url || item.link,
            snippet: item.snippet,
          }));
        }
      } catch {
        const urls = st.result.match(/https?:\/\/[^\s"'<>]+/g);
        if (urls && urls.length > 0) {
          searchItems = urls.map((u) => ({ title: u, url: u }));
        }
      }
    }
    const query = typeof args.keyword === 'string' ? args.keyword
      : typeof args.query === 'string' ? args.query
      : undefined;

    if (searchItems.length > 0) {
      return (
        <div style={{ marginTop: 6 }}>
          <WebSearchResultsBlock results={searchItems} query={query} isDark={isDark} defaultExpanded={true} />
        </div>
      );
    }
  }

  // 3. 代码 / 脚本 / MCP 执行 (Request & Response)
  if (isCodeOrScript && codeContent) {
    const lang = st.name.includes('python') ? 'python'
      : st.name.includes('bash') || st.name.includes('sh') ? 'bash'
      : (codeContent.includes('import React') || codeContent.includes('interface ')) ? 'typescript'
      : 'python';

    return (
      <div style={{ marginTop: 6 }}>
        <CodeExecutionBlock
          requestContent={codeContent}
          responseContent={st.result || (st.error ? `Error: ${st.error}` : undefined)}
          language={lang}
          status={st.status}
          isDark={isDark}
        />
      </div>
    );
  }

  // 4. 业务数据 CRUD (结构化展示)
  return (
    <div style={{ marginTop: 6 }}>
      <StructuredCrudBlock st={st} isDark={isDark} />
    </div>
  );
}

/**
 * 步骤行单行摘要的工具链（Aris 面板优化 P1-1）：语义标签按序去重相邻重复，
 * 「读章节 → 查记忆 → 写文件」一眼看出调了什么；原始工具名仍只进展开详情。
 */
export function stepChainLabel(toolNames: string[]): string {
  const labels: string[] = [];
  for (const name of toolNames) {
    const label = getToolSemanticInfo(name).label;
    if (label && labels[labels.length - 1] !== label) labels.push(label);
  }
  return labels.join(' → ');
}

export interface ExecutionProcessBlockProps {
  toolCalls?: ChatToolCallEntry[];
  toolProgress?: { tool: string; status: string; message: string; timestamp: number };
  isDark: boolean;
  isStreaming?: boolean;
}

/**
 * 一体化任务执行流程块（仿 Trae / WorkBuddy 极简精致卡片）
 * 彻底消除双卡片并排与英文函数名堆叠，所有步骤归纳为一个结构化折叠单元
 */
export function ExecutionProcessBlock({
  toolCalls = [],
  toolProgress,
  isDark,
  isStreaming = false,
}: ExecutionProcessBlockProps) {
  const [expanded, setExpanded] = useState(false);
  const [expandedStepId, setExpandedStepId] = useState<string | null>(null);

  // 合并并去重 toolCalls 与 toolProgress
  const steps = useMemo(() => {
    const list: Array<ChatToolCallEntry & { isLiveProgress?: boolean }> = [...toolCalls];
    if (toolProgress && (toolProgress.status === 'starting' || toolProgress.status === 'running' || toolProgress.status === 'searching')) {
      const matchIdx = list.findIndex(
        (t) => t.name === toolProgress.tool && (t.status === 'running' || !t.result)
      );
      if (matchIdx >= 0) {
        // 与已存在的 running 项融合，不产生第二个卡片
        list[matchIdx] = {
          ...list[matchIdx],
          message: toolProgress.message || list[matchIdx].message,
          status: 'running',
        };
      } else {
        // 作为新增进行中的步骤
        list.push({
          id: `live-${Date.now()}`,
          name: toolProgress.tool,
          arguments: {},
          message: toolProgress.message,
          status: 'running',
          isLiveProgress: true,
        });
      }
    }
    return list;
  }, [toolCalls, toolProgress]);

  // T-464（对齐 DSH 本体 D1-3 / T-441）：工具卡片结构性默认保持折叠，
  // 失败不强制摊开；可发现性由红色状态图标、错误胶囊与首行中性摘要保证，展开权归用户。
  const hasError = steps.some((s) => s.status === 'error');
  const failedStep = steps.find((s) => s.status === 'error');
  const failedInfo = failedStep ? stepFailureOf(failedStep) : null;

  if (steps.length === 0) return null;

  const isRunning = steps.some((s) => s.status === 'running') || isStreaming;
  const completedCount = steps.filter((s) => s.status === 'success' || s.result).length;
  const totalCount = steps.length;

  // 总耗时估算
  const totalDurationMs = steps.reduce((acc, cur) => acc + (cur.duration_ms || 0), 0);
  const durationText = totalDurationMs > 0
    ? totalDurationMs < 1000
      ? `${Math.round(totalDurationMs)}ms`
      : `${(totalDurationMs / 1000).toFixed(1)}s`
    : '';

  // ---- DSH 风格步骤行：按「步骤类型 × 阶段」合成一句话，取代自造的「任务执行中」 ----
  // 例：正在搜索网页 / 已读取文件并搜索网页（文案逐字取自 DSH 的 stepProcess 语言包）
  const stepKinds = steps.map((s) => stepKindFromToolName(s.name));
  const uniqueKinds = Array.from(new Set(stepKinds));
  const stepPhase: StepPhase = isRunning ? 'running' : 'done';
  const stepLine = mergeStepTexts(stepPhase, uniqueKinds);
  // 领头图标取「正在跑的那一步」，没有则取最后一步（DSH 也是显示当前步骤的图标）
  const runningIdx = steps.findIndex((s) => s.status === 'running');
  const leadKind = runningIdx >= 0 ? stepKinds[runningIdx] : (stepKinds[stepKinds.length - 1] || 'tools');

  return (
    <div
      style={{
        margin: '6px 0',
        borderRadius: 8,
        background: 'var(--ds-surface-hover)',
        border: '1px solid var(--ds-border)',
        borderLeft: isRunning
          ? '3px solid var(--ds-info)'
          : hasError
          ? '3px solid var(--ds-error)'
          : '3px solid var(--ds-success)',
        fontSize: 12,
        lineHeight: 1.5,
        overflow: 'hidden',
        transition: 'all 0.2s ease',
      }}
    >
      {/* 头部摘要栏（极简胶囊） */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '6px 10px',
          background: 'var(--ds-surface-hover)',
          cursor: 'pointer',
          userSelect: 'none',
        }}
        onClick={() => setExpanded((prev) => !prev)}
        title={expanded ? '点击收起步骤详情' : '点击展开步骤详情'}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'nowrap', minWidth: 0, flex: 1 }}>
          {isRunning ? (
            <span
              style={{
                display: 'inline-block',
                width: 7,
                height: 7,
                borderRadius: '50%',
                background: 'var(--ds-info)',
                animation: 'aiPulse 1s infinite',
              }}
            />
          ) : hasError ? (
            // 图标而非 emoji（DSH 用图标组件；emoji 在本项目里是 UI 红线）
            <Icon name="x-circle" size={13} style={{ color: 'var(--ds-error)', flexShrink: 0 }} />
          ) : (
            <Icon name="check-circle" size={13} style={{ color: 'var(--ds-success)', flexShrink: 0 }} />
          )}

          {/* 当前步骤图标（DSH：显示正在执行的那类步骤的图标） */}
          <Icon
            name={STEP_ICON[leadKind]}
            size={13}
            style={{ color: 'var(--ds-text-secondary)', flexShrink: 0 }}
          />

          {/* 状态主文案：DSH 的步骤行（准备/正在/已完成 + 类型），不再用自造的「任务执行中」 */}
          <span style={{ fontWeight: 600, color: 'var(--ds-text-primary)', fontSize: 12 }}>
            {stepLine}
          </span>

          {/* 步骤计数胶囊（仿 Trae: [1] 执行工具 1 次） */}
          <span
            style={{
              fontSize: 10.5,
              padding: '1px 6px',
              borderRadius: 4,
              background: 'var(--ds-surface-selected)',
              color: 'var(--ds-text-secondary)',
              fontWeight: 500,
            }}
          >
            {totalCount} 个操作{completedCount < totalCount && isRunning ? ` (${completedCount}/${totalCount})` : ''}{durationText ? ` · ${durationText}` : ''}
          </span>

          {/* P1-1 单行摘要工具链：不展开也看得出调了什么（成败/耗时在左侧状态与胶囊里） */}
          <span
            data-testid="execution-steps-chain"
            title={stepChainLabel(steps.map((s) => s.name))}
            style={{
              fontSize: 11.5,
              color: 'var(--ds-text-tertiary)',
              minWidth: 0,
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
          >
            {stepChainLabel(steps.map((s) => s.name))}
          </span>
        </div>

        {/* 右侧展开收起按钮 */}
        <span
          style={{
            fontSize: 11,
            color: 'var(--ds-text-tertiary)',
            display: 'inline-flex',
            alignItems: 'center',
            gap: 2,
            transition: 'color 0.15s ease',
          }}
        >
          {expanded ? '收起 ↑' : `展开明细 (${totalCount}) ↓`}
        </span>
      </div>

      {/* 折叠时只剩头部单行摘要；失败额外一行错误摘要（正常态不再占第二行） */}
      {!expanded && (
        hasError && failedInfo ? (
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 6,
              padding: '4px 10px 6px',
              fontSize: 11.5,
              color: 'var(--ds-status-error-fg)',
              cursor: 'pointer',
            }}
            onClick={() => setExpanded(true)}
            data-testid="execution-process-error-summary"
          >
            <span
              style={{
                fontWeight: 500,
                color: 'var(--ds-status-error-fg)',
                background: 'var(--ds-surface-selected)',
                padding: '1px 5px',
                borderRadius: 3,
                fontSize: 10.5,
              }}
            >
              执行未完成
            </span>
            <span style={{ fontWeight: 500, color: 'var(--ds-text-primary)' }}>
              {failedStep ? getToolSemanticInfo(failedStep.name).label : '步骤'}
            </span>
            <span style={{ color: 'var(--ds-text-tertiary)' }}>·</span>
            <span style={{ color: 'var(--ds-text-secondary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
              {failedInfo.headline}
            </span>
            {failedInfo.exitCode !== null && (
              <span
                data-testid="execution-step-exit-code"
                style={{
                  fontSize: 10,
                  padding: '1px 5px',
                  borderRadius: 3,
                  background: 'var(--ds-surface-selected)',
                  color: 'var(--ds-status-error-fg)',
                  marginLeft: 'auto',
                  flexShrink: 0,
                }}
              >
                {assistantStepExitCode(failedInfo.exitCode)}
              </span>
            )}
          </div>
        ) : null
      )}

      {/* 展开态：清晰的执行步骤树 */}
      {expanded && (
        <div
          style={{
            padding: '4px 10px 8px',
            borderTop: '1px solid var(--ds-border)',
            display: 'flex',
            flexDirection: 'column',
            gap: 4,
          }}
        >
          {steps.map((st, idx) => {
            const sInfo = getToolSemanticInfo(st.name);
            // T-395：失败一步的行摘要用中性一句话（堆栈/路径已洗掉），不把原文塞进行内
            const sFailure = stepFailureOf(st);
            const sSummary = sFailure ? sFailure.headline : getFriendlySummary(sInfo, st);
            const isStepExpanded = expandedStepId === st.id;
            const isStepRunning = st.status === 'running';

            return (
              <div
                key={st.id || idx}
                style={{
                  borderRadius: 6,
                  background: 'var(--ds-surface-hover)',
                  border: '1px solid var(--ds-border)',
                  padding: '5px 8px',
                  transition: 'background 0.15s ease',
                }}
              >
                {/* 步骤条目 */}
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 6,
                    cursor: 'pointer',
                  }}
                  onClick={() => setExpandedStepId(isStepExpanded ? null : st.id)}
                >
                  {/* 图标用设计系统 <Icon>，不用 emoji（项目红线） */}
                  <Icon
                    name={(sInfo.iconName || 'settings') as IconName}
                    size={12}
                    style={{ color: sInfo.themeColor, flexShrink: 0 }}
                  />
                  <span
                    style={{
                      fontSize: 10,
                      fontWeight: 600,
                      color: sInfo.themeColor,
                      background: `${sInfo.themeColor}18`,
                      padding: '1px 5px',
                      borderRadius: 3,
                    }}
                  >
                    {sInfo.category}
                  </span>
                  <span style={{ fontWeight: 600, fontSize: 11.5, color: 'var(--ds-text-primary)' }}>
                    {sInfo.label}
                  </span>
                  <span style={{ color: 'var(--ds-text-tertiary)', fontSize: 11, marginLeft: 2, flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {sSummary}
                  </span>

                  {/* 状态微标 */}
                  <span style={{ display: 'flex', alignItems: 'center', gap: 4, marginLeft: 'auto', flexShrink: 0 }}>
                    {isStepRunning ? (
                      <span
                        style={{
                          display: 'inline-block',
                          width: 6,
                          height: 6,
                          border: '1.5px solid var(--ds-info)',
                          borderTopColor: 'transparent',
                          borderRadius: '50%',
                          animation: 'aiSpin 0.8s linear infinite',
                        }}
                      />
                    ) : st.status === 'pending_confirm' ? (
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                        <span style={{ fontSize: 10, color: 'var(--ds-status-warning-fg)', fontWeight: 600 }}>待确认</span>
                        <button
                          type="button"
                          style={{
                            border: 'none',
                            background: 'var(--ds-info)',
                            color: 'var(--ds-text-inverse)',
                            borderRadius: 4,
                            padding: '1px 6px',
                            fontSize: 10,
                            cursor: 'pointer',
                            fontWeight: 500,
                          }}
                          onClick={(e) => {
                            e.stopPropagation();
                            window.dispatchEvent(
                              new CustomEvent('agent-confirm-action', {
                                detail: {
                                  tool: st.name,
                                  arguments: st.arguments || {},
                                },
                              })
                            );
                          }}
                        >
                          审查执行
                        </button>
                      </span>
                    ) : st.status === 'error' ? (
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                        <span style={{ fontSize: 10, color: 'var(--ds-status-error-fg)' }}>失败</span>
                        {/* T-395：退出码胶囊（有就显示，没有不显示） */}
                        {sFailure && sFailure.exitCode !== null && (
                          <span
                            data-testid="execution-step-exit-code"
                            style={{
                              fontSize: 9.5,
                              fontWeight: 600,
                              padding: '0 4px',
                              borderRadius: 3,
                              color: 'var(--ds-status-error-fg)',
                              background: 'var(--ds-status-error-bg)',
                              border: '1px solid var(--ds-status-error-border)',
                            }}
                          >
                            {assistantStepExitCode(sFailure.exitCode)}
                          </span>
                        )}
                      </span>
                    ) : (
                      <span style={{ fontSize: 10, color: 'var(--ds-status-success-fg)' }}>已完成</span>
                    )}

                    {st.duration_ms !== undefined && (
                      <span style={{ fontSize: 9.5, color: 'var(--ds-text-tertiary)' }}>
                        {st.duration_ms < 1000 ? `${st.duration_ms}ms` : `${(st.duration_ms / 1000).toFixed(1)}s`}
                      </span>
                    )}

                    <span style={{ fontSize: 9, color: 'var(--ds-text-disabled)' }}>
                      {isStepExpanded ? '▲' : '▼'}
                    </span>
                  </span>
                </div>

                {/* 步骤底层参数与输出（内容自适应分发：Terminal / Search / Code-Script / Structured-CRUD） */}
                {isStepExpanded && (
                  <AdaptiveStepDetail st={st} isDark={isDark} />
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

/** 兼容旧版 ToolCallCard（自动享受语义化包装） */
export function ToolCallCard({ tc, isDark }: { tc: ChatToolCallEntry; isDark: boolean }) {
  return <ExecutionProcessBlock toolCalls={[tc]} isDark={isDark} />;
}

/** 兼容旧版 ToolProgressIndicator（自动享受语义化包装） */
export function ToolProgressIndicator({
  toolProgress,
  isDark,
}: {
  toolProgress: { tool: string; status: string; message: string; timestamp: number };
  isDark: boolean;
}) {
  return <ExecutionProcessBlock toolProgress={toolProgress} isDark={isDark} isStreaming={true} />;
}

/**
 * 深度思考折叠块（对齐 DSH 的 ReasoningRow：24px 折叠行 + 首句提要，展开后显示正文）
 * 无论上游模型类型，均中文规范呈现，流式时微脉冲，完成后精致紧凑
 */
export function ThinkingBlock({
  thinking,
  isStreaming,
}: {
  thinking: string;
  isDark: boolean;
  isStreaming?: boolean;
}) {
  // 流式期间自动展开（实时可见思考内容），产出正文后自动收起保持版面清爽。
  // ⚠️ 旧版只写了注释「流式中默认展开」但初始值是 false 且无人置真 ——
  // 于是执行期间只能看到「思考中 (Ns)…」，思考正文必须等结束后手动点开才看得到。
  const [expanded, setExpanded] = useState<boolean>(false);
  const userToggledRef = React.useRef(false);
  const bodyRef = React.useRef<HTMLDivElement>(null);
  // T-359：已用时来自共用计时器（与首字前「正在准备… N 秒」同一口径），
  // 文案进 plainCopy —— 组件里不再拼中文。
  const thinkTimeSecs = useElapsedSeconds(Boolean(isStreaming));

  // 自动展开/收起：用户一旦手动干预过，就不再抢他的控制权
  React.useEffect(() => {
    if (userToggledRef.current) return;
    setExpanded(Boolean(isStreaming));
  }, [isStreaming]);

  // 思考流同样是模型原始输出：工具协议标记在这里也要清（走同一个净化函数）
  const cleanThinking = sanitizeForRender(thinking || '').text;

  // 思考正文增长时跟随尾部滚动，保证「实时可见」而不是停在一开始
  React.useEffect(() => {
    if (!isStreaming || !expanded) return;
    const el = bodyRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [cleanThinking, isStreaming, expanded]);

  // 提取首句核心论点提要作为折叠时的单行预览（仿 Kimi）
  const thinkingHeadline = useMemo(() => {
    if (!cleanThinking) return '';
    const lines = cleanThinking.split('\n').map((l) => l.trim()).filter(Boolean);
    for (const line of lines) {
      const cleaned = line.replace(/^[#*>\-\d\.\s]+/, '').trim();
      if (cleaned.length > 2) {
        return cleaned.length > 42 ? `${cleaned.slice(0, 42)}…` : cleaned;
      }
    }
    return '';
  }, [cleanThinking]);

  // 流式期间的单行预览取**最后一句**：让「正在思考」这件事本身有进展感
  const thinkingTail = useMemo(() => {
    if (!cleanThinking) return '';
    const lines = cleanThinking.split('\n').map((l) => l.trim()).filter(Boolean);
    const last = lines[lines.length - 1] || '';
    const cleaned = last.replace(/^[#*>\-\d\.\s]+/, '').trim();
    return cleaned.length > 56 ? `…${cleaned.slice(-56)}` : cleaned;
  }, [cleanThinking]);

  if (!cleanThinking && !isStreaming) return null;

  return (
    <div
      data-testid="assistant-step"
      data-step-kind="thinking"
      style={{ display: 'flex', flexDirection: 'column', minWidth: 0 }}
    >
      <div
        data-testid="assistant-step-thinking"
        role="button"
        aria-expanded={expanded}
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          minHeight: 24,
          cursor: 'pointer',
          color: 'var(--ds-text-tertiary)',
          userSelect: 'none',
        }}
        onClick={() => {
          userToggledRef.current = true; // 用户接管后不再自动展开/收起
          setExpanded((prev) => !prev);
        }}
        title={expanded ? '点击收起思考' : '点击展开思考'}
      >
        <Icon name="brain" size={14} style={{ flexShrink: 0 }} />
        <span style={{ fontSize: 13, fontWeight: 400, color: 'var(--ds-text-secondary)', flexShrink: 0 }}>{ASSISTANT_STEP_THINKING}</span>
        <span style={{ width: 2, height: 2, borderRadius: '50%', background: 'var(--ds-text-disabled)', flexShrink: 0 }} />

        {isStreaming ? (
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, minWidth: 0, flex: 1 }}>
            <span style={{ width: 5, height: 5, borderRadius: '50%', background: 'var(--ds-accent)', animation: 'aiPulse 1s infinite', flexShrink: 0 }} />
            <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', flexShrink: 0 }}>{assistantThinkingElapsed(thinkTimeSecs)}</span>
            {thinkingTail && (
              <span
                data-testid="thinking-preview"
                style={{
                  fontSize: 12, lineHeight: '20px', color: 'var(--ds-text-tertiary)',
                  overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', minWidth: 0,
                }}
              >
                · {thinkingTail}
              </span>
            )}
          </span>
        ) : (
          thinkingHeadline && (
            <span style={{
              flex: 1, minWidth: 0, fontSize: 12, lineHeight: '20px',
              color: 'var(--ds-text-tertiary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap',
            }}>
              {thinkingHeadline}
            </span>
          )
        )}

        <Icon
          name={expanded ? 'chevron-up' : 'chevron-down'}
          size={12}
          style={{ marginLeft: 'auto', flexShrink: 0 }}
        />
      </div>

      {expanded && (
        <div
          ref={bodyRef}
          data-testid="thinking-body"
          style={{
            marginTop: 2,
            padding: '4px 0 4px 22px',
            fontSize: 13,
            lineHeight: '20px',
            color: 'var(--ds-text-secondary)',
            whiteSpace: 'pre-wrap',
            wordBreak: 'break-word',
            maxHeight: isStreaming ? 280 : 380,
            overflowY: 'auto',
            // 流式跟随时不要因为内容变化引起整页跳动
            overflowAnchor: 'none',
          }}
        >
          {cleanThinking}
          {isStreaming && (
            <span
              style={{
                display: 'inline-block',
                width: 6,
                height: 12,
                background: 'var(--ds-accent)',
                marginLeft: 3,
                verticalAlign: 'middle',
                animation: 'aiPulse 1s infinite',
              }}
            />
          )}
        </div>
      )}
    </div>
  );
}

/** 代码块组件：语言识别 + Syntax Highlight + Copy（高亮主题跟随系统浅/深色） */
function CodeBlock({ language, children }: { language?: string; children: string }) {
  const [copied, setCopied] = useState(false);
  const isDark = useSettingsStore((s) => s.theme === 'dark');
  const handleCopy = useCallback(() => {
    navigator.clipboard.writeText(children).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    });
  }, [children]);

  return (
    <div className="ai-md-codeblock">
      <div className="ai-md-codeblock-header">
        <span className="ai-md-codeblock-lang">{language || 'code'}</span>
        <button className="ai-md-codeblock-copy" onClick={handleCopy}>
          {copied ? '✓ 已复制' : '⧉ 复制'}
        </button>
      </div>
      <Highlight theme={isDark ? themes.vsDark : themes.vsLight} code={children.trimEnd()} language={language || 'text'}>
        {({ tokens, getLineProps, getTokenProps }) => (
          <pre className="ai-md-codeblock-pre" style={{ background: 'var(--ds-surface-hover)' }}>
            <code>
              {tokens.map((line, i) => (
                <div key={i} {...getLineProps({ line })}>
                  {line.map((token, key) => (
                    <span key={key} {...getTokenProps({ token })} />
                  ))}
                </div>
              ))}
            </code>
          </pre>
        )}
      </Highlight>
    </div>
  );
}

/**
 * Markdown 表格（Aris 面板优化 P0-2/P2-1）：横向滚动容器 + 列宽下限（CSS），
 * 右上「展开」开全屏浮层看宽表。展开钮在滚动容器外，不随横滚跑掉；
 * 浮层 portal 到 body，不被面板裁切，点遮罩/关闭/Esc 退出。
 */
function MarkdownTable({ children }: { children?: React.ReactNode }) {
  const [expanded, setExpanded] = useState(false);
  React.useEffect(() => {
    if (!expanded) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setExpanded(false);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [expanded]);
  return (
    <div className="ai-md-table-shell">
      <div className="ai-md-table-wrap">
        <table className="ai-md-table">{children}</table>
      </div>
      <button
        type="button"
        className="ai-md-table-expand"
        data-testid="ai-md-table-expand"
        title="展开查看这张表"
        aria-label="展开查看这张表"
        onClick={() => setExpanded(true)}
      >
        展开
      </button>
      {expanded &&
        createPortal(
          <div
            data-testid="ai-md-table-overlay"
            role="dialog"
            aria-modal="true"
            aria-label="表格展开查看"
            onClick={() => setExpanded(false)}
            style={{
              position: 'fixed',
              inset: 0,
              zIndex: DS_Z.modal,
              background: 'var(--ds-scrim)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              padding: 24,
            }}
          >
            <div
              onClick={(e) => e.stopPropagation()}
              style={{
                maxWidth: 'min(1200px, 96vw)',
                maxHeight: '92vh',
                overflow: 'auto',
                borderRadius: 'var(--ds-radius-card)',
                border: '1px solid var(--ds-border)',
                background: 'var(--ds-surface)',
                boxShadow: 'var(--ds-shadow-floating)',
                padding: 16,
              }}
            >
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 12,
                  marginBottom: 10,
                }}
              >
                <span style={{ fontSize: 13, fontWeight: 600, color: 'var(--ds-text-primary)' }}>
                  表格展开查看
                </span>
                <button
                  type="button"
                  data-testid="ai-md-table-overlay-close"
                  aria-label="关闭展开查看"
                  onClick={() => setExpanded(false)}
                  style={{
                    border: 'none',
                    background: 'transparent',
                    color: 'var(--ds-text-secondary)',
                    fontSize: 16,
                    lineHeight: 1,
                    cursor: 'pointer',
                    padding: 4,
                  }}
                >
                  ×
                </button>
              </div>
              <table className="ai-md-table ai-md-table-expanded">{children}</table>
            </div>
          </div>,
          document.body,
        )}
    </div>
  );
}

/** 自定义 markdown 组件映射 */
const markdownComponents: Record<string, React.ComponentType<Record<string, unknown>>> = {
  // T-391：react-markdown 默认把代码块包在 <pre> 里，而下面的 code 自定义件自己就带
  // <pre>（高亮 + 复制头）。两层 <pre> 是非法嵌套，且外层 <pre> 没有横向滚动规则，
  // 长代码块会顶破气泡。这里把外层 <pre> 拆掉，代码块的框与滚动都在 .ai-md-codeblock 上。
  ul({ children, className, node: _node, ...props }: Record<string, unknown>) {
    return (
      <TaskTodoListBlock className={className as string} {...props}>
        {children as React.ReactNode}
      </TaskTodoListBlock>
    );
  },
  pre({ children }: Record<string, unknown>) {
    return <>{children as React.ReactNode}</>;
  },
  code({ className, children, node: _node, ...props }: Record<string, unknown>) {
    const cls = (className as string) || '';
    const match = /language-(\w+)/.exec(cls);
    const codeStr = String(children);
    const isInline = !match && !codeStr.includes('\n');
    if (isInline) {
      return <code className="ai-md-code" {...props}>{codeStr}</code>;
    }
    return <CodeBlock language={match?.[1]}>{codeStr.replace(/\n$/, '')}</CodeBlock>;
  },
  table({ children }: Record<string, unknown>) {
    return <MarkdownTable>{children as React.ReactNode}</MarkdownTable>;
  },
  blockquote({ children }: Record<string, unknown>) {
    return <blockquote className="ai-md-blockquote">{children as React.ReactNode}</blockquote>;
  },
  a({ href, children }: Record<string, unknown>) {
    return <a href={href as string} target="_blank" rel="noopener noreferrer" className="ai-md-link">{children as React.ReactNode}</a>;
  },
  img({ src, alt }: Record<string, unknown>) {
    const isVideo = /\.(mp4|webm|ogg)$/i.test(src as string || '') || (src as string || '').includes('video');
    if (isVideo) {
      return <div className="ai-md-media"><video src={src as string} controls className="ai-md-video" /></div>;
    }
    return <div className="ai-md-media"><img src={src as string} alt={(alt as string) || ''} className="ai-md-img" onClick={() => src && window.open(src as string, '_blank')} /></div>;
  },
  del({ children }: Record<string, unknown>) {
    return <del className="ai-md-del">{children as React.ReactNode}</del>;
  },
  input({ checked, node: _node, ...props }: Record<string, unknown>) {
    if (props.type === 'checkbox') {
      return <input type="checkbox" checked={checked as boolean} readOnly className="ai-md-checkbox" {...props} />;
    }
    return <input {...props} />;
  },
};

/**
 * 全应用唯一的 assistant 富文本渲染入口（三个对话面板 + 创作评审团抽屉 + 编辑器内对话共用）。
 *
 * 工具协议净化**只在这里**做（实现在 ai/toolProtocolSanitizer.ts）：任何新的渲染路径
 * 只要走本函数就自动继承，不需要各自再写一遍正则。历史消息、流式增量、转义形态一并覆盖；
 * 正文被标记吃光时给一句人话提示，而不是留一个空气泡。
 */
export function renderMessageContent(content: string | unknown): React.ReactNode {
  if (!content) return null;
  if (typeof content !== 'string') return String(content);

  const { text, hint } = sanitizeForRender(content);
  if (hint) {
    return (
      <div className="ai-md-root ai-tool-calling-hint" role="status" aria-live="polite">
        {TOOL_CALLING_HINT}
      </div>
    );
  }
  if (!text) {
    // 净化后为空或原始内容为空白时，显示提示避免渲染空白空气泡
    return (
      <div className="ai-md-root ai-tool-calling-hint" role="status" aria-live="polite">
        {hint ? TOOL_CALLING_HINT : '未产生文本回复，请点击下方重试。'}
      </div>
    );
  }

  return (
    <div className="ai-md-root" style={{ color: 'var(--ds-text-primary)' }}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
        {text}
      </ReactMarkdown>
    </div>
  );
}

export function renderInlineMarkdown(text: string): React.ReactNode {
  return renderMessageContent(text);
}

/* ============================================================
 * 消息时间线穿插渲染（对标 DeepSeek 穿插形态）
 * 思考块 / 紧凑工具行按真实发生顺序嵌在正文段落之间，替代旧的「全部堆顶部」
 * ============================================================ */

/** 时间线内嵌紧凑工具行：图标 + 人话摘要 + 状态微标 + 耗时 + 展开参数/结果 */
function TimelineToolRow({
  call,
  isDark: _isDark,
  isLast,
}: {
  call: Extract<MessageTimelineItem, { kind: 'tool' }>['call'];
  isDark: boolean;
  isLast: boolean;
}) {
  // T-441：回到本体口径（use-disclosure.ts:11-13）—— 步骤卡**结构性默认收起**，失败卡也一样。
  // 可发现性靠三件套：错误首行进折叠摘要 + 摘要染色 + 退出码胶囊（ToolRow.tsx:185-186,240-247）。
  // 展开权完全归用户：这里不许有任何「失败就替我展开」的 effect（它会推翻用户手动收起的动作）。
  const failure = stepFailureOf(call);
  const [expanded, setExpanded] = useState(false);
  const info = getToolSemanticInfo(call.name);
  // T-342：代码执行（内核按工具名归类为 kind=code）渲染成「代码」卡片，其余是工具卡
  const isCode = call.kind === 'code';
  const summary = getFriendlySummary(info, {
    arguments: call.arguments,
    message: call.message,
    result: call.result,
    status: call.status,
  });

  const statusColor = call.status === 'running'
    ? 'var(--ds-accent)'
    : call.status === 'error'
    ? 'var(--ds-error)'
    : call.status === 'pending_confirm'
    ? 'var(--ds-warning)'
    : 'var(--ds-success)';

  const statusNode = call.status === 'running' && info.label === '向你提问' ? (
    <span style={{ fontSize: 10, fontWeight: 600, color: 'var(--ds-accent)', flexShrink: 0 }}>待回答</span>
  ) : call.status === 'running' ? (
    <span
      title="执行中"
      style={{
        width: 6, height: 6, borderRadius: '50%', background: statusColor,
        animation: 'aiPulse 1s infinite', flexShrink: 0,
      }}
    />
  ) : call.status === 'pending_confirm' ? (
    <span title="等待作者确认" style={{ fontSize: 10, fontWeight: 600, color: statusColor, flexShrink: 0 }}>待确认</span>
  ) : call.status === 'error' ? (
    <span data-testid="assistant-step-result" data-step-status="error" style={{ fontSize: 11, color: statusColor, flexShrink: 0 }}>✕</span>
  ) : (
    <span data-testid="assistant-step-result" data-step-status="done" style={{ fontSize: 11, color: statusColor, flexShrink: 0 }}>✓</span>
  );

  const argsText = call.arguments && Object.keys(call.arguments).length > 0
    ? JSON.stringify(call.arguments, null, 2)
    : '';

  // P1-3：结构化结果视图里"能确定的事实"（耗时 / 截断 / 落点 / 产出），展开区一行说清
  const detailMeta: string[] = [];
  if (typeof call.duration_ms === 'number') {
    detailMeta.push(
      call.duration_ms >= 1000
        ? `耗时 ${(call.duration_ms / 1000).toFixed(1)}s`
        : `耗时 ${Math.round(call.duration_ms)}ms`,
    );
  }
  if (call.truncated) {
    detailMeta.push(
      typeof call.result_chars === 'number'
        ? `结果已截断（原 ${call.result_chars} 字符）`
        : '结果已截断',
    );
  }
  if (call.view?.path) detailMeta.push(`文件：${call.view.path}`);
  if (Array.isArray(call.view?.artifacts) && call.view.artifacts.length > 0) {
    detailMeta.push(`产出：${call.view.artifacts.join('、')}`);
  }
  if (call.error_kind) detailMeta.push(`错误类别：${call.error_kind}`);

  // 失败一步（T-395）：卡片头给「中性一句 + 错误首行」，退出码另起一颗胶囊；
  // 堆栈/路径/内部代号在 stepFailure 里已经洗掉了，原文只留在展开区。
  // 正常一步：优先用后端按真实参数生成的一行摘要；没有才回落到本地友好摘要
  const rawHeadline = failure
    ? failure.headline
    : (!isRawStepSummary(call.summary)
        ? call.summary!
        : (gatewayCallSummary(call.arguments) || summary));
  // label 已显示工具名，headline 再复述一遍就是「向你提问 正在执行 向你提问…」
  const headline = rawHeadline === info.label || rawHeadline === `正在执行 ${info.label}…`
    ? (call.status === 'running' ? (info.label === '向你提问' ? '等你回答' : '执行中…') : '')
    : rawHeadline;

  return (
    <div
      data-testid="assistant-step"
      data-step-kind={isCode ? 'code' : 'tool'}
      style={{ display: 'flex', flexDirection: 'column', minWidth: 0 }}
    >
      <div
        data-testid={isCode ? 'assistant-step-code' : 'assistant-step-tool'}
        role="button"
        aria-expanded={expanded}
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 7,
          minHeight: 22,
          padding: '1px 0',
          cursor: 'pointer',
          userSelect: 'none',
        }}
        onClick={() => setExpanded((v) => !v)}
        title={expanded ? '点击收起' : '点击查看调用详情'}
      >
        <span className="ai-step-tool-icon" style={{ flexShrink: 0 }}>
          <Icon name={(info.iconName as IconName) || (isCode ? 'cpu' : 'settings')} size={13} />
        </span>
        <span className="ai-step-tool-label" style={{ fontSize: 12, color: 'var(--ds-text-secondary)', flexShrink: 0 }}>
          {info.label}
        </span>
        {/* 原始工具名保留为数据锚点：展开详情里可读，界面上不再直接暴露 snake_case */}
        <span
          data-testid="assistant-step-tool-name"
          data-tool-name={call.name}
          className="ai-step-tool-raw-name"
        >
          {call.name}
        </span>
        <span
          data-testid="assistant-step-summary"
          data-step-status={call.status}
          style={{
            fontSize: 12,
            color: failure ? 'var(--ds-status-error-fg)' : 'var(--ds-text-tertiary)',
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
            minWidth: 0,
          }}
        >
          {headline}
        </span>
        {statusNode}
        {/* T-395：退出码 / 错误码胶囊 —— 有就显示，没有就不显示（不编一个默认值） */}
        {failure && failure.exitCode !== null && (
          <span
            data-testid="assistant-step-exit-code"
            title={`退出码 ${failure.exitCode}`}
            style={{
              fontSize: 10,
              fontWeight: 600,
              flexShrink: 0,
              padding: '0 5px',
              borderRadius: 4,
              lineHeight: '16px',
              color: 'var(--ds-status-error-fg)',
              background: 'var(--ds-status-error-bg)',
              border: '1px solid var(--ds-status-error-border)',
            }}
          >
            {assistantStepExitCode(failure.exitCode)}
          </span>
        )}
        {failure && failure.errorCode !== null && (
          <span
            data-testid="assistant-step-error-code"
            style={{
              fontSize: 10,
              fontWeight: 600,
              flexShrink: 0,
              padding: '0 5px',
              borderRadius: 4,
              lineHeight: '16px',
              color: 'var(--ds-status-error-fg)',
              background: 'var(--ds-status-error-bg)',
              border: '1px solid var(--ds-status-error-border)',
            }}
          >
            {assistantStepErrorCode(failure.errorCode)}
          </span>
        )}
        {/* P1-3：大结果被截断时给一颗可见胶囊（路径放 tooltip，不占行宽） */}
        {call.truncated && (
          <span
            data-testid="assistant-step-truncated"
            title={call.view?.path ? `结果已截断；完整文件：${call.view.path}` : '结果已截断，展开可看已返回的部分'}
            style={{
              fontSize: 10,
              fontWeight: 600,
              flexShrink: 0,
              padding: '0 5px',
              borderRadius: 4,
              lineHeight: '16px',
              color: 'var(--ds-text-tertiary)',
              background: 'var(--ds-surface-hover)',
              border: '1px solid var(--ds-border)',
            }}
          >
            截断
          </span>
        )}
        {(argsText || call.result) && (
          <Icon
            name={expanded ? 'chevron-up' : 'chevron-down'}
            size={11}
            style={{ marginLeft: 'auto', flexShrink: 0, opacity: 0.7 }}
          />
        )}
      </div>
      {expanded && (
        <div
          data-testid="assistant-step-details"
          style={{
            margin: '2px 0 4px 19px',
            padding: '6px 9px',
            borderRadius: 6,
            background: 'var(--ds-surface-hover)',
            border: '1px solid var(--ds-border)',
            fontSize: 11,
            lineHeight: 1.6,
            color: 'var(--ds-text-secondary)',
            maxHeight: 240,
            overflowY: 'auto',
            wordBreak: 'break-all',
          }}
        >
          <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)' }}>
            {info.label} · <span style={{ fontFamily: 'ui-monospace, monospace' }}>{call.name}</span>
          </div>
          {detailMeta.length > 0 && (
            <div
              data-testid="assistant-step-detail-meta"
              style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginTop: 2 }}
            >
              {detailMeta.join(' · ')}
            </div>
          )}
          {argsText && (
            <pre style={{ margin: 0, whiteSpace: 'pre-wrap', fontFamily: 'inherit', fontSize: 11 }}>
              {ASSISTANT_STEP_ARGS}：{argsText}
            </pre>
          )}
          {call.result && (
            <pre style={{ margin: argsText ? '6px 0 0' : 0, whiteSpace: 'pre-wrap', fontFamily: 'inherit', fontSize: 11 }}>
              {sanitizeForRender(String(call.result)).text}
            </pre>
          )}
          {/* T-395：失败原文仍可展开看全文，但堆栈行不进界面（洗过的行才留） */}
          {failure && failure.detail && (
            <pre
              data-testid="assistant-step-failure-detail"
              style={{ margin: '6px 0 0', whiteSpace: 'pre-wrap', fontFamily: 'inherit', fontSize: 11, color: 'var(--ds-status-error-fg)' }}
            >
              {ASSISTANT_STEP_FAILURE_DETAIL}：{failure.detail}
            </pre>
          )}
        </div>
      )}
      {/* 末位运行态微光标：让「工具还在跑」在穿插流里有推进感 */}
      {isLast && call.status === 'running' && (
        <span
          style={{
            display: 'inline-block', width: 6, height: 12, background: 'var(--ds-accent)',
            marginLeft: 19, verticalAlign: 'middle', animation: 'aiPulse 1s infinite',
          }}
        />
      )}
    </div>
  );
}

/**
 * 正文段（P0-5 真流式）。
 *
 * 内核 P-09 之后正文是 `text_delta` 逐分片到达，后端归一化成 `content` 事件；
 * 前端直接渲染当前已收到的全文，不再用 90 字/秒的二次假打字。这样：
 *   · 模型出字多快，界面就多快；
 *   · 网络/停止后文字立即停住，不会继续“动画”；
 *   · 历史消息与流式消息共用同一个渲染路径，不再有“假打字”视觉差。
 */
function StreamTextSegment({
  text,
  active,
  className,
  style,
}: {
  text: string;
  active: boolean;
  className?: string;
  style?: React.CSSProperties;
}) {
  return (
    <div
      className={className}
      style={style}
      data-testid={active ? 'assistant-streaming-text' : undefined}
      data-full-length={text.length}
      data-shown-length={text.length}
    >
      {renderMessageContent(text)}
      {active && <span className="ai-cursor">▊</span>}
    </div>
  );
}

export interface MessageTimelineBlockProps {
  timeline: MessageTimelineItem[];
  isDark: boolean;
  /** 流式进行中（消息级 status 推导） */
  isStreaming?: boolean;
  /** 无 text 段时的等待提示（如「正在思考」「正在调用工具」） */
  statusHint?: string;
  /** 当 timeline 内无独立 text 项时的兜底正文（如 msg.content） */
  fallbackContent?: string;
  /** 正文段的容器 class（两助手各自传气泡正文样式，保持视觉一致） */
  contentClassName?: string;
  /** 正文段的容器内联样式（创作 AI 面板气泡为内联样式时使用） */
  contentStyle?: React.CSSProperties;
  /** 跟在最后一个段之后的附件区（来源芯片 / 操作卡 / 质检报告等） */
  trailer?: React.ReactNode;
  /**
   * T-395：这一轮的实测用时（秒，来自后端 done 事件的 elapsed_s）。
   * **只在正常结束时有值**：停止/失败不传，界面就不显示「用时」——
   * 与本体一致（TurnProcessNodeView.tsx:24 失败与停止不显示耗时）。
   */
  elapsedSeconds?: number;
}

/**
 * 按真实发生顺序穿插渲染思考块、紧凑工具行与正文段落。
 * 数据来自 aiChatStream 构建的 MessageTimelineItem[]（SSE 到达序）；
 * 旧消息（无 timeline）由调用方回退到旧的「顶部堆叠」渲染路径。
 */
export function MessageTimelineBlock({
  timeline,
  isDark,
  isStreaming = false,
  statusHint,
  fallbackContent,
  contentClassName,
  contentStyle,
  trailer,
  elapsedSeconds,
}: MessageTimelineBlockProps) {
  // 步骤整体折叠（长任务时收起，只看最终回答）。Hooks 必须在提前 return 之前。
  const [stepsOpen, setStepsOpen] = useState(true);
  // T-441：运行中读数只有一个 —— 本地计时器给的已用秒数（事件断流也照样涨）。
  const liveSecs = useElapsedSeconds(isStreaming);
  const items = Array.isArray(timeline) ? timeline : [];
  const turnElapsed = typeof elapsedSeconds === 'number'
    && Number.isFinite(elapsedSeconds)
    && elapsedSeconds >= 0
    ? elapsedSeconds
    : null;
  const failedSteps = countFailedSteps(items);
  if (items.length === 0 && !trailer && failedSteps === 0 && turnElapsed === null) return null;

  // T-342 → Trae 形态：步骤不再统一堆在正文上方。
  // 时间线按 SSE 到达序穿插渲染：思考 / 工具 / 正文各段谁先到谁在前；
  // 整体折叠只隐藏「过程」（思考与工具），正文段始终保留。
  // 空思考段与空正文段都不渲染：多步 Agent 里「只有工具调用、没有正文」的步骤
  // 会生成空 text 时间线项，旧逻辑会把它渲染成「未产生文本回复」，一步一条，满屏误导。
  const hasSteps = items.some((it) => it.kind !== 'text');
  const isPlaceholder = (it: MessageTimelineItem): boolean =>
    (it.kind === 'thinking' && it.text.trim() === '') ||
    (it.kind === 'text' && it.text.trim() === '') ||
    (it.kind === 'text' && hasSteps && sanitizeForRender(it.text).hint);
  const visibleItems = items.filter((it) => !isPlaceholder(it));
  const steps = visibleItems.filter((it) => it.kind !== 'text');
  const textItems = visibleItems.filter(
    (it): it is Extract<MessageTimelineItem, { kind: 'text' }> => it.kind === 'text',
  );
  const lastVisibleIdx = visibleItems.length - 1;
  const lastTextItem = textItems.length > 0 ? textItems[textItems.length - 1] : null;
  const lastStep = steps.length > 0 ? steps[steps.length - 1] : null;
  const runningStep = lastStep !== null
    && lastStep.kind === 'tool'
    && (lastStep as Extract<MessageTimelineItem, { kind: 'tool' }>).call.status === 'running';
  // T-441：运行中只有一行 —— 一个运行指示 + 已用时（本体 RunningStatus.tsx:20-40）。
  // 不再按事件切阶段、也不再预报「还要 N 秒」；秒数只来自本地计时器。
  const waitingForUser = runningStep
    && ['ask_user_question', 'user_question'].includes(
      String((lastStep as Extract<MessageTimelineItem, { kind: 'tool' }>).call.name || ''),
    );
  const liveText = waitingForUser ? '等你回答上面的问题' : liveRunningText(liveSecs);
  // 在跑工具时补一句「正在调用工具」（statusHint 由调用方给，不在这里拼中文）
  const liveHint = runningStep && statusHint ? statusHint : '';
  /* T-451：「多久没有新内容」是另一件事，单独读数、单独一行。
     timeline 引用变了就归零（新内容到了），15 秒没变就把这一行换成分段说明 ——
     用户从此能分清「在动但很慢」和「一个字都没来」。 */
  const stallSecs = useStallSeconds(isStreaming, timeline);
  const stalled = isStreaming && !waitingForUser && stallSecs >= STALL_NOTICE_AFTER_S;

  /** 时间线本体：按真实顺序穿插；折叠时只藏过程，正文照常显示。 */
  const timelineFlow = visibleItems.map((item, idx) => {
    if (item.kind === 'text') {
      return (
        <StreamTextSegment
          key={`tl-text-${idx}`}
          text={item.text}
          active={isStreaming && item === lastTextItem}
          className={contentClassName}
          style={contentStyle}
        />
      );
    }
    if (!stepsOpen) return null;
    if (item.kind === 'thinking') {
      return (
        <ThinkingBlock
          key={`tl-think-${idx}`}
          thinking={item.text}
          isDark={isDark}
          isStreaming={isStreaming && idx === lastVisibleIdx}
        />
      );
    }
    if (item.kind === 'tool') {
      return (
        <TimelineToolRow
          key={`tl-tool-${item.call.id}-${idx}`}
          call={item.call}
          isDark={isDark}
          isLast={isStreaming && idx === lastVisibleIdx}
        />
      );
    }
    return null;
  });

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 8, minWidth: 0, width: '100%' }}>
      {steps.length > 0 ? (
        <div
          data-testid="assistant-steps"
          style={{ display: 'flex', flexDirection: 'column', gap: 8, minWidth: 0 }}
        >
          <div
            data-testid="assistant-steps-toggle"
            role="button"
            aria-expanded={stepsOpen}
            onClick={() => setStepsOpen((v) => !v)}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 6,
              minHeight: 22,
              cursor: 'pointer',
              userSelect: 'none',
              color: 'var(--ds-text-tertiary)',
            }}
            title={stepsOpen ? ASSISTANT_STEPS_HIDE : ASSISTANT_STEPS_SHOW}
          >
            <Icon name={stepsOpen ? 'chevron-down' : 'chevron-right'} size={12} style={{ flexShrink: 0 }} />
            <span style={{ fontSize: 12, color: 'var(--ds-text-secondary)', flexShrink: 0 }}>
              {ASSISTANT_STEPS} · {steps.length}
            </span>
            {/* P1-1 单行摘要：工具链 + 耗时 + 成败，不展开也看得清 */}
            {(() => {
              const chain = stepChainLabel(
                steps
                  .filter((it) => it.kind === 'tool')
                  .map((it) => String((it as Extract<MessageTimelineItem, { kind: 'tool' }>).call.name || '')),
              );
              return chain ? (
                <span
                  data-testid="assistant-steps-chain"
                  title={chain}
                  style={{
                    fontSize: 11.5,
                    color: 'var(--ds-text-tertiary)',
                    minWidth: 0,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                >
                  {chain}
                </span>
              ) : null;
            })()}
            {!isStreaming && turnElapsed !== null && (
              <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', flexShrink: 0 }}>
                {assistantTurnElapsed(turnElapsed)}
              </span>
            )}
            {isStreaming && liveSecs > 0 && (
              <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', flexShrink: 0 }}>
                {liveSecs}s
              </span>
            )}
            {!isStreaming && failedSteps > 0 && (
              <span
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 3,
                  fontSize: 11,
                  color: 'var(--ds-status-error-fg)',
                  flexShrink: 0,
                }}
              >
                <Icon name="x-circle" size={11} style={{ flexShrink: 0 }} />
                {assistantFailedSteps(failedSteps)}
              </span>
            )}
            {!isStreaming && failedSteps === 0 && (
              <span className="ai-process-summary-done">已完成</span>
            )}
            {isStreaming && runningStep && !waitingForUser && (
              <span style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', flexShrink: 0 }}>
                {ASSISTANT_STEP_RUNNING}
              </span>
            )}
            <span style={{ marginLeft: 'auto', fontSize: 11, opacity: 0.8, flexShrink: 0 }}>
              {stepsOpen ? ASSISTANT_STEPS_HIDE : ASSISTANT_STEPS_SHOW}
            </span>
          </div>
          {timelineFlow}
          {/* 时间线只有过程、没有 text 段时，调用方传入的 content 仍是已生成正文。
              旧实现在这里直接丢掉 fallback，失败收尾后会表现为“正文被吞”。 */}
          {textItems.length === 0 && fallbackContent && fallbackContent.trim() ? (
            <StreamTextSegment
              key="tl-fallback-text"
              text={fallbackContent}
              active={isStreaming}
              className={contentClassName}
              style={contentStyle}
            />
          ) : null}
        </div>
      ) : textItems.length > 0 ? (
        textItems.map((item, idx) => (
          <StreamTextSegment
            key={`tl-text-${idx}`}
            text={item.text}
            active={isStreaming && item === lastTextItem}
            className={contentClassName}
            style={contentStyle}
          />
        ))
      ) : fallbackContent && fallbackContent.trim() ? (
        <StreamTextSegment
          key="tl-fallback-text"
          text={fallbackContent}
          active={isStreaming}
          className={contentClassName}
          style={contentStyle}
        />
      ) : !isStreaming ? (
        <div
          data-testid="assistant-empty-fallback"
          style={{
            fontSize: 13,
            color: 'var(--ds-text-secondary)',
            padding: '4px 0',
            lineHeight: 1.6,
          }}
        >
          {failedSteps > 0 ? '操作未能成功完成，您可以查看上方执行步骤或稍后重试。' : '本轮对话已完成，未产生文本输出。'}
        </div>
      ) : null}
      {/* T-395：轮级结算。有失败步骤就在轮级标出来（不许整轮只显示"完成"）；
          「用时」只在这轮正常结束时给 —— 停止/失败没有实测秒数，就不显示。 */}
      {(failedSteps > 0 || (!isStreaming && turnElapsed !== null)) && (
        <div
          data-testid="ai-turn-meta"
          data-failed-steps={failedSteps}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 8,
            minHeight: 18,
            fontSize: 11,
            color: 'var(--ds-text-tertiary)',
          }}
        >
          {failedSteps > 0 && (
            <span
              data-testid="ai-turn-failed"
              style={{ display: 'inline-flex', alignItems: 'center', gap: 4, color: 'var(--ds-status-error-fg)', fontWeight: 600 }}
            >
              <Icon name="x-circle" size={11} style={{ flexShrink: 0 }} />
              {assistantFailedSteps(failedSteps)}
            </span>
          )}
          {!isStreaming && turnElapsed !== null && (
            <span data-testid="ai-turn-elapsed">{assistantTurnElapsed(turnElapsed)}</span>
          )}
        </div>
      )}
      {trailer}
      {/* T-441：运行中状态行固定在整条消息最底部（置于失败步数、文件卡片与附加内容之后） */}
      {isStreaming && !stalled && !waitingForUser && (
        <div
          className="ai-breath"
          role="status"
          aria-live="polite"
          data-testid="assistant-live-status"
          style={{ marginTop: 6 }}
        >
          <span className="ai-breath-dot" />
          <span className="ai-breath-text">
            {liveText}
            {liveHint ? ` · ${liveHint}` : ''}
          </span>
        </div>
      )}
      {/* T-451：15 秒没有新内容 ⇒ 说清楚在等模型 + 一句能做的事。 */}
      {stalled && (
        <div
          data-testid="assistant-stall-notice"
          role="status"
          aria-live="polite"
          data-stall-seconds={stallSecs}
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'baseline',
            gap: 6,
            marginTop: 6,
            fontSize: 12,
            color: 'var(--ds-text-secondary)',
          }}
        >
          <span style={{ fontWeight: 600 }}>{assistantWaitingElapsed(stallSecs)}</span>
          <span style={{ color: 'var(--ds-text-tertiary)' }}>
            {stallSecs >= 45 ? '正在等待模型返回长内容，若耗时过长可稍后重试或更换模型' : ASSISTANT_WAITING_HINT}
          </span>
        </div>
      )}
    </div>
  );
}
