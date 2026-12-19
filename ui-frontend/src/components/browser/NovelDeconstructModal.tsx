/**
 * NovelDeconstructModal.tsx — 内置浏览器拆书雷达与一键拆书工作台
 *
 * 支持起点中文网、飞卢小说网、晋江文学城、七猫小说、番茄小说：
 * - 精准剥离脚本与导航杂质，提取书名、作者、简介与免费章节列表；
 * - 起点 / 飞卢 / 晋江严格限定在免费章节范围内抓取正文（自动跳过 VIP 章节）；
 * - 逐章抓取真实正文后送入拆书模型，结果自动归入灵感暂存箱。
 */

import { useEffect, useState } from 'react';
import {
  Modal,
  Button,
  Radio,
  Progress,
  Typography,
  Space,
  Tag,
  Alert,
  message,
} from 'antd';
import {
  RadarChartOutlined,
  ThunderboltOutlined,
  CheckCircleOutlined,
  LoadingOutlined,
} from '@ant-design/icons';
import { DS_Z } from '@/design-system/tokens/layers';
import { webBrowserApi } from '@/api/webBrowser';
import { deconstructBook, deconstructLocalStream } from '@/api/inspiration';
import { useInspirationBoxStore } from '@/stores/useInspirationBoxStore';

const { Paragraph } = Typography;

export interface NovelDeconstructModalProps {
  open: boolean;
  onClose: () => void;
  currentUrl: string;
  sessionId: string;
  pageTitle?: string;
  webviewController?: {
    executeJavaScript?: <T = any>(code: string) => Promise<T>;
  } | null;
}

interface FreeChapterItem {
  title: string;
  url: string;
}

interface NovelMetaState {
  title: string;
  author: string;
  book_id: string;
  platform: string;
  intro: string;
  free_chapters: FreeChapterItem[];
  chapter_prose?: string;
}

const PLATFORM_LABELS: Record<string, { label: string; color: string }> = {
  fanqie: { label: '番茄小说', color: 'orange' },
  qidian: { label: '起点中文网', color: 'blue' },
  faloo: { label: '飞卢小说网', color: 'volcano' },
  jjwxc: { label: '晋江文学城', color: 'green' },
  qimao: { label: '七猫小说', color: 'gold' },
};

const FREE_ONLY_PLATFORMS = new Set(['qidian', 'faloo', 'jjwxc']);

function detectPlatformFromUrl(url: string): string {
  const u = (url || '').toLowerCase();
  if (u.includes('qidian.com')) return 'qidian';
  if (u.includes('faloo.com')) return 'faloo';
  if (u.includes('jjwxc.net')) return 'jjwxc';
  if (u.includes('qimao.com')) return 'qimao';
  if (u.includes('fanqienovel.com')) return 'fanqie';
  return 'unknown';
}

/**
 * 注入到 <webview> 的元数据与免费章节列表探测脚本：
 * - 严格剥离 <script>/<style> 文本；
 * - 针对起点/飞卢/晋江/七猫/番茄使用精确选择器，避免抓到导航栏或脚本代码；
 * - 对起点/飞卢/晋江仅收集免费章节链接，自动跳过 VIP 章节。
 */
const EXTRACT_META_SCRIPT = `(() => {
  const url = window.location.href || '';
  const lowUrl = url.toLowerCase();
  const platform = lowUrl.includes('qidian.com')
    ? 'qidian'
    : lowUrl.includes('faloo.com')
      ? 'faloo'
      : lowUrl.includes('jjwxc.net')
        ? 'jjwxc'
        : lowUrl.includes('qimao.com')
          ? 'qimao'
          : lowUrl.includes('fanqienovel.com')
            ? 'fanqie'
            : 'unknown';

  const cleanText = (el) => {
    if (!el) return '';
    const clone = el.cloneNode(true);
    clone.querySelectorAll('script, style, noscript, iframe').forEach((n) => n.remove());
    return (clone.innerText || clone.textContent || '').replace(/\\s+/g, ' ').trim();
  };

  const sanitizeAuthor = (raw) => {
    const s = (raw || '')
      .replace(/^作者[：:\\s]*/i, '')
      .replace(/\\s*(著|作品|签约作者|白金作家|大神作家).*$/i, '')
      .replace(/\\s+/g, ' ')
      .trim();
    if (!s || s.length > 24 || /排行|榜单|登录|注册|function\\s*\\(|document\\./i.test(s)) return '';
    return s;
  };

  let title = '';
  let author = '';
  let intro = '';
  let book_id = '';
  const free_chapters = [];
  let chapter_prose = '';

  if (platform === 'qidian') {
    const m = url.match(/book\\/(\\d+)/) || url.match(/chapter\\/(\\d+)\\//);
    book_id = m ? m[1] : '';
    title = cleanText(document.querySelector('#bookName, .book-information h1 em, .book-info h1, h1')).split(/\\s+著/)[0].trim();
    const authorCandidates = [
      document.querySelector('.book-information a.writer, a.writer-name, .author-name, .writer-name'),
      document.querySelector('a[href*="/author/"], a[href*="my.qidian.com/author"]'),
    ];
    for (const el of authorCandidates) {
      const a = sanitizeAuthor(cleanText(el));
      if (a) { author = a; break; }
    }
    if (!author) {
      const tm = (document.title || '').match(/[（(]([^）)]+)[）)]/);
      if (tm) author = sanitizeAuthor(tm[1]);
    }
    intro = cleanText(document.querySelector('#book-intro-detail, .book-intro p, .book-intro, meta[name="description"]'))
      || (document.querySelector('meta[name="description"]')?.getAttribute('content') || '');

    // 起点免费章节提取：按卷判断（跳过含 VIP 标记或锁定图标的卷/章）
    const seen = new Set();
    const volumes = Array.from(document.querySelectorAll('.volume-wrap .volume, .catalog-volume, [class*="volume-item"]'));
    if (volumes.length > 0) {
      for (const vol of volumes) {
        const headerText = cleanText(vol.querySelector('h3, .volume-name, .volume-header, [class*="volume-title"]'));
        if (/\\bVIP\\b|付费/i.test(headerText) && !/免费/.test(headerText)) continue;
        const links = Array.from(vol.querySelectorAll('a[href*="/chapter/"]'));
        for (const a of links) {
          const li = a.closest('li, .chapter-item');
          const hasLock = Boolean(
            li?.querySelector('[class*="lock"], [class*="vip"], .icon-lock') ||
            a.querySelector('[class*="lock"], [class*="vip"]') ||
            /\\bVIP\\b/i.test(li?.className || '')
          );
          if (hasLock) continue;
          const href = a.href;
          const t = cleanText(a);
          if (href && t && !seen.has(href)) {
            seen.add(href);
            free_chapters.push({ title: t, url: href });
          }
        }
      }
    }
    if (free_chapters.length === 0) {
      const links = Array.from(document.querySelectorAll('a[href*="/chapter/"]'));
      for (const a of links) {
        const li = a.closest('li, div');
        const hasLock = Boolean(li?.querySelector('[class*="lock"], [class*="vip"]') || /vip/i.test(li?.className || ''));
        if (hasLock) continue;
        const href = a.href;
        const t = cleanText(a);
        if (href && t && !seen.has(href) && t.length <= 60) {
          seen.add(href);
          free_chapters.push({ title: t, url: href });
        }
      }
    }
    const readBox = document.querySelector('.read-content, main .content, [class*="chapter-content"]');
    if (readBox) chapter_prose = cleanText(readBox);
  } else if (platform === 'faloo') {
    const m = url.match(/\\/(\\d+)(?:_\\d+)?\\.html/);
    book_id = m ? m[1] : '';
    title = cleanText(document.querySelector('#novelName, .novelName, h1')) || (document.title || '').split(/[_-]/)[0].trim();
    const authorCandidates = [
      document.querySelector('a.fs14[href*="author"], .T-L-O-Z-Box1 a[href*="author"], a[href*="author"]'),
    ];
    for (const el of authorCandidates) {
      const a = sanitizeAuthor(cleanText(el));
      if (a) { author = a; break; }
    }
    intro = cleanText(document.querySelector('.T-L-T-C-Box2, .T-L-T-C-Box1, .book-intro'))
      || (document.querySelector('meta[name="description"]')?.getAttribute('content') || '');

    // 飞卢免费章节：严格在「VIP章节部分 / VIP用户单章订阅」分隔之前截取
    const seen = new Set();
    const allNodes = Array.from(document.querySelectorAll('a[href], div, h2, h3, span'));
    let reachedVip = false;
    for (const node of allNodes) {
      if (node.tagName !== 'A') {
        const txt = (node.textContent || '').trim();
        if (txt.length <= 40 && /VIP章节部分|VIP用户单章订阅|以下为VIP/i.test(txt)) {
          reachedVip = true;
          break;
        }
        continue;
      }
      if (reachedVip) break;
      const href = node.href || '';
      if (!book_id || !new RegExp('/' + book_id + '_\\\\d+\\\\.html').test(href)) continue;
      const t = cleanText(node);
      if (t && !seen.has(href)) {
        seen.add(href);
        free_chapters.push({ title: t, url: href });
      }
    }
    const readBox = document.querySelector('.noveContent, #content, .content');
    if (readBox) chapter_prose = cleanText(readBox);
  } else if (platform === 'jjwxc') {
    const m = url.match(/novelid=(\\d+)/i);
    book_id = m ? m[1] : '';
    title = cleanText(document.querySelector('h1[itemprop="name"], span[itemprop="articleSection"], h1'))
      || (document.title || '').replace(/[《》]/g, '').split('_')[0].trim();
    const authorCandidates = [
      document.querySelector('span[itemprop="author"]'),
      document.querySelector('h2 a[href*="oneauthor.php"]'),
      document.querySelector('a[href*="oneauthor.php"]'),
    ];
    for (const el of authorCandidates) {
      const a = sanitizeAuthor(cleanText(el));
      if (a) { author = a; break; }
    }
    intro = cleanText(document.querySelector('#novelintro, div[itemprop="description"]'))
      || (document.querySelector('meta[name="description"]')?.getAttribute('content') || '');

    // 晋江免费章节：遍历目录行，跳过含 [VIP] 的行
    const seen = new Set();
    const rows = Array.from(document.querySelectorAll('tr[itemprop="chapter"], table.cytable tr'));
    for (const row of rows) {
      const rowText = (row.textContent || '');
      if (/\\[\\s*VIP\\s*\\]|入v公告/i.test(rowText) && /\\[\\s*VIP\\s*\\]/i.test(rowText)) continue;
      const a = row.querySelector('a[href*="onebook.php"][href*="chapterid="]');
      if (!a) continue;
      const href = a.href;
      const t = cleanText(a);
      if (href && t && !seen.has(href)) {
        seen.add(href);
        free_chapters.push({ title: t, url: href });
      }
    }
    const readBox = document.querySelector('.novelbody, .noveltext');
    if (readBox) chapter_prose = cleanText(readBox);
  } else {
    const fqMatch = url.match(/page\\/(\\d{10,})/) || url.match(/reader\\/(\\d{10,})/);
    const qmMatch = url.match(/shuku\\/(\\d+)/);
    book_id = fqMatch ? fqMatch[1] : (qmMatch ? qmMatch[1] : '');
    title = cleanText(document.querySelector('h1')) || (document.title || '').trim();
    const authorEl = document.querySelector('.author-name-text, .writer, a[href*="author"]');
    author = sanitizeAuthor(cleanText(authorEl));
    intro = cleanText(document.querySelector('.page-abstract-content, .book-intro, [class*="abstract"]'))
      || (document.querySelector('meta[name="description"]')?.getAttribute('content') || '');
    const readBox = document.querySelector('.muye-reader-content, .chapter-content, article');
    if (readBox) chapter_prose = cleanText(readBox);
  }

  return {
    title: title || (document.title || '').trim(),
    author,
    book_id,
    platform,
    intro: (intro || '').slice(0, 500),
    free_chapters: free_chapters.slice(0, 200),
    chapter_prose: chapter_prose.slice(0, 15000),
  };
})()`;

/**
 * 在 <webview> 同源上下文中抓取单章免费正文（自动处理 GB18030 / UTF-8 编码与广告杂质剥离）。
 */
function buildFetchChapterScript(chapterUrl: string, platform: string): string {
  return `(async () => {
    try {
      const resp = await fetch(${JSON.stringify(chapterUrl)}, { credentials: 'include' });
      const buf = await resp.arrayBuffer();
      const ct = (resp.headers.get('content-type') || '').toLowerCase();
      const needGb = ct.includes('gb') || ${JSON.stringify(platform === 'faloo' || platform === 'jjwxc')};
      let html = '';
      if (needGb) {
        try {
          html = new TextDecoder('gb18030').decode(buf);
        } catch {
          html = new TextDecoder('utf-8').decode(buf);
        }
      } else {
        html = new TextDecoder('utf-8').decode(buf);
      }
      const doc = new DOMParser().parseFromString(html, 'text/html');
      doc.querySelectorAll('script, style, noscript, iframe, .readsmall, .noveltext_ad, .chapter-ad').forEach((n) => n.remove());
      const selectors = ${JSON.stringify(
        platform === 'qidian'
          ? ['.read-content', 'main .content', '[class*="chapter-content"]', 'article']
          : platform === 'faloo'
            ? ['.noveContent', '#content', '.content']
            : platform === 'jjwxc'
              ? ['.novelbody', '.noveltext', '#noveltext']
              : ['.muye-reader-content', '.chapter-content', 'article']
      )};
      let text = '';
      for (const sel of selectors) {
        const el = doc.querySelector(sel);
        if (el) {
          const t = (el.textContent || '').replace(/\\r/g, '').replace(/[ \\t]+/g, ' ').replace(/\\n{3,}/g, '\\n\\n').trim();
          if (t.length > text.length) text = t;
        }
      }
      return text.slice(0, 8000);
    } catch {
      return '';
    }
  })()`;
}

export default function NovelDeconstructModal({
  open,
  onClose,
  currentUrl,
  sessionId,
  pageTitle = '',
  webviewController = null,
}: NovelDeconstructModalProps) {
  const [loadingMeta, setLoadingMeta] = useState(false);
  const [scope, setScope] = useState<'head3' | 'head10' | 'full'>('head3');
  const [analyzing, setAnalyzing] = useState(false);
  const [progress, setProgress] = useState(0);
  const [progressText, setProgressText] = useState('');
  const [resultTitle, setResultTitle] = useState('');
  const [novelMeta, setNovelMeta] = useState<NovelMetaState>({
    title: pageTitle || '',
    author: '',
    book_id: '',
    platform: detectPlatformFromUrl(currentUrl),
    intro: '',
    free_chapters: [],
  });

  // 打开弹窗时抓取页面小说元数据与免费章节目录
  useEffect(() => {
    if (!open) {
      setAnalyzing(false);
      setProgress(0);
      setProgressText('');
      setResultTitle('');
      return;
    }

    let active = true;
    const fetchMeta = async () => {
      setLoadingMeta(true);
      try {
        let d: any = null;
        if (webviewController?.executeJavaScript) {
          d = await webviewController.executeJavaScript(EXTRACT_META_SCRIPT);
        } else {
          const res: any = await webBrowserApi.getNovelMeta(sessionId);
          d = res?.data?.data ?? res?.data ?? res;
        }
        if (active && d && typeof d === 'object') {
          const detectedPlatform =
            d.platform && d.platform !== 'unknown'
              ? d.platform
              : detectPlatformFromUrl(currentUrl);
          setNovelMeta({
            title: d.title || pageTitle || '未知作品',
            author: d.author || '未知',
            book_id: d.book_id || '',
            platform: detectedPlatform,
            intro: d.intro || '',
            free_chapters: Array.isArray(d.free_chapters) ? d.free_chapters : [],
            chapter_prose: d.chapter_prose || '',
          });
        }
      } catch {
        if (active) {
          setNovelMeta((prev) => ({
            ...prev,
            title: pageTitle || '当前小说',
            platform: detectPlatformFromUrl(currentUrl),
            free_chapters: [],
          }));
        }
      } finally {
        if (active) setLoadingMeta(false);
      }
    };

    void fetchMeta();
    return () => {
      active = false;
    };
  }, [open, sessionId, currentUrl, pageTitle]);

  const isFreeOnlyPlatform = FREE_ONLY_PLATFORMS.has(novelMeta.platform);
  const freeCount = novelMeta.free_chapters.length;
  const platformBadge = PLATFORM_LABELS[novelMeta.platform] ?? { label: '网文平台', color: 'blue' };

  // 开始执行拆书（严格在免费章节范围内抓取真实正文）
  const handleStartDeconstruct = async () => {
    setAnalyzing(true);
    setProgress(10);
    setProgressText('正在定位免费章节并抓取正文…');

    try {
      const targetCount = scope === 'head3' ? 3 : scope === 'head10' ? 10 : 25;
      const chaptersToFetch = novelMeta.free_chapters.slice(0, targetCount);
      const chunks: string[] = [];

      if (chaptersToFetch.length > 0 && webviewController?.executeJavaScript) {
        for (let i = 0; i < chaptersToFetch.length; i += 1) {
          const ch = chaptersToFetch[i];
          setProgress(10 + Math.round(((i + 1) / chaptersToFetch.length) * 35));
          setProgressText(`正在抓取免费章节 (${i + 1}/${chaptersToFetch.length})：${ch.title}`);
          const prose = await webviewController.executeJavaScript<string>(
            buildFetchChapterScript(ch.url, novelMeta.platform),
          );
          if (prose && prose.trim().length > 120) {
            chunks.push(`### ${ch.title}\n${prose.trim()}`);
          }
        }
      } else if (novelMeta.chapter_prose && novelMeta.chapter_prose.length > 300) {
        chunks.push(novelMeta.chapter_prose);
      }

      let textToDeconstruct = chunks.join('\n\n');

      // 非目录页降级：仅在正文页时读取页面正文，避免把目录页杂乱文本送去拆解
      if (!textToDeconstruct && !isFreeOnlyPlatform) {
        try {
          const limitChars = scope === 'head3' ? 12000 : 30000;
          if (!webviewController?.executeJavaScript) {
            const pageContent: any = await webBrowserApi.getTextContent(sessionId, limitChars);
            textToDeconstruct =
              pageContent?.data?.data?.content ?? pageContent?.data?.content ?? pageContent?.content ?? '';
          }
        } catch (err) {
          console.warn('[NovelDeconstructModal] 提取页面正文降级:', err);
        }
      }

      let reportText = '';
      if (!textToDeconstruct && novelMeta.book_id && !isFreeOnlyPlatform) {
        setProgress(50);
        setProgressText('正在解析剧情结构与爽点节奏…');
        const decon = await deconstructBook(novelMeta.book_id, novelMeta.platform, 'L1');
        if (!decon?.genes) throw new Error('拆书未返回报告');
        reportText = JSON.stringify(decon.genes, null, 2);
      } else {
        if (!textToDeconstruct || textToDeconstruct.trim().length < 200) {
          message.warning('未抓取到足够的免费章节正文，请确认当前停留在作品目录页或免费正文页后重试');
          setAnalyzing(false);
          setProgress(0);
          setProgressText('');
          return;
        }
        setProgress(50);
        setProgressText(`已获取 ${chunks.length || 1} 章免费正文，正在拆解剧情结构与爽点节奏…`);
        const decon = await deconstructLocalStream(
          {
            name: novelMeta.title,
            author: novelMeta.author,
            full_text: textToDeconstruct,
            mode: scope === 'head3' ? 'head' : 'full',
          },
          (current, total) => {
            if (total > 0) {
              setProgress(Math.min(95, 50 + Math.round((current / total) * 45)));
            }
          },
        );
        if (!decon?.genes) throw new Error('拆书未返回报告');
        reportText = JSON.stringify(decon.genes, null, 2);
      }

      setProgress(100);
      setProgressText('拆书分析完成！已生成开局钩子与节奏报告。');
      setResultTitle(novelMeta.title);

      const scopeLabel =
        scope === 'head3'
          ? '免费黄金三章'
          : scope === 'head10'
            ? '免费前十章'
            : `免费详细拆解（${chunks.length || '当前'}章）`;

      // 报告本体（genes）归入灵感箱并等落库确认；失败不报成功
      await useInspirationBoxStore.getState().createObject({
        title: `【拆书分析】${novelMeta.title}`,
        user_note: `平台: ${platformBadge.label}\n作者: ${novelMeta.author}\n范围: ${scopeLabel}\n来源网址: ${currentUrl}\n简介: ${novelMeta.intro}`,
        source_type: 'book_analysis',
        evidence: [{ raw_text: reportText, source_work_id: novelMeta.title }],
      });

      message.success('拆书成功，报告已归入灵感箱');
    } catch {
      setProgressText('拆书过程中遇到阻碍，请稍后重试');
      message.error('拆书未完全成功，请稍后再试');
    } finally {
      setAnalyzing(false);
    }
  };

  return (
    <Modal
      open={open}
      onCancel={onClose}
      title={
        <Space>
          <RadarChartOutlined style={{ color: 'var(--ds-primary)' }} />
          <span>拆这本书</span>
        </Space>
      }
      footer={
        <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
          <Button onClick={onClose} disabled={analyzing}>
            {resultTitle ? '完成' : '取消'}
          </Button>
          {!resultTitle ? (
            <Button
              type="primary"
              icon={analyzing ? <LoadingOutlined /> : <ThunderboltOutlined />}
              loading={analyzing}
              disabled={loadingMeta}
              onClick={handleStartDeconstruct}
            >
              开始拆解
            </Button>
          ) : (
            <Button type="primary" onClick={onClose}>
              关闭
            </Button>
          )}
        </div>
      }
      zIndex={DS_Z.modal}
      destroyOnClose
      width={520}
    >
      <div style={{ padding: '8px 0', display: 'flex', flexDirection: 'column', gap: 14 }}>
        <Alert
          type="info"
          showIcon
          description={
            isFreeOnlyPlatform
              ? '自动跳过 VIP 章节，仅在免费章节范围内抓取真实正文并提炼开篇钩子与节奏结构。'
              : '检测到网文页面，可直接剥离广告与网页杂质，抓取免费章节正文并提炼核心卖点。'
          }
        />

        {/* 作品信息卡 */}
        <div
          style={{
            padding: '12px 14px',
            borderRadius: 8,
            background: 'var(--ds-surface-secondary)',
            border: '1px solid var(--ds-border)',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 6 }}>
            <span style={{ fontSize: 15, fontWeight: 600 }}>
              {loadingMeta ? '正在探测作品信息…' : novelMeta.title}
            </span>
            <Tag color={platformBadge.color} style={{ margin: 0, flexShrink: 0 }}>
              {platformBadge.label}
            </Tag>
          </div>
          <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginBottom: 4, display: 'flex', flexWrap: 'wrap', gap: 12 }}>
            <span>作者：{novelMeta.author || '未知'}</span>
            {novelMeta.book_id && <span>ID：{novelMeta.book_id}</span>}
            {freeCount > 0 && (
              <span style={{ color: 'var(--ds-success)' }}>已识别 {freeCount} 章免费章节</span>
            )}
          </div>
          {novelMeta.intro && (
            <Paragraph
              ellipsis={{ rows: 2 }}
              style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', margin: 0 }}
            >
              {novelMeta.intro}
            </Paragraph>
          )}
        </div>

        {/* 拆书范围选择（明确限定免费章节范围） */}
        <div>
          <div style={{ fontSize: 13, fontWeight: 500, marginBottom: 8 }}>
            拆多少章{isFreeOnlyPlatform ? '（仅限免费章节）' : ''}：
          </div>
          <Radio.Group
            value={scope}
            onChange={(e) => setScope(e.target.value)}
            disabled={analyzing}
            style={{ width: '100%' }}
          >
            <Space direction="vertical" style={{ width: '100%' }}>
              <Radio value="head3">
                <span style={{ fontWeight: 500 }}>免费黄金三章</span>
                <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', marginLeft: 8 }}>
                  抓取前 3 章免费正文，看开篇怎么抓人、矛盾冲突与主角人设（推荐）
                </span>
              </Radio>
              <Radio value="head10">
                <span style={{ fontWeight: 500 }}>免费前十章</span>
                <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', marginLeft: 8 }}>
                  抓取前 10 章免费正文，解析主线推进速度与期待感布局
                </span>
              </Radio>
              <Radio value="full">
                <span style={{ fontWeight: 500 }}>免费详细拆解</span>
                <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)', marginLeft: 8 }}>
                  在免费章节内抓取最多 25 章正文，拆解核心卖点与文风（自动跳过付费章节）
                </span>
              </Radio>
            </Space>
          </Radio.Group>
        </div>

        {/* 进度显示区 */}
        {(analyzing || resultTitle) && (
          <div
            style={{
              padding: '12px 14px',
              borderRadius: 8,
              background: 'var(--ds-surface)',
              border: '1px solid var(--ds-border)',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 }}>
              <span style={{ fontSize: 13, fontWeight: 500 }}>
                {resultTitle ? (
                  <span style={{ color: 'var(--ds-success)' }}>
                    <CheckCircleOutlined /> 拆解完成
                  </span>
                ) : (
                  <span>
                    <LoadingOutlined /> 正在拆解…
                  </span>
                )}
              </span>
              <span style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>{progress}%</span>
            </div>
            <Progress percent={progress} showInfo={false} size="small" />
            {progressText && (
              <div style={{ fontSize: 12, color: 'var(--ds-text-secondary)', marginTop: 6 }}>
                {progressText}
              </div>
            )}
          </div>
        )}
      </div>
    </Modal>
  );
}
