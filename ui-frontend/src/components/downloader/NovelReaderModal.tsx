import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  Modal,
  Button,
  Space,
  Typography,
  Spin,
  Tag,
  Segmented,
  Tooltip,
  App,
} from 'antd';
import {
  LeftOutlined,
  RightOutlined,
  UnorderedListOutlined,
  FontSizeOutlined,
  CloseOutlined,
  MessageOutlined,
  FullscreenOutlined,
  FullscreenExitOutlined,
  CopyOutlined,
} from '@ant-design/icons';
import {
  getNovelChapters,
  getChapterContent,
  getChapterCommentsSummary,
  getNovelDetailExtended,
} from '../../api/downloader';
import { ParagraphCommentDrawer } from './ParagraphCommentDrawer';
import { DS_Z } from '../../design-system/tokens/layers';
import { useNavigate } from 'react-router-dom';
import { useEditorTabsStore } from '@/stores/useEditorTabsStore';
import { buildYanyanSourceUrl, shouldOpenInSystemBrowser } from '@/utils/openBookReadTab';
import { openExternalUrl } from '@/config/appMeta';
import { openPlatformAuth } from '@/components/platform/PlatformAuthModal';
import { zhErr } from '../../api/client';
import { Alert } from 'antd';
import { useSettingsStore } from '@/stores/useSettingsStore';
import {
  readingThemeColors,
  resolveReadingTheme,
  useReadingPrefs,
  type ReadingThemeMode,
} from '@/views/reader/readingPrefs';

const { Title, Text, Paragraph } = Typography;

interface NovelReaderModalProps {
  open: boolean;
  novelId: string;
  bookTitle: string;
  initialChapterNumber?: number;
  onClose: () => void;
  /** 为 true 时直接作为独立标签页整页渲染，不套 Modal 遮罩 */
  embedded?: boolean;
}

function formatDuration(sec: number): string {
  if (sec <= 0) return '0 秒';
  if (sec < 60) return `${sec} 秒`;
  if (sec < 3600) return `${Math.floor(sec / 60)} 分 ${sec % 60} 秒`;
  return `${Math.floor(sec / 3600)} 小时 ${Math.floor((sec % 3600) / 60)} 分`;
}

interface SerialStatusBadge {
  label: '已完结' | '断更' | '连载中';
  color: string;
  tip: string;
}

function formatChapterDate(rawTs?: number): string {
  const ts = typeof rawTs === 'number' && Number.isFinite(rawTs) && rawTs > 0 ? rawTs : 0;
  if (!ts) return '';
  const tsMs = ts > 1e12 ? ts : ts * 1000;
  const d = new Date(tsMs);
  if (Number.isNaN(d.getTime())) return '';
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

/** 根据作品状态文案与最新章节更新时间戳判定：已完结 / 断更（>30天未更）/ 连载中 */
function resolveSerialStatus(statusRaw?: string, lastChapterTime?: number): SerialStatusBadge {
  const text = String(statusRaw || '').trim();
  const ts = typeof lastChapterTime === 'number' && lastChapterTime > 0 ? lastChapterTime : 0;
  const tsMs = ts > 1e12 ? ts : ts * 1000;
  const daysSince = tsMs > 0 ? Math.floor((Date.now() - tsMs) / 86_400_000) : null;
  const dateStr = formatChapterDate(ts);

  if (/完结|完本|已完|全本/.test(text)) {
    return {
      label: '已完结',
      color: 'success',
      tip: dateStr ? `作品已完结（末章更新：${dateStr}）` : '作品已完结',
    };
  }
  if (/断更|停更|太监/.test(text) || (daysSince !== null && daysSince >= 30)) {
    return {
      label: '断更',
      color: 'error',
      tip:
        daysSince !== null
          ? `最近更新于 ${dateStr}（已停更 ${daysSince} 天）`
          : '作品当前处于断更状态',
    };
  }
  return {
    label: '连载中',
    color: 'processing',
    tip: dateStr ? `连载更新中（最近更新：${dateStr}）` : '连载更新中',
  };
}

interface CachedChapterData {
  title: string;
  itemId: string;
  paragraphs: Array<{ index: number; text: string }>;
  authorSay: string;
  expectedWordCount?: number;
  contentChars?: number;
  isTruncated?: boolean | null;
  integrityNotice?: string;
  source?: string;
  previewKind?: string;
  accessState?: string;
  sourceUrl?: string;
}

const CHAPTER_CACHE_MAX = 30;
const chapterCacheMap = new Map<string, CachedChapterData>();
const inflightChapterMap = new Map<string, Promise<CachedChapterData>>();
const commentCacheMap = new Map<string, Record<number, number>>();

function chapterCacheKey(novelId: string, chapNum: number): string {
  return `${novelId}:${chapNum}`;
}

function getCachedChapter(novelId: string, chapNum: number): CachedChapterData | undefined {
  const key = chapterCacheKey(novelId, chapNum);
  const hit = chapterCacheMap.get(key);
  if (hit) {
    // LRU 刷新热度
    chapterCacheMap.delete(key);
    chapterCacheMap.set(key, hit);
  }
  return hit;
}

function putCachedChapter(novelId: string, chapNum: number, data: CachedChapterData): void {
  const key = chapterCacheKey(novelId, chapNum);
  if (chapterCacheMap.has(key)) chapterCacheMap.delete(key);
  chapterCacheMap.set(key, data);
  if (chapterCacheMap.size > CHAPTER_CACHE_MAX) {
    const oldest = chapterCacheMap.keys().next().value;
    if (oldest !== undefined) chapterCacheMap.delete(oldest);
  }
}

function fetchChapterDeduplicated(
  novelId: string,
  chapNum: number,
  forceRefresh = false,
  _silent = false,
): Promise<CachedChapterData> {
  const key = chapterCacheKey(novelId, chapNum);
  if (!forceRefresh) {
    const cached = getCachedChapter(novelId, chapNum);
    if (cached) return Promise.resolve(cached);
    const inflight = inflightChapterMap.get(key);
    if (inflight) return inflight;
  }
  const req = getChapterContent(novelId, chapNum, { silent: true })
    .then((res: any) => {
      const data = res?.data ?? res;
      const fetchedTitle = data?.title || `第 ${chapNum} 章`;
      const fetchedItemId = String(data?.item_id || '');
      let paras: Array<{ index: number; text: string }>;
      if (Array.isArray(data?.paragraphs) && data.paragraphs.length > 0) {
        paras = data.paragraphs.map((p: any, idx: number) => ({
          index: typeof p?.index === 'number' ? p.index : idx,
          text: String(p?.text || ''),
        }));
      } else {
        const rawContent = data?.content || '';
        const lines = rawContent.split(/\n+/).map((l: string) => l.trim()).filter(Boolean);
        paras = lines.map((text: string, idx: number) => ({ index: idx, text }));
      }
      const normalized: CachedChapterData = {
        title: fetchedTitle,
        itemId: fetchedItemId,
        paragraphs: paras,
        authorSay: data?.author_say || '',
        expectedWordCount: Number(data?.expected_word_count || 0) || undefined,
        contentChars: Number(data?.content_chars || 0) || undefined,
        isTruncated: typeof data?.is_truncated === 'boolean' ? data.is_truncated : null,
        integrityNotice: String(data?.integrity_notice || ''),
        source: String(data?.source || ''),
        previewKind: String(data?.preview_kind || ''),
        accessState: String(data?.access_state || ''),
        sourceUrl: String(data?.source_url || ''),
      };
      putCachedChapter(novelId, chapNum, normalized);
      return normalized;
    })
    .finally(() => {
      inflightChapterMap.delete(key);
    });
  inflightChapterMap.set(key, req);
  return req;
}

export const NovelReaderModal: React.FC<NovelReaderModalProps> = ({
  open,
  novelId,
  bookTitle,
  initialChapterNumber = 1,
  onClose,
  embedded = false,
}) => {
  const { message } = App.useApp();
  const navigate = useNavigate();
  const [currentChapterNum, setCurrentChapterNum] = useState(initialChapterNumber);
  const [chapterTitle, setChapterTitle] = useState('');
  const [paragraphs, setParagraphs] = useState<Array<{ index: number; text: string }>>([]);
  const [authorSay, setAuthorSay] = useState('');
  const [chapterIntegrity, setChapterIntegrity] = useState<{
    expected?: number;
    actual?: number;
    truncated?: boolean | null;
    notice?: string;
    previewKind?: string;
    accessState?: string;
    sourceUrl?: string;
  }>({});
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [bookDetailMeta, setBookDetailMeta] = useState<{
    status?: string;
    lastChapterTime?: number;
    sourceUrl?: string;
    platformLabel?: string;
  } | null>(null);

  // 阅读时长实时心跳
  const [totalSeconds, setTotalSeconds] = useState<number>(0);
  const totalSecondsRef = useRef<number>(0);
  totalSecondsRef.current = totalSeconds;

  // 全屏状态
  const [isFullscreen, setIsFullscreen] = useState(false);

  // 左侧内嵌目录栏（默认常驻展开，不单独弹 Drawer）
  const [catalogOpen, setCatalogOpen] = useState(true);
  const [allChapters, setAllChapters] = useState<any[]>([]);
  const activeChapterItemRef = useRef<HTMLDivElement | null>(null);

  // 段评相关
  const [currentItemId, setCurrentItemId] = useState<string>('');
  const [commentCounts, setCommentCounts] = useState<Record<number, number>>({});
  const [activeParaIndex, setActiveParaIndex] = useState<number | null>(null);
  const [activeParaText, setActiveParaText] = useState('');
  const [commentDrawerOpen, setCommentDrawerOpen] = useState(false);

  // 阅读字号/主题唯一真源（B57）：与编辑器阅读预览共用；主题默认跟随全局，可单独覆盖
  const [readingPrefs, updateReadingPrefs] = useReadingPrefs();
  const fontSize = readingPrefs.fontSize;
  const setFontSize = (updater: (s: number) => number) =>
    updateReadingPrefs({ fontSize: updater(readingPrefs.fontSize) });
  const globalTheme = useSettingsStore((s) => s.theme);
  const theme = resolveReadingTheme(readingPrefs.themeMode, globalTheme === 'dark');

  const scrollRef = useRef<HTMLDivElement>(null);
  const loadSeqRef = useRef(0);
  const metaSeqRef = useRef(0);
  const chapterCountRef = useRef(0);

  // 根据 novelId 前缀推导确定的原平台链接与名称（防止多本书切标签时跳转平台串台）
  const resolveFallbackPlatformMeta = useCallback((id: string, title: string) => {
    const s = String(id || '').trim();
    if (/^qidian_/i.test(s)) {
      const raw = s.replace(/^qidian_/i, '');
      return { sourceUrl: `https://www.qidian.com/book/${raw}/`, platformLabel: '起点中文网' };
    }
    if (/^faloo_/i.test(s)) {
      const raw = s.replace(/^faloo_/i, '');
      return { sourceUrl: `https://b.faloo.com/${raw}.html`, platformLabel: '飞卢小说' };
    }
    if (/^jjwxc_/i.test(s)) {
      const raw = s.replace(/^jjwxc_/i, '');
      return { sourceUrl: `https://www.jjwxc.net/onebook.php?novelid=${raw}`, platformLabel: '晋江文学城' };
    }
    if (/^qimao_/i.test(s)) {
      const raw = s.replace(/^qimao_/i, '');
      return { sourceUrl: `https://www.qimao.com/shuku/${raw}/`, platformLabel: '七猫中文网' };
    }
    if (/^(yanyan|zhihu_yanyan)_/i.test(s)) {
      return {
        sourceUrl: buildYanyanSourceUrl(s, title),
        platformLabel: '知乎盐言故事',
      };
    }
    const raw = s.replace(/^fanqie_/i, '');
    return { sourceUrl: raw ? `https://fanqienovel.com/page/${raw}` : '', platformLabel: '番茄小说' };
  }, []);

  // 加载作品元信息（连载状态 / 最近更新时间 / 原平台链接）
  const loadBookMeta = useCallback(async () => {
    if (!novelId) return;
    const seq = ++metaSeqRef.current;
    const fallback = resolveFallbackPlatformMeta(novelId, bookTitle);
    // 先立即同步当前书籍对应的确定性平台链接，彻底杜绝切换阅读标签页时的旧平台残留
    setBookDetailMeta({
      sourceUrl: fallback.sourceUrl,
      platformLabel: fallback.platformLabel,
    });
    try {
      const res: any = await getNovelDetailExtended(novelId);
      if (metaSeqRef.current !== seq) return;
      const data = res?.data ?? res;
      if (data && typeof data === 'object') {
        setBookDetailMeta({
          status: data.status,
          lastChapterTime: Number(data.last_chapter_time ?? data.lastChapterTime ?? 0) || 0,
          sourceUrl: data.source_url || data.sourceUrl || fallback.sourceUrl,
          platformLabel: data.platform_label || data.platformLabel || fallback.platformLabel,
        });
      }
    } catch {
      // 元信息为增强展示，失败时保留确定性平台跳转链接
    }
  }, [novelId, bookTitle, resolveFallbackPlatformMeta]);

  const openOriginalSource = useCallback((sectionUrl?: string) => {
    const fallback = resolveFallbackPlatformMeta(novelId, bookTitle);
    const url = (typeof sectionUrl === 'string' && sectionUrl)
      || bookDetailMeta?.sourceUrl
      || fallback.sourceUrl;
    if (!url) return;
    // 知乎 / 盐言：交给系统默认浏览器。应用内标签既没有用户的知乎登录态，
    // 也常常落到移动版半截页 —— 正文和购买按钮都点不完整，等于「点了个假知乎」。
    if (shouldOpenInSystemBrowser(url)) {
      void openExternalUrl(url);
      return;
    }
    const pLabel = bookDetailMeta?.platformLabel || fallback.platformLabel || '原平台';
    const tabId = `browser-orig-${String(novelId || Date.now()).replace(/[^a-zA-Z0-9_-]/g, '_')}`;
    const path = `/browser/${tabId}?url=${encodeURIComponent(url)}`;
    useEditorTabsStore.getState().openTab({
      key: tabId,
      kind: 'browser',
      id: tabId,
      path,
      title: `${pLabel} · ${bookTitle}`,
    });
    navigate(path);
  }, [bookDetailMeta, bookTitle, novelId, navigate, resolveFallbackPlatformMeta]);

  // 加载全书目录
  const loadCatalog = useCallback(async () => {
    if (!novelId) return;
    try {
      const res: any = await getNovelChapters(novelId, 1, 2000);
      const data = res?.data ?? res;
      const chapters = Array.isArray(data?.chapters) ? data.chapters : [];
      chapterCountRef.current = chapters.length;
      setAllChapters(chapters);
    } catch (err: any) {
      console.error('获取章节目录失败:', err);
      setAllChapters([]);
    }
  }, [novelId]);

  // 加载当前章节正文及非阻塞段评（命中前端 LRU 缓存时 0ms 秒切，并静默预热相邻 3 章）
  const loadChapter = useCallback(
    async (chapNum: number, forceRefresh = false) => {
      if (!novelId) return;
      const seq = ++loadSeqRef.current;

      const applyChapter = (ch: CachedChapterData) => {
        if (loadSeqRef.current !== seq) return;
        setChapterTitle(ch.title);
        setCurrentItemId(ch.itemId);
        setParagraphs(ch.paragraphs);
        setAuthorSay(ch.authorSay);
        setChapterIntegrity({
          expected: ch.expectedWordCount,
          actual: ch.contentChars,
          truncated: ch.isTruncated,
          notice: ch.integrityNotice,
          previewKind: ch.previewKind,
          accessState: ch.accessState,
          sourceUrl: ch.sourceUrl,
        });
        setLoading(false);

        // 若目录项缺少字数，加载正文后实时回填精确字数，确保各平台目录均能展示字数
        const actualWc = ch.paragraphs.reduce((sum, p) => sum + (p.text ? p.text.length : 0), 0);
        if (actualWc > 0) {
          setAllChapters((prev) => {
            let changed = false;
            const next = prev.map((it: any, idx: number) => {
              const num = Number(it.chapterNumber ?? it.chapter_number ?? idx + 1);
              const existingWc = Number(it.wordCount ?? it.word_count ?? 0);
              if (num === chapNum && existingWc <= 0) {
                changed = true;
                return { ...it, wordCount: actualWc, word_count: actualWc };
              }
              return it;
            });
            return changed ? next : prev;
          });
        }

        if (scrollRef.current) {
          scrollRef.current.scrollTop = 0;
        }

        // 记忆阅读进度到本地
        try {
          const raw = localStorage.getItem(`fanqie_reader_progress_${novelId}`);
          const prevData = raw ? JSON.parse(raw) : {};
          localStorage.setItem(
            `fanqie_reader_progress_${novelId}`,
            JSON.stringify({
              ...prevData,
              chapterNum: chapNum,
              chapterTitle: ch.title,
              timestamp: Date.now(),
              totalSeconds: totalSecondsRef.current,
            })
          );
        } catch (e) {
          console.warn('保存阅读进度失败:', e);
        }

        // 非阻塞异步拉取段评统计（先查缓存，绝不卡住正文渲染！）
        if (ch.itemId) {
          const cKey = `${novelId}:${ch.itemId}`;
          const cachedComments = commentCacheMap.get(cKey);
          if (cachedComments) {
            setCommentCounts(cachedComments);
          } else {
            setCommentCounts({});
            void getChapterCommentsSummary(novelId, ch.itemId)
              .then((sumRes) => {
                const counts = sumRes?.paragraph_counts || {};
                commentCacheMap.set(cKey, counts);
                if (loadSeqRef.current === seq) {
                  setCommentCounts(counts);
                }
              })
              .catch((err) => {
                console.warn('[NovelReader] 获取段评统计失败:', err);
                if (loadSeqRef.current === seq) setCommentCounts({});
              });
          }
        } else {
          setCommentCounts({});
        }

        // 静默预加载下两章 + 上一章并写入 LRU 缓存，切章直接 0ms 秒开
        // 单章短篇没有后续章节：按目录总数裁剪，且预加载失败不弹全局错误
        const maxChapter = chapterCountRef.current;
        const targets = [chapNum + 1, chapNum + 2, chapNum - 1].filter(
          (n) => n >= 1 && (maxChapter <= 0 || n <= maxChapter)
        );
        setTimeout(() => {
          if (loadSeqRef.current !== seq) return;
          for (const target of targets) {
            if (!getCachedChapter(novelId, target)) {
              void fetchChapterDeduplicated(novelId, target, false, true).catch((preErr) => {
                console.warn('[NovelReader] 预加载相邻章跳过:', preErr);
              });
            }
          }
        }, 80);
      };

      // 命中本地缓存：0ms 瞬间切换，零转圈
      if (!forceRefresh) {
        const cached = getCachedChapter(novelId, chapNum);
        if (cached) {
          applyChapter(cached);
          return;
        }
      }

      setLoading(true);
      setLoadError('');
      try {
        const ch = await fetchChapterDeduplicated(novelId, chapNum, forceRefresh);
        applyChapter(ch);
      } catch (err: any) {
        if (loadSeqRef.current === seq) {
          setLoading(false);
          const raw = String(err?.response?.data?.detail || err?.message || '');
          setLoadError(
            /404|not found|不存在|no module/i.test(raw)
              ? '这本书暂时读不到，可能还没有下载到本机，或原平台暂时不可用。'
              : `章节加载失败：${zhErr(raw || '请稍后再试')}`,
          );
        }
      }
    },
    [novelId, message]
  );

  // 初始化打开时，恢复上次阅读章节与累计阅读秒数
  useEffect(() => {
    if (open) {
      let startChap = initialChapterNumber;
      try {
        const saved = localStorage.getItem(`fanqie_reader_progress_${novelId}`);
        if (saved) {
          const parsed = JSON.parse(saved);
          if (parsed?.chapterNum && parsed.chapterNum >= 1 && initialChapterNumber === 1) {
            startChap = parsed.chapterNum;
          }
          if (typeof parsed?.totalSeconds === 'number') {
            setTotalSeconds(parsed.totalSeconds);
            totalSecondsRef.current = parsed.totalSeconds;
          }
        }
      } catch (e) {
        console.warn('恢复阅读进度失败:', e);
      }

      setCurrentChapterNum(startChap);
      void loadCatalog();
      void loadBookMeta();
      void loadChapter(startChap);
    }
  }, [open, novelId, initialChapterNumber, loadCatalog, loadBookMeta, loadChapter]);

  // 活跃心跳计时器：每秒累加阅读秒数并定期持久化
  useEffect(() => {
    if (!open || paragraphs.length === 0 || loadError) return;
    const timer = window.setInterval(() => {
      setTotalSeconds((prev) => {
        const next = prev + 1;
        totalSecondsRef.current = next;
        if (next % 3 === 0) {
          try {
            const raw = localStorage.getItem(`fanqie_reader_progress_${novelId}`);
            const prevData = raw ? JSON.parse(raw) : {};
            localStorage.setItem(
              `fanqie_reader_progress_${novelId}`,
              JSON.stringify({
                ...prevData,
                totalSeconds: next,
                lastReadAt: Date.now(),
              })
            );
          } catch (e) {
            console.warn('保存阅读秒数失败:', e);
          }
        }
        return next;
      });
    }, 1000);

    return () => {
      window.clearInterval(timer);
    };
  }, [open, novelId, paragraphs.length, loadError]);

  const handlePrevChapter = useCallback(() => {
    if (currentChapterNum > 1) {
      const prev = currentChapterNum - 1;
      setCurrentChapterNum(prev);
      void loadChapter(prev);
    }
  }, [currentChapterNum, loadChapter]);

  const handleNextChapter = useCallback(() => {
    if (allChapters.length > 0 && currentChapterNum >= allChapters.length) {
      message.info('已经是最新章节了');
      return;
    }
    const next = currentChapterNum + 1;
    setCurrentChapterNum(next);
    void loadChapter(next);
  }, [allChapters.length, currentChapterNum, loadChapter, message]);

  // 键盘快捷键监听：左右键翻章，Esc 退出
  useEffect(() => {
    if (!open) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      // 若段评抽屉开启中，不抢占键盘
      if (commentDrawerOpen) return;
      if (e.key === 'ArrowLeft') {
        e.preventDefault();
        handlePrevChapter();
      } else if (e.key === 'ArrowRight') {
        e.preventDefault();
        handleNextChapter();
      } else if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [open, commentDrawerOpen, catalogOpen, handlePrevChapter, handleNextChapter, onClose]);

  const handleOpenComment = (paraIdx: number, text: string) => {
    setActiveParaIndex(paraIdx);
    setActiveParaText(text);
    setCommentDrawerOpen(true);
  };

  // 切章后自动将左侧目录滚动到当前章节
  useEffect(() => {
    if (catalogOpen && activeChapterItemRef.current) {
      try {
        activeChapterItemRef.current.scrollIntoView({ block: 'nearest' });
      } catch (e) {
        console.warn('目录滚动定位跳过:', e);
      }
    }
  }, [currentChapterNum, allChapters.length, catalogOpen]);

  const handleCopyCurrentChapter = () => {
    const bodyText = paragraphs.map((p) => p.text).join('\n\n');
    const full = `${chapterTitle}\n\n${bodyText}`;
    navigator.clipboard
      .writeText(full)
      .then(() => message.success('已复制本章全文到剪贴板'))
      .catch((err) => {
        console.warn('复制本章失败:', err);
        message.error('复制失败，请稍后重试');
      });
  };

  const themeColors = readingThemeColors(theme);
  const getThemeBg = () => themeColors.bg;
  const getThemeColor = () => themeColors.color;
  const getThemeBorder = () => themeColors.border;

  const formatCommentCount = (cnt: number) => {
    return cnt.toLocaleString();
  };

  const readerBody = (
    <>
      {/* 顶部工具栏 */}
      <div
        style={{
          padding: '10px 20px',
          borderBottom: `1px solid ${getThemeBorder()}`,
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          flexShrink: 0,
        }}
      >
        <Space size="middle">
          <Button
            size="small"
            icon={<LeftOutlined />}
            onClick={onClose}
            style={{
              backgroundColor: 'transparent',
              borderColor: getThemeBorder(),
              color: getThemeColor(),
            }}
          >
            返回
          </Button>
          <Text strong style={{ fontSize: 16, color: getThemeColor() }}>
            {bookTitle}
          </Text>
          <Tag color="purple">第 {currentChapterNum} 章</Tag>
          {paragraphs.length > 0 && !loadError ? (
            <Tag color="cyan">已读 {formatDuration(totalSeconds)}</Tag>
          ) : null}
        </Space>

        <Space size="middle">
          {/* 切换左侧内嵌目录栏显隐 */}
          <Button
            type="text"
            icon={<UnorderedListOutlined />}
            onClick={() => setCatalogOpen((v) => !v)}
            style={{ color: catalogOpen ? 'var(--ds-interactive-text)' : getThemeColor() }}
          >
            {catalogOpen ? '收起目录' : '展开目录'}
          </Button>

          {/* 字号调整 */}
          <Tooltip title="字号调节">
            <Space>
              <FontSizeOutlined style={{ color: getThemeColor() }} />
              <Button
                size="small"
                type="text"
                onClick={() => setFontSize((s) => Math.max(14, s - 2))}
                style={{ color: getThemeColor() }}
              >
                A-
              </Button>
              <Text style={{ color: getThemeColor() }}>{fontSize}</Text>
              <Button
                size="small"
                type="text"
                onClick={() => setFontSize((s) => Math.min(28, s + 2))}
                style={{ color: getThemeColor() }}
              >
                A+
              </Button>
            </Space>
          </Tooltip>

          {/* 配色切换 */}
          <Tooltip title={readingPrefs.themeMode === 'follow' ? '阅读主题跟随全局主题' : '阅读主题已单独覆盖，不随全局变化'}>
            <Segmented
              size="small"
              value={readingPrefs.themeMode}
              onChange={(val) => updateReadingPrefs({ themeMode: val as ReadingThemeMode })}
              options={[
                { label: '跟随全局', value: 'follow' },
                { label: '深色', value: 'dark' },
                { label: '护眼', value: 'eye' },
                { label: '明亮', value: 'light' },
              ]}
            />
          </Tooltip>

          {/* 全屏切换 */}
          <Tooltip title={isFullscreen ? '退出全屏' : '全屏沉浸'}>
            <Button
              type="text"
              icon={isFullscreen ? <FullscreenExitOutlined /> : <FullscreenOutlined />}
              onClick={() => setIsFullscreen(!isFullscreen)}
              style={{ color: getThemeColor() }}
            />
          </Tooltip>

          {!embedded ? (
            <Button type="text" icon={<CloseOutlined />} onClick={onClose} style={{ color: getThemeColor() }} aria-label="关闭阅读器" />
          ) : null}
        </Space>
      </div>

      {/* 主体：左侧固定内嵌目录 + 右侧宽幅正文阅读区（消除过大右侧留白） */}
      <div style={{ flex: 1, minHeight: 0, display: 'flex', overflow: 'hidden' }}>
        {/* 左侧内嵌目录栏（1:1 对齐原版阅读器左侧目录，不单独弹出 Drawer） */}
        {catalogOpen && (
          <div
            style={{
              width: 260,
              flexShrink: 0,
              borderRight: `1px solid ${getThemeBorder()}`,
              display: 'flex',
              flexDirection: 'column',
              height: '100%',
              backgroundColor: getThemeBg(),
            }}
          >
            {/* 目录头部 + 复制本章 / 刷新目录 */}
            <div
              style={{
                padding: '12px 14px',
                borderBottom: `1px solid ${getThemeBorder()}`,
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'flex-start',
                gap: 8,
              }}
            >
              {(() => {
                const lastCh = allChapters.length > 0 ? allChapters[allChapters.length - 1] : null;
                const latestTs = Number(
                  bookDetailMeta?.lastChapterTime
                    || lastCh?.update_time
                    || lastCh?.updateTime
                    || 0,
                );
                const latestDateStr = formatChapterDate(latestTs);
                const st = resolveSerialStatus(bookDetailMeta?.status, latestTs);
                return (
                  <div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                      <span style={{ fontSize: 15, fontWeight: 700, color: getThemeColor() }}>
                        目录
                      </span>
                      {allChapters.length > 0 ? (
                        <Tooltip title={st.tip}>
                          <Tag color={st.color} style={{ margin: 0, fontSize: 11, lineHeight: '18px', padding: '0 6px' }}>
                            {st.label}
                          </Tag>
                        </Tooltip>
                      ) : null}
                    </div>
                    <div
                      style={{
                        fontSize: 12,
                        color: 'var(--ds-text-tertiary)',
                        marginTop: 4,
                        display: 'flex',
                        alignItems: 'center',
                        gap: 6,
                        flexWrap: 'wrap',
                      }}
                    >
                      <span>{allChapters.length > 0 ? `共 ${allChapters.length} 章` : '暂无章节'}</span>
                      {latestDateStr && <span>· 更新于 {latestDateStr}</span>}
                    </div>
                    {bookDetailMeta?.sourceUrl && (
                      <Button
                        type="link"
                        size="small"
                        onClick={() => openOriginalSource()}
                        style={{ padding: 0, height: 'auto', fontSize: 11.5, marginTop: 4 }}
                      >
                        前往{bookDetailMeta.platformLabel || '原平台'}阅读
                      </Button>
                    )}
                  </div>
                );
              })()}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <Button
                  size="small"
                  icon={<CopyOutlined />}
                  disabled={paragraphs.length === 0}
                  onClick={handleCopyCurrentChapter}
                  style={{
                    backgroundColor: 'transparent',
                    borderColor: getThemeBorder(),
                    color: getThemeColor(),
                    opacity: paragraphs.length === 0 ? 0.45 : 1,
                    fontSize: 12,
                  }}
                >
                  复制本章
                </Button>
              </div>
            </div>

            {/* 章节滚动列表 */}
            <div style={{ flex: 1, overflowY: 'auto', padding: '6px 8px' }}>
              {allChapters.map((item, index) => {
                const chapNum = item.chapter_number || index + 1;
                const isCurrent = chapNum === currentChapterNum;
                return (
                  <div
                    key={item.id || chapNum}
                    ref={isCurrent ? activeChapterItemRef : undefined}
                    onClick={() => {
                      setCurrentChapterNum(chapNum);
                      void loadChapter(chapNum);
                    }}
                    style={{
                      cursor: 'pointer',
                      padding: '8px 10px',
                      borderRadius: 6,
                      marginBottom: 2,
                      backgroundColor: isCurrent ? 'var(--ds-interactive-bg-soft)' : 'transparent',
                      borderBottom: `1px solid ${getThemeBorder()}`,
                    }}
                  >
                    <div
                      style={{
                        fontSize: 13,
                        fontWeight: isCurrent ? 700 : 500,
                        color: isCurrent ? 'var(--ds-interactive-text)' : getThemeColor(),
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {item.title || `第 ${chapNum} 章`}
                      {(item.is_locked || item.is_vip) && (
                        <Tag color="orange" style={{ marginInlineStart: 6, fontSize: 10, lineHeight: '16px' }}>
                          付费
                        </Tag>
                      )}
                    </div>
                    {item.abstract ? (
                      <div
                        style={{
                          fontSize: 11,
                          color: 'var(--ds-text-tertiary)',
                          marginTop: 3,
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap',
                        }}
                        title={String(item.abstract)}
                      >
                        官方摘要 · {String(item.abstract).slice(0, 42)}…
                      </div>
                    ) : null}
                    {(() => {
                      const wc = Number(item.wordCount ?? item.word_count ?? 0);
                      return wc > 0 ? (
                        <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginTop: 2 }}>
                          {wc.toLocaleString()} 字
                        </div>
                      ) : null;
                    })()}
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {/* 右侧正文阅读区（紧贴右侧，无过大右边距，段评胶囊紧随段尾内联展示） */}
        <div
          ref={scrollRef}
          style={{
            flex: 1,
            minWidth: 0,
            overflowY: 'auto',
            padding: '28px 32px',
            fontSize: `${fontSize}px`,
            lineHeight: 1.9,
          }}
        >
          {loading ? (
            <div style={{ textAlign: 'center', padding: '120px 0' }}>
              <Spin size="large" />
            </div>
          ) : loadError ? (
            <Alert
              type="error"
              showIcon
              message={loadError}
              action={(
                <Button size="small" onClick={() => { void loadCatalog(); void loadChapter(currentChapterNum, true); }}>
                  重试
                </Button>
              )}
            />
          ) : (
            <div>
              <Title
                level={3}
                style={{
                  marginBottom: 28,
                  color: getThemeColor(),
                  fontWeight: 700,
                }}
              >
                {chapterTitle}
              </Title>

              {chapterIntegrity.truncated === true && (
                <div
                  role="status"
                  data-testid="chapter-integrity-notice"
                  style={{
                    margin: '0 0 20px',
                    padding: '9px 12px',
                    borderRadius: 8,
                    border: '1px solid var(--ds-warning-border, var(--ds-border))',
                    background: 'var(--ds-warning-bg, var(--ds-surface-hover))',
                    color: 'var(--ds-text-secondary)',
                    fontSize: 13,
                    lineHeight: 1.7,
                  }}
                >
                  <strong style={{ color: 'var(--ds-warning)', display: 'block', marginBottom: 2 }}>
                    {chapterIntegrity.previewKind === 'ranking_description'
                      ? '当前展示的是作品简介，不是章节正文'
                      : chapterIntegrity.previewKind === 'ranking_description_empty'
                        ? '当前没有获取到正文'
                        : chapterIntegrity.sourceUrl?.includes('zhihu.com')
                        ? '当前展示的是盐言官方摘要，不是完整正文'
                        : '当前不是完整章节'}
                  </strong>
                  {chapterIntegrity.notice
                    || `当前获取到约 ${chapterIntegrity.actual || 0} 字，平台标注 ${chapterIntegrity.expected || 0} 字，可能只是试读片段。`}
                  {(chapterIntegrity.sourceUrl || bookDetailMeta?.sourceUrl) && (
                    <>
                      {' '}
                      <Button
                        type="link"
                        size="small"
                        data-testid="yanyan-open-section"
                        style={{ padding: 0, height: 'auto', fontSize: 13 }}
                        onClick={() => openOriginalSource(chapterIntegrity.sourceUrl)}
                      >
                        前往原平台查看
                      </Button>
                    </>
                  )}
                  {/^yanyan_|^zhihu_yanyan_/i.test(novelId) && (
                    <>
                      {' '}
                      <Button
                        type="link"
                        size="small"
                        data-testid="yanyan-connect-account"
                        style={{ padding: 0, height: 'auto', fontSize: 13 }}
                        onClick={() =>
                          openPlatformAuth(
                            'zhihu_yanyan',
                            '盐言会员正文需要知乎账号登录且已购买对应章节；登录后本机只检测身份，不会绕过购买校验。',
                          )
                        }
                      >
                        登录知乎账号
                      </Button>
                    </>
                  )}
                </div>
              )}

              {paragraphs.map((para) => {
                const count = commentCounts[para.index] || 0;
                return (
                  <p
                    key={para.index}
                    style={{
                      margin: '0 0 1.05em 0',
                      textIndent: '2em',
                      wordBreak: 'break-word',
                    }}
                  >
                    <span>{para.text}</span>
                    {count > 0 && (
                      <span
                        role="button"
                        tabIndex={0}
                        onClick={() => handleOpenComment(para.index, para.text)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            handleOpenComment(para.index, para.text);
                          }
                        }}
                        style={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          gap: 4,
                          marginLeft: 8,
                          padding: '1px 8px',
                          fontSize: 12,
                          lineHeight: '20px',
                          borderRadius: 10,
                          cursor: 'pointer',
                          textIndent: 0,
                          verticalAlign: 'middle',
                          color: 'var(--ds-interactive-text)',
                          background: 'var(--ds-interactive-bg-soft)',
                          userSelect: 'none',
                        }}
                      >
                        <MessageOutlined style={{ fontSize: 11 }} />
                        <span>{formatCommentCount(count)}</span>
                      </span>
                    )}
                  </p>
                );
              })}

              {/* 作者说 */}
              {authorSay && (
                <div
                  style={{
                    marginTop: 36,
                    padding: '14px 18px',
                    borderRadius: 8,
                    backgroundColor: 'var(--ds-interactive-bg-soft)',
                    borderLeft: '4px solid var(--ds-interactive-bg)',
                  }}
                >
                  <Text strong style={{ color: 'var(--ds-interactive-text)', display: 'block', marginBottom: 6 }}>
                    📢 作者有话说
                  </Text>
                  <Paragraph style={{ margin: 0, color: getThemeColor(), fontSize: fontSize - 2 }}>
                    {authorSay}
                  </Paragraph>
                </div>
              )}

              {/* 底部翻页栏 */}
              <div
                style={{
                  display: 'flex',
                  justifyContent: 'space-between',
                  alignItems: 'center',
                  marginTop: 48,
                  marginBottom: 24,
                  paddingTop: 16,
                  borderTop: `1px solid ${getThemeBorder()}`,
                }}
              >
                <Button
                  icon={<LeftOutlined />}
                  disabled={currentChapterNum <= 1}
                  onClick={handlePrevChapter}
                  size="large"
                >
                  上一章
                </Button>
                <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                  {allChapters.length > 0 ? `${currentChapterNum} / ${allChapters.length}` : `第 ${currentChapterNum} 章`} · 累计阅读 {formatDuration(totalSeconds)}
                </span>
                <Button
                  type="primary"
                  icon={<RightOutlined />}
                  onClick={handleNextChapter}
                  size="large"
                  style={{
                    background: 'var(--ds-interactive-bg)',
                    color: 'var(--ds-text-on-brand)',
                  }}
                >
                  下一章
                </Button>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* 段评抽屉（使用真实番茄 item_id，层级在阅读器之上） */}
      {activeParaIndex !== null && (
        <ParagraphCommentDrawer
          open={commentDrawerOpen}
          novelId={novelId}
          itemId={currentItemId || `chap_${currentChapterNum}`}
          paraIndex={activeParaIndex}
          paraText={activeParaText}
          onClose={() => setCommentDrawerOpen(false)}
        />
      )}
    </>
  );

  if (embedded) {
    if (!open) return null;
    return (
      <div
        style={{
          width: '100%',
          height: isFullscreen ? '100vh' : '100%',
          position: isFullscreen ? 'fixed' : 'relative',
          inset: isFullscreen ? 0 : undefined,
          zIndex: isFullscreen ? DS_Z.slashMenu : undefined,
          overflow: 'hidden',
          backgroundColor: getThemeBg(),
          color: getThemeColor(),
          display: 'flex',
          flexDirection: 'column',
        }}
      >
        {readerBody}
      </div>
    );
  }

  return (
    <Modal
      open={open}
      onCancel={onClose}
      footer={null}
      closable={false}
      centered
      wrapClassName={isFullscreen ? 'ds-modal-fullscreen-wrap' : undefined}
      width={isFullscreen ? '100vw' : '92vw'}
      style={{
        maxWidth: isFullscreen ? '100vw' : 1240,
        padding: 0,
        margin: isFullscreen ? 0 : undefined,
      }}
      styles={{
        body: {
          padding: 0,
          borderRadius: isFullscreen ? 0 : 12,
          overflow: 'hidden',
          backgroundColor: getThemeBg(),
          color: getThemeColor(),
          height: isFullscreen ? '100vh' : '90vh',
          display: 'flex',
          flexDirection: 'column',
        },
      }}
      zIndex={DS_Z.slashMenu}
    >
      {readerBody}
    </Modal>
  );
};
