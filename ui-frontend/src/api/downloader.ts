/**
 * 下载器系统 API 客户端
 * 提供 Cookie 管理、下载管理、书库浏览、字形引擎等功能
 */

import { clientV1 } from './client';
import { unwrapPayload } from './unwrap';

// ========== Cookie 管理 ==========

/** 保存 Cookie 字符串 */
export async function saveCookie(cookieString: string) {
  return clientV1.post('/downloader/cookie/save', { cookie_string: cookieString });
}

/** 获取 Cookie 状态 */
export async function getCookieStatus() {
  return clientV1.get('/downloader/cookie/status');
}

/** 验证 Cookie 有效性 */
export async function validateCookie() {
  return clientV1.post('/downloader/cookie/validate');
}

/** 清除已保存的 Cookie */
export async function clearCookie() {
  return clientV1.delete('/downloader/cookie');
}

// ========== 下载管理 ==========

/** 开始下载指定书籍 */
export async function startDownload(bookId: string, maxChapters?: number, bookName?: string, author?: string, description?: string, platform?: string) {
  return clientV1.post('/downloader/download/start', {
    book_id: bookId,
    ...(maxChapters !== undefined ? { max_chapters: maxChapters } : {}),
    ...(bookName ? { book_name: bookName } : {}),
    ...(author ? { author } : {}),
    ...(description ? { description } : {}),
    ...(platform ? { platform } : {}),
  });
}

/** 获取下载进度 */
export async function getDownloadProgress(bookId: string) {
  return clientV1.get(`/downloader/download/progress/${bookId}`);
}

/** 取消下载 */
export async function cancelDownload(bookId: string) {
  return clientV1.post(`/downloader/download/cancel/${bookId}`);
}

/** 探测书源 URL 是否被支持 */
export async function detectBookSource(tocUrl: string) {
  return clientV1.post('/downloader/download/book-source/detect', { toc_url: tocUrl });
}

/** 从书源 URL 启动下载 */
export async function startBookSourceDownload(tocUrl: string, maxChapters?: number) {
  return clientV1.post('/downloader/download/book-source/start', {
    toc_url: tocUrl,
    ...(maxChapters !== undefined ? { max_chapters: maxChapters } : {}),
  });
}

/** 获取下载列表 */
export async function getDownloadList() {
  return clientV1.get('/downloader/download/list');
}

// ========== 书库 ==========

/** 获取书库小说列表 */
export async function getLibraryNovels(status?: string) {
  return clientV1.get('/downloader/library/novels', {
    params: status ? { status } : undefined,
  });
}

/** 获取小说详情（后端路径为单数 /library/novel/{id}） */
export async function getNovelDetail(novelId: string) {
  return clientV1.get(`/downloader/library/novel/${novelId}`);
}

/** 试读响应：novel 元数据 + 已下载章节（前 10 章） */
export interface PreviewResult {
  novel: {
    id: string;
    source_book_id?: string;
    title: string;
    author?: string;
    total_chapters?: number;
    downloaded_chapters?: number;
    status?: string;
    [key: string]: unknown;
  };
  chapters: Array<{
    chapter_number: number;
    title: string;
    word_count?: number;
    [key: string]: unknown;
  }>;
  previewed: boolean;
}

/**
 * V22.24: 应用内试读（前十章）
 * 后端下载前 10 章免费内容并入库（已下载则直接返回），供扫榜/排行榜「阅读」按钮直接阅读。
 * 同步下载可能耗时（Cookie 通道软超时 15s + 网络），使用 90s 超时。
 */
export async function previewBook(
  bookId: string,
  bookName?: string,
  author?: string,
  description?: string
): Promise<PreviewResult> {
  const res = await clientV1.post(
    '/downloader/preview',
    {
      book_id: bookId,
      ...(bookName ? { book_name: bookName } : {}),
      ...(author ? { author } : {}),
      ...(description ? { description } : {}),
    },
    { timeout: 90000 }
  );
  return unwrapPayload(res) as PreviewResult;
}

/** 获取已下载章节号（升序），供阅读器上一章/下一章导航 */
export async function getNovelChapterNumbers(novelId: string) {
  const res = await clientV1.get(`/downloader/library/novel/${novelId}/chapter-numbers`);
  return unwrapPayload(res);
}

/** 获取小说章节列表（分页） */
export async function getNovelChapters(novelId: string, page?: number, pageSize?: number) {
  return clientV1.get(`/downloader/library/novel/${novelId}/chapters`, {
    params: {
      ...(page !== undefined ? { page } : {}),
      ...(pageSize !== undefined ? { page_size: pageSize } : {}),
    },
  });
}

/** 获取章节内容（后端路径为单数 /chapter/{n}；首次可能按需拉起本地签名服务，放宽超时） */
export async function getChapterContent(
  novelId: string,
  chapterNumber: number,
  options?: { silent?: boolean; signal?: AbortSignal },
) {
  return clientV1.get(`/downloader/library/novel/${novelId}/chapter/${chapterNumber}`, {
    timeout: 180000,
    ...(options?.signal ? { signal: options.signal } : {}),
    ...(options?.silent ? { skipGlobalError: true } : {}),
  } as any);
}

/** 获取小说全文 */
export async function getNovelFullText(novelId: string) {
  return clientV1.get(`/downloader/library/novel/${novelId}/full-text`);
}

// ========== V26.4: 完整章节目录（官方目录 × 下载状态） ==========

export interface CatalogChapter {
  number: number;
  title: string;
  downloaded: boolean;
  word_count: number;
}

export interface NovelCatalog {
  novel_id: string;
  source_book_id: string;
  title: string;
  author: string;
  /** 官方目录是否拉取成功（false=降级本地视角，缺失章无真实标题） */
  official_toc: boolean;
  total: number;
  downloaded: number;
  missing: number;
  chapters: CatalogChapter[];
}

/**
 * 完整章节目录：官方目录 × 本地下载状态逐章对齐。
 * novelId 兼容书库 id / source_book_id（含 fanqie_ 前缀）。
 */
export async function getNovelCatalog(novelId: string, refresh = false): Promise<NovelCatalog> {
  const res = await clientV1.get(`/downloader/library/novel/${novelId}/catalog`, {
    params: refresh ? { refresh: true } : {},
    timeout: 30000,
  });
  return unwrapPayload(res) as NovelCatalog;
}

/** 删除小说 */
export async function deleteNovel(novelId: string) {
  return clientV1.delete(`/downloader/library/novel/${novelId}`);
}

/** 搜索书库（后端参数名为 q） */
export async function searchLibrary(query: string, limit?: number) {
  return clientV1.get('/downloader/library/search', {
    params: {
      q: query,
      ...(limit !== undefined ? { limit } : {}),
    },
  });
}

/** 获取书库统计信息 */
export async function getLibraryStats() {
  return clientV1.get('/downloader/library/stats');
}

// ========== 下载质量报告与精准重试 ==========

/** 章节质量信息 */
export interface ChapterQuality {
  chapter_number: number;
  title: string;
  word_count: number;
  is_missing: boolean;
  quality_score: number;
}

/** 下载质量报告 */
export interface QualityReport {
  novel_id: string;
  title: string;
  total_chapters: number;
  downloaded_chapters: number;
  missing_chapters: number[];
  failed_chapters: number[];
  completeness: number;
  quality_score: number;
  chapter_details: ChapterQuality[];
}

/** 获取下载质量报告（缺失章节、失败章节、完整度评分） */
export async function getQualityReport(novelId: string): Promise<QualityReport> {
  // clientV1 响应拦截器已直接返回 payload，不能再解构 .data
  const res = await clientV1.get(`/downloader/library/novel/${novelId}/quality-report`);
  return unwrapPayload(res) as QualityReport;
}

/** 精准重试响应 */
export interface RetryMissingResponse {
  success: boolean;
  task_id: string;
  retry_count: number;
  message: string;
}

/** 精准重试缺失/失败章节 */
export async function retryMissingChapters(
  novelId: string,
  chapterNumbers?: number[]
): Promise<RetryMissingResponse> {
  // clientV1 响应拦截器已直接返回 payload，不能再解构 .data
  const res = await clientV1.post(
    `/downloader/library/novel/${novelId}/retry-missing`,
    chapterNumbers ? { chapter_numbers: chapterNumbers } : {}
  );
  return unwrapPayload(res) as RetryMissingResponse;
}

/** V11.2: 自愈型补齐缺失/残缺章节（接收 book_id，同时检测缺失和残章） */
export async function retryMissingChaptersApi(bookId: string, maxChapters: number = 0): Promise<RetryMissingResponse> {
  const res = await clientV1.post(
    '/downloader/download/retry-missing',
    // V26.6: maxChapters > 0 时只补到该章号（与拆书范围一致）；0 = 全书
    { book_id: bookId, max_chapters: maxChapters }
  );
  const d = unwrapPayload(res);
  return {
    success: d?.success ?? false,
    task_id: d?.task_id ?? bookId,
    retry_count: d?.healed_count ?? d?.total_missing ?? 0,
    message: d?.msg ?? '',
  };
}

// ========== 字形引擎 ==========

/** 获取字形引擎统计 */
export async function getGlyphStats() {
  return clientV1.get('/downloader/glyph/stats');
}

// ========== 内置浏览器登录 ==========

/** 启动内置浏览器扫码/验证码登录 */
export async function startBrowserLogin() {
  return clientV1.post('/downloader/login/start');
}

/** 查询登录流程状态 */
export async function getLoginStatus() {
  return clientV1.get('/downloader/login/status');
}

/** 取消登录（关闭浏览器窗口） */
export async function cancelBrowserLogin() {
  return clientV1.post('/downloader/login/cancel');
}

// ========== 小说保存目录 ==========

/** 获取小说保存目录信息 */
export async function getNovelsDir() {
  return clientV1.get('/downloader/novels-dir');
}

/** 在文件管理器中打开小说保存目录 */
export async function openNovelsDir() {
  return clientV1.post('/downloader/open-directory');
}

// ========== 带进度轮询的下载 ==========

/**
 * 启动下载并注册到全局下载管理器（顶部栏 DownloadManagerHeader 展示进度）。
 * 调用方只需 `downloadWithProgress(bookId, bookName, author?, description?)` 即可。
 */
export async function downloadWithProgress(
  bookId: string,
  bookName: string,
  author?: string,
  description?: string,
  maxChapters?: number,
  platform?: string,
): Promise<void> {
  const { useNovelDownloadStore } = await import('@/stores/useNovelDownloadStore');
  await useNovelDownloadStore.getState().addTask(bookId, bookName, author, description, maxChapters, platform);
}

// ========== 书源智能管理 ==========

/** 通过 URL 导入书源 */
export async function importBookSourceByUrl(url: string, apiKey?: string) {
  return clientV1.post('/downloader/sources/import', {
    url,
    raw_json: null,
    api_key: apiKey || null,
  });
}

/** 通过原始 JSON 导入书源 */
export async function importBookSourceByJson(rawJson: string) {
  return clientV1.post('/downloader/sources/import', {
    url: null,
    raw_json: rawJson,
  });
}

/** 获取所有书源列表 */
export async function getBookSources() {
  return clientV1.get('/downloader/sources');
}

/** 更新书源状态或 API Key */
export async function updateBookSource(sourceId: string, payload: { is_active?: boolean; api_key?: string }) {
  return clientV1.put(`/downloader/sources/${sourceId}`, payload);
}

/** 删除书源 */
export async function deleteBookSource(sourceId: string) {
  return clientV1.delete(`/downloader/sources/${sourceId}`);
}

// ========== 规则书源引擎（通用规则解析，支持任意站点） ==========

export interface NovelRuleItem {
  id: string;
  name: string;
  host: string;
  group: string;
  author: string;
  enabled: boolean;
  sort_order: number;
  search_url: string;
  search_list: string;
  search_name: string;
  toc_list: string;
  toc_name: string;
  toc_chapter_url: string;
  content_items: string;
  create_time: string;
  update_time: string;
  check_status: string;
  source_type?: string;  // "rule" | "api"
  api_key?: string;      // API 书源密钥
}

export interface DisabledSourceInfo {
  name: string;
  host: string;
  reason: string;
}

export interface RuleImportResult {
  success: boolean;
  total: number;
  imported: number;
  failed: number;
  errors: string[];
  rule_ids: string[];
  available?: number;
  disabled?: number;
  disabled_sources?: DisabledSourceInfo[];
}

export interface RuleSearchResultItem {
  title: string;
  author: string;
  url: string;
  cover: string;
  intro: string;
  latest_chapter: string;
  source_name: string;
}

/** 获取所有规则书源列表 */
export async function getRuleBookSources(group?: string, enabledOnly?: boolean) {
  const params: Record<string, string> = {};
  if (group) params.group = group;
  if (enabledOnly) params.enabled_only = 'true';
  const res = await clientV1.get('/downloader/rules', { params });
  return unwrapPayload(res);
}

/** 导入规则书源（自动识别 JSON / Legado / ESO / URL 格式） */
export async function importRuleBookSources(text: string): Promise<RuleImportResult> {
  const res = await clientV1.post('/downloader/rules/import', { text });
  const d = unwrapPayload(res);
  return {
    success: d.success ?? false,
    total: d.total ?? 0,
    imported: d.imported ?? 0,
    failed: d.failed ?? 0,
    errors: Array.isArray(d.errors) ? d.errors : [],
    rule_ids: Array.isArray(d.rule_ids) ? d.rule_ids : [],
    available: d.available ?? 0,
    disabled: d.disabled ?? 0,
    disabled_sources: Array.isArray(d.disabled_sources) ? d.disabled_sources : [],
  };
}

/** 删除规则书源 */
export async function deleteRuleBookSource(ruleId: string) {
  const res = await clientV1.delete(`/downloader/rules/${ruleId}`);
  return unwrapPayload(res);
}

/** 更新规则书源 */
export async function updateRuleBookSource(ruleId: string, rule: Record<string, unknown>) {
  const res = await clientV1.put(`/downloader/rules/${ruleId}`, { rule });
  return unwrapPayload(res);
}

/** 通用书源可用性检测（按 URL，适用于内置源等无 rule_id 的场景） */
export async function checkSourceByUrl(url: string): Promise<{
  success: boolean;
  check_status: string;
  message: string;
  latency_ms: number;
}> {
  const res = await clientV1.post('/downloader/sources/check-url', { url });
  const d = unwrapPayload(res);
  return {
    success: d.success ?? false,
    check_status: d.check_status ?? '',
    message: d.message ?? '',
    latency_ms: d.latency_ms ?? 0,
  };
}

/** 检测规则书源可用性 */
export async function checkRuleBookSource(ruleId: string): Promise<{
  success: boolean;
  check_status: string;
  message: string;
  latency_ms: number;
}> {
  const res = await clientV1.post(`/downloader/rules/${ruleId}/check`);
  const d = unwrapPayload(res);
  return {
    success: d.success ?? false,
    check_status: d.check_status ?? '',
    message: d.message ?? '',
    latency_ms: d.latency_ms ?? 0,
  };
}

/** 批量检测所有书源可用性 */
export async function checkAllBookSources(): Promise<{
  success: boolean;
  total: number;
  ok: number;
  failed: number;
  results: Array<{ id: string; name: string; status: string; message: string; latency_ms: number }>;
}> {
  const res = await clientV1.post('/downloader/rules/check-all');
  const d = unwrapPayload(res);
  return {
    success: d.success ?? false,
    total: d.total ?? 0,
    ok: d.ok ?? 0,
    failed: d.failed ?? 0,
    results: Array.isArray(d.results) ? d.results : [],
  };
}

/** 删除所有检测失败的书源 */
export async function cleanupFailedBookSources(): Promise<{
  success: boolean;
  deleted: number;
  remaining: number;
  message?: string;
}> {
  const res = await clientV1.post('/downloader/rules/cleanup-failed');
  const d = unwrapPayload(res);
  return {
    success: d.success ?? false,
    deleted: d.deleted ?? 0,
    remaining: d.remaining ?? 0,
    message: d.message,
  };
}

/** 使用规则书源搜索小说 */
export async function searchWithRuleBookSources(keyword: string, ruleId?: string, page?: number) {
  const res = await clientV1.post('/downloader/rules/search', {
    keyword,
    ...(ruleId ? { rule_id: ruleId } : {}),
    ...(page ? { page } : { page: 1 }),
  });
  const d = unwrapPayload(res);
  return {
    success: d.success ?? false,
    total: d.total ?? 0,
    results: Array.isArray(d.results) ? d.results as RuleSearchResultItem[] : [],
  };
}

/** 检测 URL 是否匹配已导入的规则书源 */
export async function detectRuleForUrl(tocUrl: string, ruleId?: string) {
  const res = await clientV1.post('/downloader/rules/detect', {
    toc_url: tocUrl,
    ...(ruleId ? { rule_id: ruleId } : {}),
  });
  const d = unwrapPayload(res);
  return {
    success: d.success ?? false,
    matched: d.matched ?? false,
    rule_id: d.rule_id,
    rule_name: d.rule_name,
    host: d.host,
    message: d.message,
  };
}

/** 使用规则书源下载小说 */
export async function downloadWithRuleBookSource(tocUrl: string, ruleId?: string, maxChapters?: number) {
  const res = await clientV1.post('/downloader/rules/download', {
    toc_url: tocUrl,
    ...(ruleId ? { rule_id: ruleId } : {}),
    ...(maxChapters !== undefined ? { max_chapters: maxChapters } : {}),
  });
  return unwrapPayload(res);
}

/** 导出规则书源为 JSON */
export async function exportRuleBookSourcesJson(ruleIds?: string[]) {
  const params: Record<string, string> = {};
  if (ruleIds) params.rule_ids = ruleIds.join(',');
  const res = await clientV1.get('/downloader/rules/export/json', { params });
  return unwrapPayload(res);
}

// ========== 小说 TXT 导出（V11.3 自愈型导出） ==========

/** 导出TXT响应 — 快速路径（无缺失） */
export interface ExportTxtDirectResult {
  success: boolean;
  file_path: string;
  file_name: string;
  file_size: number;
  chapter_count: number;
  title: string;
  author: string;
}

/** 导出TXT响应 — 自愈路径（有缺失，后台补齐中） */
export interface ExportTxtHealingResult {
  status: 'healing';
  message: string;
  progress_key: string;
  missing_count: number;
  total_chapters: number;
  novel_id: string;
}

/**
 * V11.3: 导出小说为 TXT（自愈型导出）
 *
 * - 无缺失章 → 立即返回文件信息
 * - 有缺失章 → 返回 healing 状态，后台自动补齐+导出
 */
export async function exportNovelTxt(
  novelId: string,
  payload?: { custom_dir?: string; custom_filename?: string; include_comments?: boolean }
): Promise<ExportTxtDirectResult | ExportTxtHealingResult> {
  const res = await clientV1.post(
    `/downloader/library/novel/${novelId}/export-txt`,
    payload || null,
    {
      // 开启段评导出时要逐章抓段评，整本可能数分钟
      timeout: 600000,
    }
  );
  return unwrapPayload(res);
}

// ========== 番茄小说作家平台同步 API ==========

/** 获取作家平台用户信息 */
export async function getAuthorUserInfo(): Promise<{
  success: boolean;
  author_name?: string;
  avatar_url?: string;
  level?: number;
  real_name?: string;
  message?: string;
}> {
  const res = await clientV1.get('/downloader/author-platform/user-info', {
    headers: { 'X-Silent-Error': '1' },
  });
  const d = unwrapPayload(res);
  return {
    success: d.success ?? false,
    author_name: d.author_name,
    avatar_url: d.avatar_url,
    level: d.level,
    real_name: d.real_name,
    message: d.message,
  };
}

/** 获取作家平台作品列表 */
export async function getAuthorWorks(): Promise<{
  success: boolean;
  total?: number;
  works?: Array<{
    work_id: string;
    title: string;
    status: string;
    word_count: number;
    read_count: number;
    fan_count: number;
    revenue: number;
    comment_count?: number;
  }>;
  message?: string;
}> {
  const res = await clientV1.get('/downloader/author-platform/works');
  const d = unwrapPayload(res);
  return {
    success: d.success ?? false,
    total: d.total,
    works: d.works,
    message: d.message,
  };
}

/** 获取作家平台数据看板 */
export async function getAuthorDashboard(workId?: string): Promise<{
  success: boolean;
  total_read?: number;
  total_fan?: number;
  total_revenue?: number;
  today_read?: number;
  today_revenue?: number;
  word_count?: number;
  creation_days?: number;
  update_time?: string;
  message?: string;
}> {
  const res = await clientV1.get('/downloader/author-platform/dashboard', {
    params: workId ? { work_id: workId } : {},
  });
  const d = unwrapPayload(res);
  return {
    success: d.success ?? false,
    total_read: d.total_read,
    total_fan: d.total_fan,
    total_revenue: d.total_revenue,
    today_read: d.today_read,
    today_revenue: d.today_revenue,
    word_count: d.word_count,
    creation_days: d.creation_days,
    update_time: d.update_time,
    message: d.message,
  };
}

/** 获取单本书的数据统计 */
export async function getBookStats(bookId: string): Promise<{
  success: boolean;
  book_id?: string;
  read_count?: number;
  show_count?: number;
  click_rate?: number;
  comment_count?: number;
  digg_count?: number;
  shelf_count?: number;
  payment_score?: number;
  today_read?: number;
  today_show?: number;
  yesterday_read?: number;
  yesterday_show?: number;
  message?: string;
}> {
  const res = await clientV1.get('/downloader/author-platform/book-stats', {
    params: { book_id: bookId },
  });
  const d = unwrapPayload(res);
  return {
    success: d.success ?? false,
    book_id: d.book_id,
    read_count: d.read_count,
    show_count: d.show_count,
    click_rate: d.click_rate,
    comment_count: d.comment_count,
    digg_count: d.digg_count,
    shelf_count: d.shelf_count,
    payment_score: d.payment_score,
    today_read: d.today_read,
    today_show: d.today_show,
    yesterday_read: d.yesterday_read,
    yesterday_show: d.yesterday_show,
    message: d.message,
  };
}

/** 获取收益数据 */
export async function getAuthorIncome(bookId?: string): Promise<{
  success: boolean;
  total_income?: number;
  contract_type?: number;
  compensation_total?: number;
  monthly_income?: Array<{
    month: string;
    total: number;
    detail: {
      novel_app_fee: number;
      douyin_fee: number;
      buyout_fee: number;
    };
  }>;
  message?: string;
}> {
  const res = await clientV1.get('/downloader/author-platform/income', {
    params: bookId ? { book_id: bookId } : {},
  });
  const d = unwrapPayload(res);
  return {
    success: d.success ?? false,
    total_income: d.total_income,
    contract_type: d.contract_type,
    compensation_total: d.compensation_total,
    monthly_income: d.monthly_income,
    message: d.message,
  };
}

/** 获取评论列表 */
export async function getAuthorComments(
  bookId: string,
  page: number = 0,
  pageSize: number = 20
): Promise<{
  success: boolean;
  total?: number;
  comments?: Array<{
    post_id: string;
    content: string;
    user_name: string;
    create_time: string;
    like_count: number;
    reply_count: number;
  }>;
  message?: string;
}> {
  const res = await clientV1.get('/downloader/author-platform/comments', {
    params: { book_id: bookId, page, page_size: pageSize },
  });
  const d = unwrapPayload(res);
  return {
    success: d.success ?? false,
    total: d.total,
    comments: d.comments,
    message: d.message,
  };
}

/** 获取粉丝列表 */
export async function getAuthorFans(
  bookId: string,
  page: number = 0,
  pageSize: number = 20
): Promise<{
  success: boolean;
  total?: number;
  fans?: Array<{
    user_id: string;
    user_name: string;
    avatar: string;
    fans_level: number;
    fans_name: string;
    follow_time: string;
  }>;
  message?: string;
}> {
  const res = await clientV1.get('/downloader/author-platform/fans', {
    params: { book_id: bookId, page, page_size: pageSize },
  });
  const d = unwrapPayload(res);
  return {
    success: d.success ?? false,
    total: d.total,
    fans: d.fans,
    message: d.message,
  };
}

/** 获取打赏列表 */
export async function getAuthorPraise(
  bookId: string,
  page: number = 0,
  pageSize: number = 20
): Promise<{
  success: boolean;
  total?: number;
  praises?: Array<{
    user_name: string;
    content: string;
    gift_name: string;
    gift_count: number;
    create_time: string;
  }>;
  message?: string;
}> {
  const res = await clientV1.get('/downloader/author-platform/praise', {
    params: { book_id: bookId, page, page_size: pageSize },
  });
  const d = unwrapPayload(res);
  return {
    success: d.success ?? false,
    total: d.total,
    praises: d.praises,
    message: d.message,
  };
}

/** 获取消息数量统计 */
export async function getMessageCount(): Promise<{
  success: boolean;
  comment_count?: number;
  like_count?: number;
  fans_count?: number;
  other_count?: number;
  message?: string;
}> {
  const res = await clientV1.get('/downloader/author-platform/message-count');
  const d = unwrapPayload(res);
  return {
    success: d.success ?? false,
    comment_count: d.comment_count,
    like_count: d.like_count,
    fans_count: d.fans_count,
    other_count: d.other_count,
    message: d.message,
  };
}

/** 获取所有作品的评论数量 */
export async function getBookCommentCounts(): Promise<{
  success: boolean;
  book_comments?: Array<{
    book_id: string;
    comment_count: number;
    author_speak_count: number;
  }>;
  message?: string;
}> {
  const res = await clientV1.get('/downloader/author-platform/book-comment-counts');
  const d = unwrapPayload(res);
  return {
    success: d.success ?? false,
    book_comments: d.book_comments,
    message: d.message,
  };
}

/** 清除作家平台缓存 */
export async function clearAuthorCache(): Promise<{
  success: boolean;
  message?: string;
}> {
  const res = await clientV1.post('/downloader/author-platform/clear-cache');
  const d = unwrapPayload(res);
  return {
    success: d.success ?? false,
    message: d.message,
  };
}


// ── V26.8.3: TXT 站点书源管理 ──
export async function listTxtSites() {
  return clientV1.get('/downloader/txt-sites');
}
export async function toggleTxtSite(siteId: string, enabled: boolean) {
  return clientV1.put(`/downloader/txt-sites/${siteId}/toggle`, { enabled });
}
export async function deleteTxtSite(siteId: string) {
  return clientV1.delete(`/downloader/txt-sites/${siteId}`);
}

export async function createTxtSite(data: { id?: string; name: string; base_url: string; enabled?: boolean; mode?: string; txt_url?: string }) {
  return clientV1.post('/downloader/txt-sites', data);
}
export async function updateTxtSite(siteId: string, data: { name: string; base_url: string; enabled?: boolean; mode?: string; txt_url?: string }) {
  return clientV1.put(`/downloader/txt-sites/${siteId}`, data);
}
export async function checkTxtSite(base_url: string) {
  return clientV1.post('/downloader/txt-sites/check', { base_url });
}

// ── V27.0: 番茄官方协议扩展（全量元数据 / EPUB 导出 / 段评抓取 / 目录偏好）──

export interface NovelDetailExtended {
  book_id: string;
  title: string;
  author: string;
  cover_url: string;
  alt_cover_url?: string;
  original_title?: string;
  description: string;
  status: string;
  score: string;
  word_count?: number;
  read_count_text: string;
  chapter_count: number;
  last_chapter_title: string;
  last_chapter_time: number;
  category: string;
  tags: string[];
  offline_available: boolean;
  local_novel_id?: string;
  download_status?: string;
  downloaded_chapters?: number;
  total_chapters?: number;
}

export interface ParagraphComment {
  comment_id: string;
  user_name: string;
  avatar_url: string;
  content: string;
  digg_count: number;
  create_time: number;
  reply_count?: number;
  has_author_digg?: boolean;
  is_hot?: boolean;
}

// clientV1 响应拦截器已返回 response.data，兼容已解包与裸 Axios 响应两种形态
function _unwrapDirect<T>(res: unknown): T {
  const r = res as any;
  if (r && typeof r === 'object' && 'status' in r && 'headers' in r && 'data' in r) {
    return r.data as T;
  }
  return r as T;
}

export async function getNovelDetailExtended(novelId: string): Promise<NovelDetailExtended> {
  const res = await clientV1.get(`/downloader/library/novel/${encodeURIComponent(novelId)}/detail-extended`);
  return _unwrapDirect<NovelDetailExtended>(res);
}

export async function getChapterCommentsSummary(novelId: string, itemId: string): Promise<{ item_id: string; paragraph_counts: Record<number, number> }> {
  const res = await clientV1.get(`/downloader/library/novel/${encodeURIComponent(novelId)}/chapter/${encodeURIComponent(itemId)}/comments/summary`);
  return _unwrapDirect<{ item_id: string; paragraph_counts: Record<number, number> }>(res);
}

export async function getParagraphCommentsDetail(novelId: string, itemId: string, paraIdx: number, offset = 0, count = 20): Promise<{ item_id: string; para_index: number; comments: ParagraphComment[] }> {
  const res = await clientV1.get(`/downloader/library/novel/${encodeURIComponent(novelId)}/chapter/${encodeURIComponent(itemId)}/comments/paragraph/${paraIdx}?offset=${offset}&count=${count}`);
  return _unwrapDirect<{ item_id: string; para_index: number; comments: ParagraphComment[] }>(res);
}

export async function exportNovelEpub(novelId: string, payload?: { include_comments?: boolean; custom_dir?: string; custom_filename?: string }): Promise<{ success: boolean; file_path: string; file_name: string; file_size: number; chapter_count: number }> {
  // 开启段评/书评时要逐章抓取，整本可能数分钟
  const res = await clientV1.post(`/downloader/library/novel/${encodeURIComponent(novelId)}/export-epub`, payload || {}, { timeout: 600000 });
  return _unwrapDirect<{ success: boolean; file_path: string; file_name: string; file_size: number; chapter_count: number }>(res);
}

export async function getDownloadDirPreference(): Promise<{ download_dir: string }> {
  const res = await clientV1.get('/downloader/preferences/download-dir');
  return _unwrapDirect<{ download_dir: string }>(res);
}

export async function setDownloadDirPreference(downloadDir: string): Promise<{ download_dir: string; success: boolean }> {
  const res = await clientV1.post('/downloader/preferences/download-dir', { download_dir: downloadDir });
  return _unwrapDirect<{ download_dir: string; success: boolean }>(res);
}

export async function openDownloadFolder(folderPath?: string): Promise<{ success: boolean; folder_path: string }> {
  const res = await clientV1.post('/downloader/preferences/open-folder', { folder_path: folderPath });
  return _unwrapDirect<{ success: boolean; folder_path: string }>(res);
}

export interface DownloadExportSettings {
  download_dir: string;
  export_dir: string;
  export_ask_save_path: boolean;
  // 1. 段评导出
  export_include_comments: boolean;
  comment_min_likes: number;
  comment_max_per_paragraph: number;
  comment_marker_style: 'blue_badge' | 'bubble_count' | 'plain_bracket';
  comment_divider: 'none' | 'dashed' | 'solid' | 'blank_line';
  comment_heading_style: 'index_with_orig' | 'index_only' | 'none';
  comment_write_chapter_note: boolean;
  comment_show_exported_count: boolean;
  epub_include_book_reviews: boolean;
  // 2. EPUB 排版
  epub_keep_volume_toc: boolean;
  epub_embed_illustrations: boolean;
  epub_image_compat_mode: 'off' | 'jpeg' | 'png';
  epub_split_mode: 'none' | 'by_chapters_500' | 'by_chapters_1000' | 'by_size_10mb' | 'by_size_20mb';
  epub_line_height: 'default' | '1.5' | '1.6' | '1.8' | '2.0';
  epub_paragraph_spacing: 'default' | '0' | '0.4' | '0.6' | '0.8' | '1.0';
  epub_embed_cover: boolean;
  // 3. 封面与更新
  export_save_cover_image: boolean;
  // 4. 出错重试与通知
  retry_count: number;
  retry_interval_seconds: number;
  notify_on_download_failure: boolean;
}

export async function getDownloadSettings(): Promise<DownloadExportSettings> {
  const res = await clientV1.get('/downloader/preferences/settings');
  return _unwrapDirect<DownloadExportSettings>(res);
}

export async function updateDownloadSettings(
  patch: Partial<DownloadExportSettings>
): Promise<{ success: boolean; settings: DownloadExportSettings }> {
  const res = await clientV1.put('/downloader/preferences/settings', patch);
  return _unwrapDirect<{ success: boolean; settings: DownloadExportSettings }>(res);
}

export async function resetDownloadSettings(): Promise<{
  success: boolean;
  settings: DownloadExportSettings;
}> {
  const res = await clientV1.post('/downloader/preferences/settings/reset', {});
  return _unwrapDirect<{ success: boolean; settings: DownloadExportSettings }>(res);
}

export async function saveExportTextFile(
  filename: string,
  content: string,
  targetDir?: string
): Promise<{ success: boolean; file_path: string; filename: string }> {
  const res = await clientV1.post('/downloader/preferences/save-export-file', {
    filename,
    content,
    target_dir: targetDir,
  });
  return _unwrapDirect<{ success: boolean; file_path: string; filename: string }>(res);
}

export async function importNovelToBookshelf(
  novelId: string,
  payload?: { title?: string; author?: string; description?: string; cover_url?: string }
): Promise<{ success: boolean; novel_id: string; title: string; author: string; new_imported: number; total_chapters: number; message: string }> {
  const res = await clientV1.post(`/downloader/library/novel/${encodeURIComponent(novelId)}/import-to-bookshelf`, payload || {});
  return _unwrapDirect<{ success: boolean; novel_id: string; title: string; author: string; new_imported: number; total_chapters: number; message: string }>(res);
}

export interface OfflineBookItem {
  book_id: string;
  title: string;
  author: string;
  cover_url: string;
  alt_cover_url?: string;
  description: string;
  status: string;
  category: string;
  tags: string[];
  total_chapters: number;
  downloaded_chapters: number;
  total_size_bytes: number;
  offline_available: boolean;
}

export async function listOfflineBooks(): Promise<{ total: number; books: OfflineBookItem[] }> {
  const res = await clientV1.get('/downloader/library/offline-books');
  return _unwrapDirect<{ total: number; books: OfflineBookItem[] }>(res);
}

export async function batchImportOfflineBooks(bookIds: string[]): Promise<{
  success: boolean;
  imported_count: number;
  failed_count: number;
  results: any[];
  errors: any[];
}> {
  const res = await clientV1.post('/downloader/library/offline-books/batch-import', { book_ids: bookIds });
  return _unwrapDirect<{
    success: boolean;
    imported_count: number;
    failed_count: number;
    results: any[];
    errors: any[];
  }>(res);
}





// ========== 下载中心（统一任务表，后端为准） ==========

export interface DownloadCenterSummary {
  download_dir: string;
  total_bytes: number;
  file_count: number;
}

/** 下载中心任务列表 + 下载目录占用（先对账，后端遗留进行中标 interrupted） */
export async function listDownloadTasks(limit = 100): Promise<{
  tasks: import('@/stores/downloadCenter').BackendTaskRow[];
  summary: DownloadCenterSummary;
}> {
  const res = await clientV1.get('/downloader/tasks', { params: { limit }, headers: { 'X-Silent-Error': '1' } });
  const d = unwrapPayload(res);
  return { tasks: d.tasks ?? [], summary: d.summary ?? { download_dir: '', total_bytes: 0, file_count: 0 } };
}

/** 登记一条任务到下载中心（模型/封面/小说注册等前端通道） */
export async function recordDownloadTask(payload: {
  kind: 'novel' | 'model' | 'cover' | 'export' | 'plugin' | 'update' | 'browser' | 'engine' | 'other';
  ref_id: string;
  title?: string;
  platform?: string;
  status?: string;
  percent?: number;
  current?: number;
  total?: number;
  message?: string;
  dest_path?: string;
  file_size?: number;
}) {
  return clientV1.post('/downloader/tasks/record', payload, { headers: { 'X-Silent-Error': '1' } });
}

/** 清除历史：只删已结束，进行中永不删 */
export async function clearFinishedDownloadTasks(): Promise<{ removed: number }> {
  const res = await clientV1.post('/downloader/tasks/clear-finished');
  const d = unwrapPayload(res);
  return { removed: d.removed ?? 0 };
}

/** 移除单条记录（进行中后端拒绝 409） */
export async function deleteDownloadTaskRecord(kind: string, refId: string) {
  return clientV1.delete('/downloader/tasks', { params: { kind, ref_id: refId }, headers: { 'X-Silent-Error': '1' } });
}

/** 打开任务落点：mode=file 打开文件本身，folder 打开所在文件夹（只认任务表登记的路径） */
export async function openDownloadTaskPath(taskKey: string, mode: 'file' | 'folder') {
  return clientV1.post('/downloader/tasks/open', { task_key: taskKey, mode });
}
