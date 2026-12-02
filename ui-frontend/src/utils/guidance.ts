/**
 * 错误转引导信息工具
 *
 * 将技术性错误信息转换为用户友好的引导提示
 */

import { message } from 'antd';

// 错误信息到引导信息的映射表
const GUIDANCE_MAP: Record<string, string> = {
  // 网络相关
  '网络连接失败，请检查网络': '网络连接遇到问题，请检查网络设置后重试',
  '网络连接失败': '网络连接遇到问题，请检查网络是否正常',
  '请求超时，请稍后重试': '请求响应较慢，请稍后重试',
  '无法连接到服务器，请检查网络': '无法连接到服务器，请检查网络设置',

  // 登录相关
  '登录已过期，请重新登录': '登录状态已失效，请重新登录',
  '未登录，请先登录番茄小说账号': '请先登录番茄小说账号',
  '无权访问，请重新登录': '权限不足，请重新登录',

  // 通用操作
  '操作失败': '操作未成功，请稍后重试',
  '保存失败': '保存遇到问题，请检查数据后重试',
  '删除失败': '删除未成功，请稍后重试',
  '创建失败': '创建未成功，请稍后重试',
  '更新失败': '更新未成功，请稍后重试',
  '加载失败': '加载遇到问题，请稍后重试',
  '获取数据失败': '数据获取遇到问题，请稍后重试',

  // 下载相关
  '下载启动失败': '下载启动遇到问题，请检查配置后重试',
  '下载失败': '下载遇到问题，请稍后重试',
  '启动下载失败': '下载启动遇到问题，请稍后重试',

  // AI 相关
  '模型配置加载失败': 'AI 模型配置加载遇到问题',
  '检索失败，请检查模型配置': '检索遇到问题，请检查 AI 模型配置',
  '生成失败': '生成遇到问题，请稍后重试',
};

// 错误关键词到引导信息的模式匹配
const KEYWORD_PATTERNS: Array<{ pattern: RegExp; template: (match: RegExpMatchArray) => string }> = [
  // XX失败：请检查/稍后/重试
  { pattern: /^(.+?)失败[：:](.+)$/, template: (m) => `${m[1]}遇到问题，${m[2]}` },
  { pattern: /^(.+?)失败$/, template: (m) => `${m[1]}遇到问题，请稍后重试` },

  // 网络/连接错误
  { pattern: /网络.*错误/, template: () => '网络连接遇到问题，请检查网络设置' },
  { pattern: /连接.*失败/, template: () => '连接遇到问题，请检查网络设置' },
  { pattern: /超时/, template: () => '请求响应较慢，请稍后重试' },
];

/**
 * 将错误信息转换为引导信息
 */
export function toGuidance(errorMsg: string): string {
  // 先查精确匹配
  if (GUIDANCE_MAP[errorMsg]) {
    return GUIDANCE_MAP[errorMsg];
  }

  // 再查模式匹配
  for (const { pattern, template } of KEYWORD_PATTERNS) {
    const match = errorMsg.match(pattern);
    if (match) {
      return template(match);
    }
  }

  // 无法转换时保留原意但加上引导
  if (errorMsg.includes('失败') || errorMsg.includes('错误') || errorMsg.includes('异常')) {
    return `${errorMsg}，请稍后重试`;
  }

  return errorMsg;
}

/**
 * 显示引导信息（替代 message.error）
 * 支持字符串和对象形式
 */
export function showGuidance(msg: string | { content: string; key?: string; duration?: number }, duration = 3) {
  if (typeof msg === 'string') {
    message.info({ content: toGuidance(msg), duration });
  } else {
    message.info({
      content: toGuidance(msg.content),
      key: msg.key,
      duration: msg.duration || duration,
    });
  }
}

/**
 * 显示警告引导（替代较严重的 error）
 */
export function showWarning(msg: string | { content: string; key?: string; duration?: number }, duration = 4) {
  if (typeof msg === 'string') {
    message.warning({ content: toGuidance(msg), duration });
  } else {
    message.warning({
      content: toGuidance(msg.content),
      key: msg.key,
      duration: msg.duration || duration,
    });
  }
}

/**
 * 带操作建议的引导信息
 */
export function showGuidanceWithAction(msg: string, action: string, duration = 5) {
  const guidance = toGuidance(msg);
  message.warning({
    content: `${guidance}。建议：${action}`,
    duration,
  });
}
