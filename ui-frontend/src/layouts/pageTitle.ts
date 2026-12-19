/**
 * pageTitle — 地址 → 页面中文名（唯一来源）
 *
 * 原先内联在 MainLayout.tsx，被壳顶栏和 WorkbenchToolbar 两处需要。
 * 复制两份会让同一个页面在两个位置显示不同名字。
 *
 * 匹配口径（2026-09-29 重做）：**静态表精确匹配 + 动态表整段正则**，
 * 且 '/' 只作为 '/' 这一条的名字，不再当前缀。
 * 旧实现按 key 长度倒序做 startsWith，于是 '/' 命中一切地址：
 * /meme3、/pipeline/*、/404、/books/1/detail 全部显示「书架主页」，
 * 未登记地址也不回落品牌名而是冒充书架。这条由 e2e/shell-sweep.spec.ts 逐页钉住。
 *
 * 覆盖口径（2026-12-19）：router 里每条 path 都必须有名字，含动态段与
 * 重定向条目。起因是 /ranking/insight、/ranking/cross-platform 没登记，
 * 顶栏面包屑回落品牌名「AI 扫榜/排行榜 › 梨白 · 笔最好使」，而标签上
 * 明明写着「AI 解读」。重定向条目按落点页命名（它最终渲染的就是那一页）；
 * 独立工作区标签页与开标签时写进标签的名字同值（AI 解读 / 全网趋势与机会 /
 * 跨书 AI 智能检索，见 utils/openWorkspaceTab 调用方），面包屑靠同名判定去重。
 * 全覆盖由 __tests__/pageTitle.test.ts 遍历 router + 旧地址表断言，新增路由
 * 漏登记即红。面包屑/顶栏只许用 lookupPageTitle（未命中就不画那一层），
 * 品牌名回落只留给窗口标题一类兜底，见 getPageTitle。
 */
import { toolLabelOf } from '@/reader/toolLabels';
import { memeZoneTitle } from '@/views/meme-library-v3/zoneLabels';

/** 静态地址：一字不差才匹配 */
const STATIC_TITLES: Record<string, string> = {
  '/': '书架主页',
  '/incubate': '孵化项目',
  '/inspirations': '灵感暂存箱',
  '/fusion': '百书熔炉',
  '/bookshelf/rag': '跨书 AI 智能检索',
  '/ai/models': '模型配置',
  '/ai/skills': '技能管理',
  '/learning': '学习引擎',
  '/melt': '熔书库',
  '/cover': '封面创作',
  '/market': 'AI 扫榜',
  '/market/news': '行业资讯',
  '/ranking': '排行榜',
  /* 独立工作区标签页：名字与开标签时写进标签的标题同值（openWorkspaceTab 调用方），
     面包屑同名去重靠它；不登记时顶栏显示品牌名（2026-12-19 用户截图红圈） */
  '/ranking/insight': 'AI 解读',
  '/ranking/cross-platform': '全网趋势与机会',
  '/plugins': '插件管理',
  '/history': '历史对话',
  '/settings': '系统设置',
  '/creative/drama': '漫剧工坊',
  /* 这两条是既有路由但一直没登记名字（pageTitle.test 一直红），补上以消除红测试 */
  '/mobile': '手机同屏',
  /* 移动端备忘录（MobileMemoView，/m 是手机端短地址） */
  '/mobile/memo': '备忘录',
  '/m/memo': '备忘录',
  '/settings/local-engine': '本地推理引擎',
  '/404': '页面不存在',
  '/500': '服务异常',
  /* ---- 重定向条目：按落点页命名。它最终渲染的就是落点页，
     面包屑/标题在重定向那一帧也不许冒品牌名或旧页名。 ---- */
  /* 学习引擎旧地址（原注释说不单独取名，结果面包屑回落品牌名，改为落点名） */
  '/ai/learning': '学习引擎',
  '/ai-tools/learning': '学习引擎',
  /* 梗库旧入口 → /meme3 各区（名字与 memeZoneTitle 同值） */
  '/trope-library': '梗雷达',
  '/meme2': '梗雷达',
  '/meme2/work-fit': '作品应用',
  '/meme2/incubation': '孵化记录',
  /* 设置旧地址 → /settings?tab=…，按分区名（settingsNav.ts 的 label） */
  '/settings/mobile': '远程访问',
  '/mobile-sync': '远程访问',
  '/settings/health': '健康诊断',
  '/settings/obsidian': 'Aris 人设与记忆',
  '/settings/mcp': 'MCP外部连接服务',
  '/mcp': 'MCP外部连接服务',
  '/settings/plugins': '插件',
  /* 历史旧路由 → 书架主页 / 历史对话 */
  '/bookshelf': '书架主页',
  '/deconstruct': '书架主页',
  '/outline': '书架主页',
  '/narrative/foreshadow': '书架主页',
  '/narrative/causality': '书架主页',
  '/v13-features': '书架主页',
  '/chat': '历史对话',
  '/group-chat': '历史对话',
  /* 旧地址表（router/routePaths.ts LEGACY_PATH_REDIRECTS）其余条目 */
  '/ai-tools/model-config': '模型配置',
  '/ai-tools/models': '模型配置',
  '/ai-tools': '模型配置',
  '/ai/model-config': '模型配置',
  '/model-config': '模型配置',
  '/settings/model-config': '模型配置',
  '/ai-tools/skills': '技能管理',
  /* /agent 等改投设置页：routePaths 注释定的口径就是面包屑写「系统设置」 */
  '/agent': '系统设置',
  '/settings/agent': '系统设置',
  '/settings/ai-assistant': '系统设置',
};

/**
 * 带 id 的地址：正则必须 $ 锚死，否则 /chapters/1/tools/graph 会被
 * /chapters/([^/]+)$ 之外的写法误伤。名字来自页面自身的语义，不是猜的。
 */
const DYNAMIC_TITLES: Array<readonly [RegExp, string]> = [
  [/^\/books\/[^/]+\/detail$/, '作品详情'],
  [/^\/books\/[^/]+\/settings$/, '作品设置'],
  [/^\/incubate\/[^/]+\/workspace$/, '孵化工作区'],
  // 名字取自该页自己的标题「孵化处理工作台」；该页随创作流水线一同移除（2026-09-30）
  [/^\/chapters\/[^/]+$/, '章节编辑器'],
  [/^\/creative\/drama\/[^/]+$/, '漫剧项目工作台'],
  // 内置浏览器标签页（标签条「+」新开）。不登记就会回落成品牌名，
  // 面包屑上显示「梨最好食」而不是「内置浏览器」，等于没说这是什么页。
  [/^\/browser\/[^/]+$/, '内置浏览器'],
  /* 独立阅读标签页：标签写「阅读 · 书名」（BookReadTab），页名取其前缀，
     面包屑同名判定认「页名 · 对象」形态，不再重复画一层 */
  [/^\/read\/[^/]+$/, '阅读'],
  /* 熔炉会话与 /fusion 同页同名（页内标题「百书熔炉」） */
  [/^\/fusion\/[^/]+$/, '百书熔炉'],
  /* 已下载小说详情（标签写「下载 · 书名」，页名取页面自身语义） */
  [/^\/bookshelf\/downloaded\/[^/]+$/, '已下载小说'],
  /* 微插件运行页：具体插件名在页内，页名取运行器自身叫法 */
  [/^\/plugins\/run\/[^/]+$/, '微插件'],
  /* 梗库旧详情地址重定向到 /meme3，落点名同上 */
  [/^\/meme2\/[^/]+$/, '梗雷达'],
  /* 工具根地址重定向到 tools/outline（六旧维度已合并），落点名与真实页面一致 */
  [/^\/chapters\/[^/]+\/tools$/, '大纲设定总览'],
];

/** 未命中返回 null，由调用方决定兜底：路径 * 兜底渲染的就是 404 页 */
export function lookupPageTitle(pathname: string): string | null {
  const exact = STATIC_TITLES[pathname];
  if (exact) return exact;
  for (const [re, title] of DYNAMIC_TITLES) {
    if (re.test(pathname)) return title;
  }
  // /chapters/{readerId}/tools/{key}：名字与工具条同源，见 reader/toolLabels.ts
  const tool = /^\/chapters\/[^/]+\/tools\/([^/]+)$/.exec(pathname)?.[1];
  if (tool) return toolLabelOf(tool);
  // 梗库五个区域的名字来自 MemeAppShell 的区域表本身，不在这里另抄一份
  if (pathname === '/meme3' || pathname.startsWith('/meme3/')) return memeZoneTitle(pathname);
  return null;
}

/**
 * 兼容旧调用点：未命中回落到品牌名。
 * 只许窗口标题一类兜底用；面包屑/顶栏必须用 lookupPageTitle，
 * 未命中就不画那一层——品牌名不是页面名，画进面包屑等于没说这是什么页。
 */
export function getPageTitle(pathname: string): string {
  return lookupPageTitle(pathname) ?? '梨白 · 笔最好使';
}
