/**
 * navigationRegistry.ts — 全软件唯一导航数据源
 *
 * 功能导航统一：
 * - 本注册表是全部功能子入口的唯一数据源，activityRegistry 决定每项归属哪个活动栏区域
 * - 新增功能只改这里，禁止在组件内散落硬编码导航项
 */
import type { ReactNode } from 'react';
import {
  HomeOutlined,
  RiseOutlined,
  BulbOutlined,
  ToolOutlined,
  BookOutlined,
  SettingOutlined,
  ThunderboltOutlined,
  AppstoreOutlined,
  VideoCameraOutlined,
  ReadOutlined,
  PictureOutlined,
  MobileOutlined,
  HistoryOutlined,
} from '@ant-design/icons';

/* ========== 分组定义 ========== */

export type NavGroupKey = 'workspace' | 'ai' | 'models' | 'system';

export interface NavGroup {
  key: NavGroupKey;
  label: string;
}

/** 分组顺序即导航面板渲染顺序 */
export const NAV_GROUPS: NavGroup[] = [
  { key: 'workspace', label: '工作区' },
  { key: 'ai', label: 'AI能力' },
  { key: 'models', label: '模型与Agent' },
  { key: 'system', label: '系统设置' },
];

/* ========== 导航项 ========== */

export interface NavItem {
  id: string;
  title: string;
  icon: ReactNode;
  /** 可直接导航的路径 */
  path?: string;
  group: NavGroupKey;
  description?: string;
}

/**
 * 全部**静态地址**的功能入口（路径与 ui-frontend/src/router/index.tsx 保持一致）
 *
 * 不在此登记的三类，各自有别的入口承担：
 * - 8 个创作工具 → 活动栏「创作工具」侧视图（名字来自 reader/toolLabels.ts）
 * - M2 创作控制四项 → 编辑器内抽屉，不占路由
 * - 带 id 的页面（/chapters/:id、/books/:id/*、/incubate/:id/*、/meme3/meme/:id）
 *   → 由各自的列表/卡片行进入，静态注册表放一行也跳不到具体对象
 * 以前这里写着「覆盖路由全表 0遗漏」，其实 /pipeline/* 七条整组缺失（只能手打地址），
 * 那句话是错的；现在按上面三类如实描述。
 */
export const navigationItems: NavItem[] = [
  /* ---------- 工作区 ---------- */
  { id: 'bookshelf', title: '书架主页', icon: <HomeOutlined />, path: '/', group: 'workspace', description: '作品列表与新建小说' },

  /* ---------- AI能力 ---------- */
  /* 「AI 扫榜」与「封面创作」曾于同日按「撤左侧入口」删除，2026-10-20 用户改判恢复：
     扫榜入口合并 /market + /ranking（排行榜是页面内切换器，不单列第二项）；
     封面创作恢复独立入口（工作台功能完整，不藏在作品设置里）。 */
  { id: 'market', title: 'AI 扫榜', icon: <RiseOutlined />, path: '/market', group: 'ai', description: '市场热点与题材分析' },
  { id: 'cover', title: '封面创作', icon: <PictureOutlined />, path: '/cover', group: 'ai', description: 'AI 封面生成与排版设计' },
  { id: 'skills', title: '技能管理', icon: <ToolOutlined />, path: '/ai/skills', group: 'ai' },
  {
    id: 'drama-workshop',
    title: '漫剧工坊',
    icon: <VideoCameraOutlined />,
    path: '/creative/drama',
    group: 'ai',
    /* 只写已落地的部分：分镜与逐镜头生产还没做，写在入口说明里就是超卖 */
    description: '小说改编漫剧：三源立项、分集改编、单集剧本',
  },
  {
    id: 'learning',
    title: '学习引擎',
    icon: <ReadOutlined />,
    path: '/learning',
    group: 'ai',
    /* 只写已落地的：第三屏「作品分析」跟着当前作品走，不是一进来就能用 */
    description: '导入原文 → 提炼方法卡 → 人工确认成技能；作品分析需先打开一部作品',
  },
  /* comic（漫剧工坊）、prompt-workshop（提示词工坊）、skill-plaza（技能广场）
     已删：三者无后端支撑，属空壳界面（2026-09-29） */
  /* 梗库统一入口：trope-library / meme2 语义重叠，已合并为 V3 单一入口（旧路径重定向） */
  { id: 'meme3', title: '梗库', icon: <BookOutlined />, path: '/meme3', group: 'ai', description: '发现·分析·复用·应用·追踪（市场现象→机制→作品应用→落地正文）' },
  /* 熔书库（2026-10-22）：独立域，与梗库同级；数据在 data/melt.db，不与拆书/素材卡/灵感/梗库混用 */
  { id: 'melt', title: '熔书库', icon: <ReadOutlined />, path: '/melt', group: 'ai', description: '跨作品拆书卡片库：投书入炉→AI 拆解→熔卡沉淀→熔合复用' },

  /* ---------- 创作工作区 ---------- */
  /* incubation（小说孵化中心 → /?tab=incubation）不再单列（2026-09-30 C1）：
     活动栏「孵化项目」的侧栏已直接列项目（ProjectListView），
     书架 tab「作品孵化」是完整管理页——本条目没有任何 itemIds 引用，
     属于既不渲染也跳不准的死条目 */

  /* ---------- 模型与Agent ---------- */
  { id: 'models', title: '模型配置', icon: <AppstoreOutlined />, path: '/ai/models', group: 'models' },
  /* 本地推理引擎（T-017）：llama-server 与 ollama 两套运行时的状态页——
     显存水位、已加载模型、按显卡推荐的 GGUF。此前这些能力只在日志里，用户看不见。 */
  { id: 'local-engine', title: '本地推理引擎', icon: <ThunderboltOutlined />, path: '/settings/local-engine', group: 'models', description: '两套本地运行时状态、显存水位与按显卡推荐的模型' },
  /* 手机访问（2026-10-20）：手机扫码即同步访问（局域网+公网，实时同屏），与模型配置/技能管理等同级 */
  { id: 'mobile-sync', title: '远程访问', icon: <MobileOutlined />, path: '/settings/mobile', group: 'system', description: '扫码或公网即同步访问，局域网与公网多端实时同屏' },
  /* 插件页（2026-10-19）：对标 DeepSeek Harness 的插件安装页；独立页 /plugins，
     设置页另有 ?tab=plugins 深链（同一 PluginsSettingsSection，不重复实现） */
  { id: 'plugins', title: '插件', icon: <ToolOutlined />, path: '/plugins', group: 'models', description: '安装、启用和配置插件' },
  /* 历史对话（T-181）：软件级「过去说过什么」原先没有落点 */
  { id: 'history', title: '历史对话', icon: <HistoryOutlined />, path: '/history', group: 'models', description: '搜索过去的对话、接着上次继续说、改名或删除' },

  /* ---------- 系统设置 ---------- */
  { id: 'settings', title: '系统设置', icon: <SettingOutlined />, path: '/settings', group: 'system' },
  /* health（健康诊断）、obsidian（Obsidian 知识库）不再单列：已归位为 /settings 的
     内部标签（?tab=health / ?tab=obsidian），侧栏各占一行等于让同一功能有两个入口 */

  /* ---------- 素材与灵感 ---------- */
  /* 灵感箱另有 MainLayout 顶栏的灯泡快捷入口（带总数角标），与本条目同源 /inspirations，
     是刻意的双入口而不是分叉；融合工作台此前没有任何导航入口，靠这两条才可发现 */
  { id: 'inspiration', title: '灵感暂存箱', icon: <BulbOutlined />, path: '/inspirations', group: 'workspace', description: '灵感片段与素材暂存' },
  /* fusion（融合工作台）不再单列侧栏项（2026-09-30）：内嵌灵感箱宽抽屉是唯一主形态，
     独立页 + 抽屉双呈现让用户不知道自己在哪个融合里。/fusion 路由保留，
     仅供编辑器 AI 面板与书签 deep-link（pathPrefixes 仍含 /fusion 维持活动栏高亮） */

  /* 创作流水线（/pipeline/* 七页）已整体移除（2026-09-30）：调试控制台，
     手填 draft_id、生产库 0 行数据、与孵化项目无关联，不是创作软件该有的界面。 */
];

/* ========== 查询函数 ========== */

export function getNavItemsByGroup(group: NavGroupKey): NavItem[] {
  return navigationItems.filter((item) => item.group === group);
}

export function findNavItemById(id: string): NavItem | undefined {
  return navigationItems.find((item) => item.id === id);
}

/** 按路径前缀匹配当前项（/market/news → /market） */
export function findNavItemByPath(pathname: string): NavItem | undefined {
  if (pathname === '/') return findNavItemById('bookshelf');
  const sorted = [...navigationItems]
    .filter((i) => i.path)
    .sort((a, b) => (b.path || '').length - (a.path || '').length);
  return sorted.find((item) => item.path && pathname.startsWith(item.path));
}
