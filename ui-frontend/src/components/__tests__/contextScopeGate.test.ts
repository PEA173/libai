import { describe, it, expect } from 'vitest';
import { isMinimalContextRequest } from '../GlobalAIAssistant.types';

describe('Context Scope Gate - frontend minimal', () => {
  it('URL 直达应极简', () => {
    expect(isMinimalContextRequest('给我一下B站网址')).toBe(true);
    expect(isMinimalContextRequest('给我找 B 站网址')).toBe(true);
    expect(isMinimalContextRequest('B站官网是什么')).toBe(true);
  });
  it('普通 Web 搜索应极简', () => {
    expect(isMinimalContextRequest('帮我搜索一下人工智能的最新进展')).toBe(true);
    expect(isMinimalContextRequest('搜索一下最近的网文趋势')).toBe(true);
  });
  it('创意白名单不应极简', () => {
    expect(isMinimalContextRequest('分析我的小说')).toBe(false);
    expect(isMinimalContextRequest('结合当前榜单分析一下')).toBe(false);
    expect(isMinimalContextRequest('根据这本书帮我续写')).toBe(false);
    expect(isMinimalContextRequest('比较当前作品的人设')).toBe(false);
  });
  it('外部榜单查询应极简（单字「第」不再误伤）', () => {
    expect(isMinimalContextRequest('搜一下番茄榜单')).toBe(true);
    expect(isMinimalContextRequest('帮我扫一下起点排行')).toBe(true);
    expect(isMinimalContextRequest('查一下第 3 名的番茄排行')).toBe(true);
  });
  it('润色等创作操作不应极简', () => {
    expect(isMinimalContextRequest('帮我润色这一段')).toBe(false);
  });
  it('B站平台直达应极简且不含污染', () => {
    const q = '给我找 B 站网址';
    expect(isMinimalContextRequest(q)).toBe(true);
    // 模拟 buildContextAwarePrompt 的极简分支
    const polluted = '【系统感知环境】小说标题：《别叫我恶魔》 AI 扫榜 TOP30';
    const minimalOutput = isMinimalContextRequest(q) ? q : polluted + q;
    expect(minimalOutput).not.toContain('别叫我恶魔');
    expect(minimalOutput).not.toContain('AI 扫榜');
    expect(minimalOutput).not.toContain('TOP30');
  });
  it('网页读取应极简且不含污染', () => {
    expect(isMinimalContextRequest('读一下网页 https://example.com')).toBe(true);
    expect(isMinimalContextRequest('看一下网站 https://example.com')).toBe(true);
    expect(isMinimalContextRequest('读取链接 https://example.com')).toBe(true);
    expect(isMinimalContextRequest('打开网址 https://example.com')).toBe(true);
    const q = '读一下网页 https://example.com';
    const polluted = '【系统感知环境】小说标题：《别叫我恶魔》 AI 扫榜 TOP30';
    const minimalOutput = isMinimalContextRequest(q) ? q : polluted + q;
    expect(minimalOutput).not.toContain('别叫我恶魔');
    expect(minimalOutput).not.toContain('AI 扫榜');
  });
  it('V2EX/YouTube 等平台应极简', () => {
    expect(isMinimalContextRequest('v2ex 热门')).toBe(true);
    expect(isMinimalContextRequest('youtube 热门')).toBe(true);
    expect(isMinimalContextRequest('reddit 热门')).toBe(true);
    expect(isMinimalContextRequest('github trending')).toBe(true);
    expect(isMinimalContextRequest('rss https://hnrss.org/frontpage')).toBe(true);
    expect(isMinimalContextRequest('雪球 行情')).toBe(true);
  });
  it('Exa 全网搜索应极简', () => {
    expect(isMinimalContextRequest('exa搜索 人工智能')).toBe(true);
    expect(isMinimalContextRequest('全网搜索 最新进展')).toBe(true);
    expect(isMinimalContextRequest('exa 人工智能')).toBe(true);
  });
  it('Doctor 诊断应极简', () => {
    expect(isMinimalContextRequest('doctor')).toBe(true);
    expect(isMinimalContextRequest('诊断一下')).toBe(true);
    expect(isMinimalContextRequest('健康检查')).toBe(true);
    expect(isMinimalContextRequest('渠道体检')).toBe(true);
  });
  it('系统安装应极简', () => {
    expect(isMinimalContextRequest('安装 浏览器')).toBe(true);
    expect(isMinimalContextRequest('帮我安装一下 vscode')).toBe(true);
    expect(isMinimalContextRequest('install feedparser')).toBe(true);
  });
});
