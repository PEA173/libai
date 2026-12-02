// 生成 coverage-inventory.csv 与 coverage-matrix.csv（单一定义，保证两表同源）
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = path.resolve(HERE, '..', '..', '..', 'docs', '全站实机验收-20261114');

const P = (id, domain, page, item, trigger, expect, api, source, status, evidence, note = '') => ({
  id, domain, page, item, trigger, expect, api, source, status, evidence, note,
});

const rows = [
  /* ---------- L0 壳层 ---------- */
  P('L0-01', 'L0壳层', '全局', '浅色→深色主题切换', '点击顶栏 aria-label="切换深色主题"', 'data-theme=dark、body 背景与文字色真实变化', '-', 'layouts/MainLayout.tsx:346-355', 'PASS', 'evidence/L0-theme-after-toggle.png; evidence/l0-shell.jsonl'),
  P('L0-02', 'L0壳层', '全局', '主题刷新后保持', '切换深色后 F5', '仍是深色，不闪回浅色', '-', 'App.tsx:40-44', 'PASS', 'evidence/L0-theme-after-reload.png; evidence/l0-shell.jsonl'),
  P('L0-03', 'L0壳层', '设置›通用', '主题三档「跟随系统」', '设置页选「跟随系统」并模拟系统深浅切换', '即时跟随系统', '-', 'views/settings/Settings.tsx:100-102', 'BLOCKED', '-', '本轮只验证浅/深两档切换与持久化；系统档需 emulatedMedia 补测'),
  P('L0-04', 'L0壳层', '活动栏', '7 个一级入口逐一点击', '点击 作品/孵化项目/封面创作/AI扫榜/漫剧工坊/素材与灵感/模型与设置', '路由、当前项高亮、左栏常驻三者一致', '-', 'workspace/activityRegistry.tsx:136-257', 'PASS', 'evidence/L0-act-*.png; evidence/l0-shell.jsonl'),
  P('L0-05', 'L0壳层', '标签页', '连续打开多标签并关闭当前', '7 个入口依次点击后在标签行关闭当前标签', '关闭后落到相邻标签且 URL 同步', '-', 'components/layout/WorkbenchToolbar.tsx:650-705', 'PASS', 'evidence/L0-tabs-after-close.png; evidence/l0-shell.jsonl'),
  P('L0-06', 'L0壳层', '标签页', '刷新后标签恢复', 'F5', '标签列表与当前地址恢复', '-', 'stores/useEditorTabsStore.ts; router/routePaths.ts:183-197', 'PASS', 'evidence/l0-shell.jsonl'),
  P('L0-07', 'L0壳层', '全局', '旧地址 301 式重定向（29 条）', '逐条访问 LEGACY_PATH_REDIRECTS', '全部落到新地址，不出现 404', '-', 'router/routePaths.ts:85-115', 'PASS', 'evidence/l1-routes.jsonl (REDIR-* 行); evidence/l1-summary.json'),
  P('L0-08', 'L0壳层', '错误页', '/404 与未知地址兜底', '访问 /404 与 /definitely-not-a-route', '渲染「页面不存在」与返回首页，无白屏', '-', 'router/index.tsx:268,250', 'PASS', 'evidence/error-states.json'),
  P('L0-09', 'L0壳层', '错误页', '/500 服务异常页', '访问 /500', '渲染「服务器错误」与重试/返回', '-', 'router/index.tsx:251', 'PASS', 'evidence/error-states.json'),
  P('L0-10', 'L0壳层', '全局', 'Ctrl+K 打开全局 AI 并聚焦输入框', '按 Ctrl+K', 'AI 面板从右侧滑入，activeElement 为 AI 文本域', '-', 'GlobalAIAssistant.tsx; 快捷键注册表', 'PASS', 'evidence/l0-ai.jsonl; evidence/L0-ai-ctrlK.png'),
  P('L0-11', 'L0壳层', '全局', 'Ctrl+B 折叠/展开侧栏', '按 Ctrl+B 两次', '折叠为 56px rail，再按恢复', '-', 'components/layout/SideBar.tsx:198-236', 'PASS', 'evidence/l0-shell.jsonl'),
  P('L0-12', 'L0壳层', '全局', 'Ctrl+Shift+P 命令面板', '按 Ctrl+Shift+P', '出现「搜索页面或功能，回车跳转」输入框与条目列表', '-', 'MainLayout.tsx:335-344', 'PASS', 'evidence/L0-ctrlshiftp.png; evidence/l0-ai.jsonl'),
  P('L0-13', 'L0壳层', '全局', 'AI 面板层级', '打开 AI 面板读取 computed z-index', 'z-index=1001（DS_Z.drawer），不遮挡 Modal', '.ai-panel', 'design-system/tokens/layers.ts', 'PASS', 'evidence/l0-shell.jsonl'),
  P('L0-14', 'L0壳层', '全局', '弹窗与 AI 面板叠加', '同时打开 AI 面板与 Modal', 'Modal/mask 高于面板，无穿透', '-', '-', 'BLOCKED', 'evidence/L4-layer-ai-modal.png', '未找到稳定可打开的 Modal（新建章节未弹窗），需补测'),
  P('L0-15', 'L0壳层', '全局', '全站控制台健康', '逐路由采集 console/pageerror', '无 error 级输出（antd 弃用告警除外）', '-', '全站', 'FAIL', 'evidence/l1-routes.jsonl', '每页 5-9 条 antd deprecated 以 console.error 输出（P3，见 DEF-09）'),

  /* ---------- L1 静态路由 ---------- */
  ...['/', '/incubate', '/ai/models', '/ai/skills', '/learning', '/cover', '/market', '/creative/drama',
    '/meme3', '/meme3/workshop', '/meme3/space', '/meme3/apply', '/meme3/incubation', '/inspirations',
    '/melt', '/fusion', '/ranking', '/settings', '/mobile', '/mobile/memo', '/m/memo',
    '/settings/local-engine', '/plugins', '/history', '/404', '/500'].map((route) => {
    const id = 'L1-' + (route === '/' ? 'ROOT' : route.replace(/^\//, '').replace(/[/?=]/g, '-'));
    const isMeme = route === '/meme3';
    return P(id, 'L1路由', route, '静态路由直达渲染', `地址栏直达 ${route}`, '主区渲染、无白屏、无 pageerror', route === '/meme3' ? '/api/meme3/legacy-pending' : '-', 'router/index.tsx', isMeme ? 'FAIL' : 'BLOCKED', `evidence/l1-routes.jsonl; evidence/L1-*.png`, isMeme ? '首次请求 legacy-pending 500（DEF-04）；页面本身非白屏' : '仅验证渲染与接口健康；逐控件交互未执行，按判定口径不判 PASS');
  }),

  /* ---------- L1 设置分区 ---------- */
  ...['general', 'assistant_mode', 'mobile', 'agent_security', 'mcp', 'plugins', 'fonts', 'shortcuts', 'health', 'obsidian'].map((tab) =>
    P(`L1-SETTINGS-${tab}`, 'L1路由', `/settings?tab=${tab}`, `设置分区 ${tab} 深链`, `地址栏直达 ?tab=${tab}`, '左栏分区高亮、主区渲染对应内容、刷新不丢失', '-', 'views/settings/settingsNav.ts:22-33', 'BLOCKED', `evidence/L2-settings-${tab}.png; evidence/l2-settings.jsonl`, '分区渲染与深链通过；逐控件交互未执行，不判 PASS'),
  ),

  /* ---------- L1 动态路由 ---------- */
  P('L1-DYN-books-detail', 'L1路由', '/books/:id/detail', '作品详情页', '从书架卡片点击作品', '详情页数据正确（标题/字数/章节）', '/api/novel/list', 'router/index.tsx:134', 'BLOCKED', '-', '本轮未进入详情页（导入后直接进编辑器），需补测'),
  P('L1-DYN-books-settings', 'L1路由', '/books/:id/settings', '作品设置页', '详情页/书架的设置入口', '设置项可读可存', '-', 'router/index.tsx:135', 'BLOCKED', '-', '同上，未进入'),
  P('L1-DYN-chapter-editor', 'L1路由', '/chapters/:id', '章节编辑器', '直达 /chapters/1794659231374', '章节树 + 正文 + 工具条渲染', '/api/novel/{id}/chapters', 'router/index.tsx:142', 'PASS', 'evidence/FLOW-editor-open.png; evidence/flow-editor.jsonl'),
  P('L1-DYN-tools-default', 'L1路由', '/chapters/:novelId/tools', '工具缺省跳转', '直达 /tools', '重定向到 graph 并渲染大纲设定总览', '-', 'router/index.tsx:144', 'PASS', 'evidence/L2-tools-_chapters_1794659231374_tools.png'),
  P('L1-DYN-tools-tool', 'L1路由', '/chapters/:novelId/tools/:tool', 'outline / analysis 工具页', '分别直达 outline、analysis、bridge-*', '两页均渲染，数据计数来自服务端', '/api/creative/outlines/list', 'reader/toolLabels.ts', 'BLOCKED', 'evidence/l2-tools-routes.jsonl', '渲染通过；工具内交互另见 WORLD-* / OUTLINE 行'),
  P('L1-DYN-browser', 'L1路由', '/browser/:tabId', '内置浏览器标签', '从编辑器标签条点「浏览器」新建', '标签条 + 地址栏 + 网页区（canvas 实帧）', '/api/browser/sessions', 'components/browser/BrowserTab.tsx', 'PASS', 'evidence/BROWSER-open.png; evidence/builtin-browser.jsonl'),
  P('L1-DYN-incubate-workspace', 'L1路由', '/incubate/:projectId/workspace', '孵化工作区直达', '直达已存在项目', '渲染 8 阶段工作区', '/api/incubate/sync/projects', 'router/index.tsx:139', 'PASS', 'evidence/FLOW-incubate-direct.png; evidence/flow-incubate.jsonl'),
  P('L1-DYN-drama-detail', 'L1路由', '/creative/drama/:projectId', '漫剧项目详情', '直达', '按开关渲染锁屏页', '-', 'constants/dramaAccess.ts (false)', 'N-A', 'evidence/L0-act-漫剧工坊.png', 'DRAMA_WORKSHOP_OPEN=false，产品明确未开放'),
  P('L1-DYN-meme-detail', 'L1路由', '/meme3/meme/:id', '梗详情六段', '从梗库列表点击', '详情页渲染', '/api/meme3/*', 'router/index.tsx:203', 'BLOCKED', '-', '梗库首屏 500（DEF-04），未进入详情'),
  P('L1-DYN-fusion-session', 'L1路由', '/fusion/:sessionId', '融合会话深链', '直达会话 id', '恢复融合会话', '/api/v1/fusion/*', 'router/index.tsx:213', 'BLOCKED', '-', '未创建融合会话，需补测'),

  /* ---------- 导入 / 书架 ---------- */
  P('SHELF-01', '作品域', '书架', '导入单个 TXT（3 章）', '导入作品 → 上传 [E2E-验收] 星海拾遗.txt', '创建作品并切出 3 章、字数 913', 'POST /api/novel/import-file', 'views/bookshelf/Bookshelf.tsx:1376-1440', 'PASS', 'evidence/FLOW-import-after.png; evidence/flow-import.jsonl'),
  P('SHELF-02', '作品域', '书架', '批量导入 200 章', '导入作品 → 上传 200 章 TXT', '200 章切分正确、耗时 < 10s', 'POST /api/novel/{id}/import-file', '同上', 'PASS', 'evidence/L4-import-batch-after.png; evidence/l4-import-batch.jsonl', '实测 4.57s，首末章标题正确'),
  P('SHELF-03', '作品域', '书架', '作品卡片章节/字数统计', '导入后刷新书架', '显示 3 章 / 913 字', 'GET /api/novel/list', 'stores/useNovelStore.ts:583-600', 'PASS', 'evidence/FLOW-bookshelf-verify-12s.png; evidence/flow-bookshelf-verify.json', '同步完成前会短暂闪 0 章 0 字（DEF-10）'),
  P('SHELF-04', '作品域', '书架', '新建作品（进入孵化）', '点击「新建作品」', '创建孵化项目并进入工作区', 'PUT /api/incubate/sync/projects/{id}', 'Bookshelf.tsx:1038-1050', 'PASS', 'evidence/FLOW-repro-after-10s.png; evidence/flow-repro.jsonl', '首次点击约 10s 才换页（DEF-08），无加载反馈'),
  P('SHELF-05', '作品域', '书架', '作品详情页', '点击作品卡片', '详情数据正确', 'GET /api/novel/list', 'Bookshelf.tsx:1052-1062', 'BLOCKED', '-', '未进入详情页'),

  /* ---------- 编辑器 ---------- */
  P('EDIT-01', '编辑器', '章节编辑器', '打开作品/章节树', '直达 /chapters/{novelId}', '3 章列表与正文 273 字', 'GET /api/novel/{id}/chapters', 'ChapterEditor.tsx', 'PASS', 'evidence/FLOW-editor-open.png; evidence/flow-editor.jsonl'),
  P('EDIT-02', '编辑器', '章节编辑器', '正文键盘输入', '在 ProseMirror 末尾输入标记', 'DOM 文本新增标记', '-', 'ChapterEditor.tsx:1049-1050', 'PASS', 'evidence/FLOW-editor-after-edit.png; evidence/flow-editor.jsonl'),
  P('EDIT-03', '编辑器', '章节编辑器', '自动保存（5s 设置）', '输入后等待 9 秒不按 Ctrl+S', '发出 PUT /api/novel/{id}/chapters/{id} 并落库', 'PUT /api/novel/{id}/chapters/{id}', 'hooks/useChapterSave.ts:143-163; hooks/useAutoSave.ts:49-73', 'FAIL', 'evidence/flow-editor2.jsonl; evidence/FLOW-editor2-after-reload.png', '9s 内无 PUT，保存状态停在「保存中」，刷新丢失（DEF-01）'),
  P('EDIT-04', '编辑器', '章节编辑器', 'Ctrl+S 保存 + 刷新持久化', '输入后按 Ctrl+S，再 F5', 'PUT 200，刷新后正文与编辑标记仍在', 'PUT /api/novel/{id}/chapters/{id}', 'useChapterSave.ts:60-134', 'PASS', 'evidence/diag-editor-save.jsonl; evidence/FLOW-editor2-after-reload.png'),
  P('EDIT-05', '编辑器', '章节编辑器', '章节快照/版本记录', '点击「章节快照」', '显示 v1 快照 283 字、来源 manual_save、回滚/发布操作', 'GET /api/novel/{id}/chapters/{id}/versions', '章节历史快照抽屉', 'PASS', 'evidence/L4-snapshot2.png; evidence/l4-snapshot-layer2.jsonl'),
  P('EDIT-06', '编辑器', '章节编辑器', '新建章节', '点击「新建章节」', '新增章节并切换正文', 'POST /api/novel/{id}/chapters', 'ChapterEditor.tsx:2786-2821', 'BLOCKED', 'evidence/L4-layer2.png', '点击后未观察到弹窗/新章节，需确认按钮触发的实际行为'),
  P('EDIT-07', '编辑器', '章节编辑器', '审稿菜单', '点击「审稿」', '展开主编/文笔/情节/人物等审稿项', '-', 'ChapterEditor 工具条', 'PASS', 'evidence/L2-tool-审稿.png; evidence/l2-editor-tools.jsonl'),
  P('EDIT-08', '编辑器', '章节编辑器', '剧情沙盘菜单', '点击「剧情沙盘」', '展开世界版本/分支/模拟/一致性检查', '-', 'ChapterEditor 工具条', 'PASS', 'evidence/L2-tool-剧情沙盘.png'),
  P('EDIT-09', '编辑器', '章节编辑器', '深度推演菜单', '点击「深度推演」', '展开因果链路/伏笔网络/推演沙盘等项', '-', 'ChapterEditor 工具条', 'PASS', 'evidence/L2-tool-深度推演.png'),
  P('EDIT-10', '编辑器', '章节编辑器', '格式与导出菜单', '点击「格式与导出」', '展开导出本章 TXT/MD、全书 TXT、设定集', '-', 'ChapterEditor 工具条', 'PASS', 'evidence/L4-export-menu.png; evidence/l4-export.jsonl'),
  P('EDIT-11', '编辑器', '章节编辑器', '导出本章 TXT', '菜单点击「导出本章 TXT」', '下载 881B 文件，含第一章标题与正文', '-', '导出实现', 'PASS', 'evidence/downloads/chapter.txt; evidence/l4-export.jsonl'),
  P('EDIT-12', '编辑器', '章节编辑器', '导出本章 Markdown', '菜单点击「导出本章 Markdown」', '下载 871B，标题为 # 第一章 信号', '-', '导出实现', 'PASS', 'evidence/downloads/chapter.md'),
  P('EDIT-13', '编辑器', '章节编辑器', '导出全书 TXT', '菜单点击「导出全书 TXT」', '下载 3107B，含三章正文', '-', '导出实现', 'PASS', 'evidence/downloads/book.txt'),
  P('EDIT-14', '编辑器', '章节编辑器', '导出设定集/分析数据/报告', '菜单点击对应项', '生成对应文件', '-', '-', 'BLOCKED', 'evidence/L4-export-menu.png', '菜单项存在，未逐个执行'),
  P('EDIT-15', '编辑器', '章节编辑器', 'AI 续写', '点击「AI 续写」', '打开续写指令弹窗并流式写入', '/api/ai/write/stream', 'ChapterEditor.tsx:2558-2600', 'BLOCKED', '-', '入口存在，未实际生成（避免污染验收正文）'),
  P('EDIT-16', '编辑器', '创作 AI', '打开创作 AI 面板', '点击 aria-label="创作 AI 助手"', '右侧 540px 面板出现', '-', 'ChapterEditor.tsx:3820-3843', 'PASS', 'evidence/FLOW-creative-ai-open.png; evidence/flow-creative-ai.jsonl'),
  P('EDIT-17', '编辑器', '创作 AI', '本章上下文问答（主角是谁）', '问「本章主角叫什么？只回答名字」', '回答「林舟」，且不覆盖正文', 'POST /api/ai/chat/stream', 'Context Engine L1/L2', 'FAIL', 'evidence/diag-creative-ai.jsonl; evidence/DCAI-10s.png; evidence/DCAI-60s.png', '10s 时仍「正在回复」，20s 面板消失；线程只有 user 消息，无 assistant 回答（DEF-02）'),
  P('EDIT-18', '编辑器', '创作 AI', '选区润色/扩写/查资料', '选中正文后点击润色', 'AI 结果作为草稿，不自动覆盖正文', '/api/ai/*', 'AIChatPanel', 'BLOCKED', '-', '被 EDIT-17 阻断'),

  /* ---------- 设定域 ---------- */
  P('WORLD-01', '设定域', '大纲设定总览', '大纲新增', '大纲剧情 → 新增 → 填标题/内容 → 保存', 'POST 200，计数 0→1，刷新仍在', 'POST /api/creative/outlines', 'OutlineManagementPanel.tsx:681-707', 'PASS', 'evidence/L4-outline-after-reload.png; evidence/l4-outline.jsonl'),
  P('WORLD-02', '设定域', '大纲设定总览', '人物新增', '人物角色 → 新增 → 苏晚/配角/描述 → 保存', '保存成功并出现在列表', 'POST /api/creative/characters', 'OutlineManagementPanel.tsx:701-704', 'FAIL', 'evidence/diag-character-422.json; evidence/DIAG-character-save-422.png', '请求体 title/tags/content 与后端 name/alias/description 不匹配，422 且无提示（DEF-03）'),
  P('WORLD-03', '设定域', '大纲设定总览', '世界观百科/地理/时间线/势力渲染', '点击各分区', '计数与卡片来自服务端（3/1/1/1）', 'GET /api/creative/world|timeline|items', 'OutlinePage', 'BLOCKED', 'evidence/l2-tools-routes.jsonl', '渲染与计数通过；分区内增删改未逐项执行'),
  P('WORLD-04', '设定域', '阅读分析', '阅读分析页', '直达 tools/analysis', '渲染实体/关系/事件/章节分析统计', '/api/reader/*', 'reader/pages/AnalysisPage.tsx', 'BLOCKED', 'evidence/L2-tools-_chapters_1794659231374_tools_analysis.png', '渲染通过；分析任务未启动'),
  P('WORLD-05', '设定域', '大纲设定总览', '人物关系图谱/3D 拓扑', '点击「3D星系拓扑」', '图谱渲染且无报错', '-', 'CharacterGraph3D.tsx', 'BLOCKED', '-', '未点击，需补测'),
  P('WORLD-06', '设定域', '大纲设定总览', '同步推演', '点击「同步推演」', 'AI 生成大纲/设定并落库', '/api/creative/*', 'OutlinePage', 'BLOCKED', '-', 'AI 调用成本与污染风险，未执行'),

  /* ---------- 素材域 ---------- */
  P('MAT-01', '素材域', '灵感暂存箱', '新建灵感', '收藏灵感 → 填标题/备注/证据 → 收藏', 'POST 200，列表出现，刷新仍在', 'POST /api/v1/inspiration/objects', 'views/inspiration/InspirationBox.tsx:999-1024', 'PASS', 'evidence/L4-inspiration-after-reload.png; evidence/l4-inspiration.jsonl'),
  P('MAT-02', '素材域', '灵感暂存箱', '灵感加入融合工作台', '卡片「选择资产」→ 融合', '进入融合会话', '/api/v1/fusion/*', 'FusionWorkspace.tsx', 'BLOCKED', '-', '未执行'),
  P('MAT-03', '素材域', '熔书库', '投书入炉/拆解/熔卡', '进入 /melt 操作', '卡片入库并可复用', '/api/melt/*', 'views/melt/MeltLibrary.tsx', 'BLOCKED', 'evidence/l1-routes.jsonl', '仅渲染，未投书'),
  P('MAT-04', '素材域', '梗库 V3', '五个一级区域', '点击雷达/工坊/空间/应用/孵化', '各区域渲染与数据加载', '/api/meme3/*', 'MemeAppShell', 'BLOCKED', 'evidence/l1-routes.jsonl', '仅区域直达渲染；/meme3 首屏 legacy-pending 500（DEF-04）'),
  P('MAT-05', '素材域', '融合工作台', '新建融合会话/版本记录', '进入 /fusion 操作', '生成方案并可落地作品', '/api/v1/fusion/*', 'FusionWorkspace.tsx', 'BLOCKED', '-', '未执行'),

  /* ---------- 孵化 ---------- */
  P('INC-01', '孵化域', '孵化工作区', '频道/分类定位', '选男频 → 选分类', '进入工作区，各阶段可编辑', 'PUT /api/incubate/sync/projects/{id}', 'IncubationWorkspace.tsx', 'BLOCKED', 'evidence/flow-incubate-position.json; evidence/FLOW-position-after-channel.png', '自动化时序下未稳定完成定位；页面显示「请先选择频道」'),
  P('INC-02', '孵化域', '孵化完成', '质量门检查', '进入第 8 步', '列出 4 项阻断并给出前往修复', '-', 'utils/incubationCheck.ts', 'PASS', 'evidence/L4-incubate-dock.png', '阻断项与空数据一致'),
  P('INC-03', '孵化域', '孵化完成', '转正式作品', '点击「一键转正式书架」', '创建正式作品并关联', '/api/novel/from-incubate', 'IncubationBlueprintDock.tsx:168-187', 'N-A', 'evidence/L4-incubate-dock.png', '页面明示「创建正式作品的确认流程将在后续阶段开放」，产品未开放'),

  /* ---------- 设置域 ---------- */
  P('SET-01', '设置域', '模型配置', '供应商列表与默认模型', '打开 /ai/models', '36 家供应商、12 个模型、默认 gemini', '/api/ai/providers; /api/ai/model-config', 'views/ai-tools/ModelConfig.tsx', 'BLOCKED', 'evidence/L1-ai-models.png', '仅渲染，未用假 Key 验证错误提示'),
  P('SET-02', '设置域', '智能体安全与权限', '四档权限切换', 'AI 面板顶部点权限触发器逐档切换', '四档均可切换并持久化；完全权限弹风险确认', '/api/agent/write-permission; /api/settings/ai-write-permission', 'components/ai/AgentPermissionPicker.tsx', 'PASS', 'evidence/PERM-menu.png; evidence/terminal-agent.jsonl', '四档文案与风险确认逐项实机点击通过'),
  P('SET-03', '设置域', '插件', '插件列表/安装', '打开 /plugins', '内置能力与已装插件渲染', '/api/plugins', 'views/plugins/Plugins.tsx', 'BLOCKED', 'evidence/L2-settings-plugins.png', '列表渲染通过；安装外部插件未测'),
  P('SET-04', '设置域', 'MCP', '外部服务列表/添加', '打开 ?tab=mcp', '服务列表与添加按钮渲染', '/api/mcp/servers', 'settings MCP 分区', 'BLOCKED', 'evidence/L2-settings-mcp.png', '渲染通过；未连接真实 MCP'),
  P('SET-05', '设置域', '健康诊断', '服务与数据源健康', '打开 ?tab=health', '数据库/Redis/磁盘/榜单状态渲染，密钥缺失提示', '/api/health/*', 'settings health 分区', 'BLOCKED', 'evidence/L2-settings-health.png', '渲染通过；「去修复」等操作未执行'),
  P('SET-06', '设置域', '快捷键', '快捷键列表与改键', '打开 ?tab=shortcuts', '列出 Ctrl+K/Ctrl+S 等并提供改键', '-', 'settings shortcuts', 'BLOCKED', 'evidence/L2-settings-shortcuts.png', '列表渲染通过；未实际改键'),
  P('SET-07', '设置域', '字体', '字体设置', '打开 ?tab=fonts', '字体列表/下载/恢复默认渲染', '/api/beauty-fonts/*', 'settings fonts', 'BLOCKED', 'evidence/L2-settings-fonts.png', '仅渲染，未应用字体'),
  P('SET-08', '设置域', '远程访问', '手机访问地址/二维码', '打开 ?tab=mobile', '局域网地址与可扫二维码', '/api/settings/mobile/*', 'settings mobile', 'PASS', 'evidence/MOBILE-settings-qr.png; evidence/mobile-access.jsonl', 'LAN 地址 http://192.168.5.3:5300/mobile，QR 用 OpenCV 解码得到同一地址，LAN 访问 200；真机扫码见 MOBILE-02'),
  P('SET-09', '设置域', '助手模式', '助手模式选择', '打开 ?tab=assistant_mode', '精简/标准/定制三档、工具数、当前档', '/api/assistant-hub/modes', 'views/settings/AssistantModeSettings.tsx', 'PASS', 'evidence/MODE-list.png; evidence/terminal-agent.jsonl', '实测切到精简（6 工具）再切回标准（19 工具）；定制暂不可用'),
  P('SET-11', '设置域', '内置浏览器画质', '自动/流畅1x/清晰2x', '设置项切换', '需重启时弹确认；重启后生效', '/api/browser/*', 'settings', 'N-A', 'evidence/BROWSER-open.png', '画质设置已于 2026-10-07 从设置页删除，渲染密度按 DPR 自动（api/webBrowser.ts:140）；提示词中的该项已过时'),
  P('SET-10', '设置域', 'Obsidian', 'Vault 检测与连接', '打开 ?tab=obsidian → 自动检测', '检测到本机 Vault 并可一键填入路径', '/api/obsidian/*', 'settings obsidian', 'PASS', 'evidence/OBSIDIAN-detect.png; evidence/obsidian-detect.jsonl', '检测到 C:\\Users\\91537\\Documents\\Obsidian Vault（可用）；「使用此路径/连接 Vault」未执行'),
  P('SET-11', '设置域', '内置浏览器画质', '自动/流畅1x/清晰2x', '设置项切换', '需重启时弹确认；重启后生效', '/api/browser/*', 'settings', 'BLOCKED', '-', '未找到/未切换，需补测'),

  /* ---------- 全局 AI ---------- */
  P('AI-01', '全局AI', '全局 AI', '发送并收到回答', '问「请只回答一句可以正常工作」', '34s 内流式返回「可以正常工作」', 'POST /api/ai/chat/stream', 'GlobalAIAssistant.tsx', 'PASS', 'evidence/L0-ai-wait-final.png; evidence/l0-ai-wait.jsonl'),
  P('AI-02', '全局AI', '全局 AI', '会话落库/历史列表', '发送后查看会话列表', 'thread 创建、消息写入、可继续', 'POST /api/chat/threads', 'useGlobalAIAssistantStore', 'PASS', 'evidence/L0-ai-send-result.png; evidence/l0-ai-send.jsonl'),
  P('AI-03', '全局AI', '全局 AI', '首次加载（后端 warmup 未完成）', '后端路由未就绪时打开首页', '应等待/自动重试，而不是报配置为空', '/api/ai/model-config', 'App.tsx:50-71', 'FAIL', 'evidence/snapshot-home.json; evidence/L0-home-1280.png', '出现「AI 模型配置加载失败/模型配置为空」（DEF-07）'),
  P('AI-04', '全局AI', '全局 AI', 'Web Search 开关与来源展示', '打开联网开关提问', '来源列表可查看并引用', '/api/ai/*', 'GlobalAIAssistant', 'BLOCKED', '-', '未开启联网提问'),
  P('AI-05', '全局AI', '全局 AI', '失败错误分类（限流/额度/超时）', '构造 429/超时', '分别给出中文可操作提示', '/api/ai/chat/stream', '统一错误分类', 'BLOCKED', '-', '未构造失败场景'),

  /* ---------- 后端 ---------- */
  P('BE-01', '后端', 'API', '健康检查 / 路由就绪', 'GET /api/health', '200 且 warmup.routes_ready=true', '/api/health', 'backend/app/main.py', 'PASS', 'docs/全站实机验收-20261114/logs/backend.out.log', '约 76s 后 routes_ready'),
  P('BE-02', '后端', 'API', 'meme3 legacy-pending 首次 500', 'GET /api/meme3/legacy-pending?limit=100', '200 且表存在', '/api/meme3/legacy-pending', 'backend/app/api/meme3.py', 'FAIL', 'evidence/l1-routes.jsonl; evidence/L1-meme3.png', '首次 no such table: v3_legacy_pending，第二次 200（DEF-04）'),
  P('BE-03', '后端', 'API', 'creative-track 后台写库', '保存章节后触发 discovery', '增量写入成功', '/api/discovery/creative-track', 'backend/app/api/discovery.py', 'FAIL', 'docs/全站实机验收-20261114/logs/backend.out.log', '反复 Cannot operate on a closed database（DEF-05）'),
  P('BE-04', '后端', 'API', '人物创建契约', 'POST /api/creative/characters/', '接受前端表单字段', '/api/creative/characters', 'backend/app/api/creative.py:114-122', 'FAIL', 'evidence/diag-character-422.json', '前端 title/tags/content vs 后端 name/alias/description（DEF-03）'),
  P('BE-05', '后端', 'API', '孤儿接口盘点（后端有路由、前端无入口）', '比对 main.py include_router 与前端引用', '列出孤儿端点', '-', 'backend/app/main.py:1352-1853', 'BLOCKED', '-', '本轮未完成端点级比对'),
  P('BE-06', '后端', '前端产物', 'dist 与当前源码一致性', '比对 ui-frontend/dist 与源码构建时间', '用户实际跑的不是旧包', '-', 'ui-frontend/dist', 'BLOCKED', '-', '本轮跑的是 dev server，未核对 dist'),
  P('BE-07', '后端', 'API', '外部数据源（知乎热榜）', '梗库采集', '200 并入库', 'https://www.zhihu.com/api/v3/feed/...', 'meme_collector', 'BLOCKED', 'logs/backend.out.log', '401 Authorization Required（外部鉴权，非本地缺陷）'),

  /* ---------- 面板拖拽 ---------- */
  P('DRAG-01', '交互', '全局侧栏', '侧栏宽度拖拽', '拖动 aria-label="调整侧边栏宽度" 向右 110px', '宽度 260→370，实时跟手', '-', 'components/layout/SideBarResizer.tsx:72-84', 'PASS', 'evidence/drag-panels.jsonl; evidence/DRAG-sidebar-after.png', ''),
  P('DRAG-02', '交互', '全局侧栏', '侧栏宽度边界钳制', '向左拖 600、向右拖 1200', '收敛到 200 / 420，不越界', '-', 'useLayoutStore', 'PASS', 'evidence/drag-panels.jsonl', ''),
  P('DRAG-03', '交互', '全局侧栏', '侧栏宽度持久化', '拖到 420 后 F5', '刷新后仍为 420', '-', 'useLayoutStore', 'PASS', 'evidence/drag-panels.jsonl', ''),
  P('DRAG-04', '交互', '作品侧栏', '作品列表/章节分栏拖拽', '拖动 aria-label="调整作品列表与章节目录的高度" 下移 60px', '分栏手柄 682→742', '-', 'sidebarViews/NovelExplorerView.tsx:130-140', 'PASS', 'evidence/DRAG-split-after.png', ''),
  P('DRAG-05', '交互', '创作 AI', 'AI 面板宽度拖拽', '拖动 assistant-shell-resizer 向左 120px', '面板 540→660', '-', 'components/ai/AssistantShell.tsx:286-297', 'PASS', 'evidence/DRAG-ai-after.png', ''),
  P('DRAG-06', '交互', '创作 AI', 'AI 面板最小宽度', '向右拖 1000', '收敛到 320，不压没正文', '-', 'ChapterEditor 面板宽度状态', 'PASS', 'evidence/drag-panels.jsonl', ''),

  /* ---------- 内置浏览器 ---------- */
  P('BROWSER-01', '内置浏览器', '内置浏览器', '新建浏览器标签', '点标签条「浏览器」+', '生成 /browser/:tabId 与工具栏/canvas', 'POST /api/browser/sessions', 'components/browser/NewTabButton.tsx', 'PASS', 'evidence/BROWSER-open.png; evidence/builtin-browser.jsonl', ''),
  P('BROWSER-02', '内置浏览器', '内置浏览器', '地址栏访问真实网页', '输入 http://127.0.0.1:8123/api/health 回车', '页面真实加载，/text 返回健康 JSON', 'POST /api/browser/sessions/{id}/navigate', 'BrowserEngine.tsx:1441-1465', 'PASS', 'evidence/BROWSER-health.png; evidence/builtin-browser.jsonl', ''),
  P('BROWSER-03', '内置浏览器', '内置浏览器', '后退/前进', '先后访问两个地址后点后退、前进', '后退回 health，前进去 agent/status', 'POST .../back; .../forward', 'BrowserEngine.tsx:1355-1375', 'PASS', 'evidence/B2-back.png; evidence/builtin-browser2.jsonl', '第一次只访问一页时后退无位移，属历史只有一条；两页后正常'),
  P('BROWSER-04', '内置浏览器', '内置浏览器', '刷新', '点刷新按钮', 'reload 200 并重绘', 'POST .../reload', 'BrowserEngine.tsx:1397', 'PASS', 'evidence/builtin-browser.jsonl', ''),
  P('BROWSER-05', '内置浏览器', '内置浏览器', '收藏/收藏夹', '点收藏按钮，再点收藏夹', '按钮变为「取消收藏」，收藏夹显示 1 条', 'POST/DELETE 收藏接口', 'BrowserEngine.tsx:1553-1745', 'PASS', 'evidence/BROWSER-bookmarks-list.png', ''),
  P('BROWSER-06', '内置浏览器', '内置浏览器', '浏览历史面板', '点历史按钮', '列出两条刚访问记录', '-', 'BrowserEngine.tsx:1637', 'PASS', 'evidence/B2-history.png; evidence/builtin-browser2.jsonl', ''),
  P('BROWSER-07', '内置浏览器', '内置浏览器', '缩放菜单', '点缩放按钮', '自适应/100/80/75/50/125/150/200% 全部可选', '-', 'BrowserEngine.tsx:1787-1790', 'PASS', 'evidence/B2-zoom.png', ''),
  P('BROWSER-08', '内置浏览器', '内置浏览器', '页内查找/全屏/截图/阅读模式', '逐项点击', '各自生效', '-', 'BrowserEngine.tsx:1592-1826', 'BLOCKED', 'evidence/BROWSER-open.png', '入口存在，未逐项执行'),
  P('BROWSER-09', '内置浏览器', '内置浏览器', '渲染密度切换', '设置页切 1x/2x', '需重启内核并提示', '/api/browser/screen', 'api/webBrowser.ts:140', 'N-A', '-', '画质设置已于 2026-10-07 删除，密度按 DPR 自动，提示词该项过时'),

  /* ---------- DSH 内核 ---------- */
  P('DSH-01', 'DSH内核', 'AI 助手', '引擎路由到 DSH', '发起全局 AI 流式对话', '后端日志 engine=dsh，profile=lzh-brain-full', 'POST /api/ai/chat/stream', 'backend/app/core/dsh_bridge.py:1393-1425', 'PASS', 'logs/backend.out.log（21:25:17 引擎策略）', ''),
  P('DSH-02', 'DSH内核', 'AI 助手', '常驻内核复用与代际重建', '连续对话；MCP 变更后下一轮', '复用 pid；profile 变更时重建并标记', '-', 'backend/app/core/dsh_resident.py', 'PASS', 'logs/backend.out.log（21:25:18-32）', '实测复用 pid=22532，代际 0→8 后重建 pid=11112，挂载 14.1s'),
  P('DSH-03', 'DSH内核', 'AI 助手', '技能目录', '启动/每轮同步', '39 个技能可用，0 个丢失', '-', 'backend/app/core/dsh_profile.py', 'PASS', 'logs/backend.out.log', ''),
  P('DSH-04', 'DSH内核', '助手模式', '三档模式切换', '设置→助手模式切精简/标准', '精简 6 工具、标准 19 工具，切换持久', '/api/assistant-hub/modes', 'AssistantModeSettings.tsx', 'PASS', 'evidence/MODE-list.png; evidence/terminal-agent.jsonl', ''),
  P('DSH-05', 'DSH内核', 'Agent 工具总线', '只读工具执行', 'POST /api/agent/tools/execute tool=novels.list', '返回 2 部作品，permission=READ、allowed=true', 'POST /api/agent/tools/execute', 'backend/app/api/agent.py:1101-1145', 'PASS', 'evidence/dsh-tool-loop.jsonl; API 返回', '工具总线 186 个工具'),
  P('DSH-06', 'DSH内核', 'Agent 工具总线', '写工具审批门禁', '执行 save_chapter_content', '返回 write_needs_approval，未写入', 'POST /api/agent/tools/execute', 'agent.py:1143-1150', 'PASS', 'API 返回 + logs/backend.out.log', ''),
  P('DSH-07', 'DSH内核', 'Agent 工具总线', '系统命令审批单', '执行 terminal echo', '生成 pending 工单并等待，45s 后 approval_timeout；未执行', 'POST /api/agent/tools/execute', 'agent.py:2864-2947', 'PASS', 'API 返回 + evidence/terminal-agent.jsonl', '随后已 deny 清理，无命令执行'),
  P('DSH-08', 'DSH内核', 'AI 助手', '工具型提问的 UI 闭环', '问「必须调用工具列出书架作品」', '工具卡片 + 最终标题列表', 'POST /api/ai/chat/stream', 'aiWs 首事件预算', 'BLOCKED', 'evidence/dsh-tool-loop.jsonl; logs/backend.out.log', '150s 内仍「正在思考」；期间内核因 MCP 变更重建并在 21:25:40 client_abort；需无 MCP 变更时复测（DEF-13）'),

  /* ---------- 终端 ---------- */
  P('TERM-01', '终端', '工作台控制台', '打开控制台', '点状态栏「>_ 控制台」', '控制台面板出现，含终端/任务/外部服务/审计', '-', 'layouts/MainLayout.tsx:609-628', 'PASS', 'evidence/TERM-open.png', ''),
  P('TERM-02', '终端', '工作台控制台', '启用终端并持久化', '点「一键启用终端」', '提示「终端执行权限已开启并持久化」', '/api/terminal/status', 'WorkbenchConsole.tsx:724-740', 'PASS', 'evidence/TERM-exec.png', ''),
  P('TERM-03', '终端', '工作台控制台', '执行命令', '输入 echo e2e-terminal-ok && pwd 回车', '输出 e2e-terminal-ok', 'POST /api/terminal/stream-execute', 'WorkbenchConsole.tsx:844', 'PASS', 'evidence/TERM-exec.png; evidence/terminal-agent.jsonl', 'Windows cmd 无 pwd，pwd 报错属环境差异'),
  P('TERM-04', '终端', '工作台控制台', '命令中止/历史/后台进程', 'Ctrl+C、上下键、后台列表', '可中止/翻历史/看到后台进程', '/api/terminal/*', 'WorkbenchConsole.tsx', 'BLOCKED', 'evidence/TERM-exec.png', '仅验证 echo 执行'),

  /* ---------- MCP ---------- */
  P('MCP-01', 'MCP', '设置›外部服务连接', '页面与官方预设', '打开 ?tab=mcp', '空态/预设/添加按钮渲染', 'GET /api/mcp/presets', 'MCPSettingsSection.tsx', 'PASS', 'evidence/MCP-add-modal.png', '预设中 SQLite 可用，其余 3 个灰显'),
  P('MCP-02', 'MCP', '设置›外部服务连接', '添加 stdio 服务', '用 SQLite 预设 → 确认添加', 'POST 200，服务卡出现，state=connected', 'POST /api/mcp/servers', 'MCPSettingsSection.tsx:343-373', 'PASS', 'evidence/mcp-crud.jsonl; logs/backend.out.log', '手工空 transport 时点击无反馈（DEF-14，P3）'),
  P('MCP-03', 'MCP', '设置›外部服务连接', '坏命令连通性测试', 'POST test-connection command=definitely-not-a-command', '返回中文「未能建立连接，请检查命令、URL 或本地进程状态」', 'POST /api/mcp/test-connection', 'backend MCPSettingsSection', 'PASS', 'API 返回', '无英文堆栈'),
  P('MCP-04', 'MCP', '设置›外部服务连接', '删除服务', 'DELETE /api/mcp/servers/{name}', '200 并移除', 'DELETE /api/mcp/servers/{name}', 'MCPSettingsSection.tsx:375-381', 'PASS', 'API 返回', 'UI Popconfirm 删除未单独点击，清理走 API'),
  P('MCP-05', 'MCP', '设置›外部服务连接', 'MCP→DSH 同步', '添加/删除服务后', 'dsh_sync.changed=true，下一轮重建内核', '-', 'backend/app/core/mcp_dsh_sync.py', 'PASS', 'API 返回 dsh_sync / logs', ''),

  /* ---------- Agent 能力 ---------- */
  P('AGENT-01', 'Agent', 'Agent 工具总线', '工具目录规模', 'GET /api/agent/tools', '186 个工具、40 类（含 browser 11/terminal/filesystem/mcp 16）', 'GET /api/agent/tools', 'backend/app/api/agent.py', 'PASS', 'API 返回', ''),
  P('AGENT-02', 'Agent', 'Agent 能力层', '能力清单', 'GET /api/agent/capabilities', '21 页面、17 能力（query 12/mutation 5）', 'GET /api/agent/capabilities', 'backend/app/api/agent.py', 'PASS', 'API 返回', ''),
  P('AGENT-03', 'Agent', 'AI 面板', '四档权限选择', '点权限触发器逐档切换', '四档文案齐全，切换 POST 200 并持久', 'POST /api/settings/ai-write-permission', 'AgentPermissionPicker.tsx', 'PASS', 'evidence/PERM-menu.png; evidence/terminal-agent.jsonl', ''),
  P('AGENT-04', 'Agent', 'AI 面板', '完全权限风险确认', '点「完全权限」', '弹风险说明，需二次确认；可取消', '-', 'AgentPermissionPicker.tsx', 'PASS', 'evidence/PERM-full-warning.png', ''),
  P('AGENT-05', 'Agent', 'Agent 审计/任务', 'hooks/kanban/goal/审计', 'GET /api/agent/status|hooks|kanban|approvals', '状态可读（当前全空）', 'GET /api/agent/*', 'agent.py:1800-2249', 'BLOCKED', 'API 返回', '只验证了状态接口，UI 审批卡/看板未逐项操作'),

  /* ---------- 供应商 ---------- */
  P('PROV-01', '设置域', '模型配置', '假 Key 连接错误提示', '自定义提供商填假 Key/不可达地址 → 连接测试', '中文错误分类、不堆英文栈', 'POST /api/ai/model-config/test', 'ModelConfig.tsx:1489-1523', 'PASS', 'evidence/provider-fake-key3.jsonl; API 返回', '401→「密钥无效或已失效，去提供商那里更新密钥」；不可达→「检查网络或代理设置」；UI 保存并连接未立即弹错（见备注）'),
  P('PROV-02', '设置域', '模型配置', '假提供商隔离与清理', '隔离 model_config 副本写入假提供商 → 测试后恢复', '真实 backend/config/model_config.json 哈希不变', '-', 'docs/.../scripts/start-isolated.ps1', 'PASS', 'evidence/provider-fake-key.jsonl', '真实配置哈希 7A91… 未变；隔离副本恢复后哈希一致，假模型 0 条'),
  P('PROV-03', '设置域', '模型配置', '保存并连接的即时错误反馈', '假 Key 保存并连接后观察 toast/卡片状态', '立即提示连接失败原因', '-', 'ModelConfig.tsx', 'BLOCKED', 'evidence/provider-fake-key.jsonl', '保存后 20s 内无 toast（messages 为空），假模型被写入列表；是否异步测试/卡片状态需补测'),

  /* ---------- 手机访问 ---------- */
  P('MOBILE-01', '手机访问', '/mobile', '移动端三模式与排版', '390×844 触屏视口打开 /mobile', '审批与指令/码字与审阅/实时同屏切换、A-/A+、章节导航渲染', 'GET /api/health', 'views/mobile/MobileCompanionView.tsx', 'PASS', 'evidence/MOBILE-page.png; evidence/MOBILE-mode-*.png; evidence/mobile-access.jsonl', '两种模式切换有效；A+ 点击后字号测量仍 16px（MOBILE-06）'),
  P('MOBILE-02', '手机访问', '/mobile', '真实手机扫码', '用手机相机扫描设置页二维码', '手机打开 http://192.168.5.3:5300/mobile 并显示同屏', '-', '-', 'BLOCKED', 'evidence/MOBILE-settings-qr.png', '缺真实手机/平板；QR 已用 OpenCV 解码为 http://192.168.5.3:5300/mobile，且本机访问该 LAN 地址 200'),
  P('MOBILE-03', '手机访问', '/mobile/memo', '随身灵感闪记新增', '填主题/正文 → 记录闪现灵感', '本地闪记箱 0→1，提示已存入', '-', 'MobileMemoView.tsx:178-200', 'PASS', 'evidence/MEMO-after-add.png; evidence/mobile-access.jsonl', ''),
  P('MOBILE-04', '手机访问', '/mobile/memo', '同步到电脑', '点「同步到电脑」', 'POST 200，电脑端 memo 列表出现且 synced_at 有值', 'POST /api/settings/mobile/memo/sync', 'MobileMemoView.tsx:138-146', 'PASS', 'evidence/mobile-access.jsonl; /api/settings/mobile/memo/list', '电脑端 /memo/list 返回 3 条，含本条（synced_at 21:57:19）'),
  P('MOBILE-05', '手机访问', '/m/memo', '独立备忘录路由', '直达 /m/memo', '与 /mobile/memo 相同的移动端形态', '-', 'router/index.tsx:65', 'BLOCKED', 'evidence/MEMO-m-route.png', '实际渲染为桌面壳+备忘录（含侧栏/AI 面板），与 /mobile/memo 独立形态不一致，是否为产品预期需确认'),
  P('MOBILE-06', '手机访问', '/mobile', 'A+/A- 字号', '点 A+ / A-', '正文字号变化', '-', 'MobileCompanionView.tsx:673-681', 'BLOCKED', 'evidence/mobile-access.jsonl', '点击 A+ 后测得容器字号仍 16px；可能作用于正文内部节点，需定点复测'),

  /* ---------- 其它设置 ---------- */
  P('OBSIDIAN-01', '设置域', 'Obsidian', '连接 Vault', '点「使用此路径/连接 Vault」', '连接成功并可读笔记', '/api/obsidian/*', 'settings obsidian', 'BLOCKED', 'evidence/OBSIDIAN-detect.png', '检测已通过；连接会写入配置，本轮未执行'),
  P('PLUGIN-01', '设置域', '插件', '内置实验性插件开关', '点实验性插件开关', '可开启/关闭', '/api/plugins', 'views/plugins/Plugins.tsx', 'N-A', 'evidence/PLUGIN-toggle.png（未生成）', '开关 disabled，aria-label「记忆胶囊（暂不支持在此开启）」；产品明确未开放'),
  P('PLUGIN-02', '设置域', '插件', '外部插件安装', '点「添加插件」上传/安装', '插件安装并启用', '/api/plugins', 'views/plugins/Plugins.tsx', 'BLOCKED', 'evidence/L2-settings-plugins.png', '未执行安装（需真实插件包）'),
  P('FONT-01', '设置域', '字体', '应用字体/恢复默认', '选字体 → 应用 → 恢复默认', '正文字体真实变化', '/api/beauty-fonts/*', 'settings fonts', 'BLOCKED', 'evidence/FONT-after.png', '页面只有「下载/恢复默认字体」可见按钮，自动化未命中字体项；未确认应用效果'),
];

const csvCell = (v) => `"${String(v ?? '').replace(/"/g, '""')}"`;
const invHeader = ['ID', '域', '页面', '元素或功能', '触发方式', '预期结果', '关联接口', '源码位置'];
const inv = [invHeader, ...rows.map((r) => [r.id, r.domain, r.page, r.item, r.trigger, r.expect, r.api, r.source])]
  .map((line) => line.map(csvCell).join(','))
  .join('\r\n');
const matHeader = ['ID', '结论', '证据', '备注'];
const mat = [matHeader, ...rows.map((r) => [r.id, r.status, r.evidence, r.note])]
  .map((line) => line.map(csvCell).join(','))
  .join('\r\n');
fs.writeFileSync(path.join(OUT, 'coverage-inventory.csv'), '\ufeff' + inv, 'utf-8');
fs.writeFileSync(path.join(OUT, 'coverage-matrix.csv'), '\ufeff' + mat, 'utf-8');
const counts = rows.reduce((a, r) => ((a[r.status] = (a[r.status] || 0) + 1), a), {});
console.log('total', rows.length, counts);
