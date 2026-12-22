/**
 * ExportModal.tsx
 * 编辑器「导出」面板（V23 三段式信息架构）
 *
 * 1. 导出内容：卡片式单选 —— 正文排版 / 投稿包 / 建书包 / 设定集 / 整书备份
 *    （2026-12-20 菜单合并线A：wiki/air/report 三类无入口分支与完本终审死按钮已删，
 *     旧偏好残留 kind 值由 pickEnum 白名单回落 manuscript）
 * 2. 配置区（随内容联动）：设定集 → 模板 + 模块多选（按分组）+ 格式 + 章节范围
 * 3. 导出位置（路径管理）：当前导出根目录（可编辑保存）+ 导出后文件列表（下载/打包zip/打开目录）
 *    底部「导出记录」子页签：历史记录 + 重新下载 / 打包
 *
 * 后端端点（/api/reader 前缀）：
 *   GET/PUT /settings/export-root                查看/修改导出根目录
 *   POST /novels/{id}/series-bible/export        设定集导出（save_to_disk=true 落盘）
 *   GET  /novels/{id}/export/records             导出历史
 *   POST /export/records/{rid}/download          单文件下载
 *   POST /export/records/zip                     选定记录打包 zip
 *   POST /novels/{id}/export/zip                 全书导出打包 zip
 *   POST /novels/{id}/export/open-dir            打开本地导出目录
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Modal, Tabs, Radio, InputNumber, Checkbox, Button, Table, Space, Tag, Typography, App as AntdApp, Tooltip, Empty, Input, Switch, Select } from 'antd';
import {
  DownloadOutlined,
  FolderOpenOutlined,
  FileZipOutlined,
  FileTextOutlined,
  BookOutlined,
  ReloadOutlined,
  CheckCircleOutlined,
  FolderOutlined,
  TrophyOutlined,
  FileWordOutlined,
  SafetyCertificateOutlined,
} from '@ant-design/icons';
import type { ThemeColors } from './editorTypes';
import { fetchChapters, fetchEntities, fetchGraphData, fetchNovel } from '../../reader/api/client';
import { analyzeLocalProseMetrics } from '../../utils/localProseMetrics';
import { runOfficialHardChecks } from '../../utils/officialHardChecks';
import { useNovelStore } from '../../stores/useNovelStore';
import BookPackChecks, { type PackagingIssue, type VerificationMilestone } from './BookPackChecks';
import { writeClipboardText } from '@/components/ai/messageClipboard';

const { Text } = Typography;

/* 本文件全部走原生 fetch（绕过 axios 60s 超时）：后端一卡请求就无限挂，
   按钮转圈到天荒地老 = 假死。统一加超时（导出类 180s、其余 30s），
   超时抛可读错误；导出主请求另可由用户取消。 */
export async function fetchWithTimeout(
  input: string,
  init: RequestInit = {},
  timeoutMs = 30_000,
): Promise<Response> {
  const timeoutSignal = AbortSignal.timeout(timeoutMs);
  const signal = init.signal
    ? AbortSignal.any([init.signal, timeoutSignal])
    : timeoutSignal;
  try {
    return await fetch(input, { ...init, signal });
  } catch (e: any) {
    if (timeoutSignal.aborted && !init.signal?.aborted) {
      throw new Error(`请求超过 ${Math.round(timeoutMs / 1000)} 秒未返回，已自动停止等待，可重试`);
    }
    throw e;
  }
}
const EXPORT_TIMEOUT_MS = 180_000;

/* ========== 导出内容卡片定义 ========== */

type ExportKind = 'manuscript' | 'submission_zip' | 'book_pack' | 'bible' | 'archive';

const EXPORT_KINDS: Array<{
  key: ExportKind;
  icon: React.ReactNode;
  title: string;
  desc: string;
}> = [
  {
    key: 'manuscript',
    icon: <FileWordOutlined />,
    title: '正文全稿排版导出',
    desc: '全书正文标准化排版（Word .docx / 规范排版 .txt / Markdown .md / EPUB），支持首行两字符全角缩进、卷章目录与出版级版心预设。',
  },
  {
    key: 'submission_zip',
    icon: <FileZipOutlined />,
    title: '通用投稿包 ZIP（番茄口径 + 900×1200 封面）',
    desc: '通用投稿包（番茄口径正文 + 900×1200 封面），不是 7 平台导出；各平台尺寸请走封面/导出功能按平台生成。含书名简介 + 分卷排版 TXT + Word 稿件 + 封面 JPG。',
  },
  {
    key: 'book_pack',
    icon: <TrophyOutlined />,
    title: '一键建书包（书名 / 简介 / 标签）',
    desc: '按网文认知合同产出 5 个书名（五种取法 + 100 分评分）、3 版简介（逐版检查）与标签；正文默认不带入，可显式开启带入前 3 章节选。',
  },
  {
    key: 'bible',
    icon: <BookOutlined />,
    title: '设定集与分析报告',
    desc: '导出人物档案、关系网、世界观与时间线（支持 Word/Markdown/PDF/Excel/JSON）。',
  },
  {
    key: 'archive',
    icon: <SafetyCertificateOutlined />,
    title: '整书完整备份（.lzhbook）',
    desc: '离线完整备份全书正文、大纲、人物与关系网，支持换电脑完整还原。',
  },
];

/* ========== 设定集配置常量 ========== */

const BIBLE_TEMPLATES = [
  { id: 'production', name: '完整专业版设定集', desc: '包含人物弱点档案、章节细纲、伤势物品状态、角色信息差、伏笔追踪等全部模块' },
  { id: 'complete', name: '通用模板', desc: '完整世界观文档，含全部模块' },
  { id: 'author', name: '网文作者套件', desc: '人物设定卡 + 势力分布 + 时间线大纲' },
];

/** 设定集模块（按分组展示） */
const BIBLE_MODULE_GROUPS: Array<{ group: string; modules: Array<{ id: string; label: string }> }> = [
  { group: '工业创作', modules: [
    { id: 'three_tier_outline', label: '细纲三层因果' },
    { id: 'state_delta', label: '物理状态版本' },
    { id: 'information_gap', label: '知情差沙盘' },
    { id: 'foreshadowings', label: '伏笔生命周期' },
    { id: 'dream_evolutions', label: '梦境自演化精选' },
  ] },
  { group: '人物', modules: [{ id: 'characters', label: '人物档案（含软肋）' }] },
  { group: '关系', modules: [{ id: 'relations', label: '关系网络' }] },
  { group: '世界观', modules: [{ id: 'locations', label: '地点百科' }, { id: 'orgs', label: '组织势力' }, { id: 'items', label: '物品道具' }] },
  { group: '事件', modules: [{ id: 'timeline', label: '时间线' }] },
];

const BIBLE_FORMATS = [
  { id: 'markdown', label: 'Markdown', ext: '.md' },
  { id: 'json', label: 'JSON（全要素数据包）', ext: '.json' },
  { id: 'docx', label: 'Word', ext: '.docx' },
  { id: 'xlsx', label: 'Excel', ext: '.xlsx' },
  { id: 'pdf', label: 'PDF', ext: '.pdf' },
];

/* ========== 导出记录类型 ========== */

interface ExportRecord {
  id: number;
  novel_id: string;
  export_type: string; // 历史记录类型（含已下线的 air/report，仅展示标签）
  filename: string;
  filepath: string;
  size_bytes: number;
  created_at: string;
}

const EXPORT_TYPE_LABEL: Record<string, string> = {
  manuscript_docx: 'Word正文',
  manuscript_txt: 'TXT正文',
  manuscript_md: 'MD正文',
  manuscript_epub: 'EPUB电子书',
  manuscript_txt_platform: '平台投稿TXT',
  archive_lzhbook: '全维度容灾快照',
  bible: '设定集',
  air: '数据包',
  report: '报告',
  data: 'JSON',
};

function formatSize(bytes: number): string {
  if (!bytes && bytes !== 0) return '-';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
}

/* 批4B 类别1：导出选择记住上次（种类/格式/平台/排版/建书包口径），
   打开弹窗即上次口径，不再每次从默认重选一遍。章节范围不记（每本不同）。 */
const EXPORT_PREFS_KEY = 'libai_export_prefs';
interface ExportPrefs {
  kind?: string; manuscriptFormat?: string; submissionPlatform?: string;
  typesettingPreset?: string; editorialMode?: string;
  manuscriptToc?: boolean; manuscriptSynopsis?: boolean; manuscriptPageBreak?: boolean;
  bibleTemplate?: string; bibleFormat?: string;
  bookPackMode?: string; bookPackPlatform?: string; bookPackAuthorStage?: string;
}
function loadExportPrefs(): ExportPrefs {
  try { return JSON.parse(localStorage.getItem(EXPORT_PREFS_KEY) || '{}') as ExportPrefs; } catch { return {}; }
}
const pickEnum = <T extends string>(v: string | undefined, allowed: readonly T[], fallback: T): T =>
  (allowed as readonly string[]).includes(v || '') ? (v as T) : fallback;

/* ========== 组件 ========== */

interface ExportModalProps {
  open: boolean;
  onClose: () => void;
  novelId?: string;
  /** reader 库小说 id（bridge-{创作小说id}） */
  readerNovelId: string;
  novelTitle: string;
  /** 导出前先保存未保存改动（读后端正文的导出不先保存会导出旧版）；抛错=取消导出 */
  onBeforeExport?: () => Promise<void>;
  isDark: boolean;
  theme: ThemeColors;
}

export default function ExportModal({
  open,
  onClose,
  novelId,
  readerNovelId,
  novelTitle,
  onBeforeExport,
  isDark,
  theme: THEME,
}: ExportModalProps) {
  const { message: appMessage, modal: appModal } = AntdApp.useApp();
  const storeChapters = useNovelStore((s) => s.chapters);
  const [exportPrefs0] = useState<ExportPrefs>(() => loadExportPrefs());
  const [bookPackMode, setBookPackMode] = useState<'long' | 'short'>(() => pickEnum(exportPrefs0.bookPackMode, ['long', 'short'] as const, 'long'));
  const [bookPackResult, setBookPackResult] = useState<{
    titles: string[];
    synopses: string[];
    tags: string[];
    title_scores?: Array<{ title: string; type: string; total: number; expected_effect?: string; deduction_reason?: string }>;
    synopsis_checks?: Array<{ synopsis_index: number; opening_consistency?: string; issues?: Array<{ level: string; rule: string; evidence: string; fix: string }> }>;
    missing_evidence?: string[];
    source?: string;
    generation_error?: string | null;
    excerpt_included?: boolean;
    packaging_checks?: PackagingIssue[];
    cover_checklist?: string[];
    verification_milestone?: VerificationMilestone | null;
  } | null>(null);
  const [bookPackIncludeExcerpt, setBookPackIncludeExcerpt] = useState(false);
  const [bookPackPlatform, setBookPackPlatform] = useState(() => exportPrefs0.bookPackPlatform || 'unknown');
  const [bookPackAuthorStage, setBookPackAuthorStage] = useState(() => exportPrefs0.bookPackAuthorStage || 'new');
  const [bookPackExcerptPreview, setBookPackExcerptPreview] = useState<string | null>(null);
  const [bookPackError, setBookPackError] = useState<string>('');
  // 切书/重开弹窗清掉上一本的预览与结果，避免界面残留误读
  useEffect(() => {
    if (!open) return;
    setBookPackExcerptPreview(null);
    setBookPackResult(null);
    setBookPackError('');
    setBookPackIncludeExcerpt(false);
  }, [open, novelId, readerNovelId]);
  const loadBookPackExcerptPreview = async () => {
    const rawId = novelId || (readerNovelId ? readerNovelId.replace(/^bridge-/, '') : '');
    if (!rawId) return;
    try {
      const res = await fetchWithTimeout(`/api/book/novels/${rawId}/book-pack/excerpt-preview`);
      const body = await res.json().catch(() => null);
      if (!res.ok) {
        // 失败明示，不许把接口 500 显示成「前 3 章暂无正文」（质量环 P0-4）
        setBookPackExcerptPreview(null);
        setBookPackError(`正文节选预览失败（${res.status}）：${body?.detail || body?.msg || body?.message || '后端未返回原因'}`);
        return;
      }
      setBookPackExcerptPreview(body?.data?.excerpt ?? '');
    } catch (e) {
      setBookPackExcerptPreview(null);
      setBookPackError(`正文节选预览失败：${e instanceof Error ? e.message : String(e)}`);
    }
  };

  /* ---- 导出内容（默认首选正文排版导出） ---- */
  const [kind, setKind] = useState<ExportKind>(() => pickEnum(exportPrefs0.kind, ['manuscript', 'submission_zip', 'book_pack', 'bible', 'archive'] as const, 'manuscript'));
  const [precheck, setPrecheck] = useState<any>(null);
  const [prechecking, setPrechecking] = useState(false);
  const runPrecheck = async () => {
    const rawId = novelId || (readerNovelId ? readerNovelId.replace(/^bridge-/, '') : '');
    if (!rawId) { appMessage.warning('未识别到当前作品 ID'); return; }
    setPrechecking(true);
    try {
      const res = await fetchWithTimeout(`/api/book/novels/${rawId}/submission-precheck`, { method: 'POST' }, EXPORT_TIMEOUT_MS);
      const body = await res.json().catch(() => null);
      if (!res.ok) throw new Error(body?.detail ?? `自查失败: ${res.status}`);
      setPrecheck(body?.data ?? null);
    } catch (e) { appMessage.error(e instanceof Error ? e.message : '自查失败'); }
    finally { setPrechecking(false); }
  };

  /* ---- 正文排版配置 ---- */
  const [manuscriptFormat, setManuscriptFormat] = useState<'docx' | 'txt' | 'md' | 'epub'>(() => pickEnum(exportPrefs0.manuscriptFormat, ['docx', 'txt', 'md', 'epub'] as const, 'docx'));
  const [submissionPlatform, setSubmissionPlatform] = useState<'' | 'fanqie' | 'qidian' | 'qimao'>(() => pickEnum(exportPrefs0.submissionPlatform, ['', 'fanqie', 'qidian', 'qimao'] as const, ''));
  const [typesettingPreset, setTypesettingPreset] = useState<'classic' | 'modern' | 'compact'>(() => pickEnum(exportPrefs0.typesettingPreset, ['classic', 'modern', 'compact'] as const, 'classic'));
  const [editorialMode, setEditorialMode] = useState<'clean' | 'annotated'>(() => pickEnum(exportPrefs0.editorialMode, ['clean', 'annotated'] as const, 'clean'));
  const [manuscriptToc, setManuscriptToc] = useState(() => exportPrefs0.manuscriptToc !== false);
  const [manuscriptSynopsis, setManuscriptSynopsis] = useState(() => exportPrefs0.manuscriptSynopsis !== false);
  const [manuscriptPageBreak, setManuscriptPageBreak] = useState(() => exportPrefs0.manuscriptPageBreak !== false);

  /* ---- 设定集配置 ---- */
  const [bibleTemplate, setBibleTemplate] = useState(() => exportPrefs0.bibleTemplate || 'production');
  const [bibleFormat, setBibleFormat] = useState(() => exportPrefs0.bibleFormat || 'markdown');
  const [bibleModules, setBibleModules] = useState<string[]>(
    BIBLE_MODULE_GROUPS.flatMap(g => g.modules.map(m => m.id))
  );
  useEffect(() => {
    try {
      localStorage.setItem(EXPORT_PREFS_KEY, JSON.stringify({
        kind, manuscriptFormat, submissionPlatform, typesettingPreset, editorialMode,
        manuscriptToc, manuscriptSynopsis, manuscriptPageBreak,
        bibleTemplate, bibleFormat, bookPackMode, bookPackPlatform, bookPackAuthorStage,
      } satisfies ExportPrefs));
    } catch { /* 本页生效 */ }
  }, [kind, manuscriptFormat, submissionPlatform, typesettingPreset, editorialMode,
    manuscriptToc, manuscriptSynopsis, manuscriptPageBreak,
    bibleTemplate, bibleFormat, bookPackMode, bookPackPlatform, bookPackAuthorStage]);
  const [chapterStart, setChapterStart] = useState<number | null>(null);
  const [chapterEnd, setChapterEnd] = useState<number | null>(null);
  const [exportAll, setExportAll] = useState(false);
  const [totalChapters, setTotalChapters] = useState(0);
  const [exporting, setExporting] = useState(false);
  const [exportElapsed, setExportElapsed] = useState(0);
  const exportAbortRef = useRef<AbortController | null>(null);
  const [recordBusy, setRecordBusy] = useState(false);
  useEffect(() => {
    if (!exporting) { setExportElapsed(0); return; }
    const start = Date.now();
    const t = window.setInterval(() => setExportElapsed(Math.floor((Date.now() - start) / 1000)), 1000);
    return () => window.clearInterval(t);
  }, [exporting]);

  /* ---- 导出位置（路径管理） ---- */
  const [exportRoot, setExportRoot] = useState('');
  const [exportRootIsDefault, setExportRootIsDefault] = useState(false);
  const [rootDraft, setRootDraft] = useState('');
  const [records, setRecords] = useState<ExportRecord[]>([]);
  const [recordsLoading, setRecordsLoading] = useState(false);
  const [stats, setStats] = useState<{ analyzed: number; active: number; persons: number; relations: number } | null>(null);

  const loadRoot = useCallback(async () => {
    try {
      const res = await fetchWithTimeout('/api/reader/settings/export-root');
      if (!res.ok) throw new Error(`查询导出目录失败: ${res.status}`);
      const data = await res.json();
      const root = data?.root || '';
      setExportRoot(root);
      setExportRootIsDefault(data?.is_default === true);
      // 默认目录不把服务器绝对路径填进输入框；留空=默认，用户自设才显示其路径
      setRootDraft(data?.is_default === true ? '' : root);
    } catch (e) {
      console.warn('[export] 查询导出根目录失败:', e);
    }
  }, []);

  const loadRecords = useCallback(async () => {
    if (!readerNovelId) return;
    setRecordsLoading(true);
    try {
      const res = await fetchWithTimeout(`/api/reader/novels/${readerNovelId}/export/records`);
      if (!res.ok) throw new Error(`查询导出记录失败: ${res.status}`);
      const data = await res.json();
      setRecords(Array.isArray(data?.records) ? data.records : []);
    } catch (e) {
      console.warn('[export] 查询导出记录失败:', e);
      setRecords([]);
    } finally {
      setRecordsLoading(false);
    }
  }, [readerNovelId]);

  const loadStats = useCallback(async () => {
    if (!readerNovelId) return;
    try {
      const [novel, chRes, entRes, graphRes] = await Promise.allSettled([
        fetchNovel(readerNovelId),
        fetchChapters(readerNovelId),
        fetchEntities(readerNovelId),
        fetchGraphData(readerNovelId),
      ]);
      const chapters = chRes.status === 'fulfilled' ? (chRes.value as any)?.chapters || [] : [];
      const entities = entRes.status === 'fulfilled' ? (entRes.value as any)?.entities || [] : [];
      const edges = graphRes.status === 'fulfilled' ? (graphRes.value as any)?.edges || [] : [];
      const total = novel.status === 'fulfilled' ? Number((novel.value as any)?.total_chapters ?? chapters.length) : chapters.length;
      const active = chapters.filter((c: any) => !c.is_excluded).length || total;
      const analyzed = chapters.filter((c: any) => !c.is_excluded && c.analysis_status === 'completed').length;
      const persons = entities.filter((e: any) => e.type === 'person').length;
      setTotalChapters(total);
      setStats({ analyzed, active, persons, relations: Array.isArray(edges) ? edges.length : 0 });
    } catch (e) {
      console.warn('[export] 统计信息加载失败:', e);
    }
  }, [readerNovelId]);

  useEffect(() => {
    if (!open) return;
    if (!readerNovelId && kind === 'bible') {
      setKind('manuscript');
    }
    setExporting(false);
    loadRoot();
    loadRecords();
    loadStats();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, readerNovelId]);

  /* ---- 保存导出根目录 ---- */
  const handleSaveRoot = async () => {
    const value = rootDraft.trim();
    if (!value) {
      appMessage.warning('导出根目录不能为空');
      return;
    }
    try {
      const res = await fetchWithTimeout('/api/reader/settings/export-root', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ root: value }),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => null);
        throw new Error(body?.detail ?? `保存失败: ${res.status}`);
      }
      const data = await res.json();
      setExportRoot(data?.root || value);
      setExportRootIsDefault(data?.is_default === true);
      setRootDraft(data?.is_default === true ? '' : (data?.root || value));
      appMessage.success('导出根目录已更新');
    } catch (e) {
      appMessage.error(e instanceof Error ? e.message : '保存导出根目录失败');
    }
  };

  /* ---- 执行导出（写入后端目录 + 落记录） ---- */
  const executeExport = async () => {
    const rawId = novelId || (readerNovelId ? readerNovelId.replace(/^bridge-/, '') : '');
    if (kind !== 'bible') {
      if (!rawId) {
        appMessage.warning('未识别到当前作品 ID，无法导出');
        return;
      }
    } else if (!readerNovelId) {
      appMessage.warning('设定集导出需先完成作品分析桥接，或请切换为「正文排版导出 / 投稿资料包 / 整书备份」');
      return;
    }
    if (exporting) return;
    const abort = new AbortController();
    exportAbortRef.current = abort;
    setExporting(true);
    try {
      if (kind === 'book_pack') {
        setBookPackError('');
        const res = await fetchWithTimeout(`/api/book/novels/${rawId}/book-pack`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ mode: bookPackMode, include_excerpt: bookPackIncludeExcerpt, platform: bookPackPlatform, author_stage: bookPackAuthorStage }),
          signal: abort.signal,
        }, EXPORT_TIMEOUT_MS);
        if (!res.ok) {
          const body = await res.json().catch(() => null);
          const reason = body?.detail || body?.msg || body?.message || '后端未返回原因';
          setBookPackError(`一键建书包生成失败（${res.status}）：${reason}。未生成任何书名/简介，请修复后重试。`);
          throw new Error(`一键建书包生成失败（${res.status}）：${reason}`);
        }
        const body = await res.json();
        const data = body?.data;
        if (data) {
          setBookPackResult({
            titles: Array.isArray(data.titles) ? data.titles : [],
            synopses: Array.isArray(data.synopses) ? data.synopses : [],
            tags: Array.isArray(data.tags) ? data.tags : [],
            title_scores: Array.isArray(data.title_scores) ? data.title_scores : [],
            synopsis_checks: Array.isArray(data.synopsis_checks) ? data.synopsis_checks : [],
            missing_evidence: Array.isArray(data.missing_evidence) ? data.missing_evidence : [],
            source: data.source,
            generation_error: data.generation_error ?? null,
            excerpt_included: data.excerpt_included,
            packaging_checks: Array.isArray(data.packaging_checks) ? data.packaging_checks : undefined,
            cover_checklist: Array.isArray(data.cover_checklist) ? data.cover_checklist : undefined,
            verification_milestone: data.verification_milestone ?? null,
          });
          appMessage.success('一键建书包已生成，可直接点击复制');
        }
        return;
      }
      if (kind === 'submission_zip') {
        const res = await fetchWithTimeout(`/api/book/novels/${rawId}/submission-zip`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          signal: abort.signal,
        }, EXPORT_TIMEOUT_MS);
        if (!res.ok) {
          const body = await res.json().catch(() => null);
          throw new Error(body?.detail ?? `投稿资料包生成失败: ${res.status}`);
        }
        const body = await res.json();
        const item = body?.data;
        if (item?.download_url) {
          const link = document.createElement('a');
          link.href = item.download_url;
          link.download = item.filename || '投稿资料包.zip';
          document.body.appendChild(link);
          link.click();
          link.remove();
          appMessage.success(`投稿资料包已打包（含 ${(item.files || []).length} 个文件，封面 ${item.cover_size || '900x1200'}）`);
        }
        return;
      }
      let files: Array<{ filename: string; path: string; size_bytes: number; record_id: number }> = [];
      if (kind === 'manuscript') {
        const res = await fetchWithTimeout('/api/book/export-manuscript', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            novel_id: String(rawId),
            format: manuscriptFormat,
            platform: manuscriptFormat === 'txt' ? (submissionPlatform || undefined) : undefined,
            typesetting_preset: typesettingPreset,
            editorial_mode: editorialMode,
            include_toc: manuscriptToc,
            include_synopsis: manuscriptSynopsis,
            page_break: manuscriptPageBreak,
          }),
          signal: abort.signal,
        }, EXPORT_TIMEOUT_MS);
        if (!res.ok) {
          const body = await res.json().catch(() => null);
          throw new Error(body?.detail ?? `正文排版导出失败: ${res.status}`);
        }
        const body = await res.json();
        const item = body?.data;
        if (item) {
          files = [{
            filename: item.filename,
            path: item.filepath,
            size_bytes: item.file_size,
            record_id: item.record_id,
          }];
        }
      } else if (kind === 'archive') {
        const res = await fetchWithTimeout(`/api/book/novels/${rawId}/archive`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          signal: abort.signal,
        }, EXPORT_TIMEOUT_MS);
        if (!res.ok) {
          const body = await res.json().catch(() => null);
          throw new Error(body?.detail ?? `全维度容灾快照生成失败: ${res.status}`);
        }
        const body = await res.json();
        const item = body?.data;
        if (item) {
          files = [{
            filename: item.filename,
            path: item.filepath,
            size_bytes: item.file_size,
            record_id: item.record_id,
          }];
        }
      } else if (kind === 'bible') {
        const res = await fetchWithTimeout(`/api/reader/novels/${readerNovelId}/series-bible/export`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            template: bibleTemplate,
            modules: bibleModules,
            format: bibleFormat,
            chapter_start: chapterStart || undefined,
            chapter_end: chapterEnd || undefined,
            export_all: exportAll,
            save_to_disk: true,
          }),
          signal: abort.signal,
        }, EXPORT_TIMEOUT_MS);
        if (!res.ok) {
          const body = await res.json().catch(() => null);
          throw new Error(body?.detail ?? `设定集导出失败: ${res.status}`);
        }
        const body = await res.json();
        files = body?.data?.files || [];
      }
      if (files.length === 0) {
        throw new Error('导出完成但未生成文件');
      }
      appMessage.success(`导出成功：${files.map(f => f.filename).join('、')}`);
      await loadRecords();
      setRecords(prev => {
        // 把本次导出文件提到最前（若 loadRecords 已拉回则置顶，未拉回则合成临时记录置顶，绝不误删）
        const recordIds = new Set(files.map(f => f.record_id).filter(Boolean));
        const matched = prev.filter(r => recordIds.has(r.id));
        const existingIds = new Set(matched.map(r => r.id));
        const nowStr = new Date().toISOString().replace('T', ' ').slice(0, 19);
        const synthesized: ExportRecord[] = files
          .filter(f => !f.record_id || !existingIds.has(f.record_id))
          .map((f, idx) => ({
            id: f.record_id || -(Date.now() + idx),
            novel_id: String(readerNovelId || rawId),
            export_type: kind,
            template: kind === 'bible' ? bibleTemplate : kind,
            format: kind === 'manuscript' ? manuscriptFormat : (kind === 'bible' ? bibleFormat : kind),
            modules: kind === 'bible' ? bibleModules : [],
            chapter_range: 'all',
            filename: f.filename,
            filepath: f.path,
            size_bytes: f.size_bytes || 0,
            created_at: nowStr,
          }));
        const rest = prev.filter(r => !recordIds.has(r.id));
        return [...synthesized, ...matched, ...rest];
      });
    } catch (e) {
      appMessage.error(abort.signal.aborted ? '已取消导出（后端若已生成文件，可在导出记录里查看）' : (e instanceof Error ? e.message : '导出失败'));
    } finally {
      exportAbortRef.current = null;
      setExporting(false);
    }
  };

  /** 导出红绿灯：前 3 章 0 成本本地体检（critical 阻断，二次确认才可放行） */
  const handleExport = async () => {
    // 先保存再导出：本面板所有导出读的都是后端已保存正文，
    // 有未保存改动直接导会导出旧版还报成功；保存失败明示取消。
    if (onBeforeExport) {
      try {
        await onBeforeExport();
      } catch (e) {
        appMessage.error(e instanceof Error ? e.message : '保存失败，已取消导出');
        return;
      }
    }
    if (kind === 'manuscript' || kind === 'submission_zip') {
      const rawId = novelId || (readerNovelId ? readerNovelId.replace(/^bridge-/, '') : '');
      const firstThree = (storeChapters || [])
        .filter((c: any) => !rawId || String(c.novelId) === String(rawId))
        .slice(0, 3);
      const combined = firstThree.map((c: any) => String(c.content || '')).join('\n\n');
      if (combined.trim().length >= 80) {
        const metrics = analyzeLocalProseMetrics(combined);
        const hardReport = runOfficialHardChecks(combined);
        const criticalIssues = hardReport.issues.filter((i) => i.severity === 'critical');
        const warningIssues = hardReport.issues.filter((i) => i.severity === 'warning');
        const blockingCount = criticalIssues.length + metrics.redlineTotalCount;
        const risky =
          metrics.clicheTotalCount >= 3 ||
          warningIssues.length > 0 ||
          hardReport.infoCount > 0;

        if (blockingCount > 0) {
          appModal.confirm({
            title: '导出红绿灯：检测到高风险问题（前 3 章）',
            width: 580,
            content: (
              <div style={{ fontSize: 13, lineHeight: 1.7 }}>
                <div>
                  前 3 章体检未通过：<b style={{ color: 'var(--ds-error)' }}>阻断项 {blockingCount}</b>
                  {metrics.redlineTotalCount > 0 ? `（其中红线词 ${metrics.redlineTotalCount} 处）` : ''}。
                </div>
                <ul style={{ margin: '8px 0 0 0', paddingLeft: 18 }}>
                  {criticalIssues.slice(0, 5).map((issue, idx) => (
                    <li key={`${issue.code}-${issue.paragraph}-${idx}`} style={{ marginBottom: 4 }}>
                      <b>P{issue.paragraph} {issue.title}</b>：{issue.evidence}
                    </li>
                  ))}
                  {metrics.redlineHits.slice(0, 3).map((hit) => (
                    <li key={`redline-${hit.word}`} style={{ marginBottom: 4 }}>
                      <b>平台红线词</b>：{hit.word}×{hit.count}
                    </li>
                  ))}
                </ul>
                <div style={{ marginTop: 8, color: THEME.textSecondary, fontSize: 12 }}>
                  建议回到「文风润色体检 → 官方硬检测」逐条定位修改；带高风险内容导出可能导致平台拒稿或限流。
                </div>
              </div>
            ),
            okText: '返回修改（推荐）',
            cancelText: '仍要导出',
            onCancel: () => {
              appModal.confirm({
                title: '二次确认：仍要带风险导出？',
                content: `本次导出仍有 ${blockingCount} 项高风险问题未处理，确认继续吗？`,
                okText: '确认仍要导出',
                okButtonProps: { danger: true },
                cancelText: '我再改改',
                onOk: () => executeExport(),
              });
            },
          });
          return;
        }

        if (risky) {
          appModal.confirm({
            title: '导出前过签快检提醒（前 3 章）',
            content: (
              <div style={{ fontSize: 13, lineHeight: 1.7 }}>
                <div>
                  前 3 章本地体检：通顺度（非质量分） <b>{metrics.humanScore ?? '--'}</b> 分，命中 AI 套话{' '}
                  <b>{metrics.clicheTotalCount}</b> 处，硬检测提醒{' '}
                  <b>{warningIssues.length + hardReport.infoCount}</b> 项。
                </div>
                {metrics.clicheHits.length > 0 && (
                  <div style={{ marginTop: 6, color: THEME.textSecondary, fontSize: 12 }}>
                    高频套话：{metrics.clicheHits.slice(0, 5).map((h) => `${h.phrase}×${h.count}`).join('、')}
                  </div>
                )}
                {(warningIssues.length > 0 || hardReport.infoCount > 0) && (
                  <div style={{ marginTop: 6, color: THEME.textSecondary, fontSize: 12 }}>
                    硬检测提醒：{hardReport.issues
                      .filter((i) => i.severity !== 'critical')
                      .slice(0, 4)
                      .map((i) => `${i.title}(P${i.paragraph})`)
                      .join('、')}
                  </div>
                )}
                <div style={{ marginTop: 8 }}>建议先精修黄金三章再投稿，也可以忽略提醒直接导出。</div>
              </div>
            ),
            okText: '忽略并继续导出',
            cancelText: '返回精修',
            onOk: () => executeExport(),
          });
          return;
        }
      }
    }
    await executeExport();
  };

  /* ---- 下载单文件 / 打包 zip / 打开目录 ---- */
  const triggerBlobDownload = (url: string, fallbackName: string) =>
    fetchWithTimeout(url, { method: 'POST' }, EXPORT_TIMEOUT_MS)
      .then(async (res) => {
        if (!res.ok) {
          const body = await res.json().catch(() => null);
          throw new Error(body?.detail ?? `下载失败: ${res.status}`);
        }
        const blob = await res.blob();
        const objectUrl = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = objectUrl;
        a.download = fallbackName;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        URL.revokeObjectURL(objectUrl);
      });

  const handleDownloadRecord = async (record: ExportRecord) => {
    if (recordBusy) return;
    setRecordBusy(true);
    try {
      await triggerBlobDownload(`/api/reader/export/records/${record.id}/download`, record.filename);
    } catch (e) {
      appMessage.error(e instanceof Error ? e.message : '下载失败');
    } finally {
      setRecordBusy(false);
    }
  };

  const handleZipRecords = async (ids: number[], fallbackName: string) => {
    if (recordBusy) return;
    setRecordBusy(true);
    try {
      if (ids.length === 1) {
        await triggerBlobDownload(`/api/reader/export/records/${ids[0]}/download`, fallbackName);
        return;
      }
      const res = await fetchWithTimeout('/api/reader/export/records/zip', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ record_ids: ids }),
      }, EXPORT_TIMEOUT_MS);
      if (!res.ok) {
        const body = await res.json().catch(() => null);
        throw new Error(body?.detail ?? '打包失败');
      }
      const blob = await res.blob();
      const objectUrl = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = objectUrl;
      a.download = fallbackName;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(objectUrl);
    } catch (e) {
      appMessage.error(e instanceof Error ? e.message : '打包下载失败');
    } finally {
      setRecordBusy(false);
    }
  };

  const handleZipAll = () => {
    if (!readerNovelId || records.length === 0) {
      appMessage.warning('暂无导出记录');
      return;
    }
    handleZipRecords(records.map(r => r.id), `${novelTitle || '作品'}_导出归档.zip`);
  };

  const handleOpenDir = async () => {
    if (!readerNovelId) return;
    try {
      const res = await fetchWithTimeout(`/api/reader/novels/${readerNovelId}/export/open-dir`, { method: 'POST' });
      if (!res.ok) {
        const body = await res.json().catch(() => null);
        throw new Error(body?.detail ?? '打开目录失败');
      }
      const data = await res.json();
      if (data?.opened) {
        appMessage.success('已在本地打开导出目录');
      } else {
        appMessage.info(data?.message || '导出目录不存在');
      }
    } catch (e) {
      appMessage.error(e instanceof Error ? e.message : '打开导出目录失败');
    }
  };

  /* ---- 导出记录表格 ---- */
  const recordColumns = useMemo(() => [
    {
      title: '文件',
      dataIndex: 'filename',
      key: 'filename',
      ellipsis: true,
      render: (name: string, rec: ExportRecord) => (
        <Space size={6}>
          {rec.export_type === 'bible' ? <BookOutlined style={{ color: THEME.accent }} /> : <FileTextOutlined style={{ color: THEME.textSecondary }} />}
          <Tooltip title={rec.filepath}><Text style={{ color: THEME.textPrimary, fontSize: 12 }} ellipsis>{name}</Text></Tooltip>
        </Space>
      ),
    },
    {
      title: '类型',
      dataIndex: 'export_type',
      key: 'export_type',
      width: 72,
      render: (t: string) => <Tag color="processing" style={{ margin: 0, fontSize: 11 }}>{EXPORT_TYPE_LABEL[t] || t}</Tag>,
    },
    {
      title: '大小',
      dataIndex: 'size_bytes',
      key: 'size_bytes',
      width: 80,
      render: (b: number) => <Text style={{ color: THEME.textSecondary, fontSize: 12 }}>{formatSize(b)}</Text>,
    },
    {
      title: '时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 150,
      render: (t: string) => <Text style={{ color: THEME.textSecondary, fontSize: 12 }}>{t || '-'}</Text>,
    },
    {
      title: '操作',
      key: 'actions',
      width: 140,
      render: (_: unknown, rec: ExportRecord) => (
        <Space size={0}>
          <Tooltip title="下载文件">
            <Button type="text" size="small" icon={<DownloadOutlined />} onClick={() => handleDownloadRecord(rec)} />
          </Tooltip>
          <Tooltip title="打包 zip 下载">
            <Button type="text" size="small" icon={<FileZipOutlined />} onClick={() => handleZipRecords([rec.id], `${rec.filename}.zip`)} />
          </Tooltip>
        </Space>
      ),
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
  ], [THEME, records]);

  /* ---- 设定集模块分组勾选 ---- */
  const toggleModule = (id: string) => {
    setBibleModules(prev => (prev.includes(id) ? prev.filter(m => m !== id) : [...prev, id]));
  };
  const allModuleIds = useMemo(() => BIBLE_MODULE_GROUPS.flatMap(g => g.modules.map(m => m.id)), []);
  const isAllModulesSelected = useMemo(
    () => allModuleIds.length > 0 && allModuleIds.every(id => bibleModules.includes(id)),
    [allModuleIds, bibleModules]
  );
  const toggleSelectAllModules = () => {
    if (isAllModulesSelected) {
      setBibleModules([]);
    } else {
      setBibleModules(allModuleIds);
    }
  };
  const selectAllModules = () => setBibleModules(allModuleIds);

  const darkBorder = 'var(--ds-border)';
  const darkCardBg = 'var(--ds-bg-layout)';

  return (
    <Modal
      open={open}
      onCancel={exporting ? undefined : onClose}
      closable={!exporting}
      maskClosable={!exporting}
      keyboard={!exporting}
      footer={null}
      width="min(760px, 92vw)"
      title={
        <Space size={8}>
          <DownloadOutlined style={{ color: THEME.accent }} />
          <span>导出《{novelTitle || '当前作品'}》</span>
        </Space>
      }
      destroyOnClose={false}
    >
      {/* 顶部作品信息条：书名 + 已分析 N/M 章 + 实体/关系统计 */}
      <div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'space-between', alignItems: 'center', gap: 16, padding: '10px 14px', borderRadius: 8, background: darkCardBg, border: `1px solid ${darkBorder}`, marginBottom: 14 }}>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 16, alignItems: 'center' }}>
          <div>
            <div style={{ fontSize: 11, color: THEME.textTertiary }}>作品</div>
            <div style={{ fontSize: 13, color: THEME.textPrimary, fontWeight: 500, maxWidth: 180, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{novelTitle || '-'}</div>
          </div>
          <div>
            <div style={{ fontSize: 11, color: THEME.textTertiary }}>已分析章节</div>
            <div style={{ fontSize: 13, color: THEME.textPrimary }}>{stats ? `${stats.analyzed} / ${stats.active} 章` : '加载中…'}</div>
          </div>
          <div>
            <div style={{ fontSize: 11, color: THEME.textTertiary }}>人物</div>
            <div style={{ fontSize: 13, color: THEME.textPrimary }}>{stats ? `${stats.persons} 个` : '-'}</div>
          </div>
          <div>
            <div style={{ fontSize: 11, color: THEME.textTertiary }}>关系</div>
            <div style={{ fontSize: 13, color: THEME.textPrimary }}>{stats ? `${stats.relations} 条` : '-'}</div>
          </div>
        </div>
      </div>

      <Tabs
        defaultActiveKey="export"
        items={[
          {
            key: 'export',
            label: '导出内容',
            children: (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                {/* ① 导出内容：卡片式单选 */}
                {/* 铁律严查B：单选点进卡内左上，不再悬在卡外 */}
                <style>{`.export-kind-radio .ant-radio{position:absolute;top:14px;left:12px;z-index:1}.export-kind-radio>span:last-child{padding-inline-start:0;display:block;width:100%}`}</style>
                <Radio.Group value={kind} onChange={e => setKind(e.target.value)} style={{ display: 'block' }}>
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(150px, 100%), 1fr))', gap: 10 }}>
                    {EXPORT_KINDS.map(k => (
                      <Radio value={k.key} key={k.key} className="export-kind-radio" style={{ width: '100%', minWidth: 0, position: 'relative', display: 'block' }}>
                        <div
                          style={{
                            minWidth: 0,
                            overflowWrap: 'anywhere',
                            padding: '12px 12px 12px 36px',
                            borderRadius: 8,
                            border: `1px solid ${kind === k.key ? THEME.accent : darkBorder}`,
                            background: kind === k.key ? (isDark ? 'var(--ds-brand-100)' : 'var(--ds-brand-50)') : darkCardBg,
                            cursor: 'pointer',
                            minHeight: 120,
                          }}
                        >
                          <div style={{ fontSize: 18, color: kind === k.key ? THEME.accent : THEME.textSecondary, marginBottom: 6 }}>{k.icon}</div>
                          <div style={{ fontSize: 13, color: THEME.textPrimary, fontWeight: 500, marginBottom: 4 }}>{k.title}</div>
                          <div style={{ fontSize: 11, color: THEME.textSecondary, lineHeight: 1.5 }}>{k.desc}</div>
                        </div>
                      </Radio>
                    ))}
                  </div>
                </Radio.Group>

                {/* ② 配置区（随内容联动） */}
                {kind === 'manuscript' && (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                    {/* 排版格式 */}
                    <div>
                      <div style={{ fontSize: 12, color: THEME.textSecondary, marginBottom: 8 }}>排版格式</div>
                      <Radio.Group
                        value={manuscriptFormat}
                        onChange={e => setManuscriptFormat(e.target.value)}
                        style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 10, width: '100%' }}
                      >
                        <Radio.Button value="docx" style={{ height: 'auto', padding: '8px 12px', textAlign: 'center' }}>
                          <div style={{ fontWeight: 500 }}>Word 文档 (.docx)</div>
                          <div style={{ fontSize: 11, color: THEME.textTertiary, marginTop: 2 }}>出版级宋体 + 首行缩进 + 分卷分页</div>
                        </Radio.Button>
                        <Radio.Button value="txt" style={{ height: 'auto', padding: '8px 12px', textAlign: 'center' }}>
                          <div style={{ fontWeight: 500 }}>纯文本 (.txt)</div>
                          <div style={{ fontSize: 11, color: THEME.textTertiary, marginTop: 2 }}>支持主流网文平台投稿专用格式</div>
                        </Radio.Button>
                        <Radio.Button value="epub" style={{ height: 'auto', padding: '8px 12px', textAlign: 'center' }}>
                          <div style={{ fontWeight: 500 }}>电子书 (.epub)</div>
                          <div style={{ fontSize: 11, color: THEME.textTertiary, marginTop: 2 }}>标准出版电子书，支持各类阅读器</div>
                        </Radio.Button>
                        <Radio.Button value="md" style={{ height: 'auto', padding: '8px 12px', textAlign: 'center' }}>
                          <div style={{ fontWeight: 500 }}>Markdown (.md)</div>
                          <div style={{ fontSize: 11, color: THEME.textTertiary, marginTop: 2 }}>供知识库 / 静态博客与个人笔记</div>
                        </Radio.Button>
                      </Radio.Group>
                    </div>

                    {/* 投稿平台专属规范（当选中 TXT 时提供平台特异性排版） */}
                    {manuscriptFormat === 'txt' && (
                      <div style={{ padding: '10px 14px', borderRadius: 8, border: `1px solid ${darkBorder}`, background: darkCardBg }}>
                        <div style={{ fontSize: 12, color: THEME.textSecondary, marginBottom: 6 }}>投稿平台格式规范</div>
                        <Radio.Group
                          value={submissionPlatform}
                          onChange={e => setSubmissionPlatform(e.target.value)}
                          style={{ display: 'flex', gap: 12 }}
                        >
                          <Radio value="">标准规范（通用）</Radio>
                          <Radio value="fanqie">番茄小说（直接标题+2空行）</Radio>
                          <Radio value="qidian">起点中文网（3空行分隔）</Radio>
                          <Radio value="qimao">七猫小说（3空行分隔）</Radio>
                        </Radio.Group>
                      </div>
                    )}

                    {/* 版心排版预设（当选中 Word 或 EPUB 时提供出版级版心控制） */}
                    {(manuscriptFormat === 'docx' || manuscriptFormat === 'epub') && (
                      <div style={{ padding: '10px 14px', borderRadius: 8, border: `1px solid ${darkBorder}`, background: darkCardBg }}>
                        <div style={{ fontSize: 12, color: THEME.textSecondary, marginBottom: 6 }}>版心排版预设（出版级度量）</div>
                        <Radio.Group
                          value={typesettingPreset}
                          onChange={e => setTypesettingPreset(e.target.value)}
                          style={{ display: 'flex', gap: 12 }}
                        >
                          <Radio value="classic">经典文学（宋体宽松·标准出版行距）</Radio>
                          <Radio value="modern">现代小说（黑体平衡·屏幕阅读优选）</Radio>
                          <Radio value="compact">网文精排（紧凑呼吸感·高密度长篇）</Radio>
                        </Radio.Group>
                      </div>
                    )}

                    {/* 出版审校流水线模式（阶段 P.2 双轨分流） */}
                    <div style={{ padding: '10px 14px', borderRadius: 8, border: `1px solid ${darkBorder}`, background: darkCardBg }}>
                      <div style={{ fontSize: 12, color: THEME.textSecondary, marginBottom: 6 }}>出版审校双轨模式</div>
                      <Radio.Group
                        value={editorialMode}
                        onChange={e => setEditorialMode(e.target.value)}
                        style={{ display: 'flex', gap: 16 }}
                      >
                        <Radio value="clean">
                          <span style={{ fontWeight: 500 }}>纯净终审稿</span>
                          <span style={{ fontSize: 11, color: THEME.textTertiary, marginLeft: 4 }}>（推荐：彻底剥离全部审校批注与内部记号）</span>
                        </Radio>
                        <Radio value="annotated">
                          <span style={{ fontWeight: 500 }}>审校双轨稿</span>
                          <span style={{ fontSize: 11, color: THEME.textTertiary, marginLeft: 4 }}>（保留责任编辑批注意见与修订侧注，适合团队审校）</span>
                        </Radio>
                      </Radio.Group>
                    </div>

                    {/* 排版控制 */}
                    <div style={{ padding: '12px 14px', borderRadius: 8, border: `1px solid ${darkBorder}`, background: darkCardBg }}>
                      <div style={{ fontSize: 12, color: THEME.textSecondary, marginBottom: 8 }}>排版与输出选项</div>
                      <Space orientation="vertical" size={8} style={{ width: '100%' }}>
                        <Checkbox checked={manuscriptToc} onChange={e => setManuscriptToc(e.target.checked)}>
                          生成全书章节目录（含各章字数统计）
                        </Checkbox>
                        <Checkbox checked={manuscriptSynopsis} onChange={e => setManuscriptSynopsis(e.target.checked)}>
                          包含书名、作者与作品简介元数据导言
                        </Checkbox>
                        {manuscriptFormat === 'docx' && (
                          <Checkbox checked={manuscriptPageBreak} onChange={e => setManuscriptPageBreak(e.target.checked)}>
                            章节之间插入硬分页符（适合印刷/正式投递）
                          </Checkbox>
                        )}
                        <Text style={{ fontSize: 11, color: THEME.textTertiary, display: 'block', marginTop: 4 }}>
                          默认已规范段首全角两字缩进与标准出版行距，符合各大中文平台与出版社审阅要求。
                        </Text>
                      </Space>
                    </div>
                  </div>
                )}

                {kind === 'submission_zip' && (
                  <div style={{ padding: '16px', borderRadius: 8, border: `1px solid ${darkBorder}`, background: darkCardBg }}>
                    <div style={{ fontSize: 13, fontWeight: 500, color: THEME.textPrimary, marginBottom: 8 }}>
                      通用投稿包 ZIP（番茄口径正文 + 900×1200 封面）
                    </div>
                    <div style={{ fontSize: 12, color: THEME.textSecondary, marginBottom: 6 }}>这是通用投稿包，不是 7 平台导出；各平台尺寸与体积上限请走封面/导出功能按平台生成。</div>
                    <div style={{ fontSize: 12, color: THEME.textSecondary, lineHeight: 1.8 }}>
                      • <code>01_书名与简介.txt</code>：作品书名、题材与简介文案。<br />
                      • <code>02_全书正文_分卷排版.txt</code>：番茄/平台规范首行缩进纯文本。<br />
                      • <code>03_全书正文.docx</code>：标准排版 Word 文档。<br />
                      • <code>04_封面_900x1200.jpg</code>：自动按 3:4 比例居中裁剪缩放至 900×1200（未设封面时自动生成规范底图）。<br />
                      • <code>05_投稿前自查.txt</code>：套话密度/句长/解释段/红线/衔接/名字机械查 + 结尾收透与结构自查人工清单。
                    </div>
                    <Button size="small" loading={prechecking} onClick={runPrecheck} style={{ marginTop: 10 }}>
                      投稿前自查（先查再投）
                    </Button>
                    {precheck && (
                      <div style={{ fontSize: 12, color: THEME.textSecondary, lineHeight: 1.8, marginTop: 8 }}>
                        不过 {precheck.summary?.fail ?? 0} · 警告 {precheck.summary?.warning ?? 0} · 过 {precheck.summary?.pass ?? 0} · 待人工确认 {precheck.summary?.manual_required ?? 0}
                        {(precheck.checks || []).filter((c: any) => c.status === 'fail' || c.status === 'warning').map((c: any) => (
                          <div key={c.check}>⚠ {c.check}：{c.status}{c.fix ? `，${c.fix}` : ''}</div>
                        ))}
                        <div>结尾收透（主线/反派/配角归宿）与结构三换一打散为人工清单，未确认不算过；{precheck.cross_review?.note}</div>
                      </div>
                    )}
                  </div>
                )}

                {kind === 'book_pack' && (
                  <div style={{ padding: '16px', borderRadius: 8, border: `1px solid ${darkBorder}`, background: darkCardBg }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                      <div style={{ fontSize: 13, fontWeight: 500, color: THEME.textPrimary }}>
                        {bookPackMode === 'short' ? '短故事投稿包（书名 + 首屏导语 + 标签）' : '一键建书包（5 个书名 + 3 版首屏简介 + 标签）'}
                      </div>
                      <Radio.Group
                        size="small"
                        optionType="button"
                        value={bookPackMode}
                        onChange={(e) => setBookPackMode(e.target.value)}
                        options={[
                          { label: '长篇建书包', value: 'long' },
                          { label: '短故事投稿包', value: 'short' },
                        ]}
                      />
                    </div>
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, alignItems: 'center', marginBottom: 8, fontSize: 12, color: THEME.textSecondary }}>
                      <span>
                        带入正文节选{' '}
                        <Switch
                          size="small"
                          checked={bookPackIncludeExcerpt}
                          onChange={(v) => { setBookPackIncludeExcerpt(v); if (v && bookPackExcerptPreview === null) void loadBookPackExcerptPreview(); }}
                        />{' '}
                        {bookPackIncludeExcerpt ? '将带入前 3 章、每章前 600 字进模型' : '默认关：正文不进模型，只用书名/简介/题材生成'}
                      </span>
                      <Select size="small" value={bookPackPlatform} onChange={setBookPackPlatform} style={{ width: 110 }}
                        options={[
                          { label: '平台未定', value: 'unknown' }, { label: '起点', value: 'qidian' },
                          { label: '番茄', value: 'fanqie' }, { label: '七猫', value: 'qimao' },
                          { label: '晋江', value: 'jjwxc' }, { label: '飞卢', value: 'feilu' },
                        ]} />
                      <Select size="small" value={bookPackAuthorStage} onChange={setBookPackAuthorStage} style={{ width: 110 }}
                        options={[
                          { label: '新人', value: 'new' }, { label: '已签约', value: 'signed' },
                          { label: '老作者', value: 'veteran' }, { label: '阶段未定', value: 'unknown' },
                        ]} />
                      <Button size="small" type="link" onClick={() => void loadBookPackExcerptPreview()}>预览将带入的节选</Button>
                    </div>
                    {bookPackError && (
                      <div role="alert" style={{ fontSize: 12, color: 'var(--ds-error, #cf1322)', border: `1px solid ${darkBorder}`, borderRadius: 6, padding: '6px 8px', marginBottom: 8 }}>
                        {bookPackError}
                      </div>
                    )}
                    {bookPackExcerptPreview !== null && (
                      <div style={{ maxHeight: 140, overflow: 'auto', whiteSpace: 'pre-wrap', fontSize: 11, color: THEME.textSecondary, border: `1px solid ${darkBorder}`, borderRadius: 6, padding: '6px 8px', marginBottom: 8 }}>
                        {bookPackExcerptPreview || '（前 3 章暂无正文）'}
                      </div>
                    )}
                    {!bookPackResult ? (
                      <div style={{ fontSize: 12, color: THEME.textSecondary }}>
                        点击右下角「开始导出」按钮，按网文认知合同生成 5 个书名（五种取法 + 100 分评分）、3 版简介（逐版检查）与推荐标签。
                      </div>
                    ) : (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                        <div>
                          <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>备选书名（点击复制）</div>
                          <Space wrap size={6}>
                            {bookPackResult.titles.map((t, idx) => (
                              <Tag
                                key={idx}
                                style={{ cursor: 'pointer', marginInlineEnd: 0 }}
                                onClick={async () => {
                                  if (await writeClipboardText(t)) appMessage.success(`已复制书名：${t}`);
                                  else appMessage.error('复制失败，请手动选中书名复制');
                                }}
                              >
                                {t}
                              </Tag>
                            ))}
                          </Space>
                        </div>
                        <div>
                          <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>首屏简介（点击复制）</div>
                          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                            {bookPackResult.synopses.map((s, idx) => (
                              <div
                                key={idx}
                                onClick={async () => {
                                  if (await writeClipboardText(s)) appMessage.success(`已复制简介版本 ${idx + 1}`);
                                  else appMessage.error('复制失败，请手动选中简介复制');
                                }}
                                style={{
                                  padding: '8px 10px',
                                  borderRadius: 6,
                                  border: `1px solid ${darkBorder}`,
                                  fontSize: 12,
                                  color: THEME.textPrimary,
                                  cursor: 'pointer',
                                  lineHeight: 1.6,
                                }}
                              >
                                <Text type="secondary" style={{ fontSize: 11, marginRight: 6 }}>版{idx + 1}</Text>
                                {s}
                              </div>
                            ))}
                          </div>
                        </div>
                        {(bookPackResult.missing_evidence ?? []).map((m, i) => (
                          <div key={i} style={{ fontSize: 11, color: THEME.textSecondary }}>{m}</div>
                        ))}
                        {bookPackResult.source === 'fallback' && (
                          <div style={{ fontSize: 11, color: THEME.textSecondary }}>
                            规则版保底结果（source=fallback），非模型生成。
                            {bookPackResult.generation_error ? ` ${bookPackResult.generation_error}` : ''}
                          </div>
                        )}
                        {(bookPackResult.title_scores ?? []).length > 0 && (
                          <div style={{ fontSize: 11, color: THEME.textSecondary, lineHeight: 1.7 }}>
                            {bookPackResult.title_scores!.map((sc, i) => (
                              <div key={i}>{sc.type}《{sc.title}》{sc.total}/100{sc.expected_effect ? ` · ${sc.expected_effect}` : ''}{sc.deduction_reason ? ` · 扣分：${sc.deduction_reason}` : ''}</div>
                            ))}
                          </div>
                        )}
                        {(bookPackResult.synopsis_checks ?? []).map((ck) => (
                          <div key={ck.synopsis_index} style={{ fontSize: 11, color: THEME.textSecondary, lineHeight: 1.7 }}>
                            版{ck.synopsis_index + 1}检查（与开篇统一：{ck.opening_consistency ?? '未检'}）
                            {(ck.issues ?? []).map((it, i) => (
                              <div key={i}>[{it.level}] {it.rule}：{it.evidence} 改法：{it.fix}</div>
                            ))}
                          </div>
                        ))}
                        <div>
                          <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>推荐标签</div>
                          <Space wrap size={6}>
                            {bookPackResult.tags.map((tg, idx) => (
                              <Tag key={idx} color="blue" style={{ marginInlineEnd: 0 }}>{tg}</Tag>
                            ))}
                          </Space>
                        </div>
                        <BookPackChecks
                          packagingChecks={bookPackResult.packaging_checks}
                          coverChecklist={bookPackResult.cover_checklist}
                          verification={bookPackResult.verification_milestone}
                          theme={THEME}
                          border={darkBorder}
                        />
                      </div>
                    )}
                  </div>
                )}

                {kind === 'archive' && (
                  <div style={{ padding: '16px', borderRadius: 8, border: `1px solid ${darkBorder}`, background: darkCardBg }}>
                    <div style={{ fontSize: 13, fontWeight: 500, color: THEME.textPrimary, marginBottom: 8 }}>
                      全维度离线容灾热快照 (.lzhbook)
                    </div>
                    <div style={{ fontSize: 12, color: THEME.textSecondary, lineHeight: 1.8 }}>
                      • <b>一致性热快照</b>：无中断完整导出当前作品的章节、大纲、人物、关系网络、伏笔与因果链。<br />
                      • <b>离线双重保障</b>：打包内含结构化 <code>data.json</code> 与记事本可直接阅读的 <code>chapters/</code> 纯文本分章文件。<br />
                      • <b>SHA256 散列自检</b>：自动生成全文件校验和清单 <code>checksum.sha256</code>，杜绝损坏快照并提供自愈降级恢复。
                    </div>
                  </div>
                )}

                {kind === 'bible' && (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                    {/* 模板 */}
                    <div>
                      <div style={{ fontSize: 12, color: THEME.textSecondary, marginBottom: 8 }}>模板</div>
                      <Radio.Group
                        value={bibleTemplate}
                        onChange={e => {
                          const val = e.target.value;
                          setBibleTemplate(val);
                          if (val === 'production') {
                            selectAllModules();
                          }
                        }}
                        style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 10, width: '100%' }}
                      >
                        {BIBLE_TEMPLATES.map(t => (
                          <Radio value={t.id} key={t.id} style={{ width: '100%' }}>
                            <div style={{ padding: '8px 10px', borderRadius: 8, border: `1px solid ${bibleTemplate === t.id ? THEME.accent : darkBorder}`, height: '100%' }}>
                              <div style={{ fontSize: 13, color: THEME.textPrimary, fontWeight: 500 }}>{t.name}</div>
                              <div style={{ fontSize: 11, color: THEME.textSecondary, marginTop: 4 }}>{t.desc}</div>
                            </div>
                          </Radio>
                        ))}
                      </Radio.Group>
                    </div>

                    {/* 格式 */}
                    <div>
                      <div style={{ fontSize: 12, color: THEME.textSecondary, marginBottom: 8 }}>格式</div>
                      <Radio.Group value={bibleFormat} onChange={e => setBibleFormat(e.target.value)} style={{ display: 'flex', gap: 8 }}>
                        {BIBLE_FORMATS.map(f => (
                          <Radio.Button value={f.id} key={f.id}>{f.label} <span style={{ fontSize: 10, opacity: 0.7 }}>{f.ext}</span></Radio.Button>
                        ))}
                      </Radio.Group>
                    </div>

                    {/* 模块（按分组） */}
                    <div>
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 }}>
                        <span style={{ fontSize: 12, color: THEME.textSecondary }}>模块</span>
                        <Button type="link" size="small" style={{ padding: 0, fontSize: 11 }} onClick={toggleSelectAllModules}>
                          {isAllModulesSelected ? '取消全选' : '全选'}
                        </Button>
                      </div>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                        {BIBLE_MODULE_GROUPS.map(g => (
                          <div key={g.group} style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                            <Tag color="default" style={{ width: 52, textAlign: 'center', margin: 0, fontSize: 11, flexShrink: 0 }}>{g.group}</Tag>
                            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                              {g.modules.map(m => (
                                <Checkbox key={m.id} checked={bibleModules.includes(m.id)} onChange={() => toggleModule(m.id)} style={{ fontSize: 12 }}>
                                  {m.label}
                                </Checkbox>
                              ))}
                            </div>
                          </div>
                        ))}
                      </div>
                      <div style={{ marginTop: 8 }}>
                        <Checkbox checked={exportAll} onChange={e => setExportAll(e.target.checked)} style={{ fontSize: 12 }}>
                          导出全部实体与关系
                        </Checkbox>
                        <span style={{ fontSize: 11, color: THEME.textTertiary, marginLeft: 6 }}>（默认仅核心 Top-50；长篇全量导出较慢）</span>
                      </div>
                    </div>

                    {/* 章节范围 */}
                    <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                      <span style={{ fontSize: 12, color: THEME.textSecondary }}>章节范围</span>
                      <InputNumber
                        size="small"
                        min={1}
                        max={totalChapters || undefined}
                        placeholder="起始"
                        value={chapterStart}
                        onChange={v => setChapterStart(v)}
                        style={{ width: 80 }}
                      />
                      <span style={{ color: THEME.textTertiary }}>~</span>
                      <InputNumber
                        size="small"
                        min={1}
                        max={totalChapters || undefined}
                        placeholder="结束"
                        value={chapterEnd}
                        onChange={v => setChapterEnd(v)}
                        style={{ width: 80 }}
                      />
                      <span style={{ fontSize: 11, color: THEME.textTertiary }}>共 {totalChapters || '-'} 章（留空导出全部）</span>
                    </div>
                  </div>
                )}
                {/* 导出按钮 */}
                <div style={{ alignSelf: 'flex-end', display: 'flex', gap: 8 }}>
                  {exporting && (
                    <Button danger onClick={() => exportAbortRef.current?.abort()}>取消导出</Button>
                  )}
                  <Button
                    type="primary"
                    icon={exporting ? <ReloadOutlined spin /> : <DownloadOutlined />}
                    onClick={handleExport}
                    loading={exporting}
                    disabled={exporting || (kind === 'bible' && bibleModules.length === 0)}
                    style={{ minWidth: 160 }}
                  >
                    {exporting ? `导出中… ${exportElapsed} 秒` : '导出到本地目录'}
                  </Button>
                </div>
              </div>
            ),
          },
          {
            key: 'records',
            label: `导出记录（${records.length}）`,
            children: (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                <Table<ExportRecord>
                  rowKey="id"
                  size="small"
                  loading={recordsLoading}
                  dataSource={records}
                  columns={recordColumns}
                  locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无导出记录，先在上方完成一次导出" /> }}
                  pagination={{ pageSize: 8, showSizeChanger: false }}
                />
              </div>
            ),
          },
        ]}
      />

      {/* ③ 导出位置（路径管理） */}
      <div style={{ marginTop: 14, padding: '12px 14px', borderRadius: 8, border: `1px solid ${darkBorder}`, background: darkCardBg }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
          <FolderOutlined style={{ color: THEME.accent }} />
          <span style={{ fontSize: 12, color: THEME.textSecondary }}>导出位置（根目录）</span>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <Input
            size="small"
            value={rootDraft}
            onChange={e => setRootDraft(e.target.value)}
            placeholder="导出根目录，如 D:\novel-exports（每本书导出到其下的书名子目录）"
            style={{ flex: 1 }}
          />
          <Button size="small" onClick={handleSaveRoot} icon={<CheckCircleOutlined />}>保存位置</Button>
          <Button size="small" onClick={handleOpenDir} icon={<FolderOpenOutlined />}>打开目录</Button>
        </div>
        {exportRoot && (
          <div style={{ marginTop: 6, fontSize: 11, color: THEME.textTertiary, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {exportRootIsDefault
              ? '当前：程序数据目录下的 exports 文件夹（每本书一个子目录）；想换位置在上方填你的文件夹路径保存'
              : `当前：${exportRoot}`}
          </div>
        )}
        {/* 本次/最近导出文件快捷操作 */}
        {records.length > 0 && (
          <div style={{ marginTop: 10, paddingTop: 10, borderTop: `1px solid ${darkBorder}`, display: 'flex', alignItems: 'center', gap: 8 }}>
            <span style={{ fontSize: 11, color: THEME.textTertiary, flexShrink: 0 }}>最近导出：</span>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', flex: 1, minWidth: 0 }}>
              {records.slice(0, 3).map(r => (
                <Tag
                  key={r.id}
                  style={{ margin: 0, fontSize: 11, maxWidth: 180, overflow: 'hidden', textOverflow: 'ellipsis', cursor: 'pointer' }}
                  onClick={() => handleDownloadRecord(r)}
                >
                  {r.filename}
                </Tag>
              ))}
            </div>
            <Tooltip title="全部导出记录打包 zip 下载">
              <Button size="small" icon={<FileZipOutlined />} onClick={handleZipAll}>全部打包</Button>
            </Tooltip>
          </div>
        )}
      </div>
    </Modal>
  );
}
