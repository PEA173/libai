import React, { Suspense, useEffect, useState } from 'react';
import { useRoutes, Navigate } from 'react-router-dom';
import { KeepAlive } from 'react-activation';
import { Spin } from 'antd';
import { routeLoaders } from './routePrefetch';

/* 懒加载占位组件：延迟 140ms 才显影，命中预加载/高速切换时零闪烁 */
const LoadingFallback = () => {
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const t = window.setTimeout(() => setVisible(true), 140);
    return () => window.clearTimeout(t);
  }, []);
  if (!visible) return null;
  return (
    <div style={{
      display: 'flex',
      flexDirection: 'column',
      justifyContent: 'center',
      alignItems: 'center',
      height: '100%',
      minHeight: 360,
      borderRadius: 'var(--ds-radius-panel)',
      padding: 40,
    }}>
      <Spin size="default" />
      <div style={{ marginTop: 12, fontSize: 13, color: 'var(--ds-text-secondary)', fontWeight: 500 }}>正在加载页面…</div>
    </div>
  );
};

import { LEGACY_ROUTE_REDIRECTS } from './routePaths';

/* ========== 书架与作品管理 ========== */
const Bookshelf = React.lazy(routeLoaders.bookshelf);
const BookSettings = React.lazy(routeLoaders.bookSettings);
const NovelDetail = React.lazy(routeLoaders.novelDetail);
const DownloadedNovelPage = React.lazy(() => import('../views/bookshelf/DownloadedNovelPage'));
const RAGSearchPage = React.lazy(() => import('../views/bookshelf/RAGSearchPage'));
const MultiBoardInsightPage = React.lazy(() => import('../views/ranking/MultiBoardInsightPage'));
const CrossPlatformIPPage = React.lazy(() => import('../views/ranking/CrossPlatformIPPage'));

/* ========== 创作中心 ========== */
const ChapterEditor = React.lazy(routeLoaders.chapterEditor);
/* 核心工具工作台（AI-Reader 分析全屏页，路由 /chapters/:novelId/tools/:tool） */
const ToolsLayout = React.lazy(routeLoaders.toolsLayout);

/* ========== AI工具箱 ========== */
const ModelConfig = React.lazy(routeLoaders.modelConfig);
const Plugins = React.lazy(routeLoaders.plugins);
const MicroPluginRunner = React.lazy(routeLoaders.microPluginRunner);
/* 历史对话（T-181）：列出 / 搜索 / 继续对话 / 改名 / 删除，数据在本软件自己的会话库 */
const HistoryConsole = React.lazy(routeLoaders.historyConsole);
/* 技能管理 Pro（2026-10-23）：行列表 + 目录管理 + 内置技能编辑/留痕/恢复默认 */
const SkillManagerPro = React.lazy(routeLoaders.skillManagerPro);
const LearningEngine = React.lazy(routeLoaders.learningEngine);

/* ========== 内置浏览器 ========== */
const BrowserTab = React.lazy(routeLoaders.browserTab);
const BookReadTab = React.lazy(routeLoaders.bookReadTab);

/* ========== 封面创作 ========== */
const CoverStudio = React.lazy(routeLoaders.coverStudio);
/* ========== 市场与数据 ========== */
const MarketRadar = React.lazy(routeLoaders.marketRadar);
/* 漫剧工坊（批 2 前半：三源立项 + 项目台账） */
const DramaWorkshop = React.lazy(routeLoaders.dramaWorkshop);
const DramaProjectDetail = React.lazy(routeLoaders.dramaProjectDetail);

/* ========== 梗库系统 ========== */
const MemeAppShell = React.lazy(routeLoaders.memeAppShell);
const RadarZone = React.lazy(routeLoaders.radarZone);
const WorkshopZone = React.lazy(routeLoaders.workshopZone);
const SpaceZone = React.lazy(routeLoaders.spaceZone);
const ApplyZone = React.lazy(routeLoaders.applyZone);
const IncubationZone = React.lazy(routeLoaders.incubationZone);
const MemeDetailV3 = React.lazy(routeLoaders.memeDetailV3);

/* ========== 灵感暂存箱 ========== */
const InspirationBox = React.lazy(routeLoaders.inspirationBox);

/* ========== 熔书库（独立域，2026-10-22：与梗库同级、数据彻底隔离） ========== */
const MeltLibrary = React.lazy(routeLoaders.meltLibrary);

/* ========== 融合工作台 V2（统一融合领域入口） ========== */
const FusionWorkspace = React.lazy(routeLoaders.fusionWorkspace);

/* ========== 排行榜 ========== */
const Ranking = React.lazy(routeLoaders.ranking);

/* ========== 系统设置 ========== */
const Settings = React.lazy(routeLoaders.settings);
const MobileCompanionView = React.lazy(routeLoaders.mobileCompanionView);
const MobileMemoView = React.lazy(routeLoaders.mobileMemoView);
/* 本地推理引擎状态页（T-017）：llama-server / ollama 两套运行时的状态、显存、推荐模型 */
const LocalEngine = React.lazy(routeLoaders.localEngine);

/* ========== 小说孵化（作品生命周期必经层） ========== */
const IncubateEntry = React.lazy(routeLoaders.incubateEntry);
const IncubationWorkspace = React.lazy(routeLoaders.incubationWorkspace);

/* ========== 错误页面 ========== */
const NotFound = React.lazy(routeLoaders.notFound);
const ServerError = React.lazy(routeLoaders.serverError);

/* ========== 路由配置 ========== */
const SuspenseWrap: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <Suspense fallback={<LoadingFallback />}>{children}</Suspense>
);

/** 高频重型页面路由级保活：切走保留 DOM/状态与滚动位，切回零重建秒开
 *  注意：react-activation 会把 children 搬到根层 <AliveScope> 渲染，
 *  因此 <SuspenseWrap> 必须在 <KeepAlive> 内部且外包一层稳定容器 div，
 *  否则 React.lazy 挂起时 <KeepAlive> 抓取到 0 个 DOM 节点或 Suspense 越界，导致页面永久白屏。 */
const KeepAliveRoute: React.FC<{ cacheKey: string; children: React.ReactNode }> = ({ cacheKey, children }) => (
  <KeepAlive id={cacheKey} cacheKey={cacheKey} saveScrollPosition>
    <div style={{ height: '100%', minHeight: 0, width: '100%' }}>
      <SuspenseWrap>{children}</SuspenseWrap>
    </div>
  </KeepAlive>
);

const routeConfig = [
  /* 书架与作品管理 */
  { path: '/', element: <SuspenseWrap><Bookshelf /></SuspenseWrap> },
  { path: '/books/:id/detail', element: <SuspenseWrap><NovelDetail /></SuspenseWrap> },
  { path: '/books/:id/settings', element: <SuspenseWrap><BookSettings /></SuspenseWrap> },

  /* 小说孵化：/incubate 为重定向/空态承载页，工作区按项目 id 直达 */
  { path: '/incubate', element: <SuspenseWrap><IncubateEntry /></SuspenseWrap> },
  { path: '/incubate/:projectId/workspace', element: <SuspenseWrap><IncubationWorkspace /></SuspenseWrap> },

  /* 创作中心 - 统一编辑器入口 */
  { path: '/chapters/:id', element: <SuspenseWrap><ChapterEditor /></SuspenseWrap> },
  /* 创作中心 - 核心工具工作台（novelId 即 reader 库小说 id，缺省落到人物关系） */
  { path: '/chapters/:novelId/tools', element: <Navigate to="graph" replace /> },
  { path: '/chapters/:novelId/tools/:tool', element: <SuspenseWrap><ToolsLayout /></SuspenseWrap> },

  /* AI工具箱 */
  /* /ai/comic（漫剧工坊）、/ai/prompt-workshop、/ai/skill-plaza 已删：
     三者均为无后端支撑的空壳界面，路由一并移除，不留死入口（2026-09-29） */
  { path: '/ai/models', element: <KeepAliveRoute cacheKey="route:models"><ModelConfig /></KeepAliveRoute> },
  { path: '/ai/skills', element: <KeepAliveRoute cacheKey="route:skills"><SkillManagerPro /></KeepAliveRoute> },
  /* 学习引擎：独立页面（2026-10-04 用户要求「单独入口 + 单独页面，不要弹面板」）。
     旧地址 /ai/learning 是它做过独立路由时的形态，留一条重定向认旧书签。 */
  { path: '/learning', element: <KeepAliveRoute cacheKey="route:learning"><LearningEngine /></KeepAliveRoute> },
  { path: '/ai/learning', element: <Navigate to="/learning" replace /> },

  /* 内置浏览器：标签条「+」新开的标签落在这里。tabId 与标签 key 同值，
     标签行高亮/关闭靠它对回 EditorTabRow。 */
  { path: '/browser/:tabId', element: <SuspenseWrap><BrowserTab /></SuspenseWrap> },

  /* 独立小说阅读标签页：铺满编辑区，不阻塞切回其他标签页 */
  { path: '/read/:bookId', element: <SuspenseWrap><BookReadTab /></SuspenseWrap> },

  /* 封面创作（独立页面 + 支持 ?novelId=xxx 携带作品参数） */
  { path: '/cover', element: <KeepAliveRoute cacheKey="route:cover"><CoverStudio /></KeepAliveRoute> },

  /* 市场与数据 */
  { path: '/market', element: <SuspenseWrap><MarketRadar /></SuspenseWrap> },

  /* 漫剧工坊（旧 /ai/comic 空壳已删，这里是带后端支撑的新实现，不复用旧地址） */
  /* 漫剧工坊：入口上锁时两条地址都只渲染锁屏页（手打 projectId 也一样落到锁屏）。
     开关在 constants/dramaAccess.ts，是唯一一处判据。 */
  {
    path: '/creative/drama',
    element: <KeepAliveRoute cacheKey="route:drama"><DramaWorkshop /></KeepAliveRoute>,
  },
  {
    path: '/creative/drama/:projectId',
    element: <SuspenseWrap><DramaProjectDetail /></SuspenseWrap>,
  },

  /* 梗库系统 */
  /* 旧入口（trope-library / meme2 语义重叠）统一废弃并重定向到 V3 */
  { path: '/trope-library', element: <Navigate to="/meme3" replace /> },
  { path: '/meme2', element: <Navigate to="/meme3" replace /> },
  { path: '/meme2/:id', element: <Navigate to="/meme3" replace /> },
  { path: '/meme2/work-fit', element: <Navigate to="/meme3/apply" replace /> },
  { path: '/meme2/incubation', element: <Navigate to="/meme3/incubation" replace /> },
  /* 梗库 V3：AppShell 嵌套布局 + 5 一级区域 */
  {
    path: '/meme3',
    element: <SuspenseWrap><MemeAppShell /></SuspenseWrap>,
    children: [
      { index: true, element: <SuspenseWrap><RadarZone /></SuspenseWrap> },
      { path: 'workshop', element: <SuspenseWrap><WorkshopZone /></SuspenseWrap> },
      { path: 'space', element: <SuspenseWrap><SpaceZone /></SuspenseWrap> },
      { path: 'apply', element: <SuspenseWrap><ApplyZone /></SuspenseWrap> },
      { path: 'incubation', element: <SuspenseWrap><IncubationZone /></SuspenseWrap> },
    ],
  },
  /* 梗详情（候选叙事六段）：/meme3/meme/:id */
  { path: '/meme3/meme/:id', element: <SuspenseWrap><MemeDetailV3 /></SuspenseWrap> },

  /* 灵感暂存箱 */
  { path: '/inspirations', element: <KeepAliveRoute cacheKey="route:inspirations"><InspirationBox /></KeepAliveRoute> },

  /* 熔书库（独立域：/api/melt + data/melt.db，不与拆书/素材卡/灵感/梗库混用） */
  { path: '/melt', element: <KeepAliveRoute cacheKey="route:melt"><MeltLibrary /></KeepAliveRoute> },

  /* 融合工作台 V2（统一融合领域入口；:sessionId 供灵感箱「选择资产」加入后直达会话） */
  { path: '/fusion', element: <KeepAliveRoute cacheKey="route:fusion"><FusionWorkspace /></KeepAliveRoute> },
  { path: '/fusion/:sessionId', element: <SuspenseWrap><FusionWorkspace /></SuspenseWrap> },

  /* 排行榜与跨平台多榜 AI 解读独立工作区标签页 */
  { path: '/ranking', element: <KeepAliveRoute cacheKey="route:ranking"><Ranking /></KeepAliveRoute> },
  { path: '/ranking/insight', element: <KeepAliveRoute cacheKey="route:ranking-insight"><MultiBoardInsightPage /></KeepAliveRoute> },
  { path: '/ranking/cross-platform', element: <KeepAliveRoute cacheKey="route:ranking-cross-platform"><CrossPlatformIPPage /></KeepAliveRoute> },
  /* 书架跨书 AI 智能检索 & 已下载小说详情独立标签页 */
  { path: '/bookshelf/rag', element: <KeepAliveRoute cacheKey="route:bookshelf-rag"><RAGSearchPage /></KeepAliveRoute> },
  { path: '/bookshelf/downloaded/:bookId', element: <SuspenseWrap><DownloadedNovelPage /></SuspenseWrap> },

  /* 系统设置与手机访问 */
  { path: '/settings', element: <KeepAliveRoute cacheKey="route:settings"><Settings /></KeepAliveRoute> },
  { path: '/settings/mobile', element: <Navigate to="/settings?tab=mobile" replace /> },
  { path: '/mobile-sync', element: <Navigate to="/settings?tab=mobile" replace /> },
  { path: '/mobile', element: <SuspenseWrap><MobileCompanionView /></SuspenseWrap> },
  { path: '/mobile/memo', element: <SuspenseWrap><MobileMemoView /></SuspenseWrap> },
  { path: '/m/memo', element: <SuspenseWrap><MobileMemoView /></SuspenseWrap> },
  /* 本地推理引擎状态页（T-017）：独占地址，避免和 /settings 的 ?tab= 深链混在一起 */
  { path: '/settings/local-engine', element: <KeepAliveRoute cacheKey="route:local-engine"><LocalEngine /></KeepAliveRoute> },
  /* 健康诊断与 Obsidian 已归位为 /settings 的内部标签（2026-09-29）。
     旧地址保留为重定向而不是删掉：它们是书签与外部按钮的目标，
     直接删会让旧链接落进 404。重定向后由 Settings 读 ?tab= 切到对应标签。 */
  { path: '/settings/health', element: <Navigate to="/settings?tab=health" replace /> },
  { path: '/settings/obsidian', element: <Navigate to="/settings?tab=obsidian" replace /> },
  { path: '/settings/mcp', element: <Navigate to="/settings?tab=mcp" replace /> },
  { path: '/mcp', element: <Navigate to="/settings?tab=mcp" replace /> },
  /* 插件页（2026-10-19）：独立页承载管理面，同时支持设置页 ?tab= 深链 */
  { path: '/plugins', element: <KeepAliveRoute cacheKey="route:plugins"><Plugins /></KeepAliveRoute> },
  { path: '/plugins/run/:slug', element: <MicroPluginRunner /> },
  { path: '/settings/plugins', element: <Navigate to="/settings?tab=plugins" replace /> },
  /* 历史对话（T-181）：独立页；设置页「通用」里有快捷入口 */
  { path: '/history', element: <KeepAliveRoute cacheKey="route:history"><HistoryConsole /></KeepAliveRoute> },

  /* 历史 Agent 远控旧路由重定向 */
  { path: '/deconstruct', element: <Navigate to="/" replace /> },
  { path: '/outline', element: <Navigate to="/" replace /> },
  { path: '/narrative/foreshadow', element: <Navigate to="/" replace /> },
  { path: '/narrative/causality', element: <Navigate to="/" replace /> },
  { path: '/v13-features', element: <Navigate to="/" replace /> },
  { path: '/chat', element: <Navigate to="/history" replace /> },
  { path: '/group-chat', element: <Navigate to="/history" replace /> },
  { path: '/bookshelf', element: <Navigate to="/" replace /> },

  /* 错误页面 */
  { path: '/404', element: <SuspenseWrap><NotFound /></SuspenseWrap> },
  { path: '/500', element: <SuspenseWrap><ServerError /></SuspenseWrap> },

  /* 创作流水线（/pipeline/* 七页）与 /incubate/:projectId/finalize 已整体移除（2026-09-30）。
     它们是 creation pipeline 的调试控制台：手填 draft_id/run_id/idempotency_key，
     直接暴露 fencing_token、epoch、CAS 409 等内部字段；生产库 30 张表实测全为 0 行，
     后端除自身路由外零调用方，draft 与孵化 project 之间也不存在任何关联列或映射表。
     保留它等于给作者一个跑不通的控制台，与「小说创作软件」的产品定位无关。
     后端 creation_pipeline 服务与 /api/creation/* 路由保留，将来要做真功能时可重启。 */

  /* 旧地址重定向：表在 ./routePaths（标签恢复也用同一张表）。
     刷新落在已经搬家的老地址时直接去现地址，而不是给用户看一张 404 页。 */
  ...LEGACY_ROUTE_REDIRECTS.map(({ path, to }) => ({
    path,
    element: <Navigate to={to} replace />,
  })),

  /* 兜底 404：必须是最后一条，放前面会吞掉上方所有路径 */
  { path: '*', element: <SuspenseWrap><NotFound /></SuspenseWrap> },
];

/** 路由一致性测试的对照物：逐条 URL 断言"没有落到兜底页" */
export { routeConfig };
export const NOT_FOUND_VIEW = NotFound;

export function Routes() {
  return useRoutes(routeConfig);
}

export default routeConfig;
