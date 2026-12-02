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
 */
import { toolLabelOf } from '@/reader/toolLabels';
import { memeZoneTitle } from '@/views/meme-library-v3/zoneLabels';

/** 静态地址：一字不差才匹配 */
const STATIC_TITLES: Record<string, string> = {
  '/': '书架主页',
  '/incubate': '新建孵化作品',
  '/inspirations': '灵感暂存箱',
  '/fusion': '融合工作台',
  '/ai/models': '模型配置',
  '/ai/skills': '技能管理',
  '/learning': '学习引擎',
  '/melt': '熔书库',
  '/cover': '封面创作',
  /* 旧地址 /ai/learning 只是重定向，不单独取名：标题由目标页 /learning 决定 */
  '/market': 'AI 扫榜',
  '/market/news': '行业资讯',
  '/ranking': '排行榜',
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

/** 兼容旧调用点：未命中回落到品牌名 */
export function getPageTitle(pathname: string): string {
  return lookupPageTitle(pathname) ?? '梨白 · 笔最好使';
}
