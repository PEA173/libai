import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  App,
  Card,
  Button,
  List,
  Input,
  Tag,
  Typography,
  Empty,
  Modal,
  Space,
  Divider,
  message,
  Alert,
  Select,
  Spin,
  Form,
  Tooltip,
  Upload,
  Progress,
} from 'antd';
/* T-388：面板尺寸统一约束（不许再写死超过 640 的宽度） */
import { panelWidth } from '@/design-system/layout/panelBounds';
import {
  ReloadOutlined,
  EyeOutlined,
  CopyOutlined,
  FileTextOutlined,
  DownloadOutlined,
  PlayCircleOutlined,
  BulbOutlined,
  ClockCircleOutlined,
  CheckCircleFilled,
  CloseCircleOutlined,
  InboxOutlined,
  FolderOpenOutlined,
} from '@ant-design/icons';
import { useParams } from 'react-router-dom';
import { deconstructBook, deconstructBatch, deconstructFull, deconstructLocalStream } from '@/api/inspiration';
import { parseBookIds, deconstructDisplayTitle } from '@/utils/incubationAdaptive';
import { getDeconstructHistory } from '@/api/incubate';
import { DeconAssetsCards } from '@/lib/deconAssets';
import { useDownloadStore } from '@/stores/useNovelDownloadStore';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { useSettingsStore } from '@/stores/useSettingsStore';
import type { CartBookItem } from '@/api/inspiration';

const { Title, Text } = Typography;

interface DeconstructBook {
  id: string;
  title: string;
  author: string;
  platform: string;
  status: 'pending' | 'processing' | 'completed' | 'failed';
  progress: number;
  result?: any;
  coverage?: any;
  error?: string;
  task_id?: string;
  created_at?: string;
}

interface BookAnalysisSourceProcessorProps {
  sourceKey: 'book_analysis';
  onComplete: () => void;
  project: any;
}

type PlatformType = 'fanqie' | 'qidian' | 'hongxiu' | 'jjwxc';

const PLATFORM_OPTIONS: { value: PlatformType; label: string }[] = [
  { value: 'fanqie', label: '番茄小说' },
  { value: 'qidian', label: '起点中文网' },
  { value: 'hongxiu', label: '红袖读书' },
  { value: 'jjwxc', label: '晋江文学城' },
];

export const BookAnalysisSourceProcessor: React.FC<BookAnalysisSourceProcessorProps> = ({
  onComplete,
  project,
}) => {
  const { projectId: routeProjectId } = useParams<{ projectId: string }>();
  const projectId = routeProjectId || project?.project_id;
  const { modal } = App.useApp();
  const appendSourceCards = useIncubationStore((s) => s.appendSourceCards);
  const [books, setBooks] = useState<DeconstructBook[]>([]);
  const [loading, setLoading] = useState(false);
  const [selectedBook, setSelectedBook] = useState<DeconstructBook | null>(null);
  const [showDetailModal, setShowDetailModal] = useState(false);
  // 按 ID 拆书后端只看简介/分类（所谓 L2 深度此前与 L1 同路、假档位）；
  // 真读正文的深度拆走上传 txt / 全文拆解。档位选择器下线，不再假装。
  const resolution = 'L1' as const;
  const [batchPlatform, setBatchPlatform] = useState<PlatformType>('fanqie');
  const [batchGender, setBatchGender] = useState<'male' | 'female'>(
    project?.blueprint?.channel === 'female' ? 'female' : 'male',
  );
  const [batchBooks, setBatchBooks] = useState<string>('');
  /* 上传位置：选择书籍清单 / 拆书素材文件，识别书籍 ID 后预填批量拆解 */
  const [uploadedFiles, setUploadedFiles] = useState<string[]>([]);
  
  // 单本拆解受控表单状态
  const [singleForm, setSingleForm] = useState<{
    bookId: string;
    title: string;
    author: string;
    platform: PlatformType;
  }>({
    bookId: '',
    title: '',
    author: '',
    platform: 'fanqie',
  });
  
  // 进度轮询定时器：统一放 ref，避免 effect 依赖它造成重复拉取与重复轮询
  const pollingTasksRef = useRef<Record<string, NodeJS.Timeout>>({});
  // startPolling 放 ref，供 loadCachedResults 调用，避免两个 useCallback 互相依赖
  const startPollingRef = useRef<(taskId: string, bookId: string) => void>(() => {});
  // loadCachedResults 同样放 ref，供 startPolling 内部完成后回调刷新
  const loadCachedResultsRef = useRef<() => void>(() => {});

  // 启动进度轮询
  const startPolling = useCallback((taskId: string, bookId: string) => {
    // 清除已存在的定时器（同一任务不重复起轮询）
    const existing = pollingTasksRef.current[taskId];
    if (existing) clearInterval(existing);

    const timer = setInterval(async () => {
      try {
        const res = await getDeconstructHistory({ task_id: taskId });
        const data = res?.data ?? res;
        const task = Array.isArray(data) ? data[0] : (data?.items?.[0] || data);
        
        if (task) {
          const newStatus = task.status === 'completed' ? 'completed' : 
                           task.status === 'failed' ? 'failed' : 'processing';
          const newProgress = task.progress || (newStatus === 'completed' ? 100 : 0);
          
          setBooks(prev => prev.map(b => 
            b.id === bookId 
              ? { ...b, status: newStatus, progress: newProgress, result: task.genes || task.result, error: task.error }
              : b
          ));
          
          // 任务完成或失败，停止轮询
          if (newStatus !== 'processing') {
            clearInterval(timer);
            delete pollingTasksRef.current[taskId];
            
            if (newStatus === 'completed') {
              message.success(`《${bookId}》拆解完成`);
              loadCachedResultsRef.current(); // 刷新列表获取完整结果
            } else if (newStatus === 'failed') {
              message.error(`《${bookId}》拆解失败: ${task.error || '未知错误'}`);
            }
          }
        }
      } catch (e) {
        console.error('轮询失败:', e);
      }
    }, 3000); // 每3秒轮询一次
    
    pollingTasksRef.current[taskId] = timer;
  }, []);

  // 供 loadCachedResults 调用（两者互相引用，用 ref 打破循环依赖）
  startPollingRef.current = startPolling;

  const loadCachedResults = useCallback(async () => {
    setLoading(true);
    try {
      // 调用后端获取历史拆解记录
      const res = await getDeconstructHistory({ limit: 50 });
      const data = res?.data ?? res;
      const history = Array.isArray(data) ? data : (data?.items || []);
      
      // 转换为前端格式
      const mapped: DeconstructBook[] = history.map((item: any) => ({
        id: item.book_id || item.id,
        title: item.name || item.title || `Book ${item.book_id}`,
        author: item.author || '未知',
        platform: item.platform || 'fanqie',
        status: item.status === 'completed' ? 'completed' : 
                item.status === 'processing' ? 'processing' :
                item.status === 'failed' ? 'failed' : 'pending',
        progress: item.progress || (item.status === 'completed' ? 100 : 0),
        result: item.genes || item.result,
        coverage: item.coverage,
        error: item.error,
        task_id: item.task_id,
        created_at: item.created_at,
      }));
      
      setBooks(mapped);
      
      // 为进行中的任务启动轮询
      mapped.forEach(book => {
        if (book.status === 'processing' && book.task_id) {
          startPollingRef.current(book.task_id, book.id);
        }
      });
    } catch (e: any) {
      // 历史列表依赖后端能力，取不到时按空历史降级，不打断拆书主流程
      console.warn('拆书历史加载失败（按空历史降级）:', e);
      message.warning('暂时无法读取历史拆解记录，仍可正常发起新的拆解');
    } finally {
      setLoading(false);
    }
  }, []);

  // 两个 useCallback 互相引用，用 ref 打破循环依赖，同时保持两者引用稳定
  loadCachedResultsRef.current = () => {
    void loadCachedResults();
  };

  useEffect(() => {
    loadCachedResults();
    // 清理函数：组件卸载时清除所有轮询
    const timers = pollingTasksRef.current;
    return () => {
      Object.values(timers).forEach(timer => clearInterval(timer));
    };
  }, [loadCachedResults]);

  const handleSingleDeconstruct = async () => {
    const { title, author, platform } = singleForm;
    // 批4C 自适应：粘贴链接自动提取 ID；书名可空（后端按 ID 拆，只作展示）
    const bookId = parseBookIds(singleForm.bookId)[0] ?? singleForm.bookId.trim();
    if (!bookId) {
      message.warning('请填写书籍 ID（也可以直接粘贴书籍链接）');
      return;
    }
    
    const newBook: DeconstructBook = {
      id: bookId,
      title: deconstructDisplayTitle(title, bookId),
      author: author || '未知',
      platform,
      status: 'processing',
      progress: 0,
    };
    setBooks(prev => [newBook, ...prev]);
    
    // 清空表单
    setSingleForm({ bookId: '', title: '', author: '', platform: 'fanqie' });

    try {
      // V26.5: 注册进下载管理（拆书触发的下载可见可查）
      useDownloadStore.getState().registerTask(bookId, deconstructDisplayTitle(singleForm.title, bookId));
      const result = await deconstructBook(bookId, platform, resolution);
      // 后端直接返回结果（同步）
      if (result?.genes) {
        setBooks(prev => prev.map(b => 
          b.id === bookId ? { ...b, status: 'completed', progress: 100, result: result.genes } : b
        ));
        message.success('拆解完成');
      } else {
        setBooks(prev => prev.map(b => 
          b.id === bookId ? { ...b, status: 'failed', error: '未返回拆解结果' } : b
        ));
        message.error('拆解失败：未返回结果');
      }
    } catch (e: any) {
      setBooks(prev => prev.map(b => 
        b.id === bookId ? { ...b, status: 'failed', error: e?.response?.data?.detail || e?.message } : b
      ));
      message.error(`拆解失败: ${e?.response?.data?.detail || e?.message}`);
    }
  };

  const handleBatchDeconstruct = async () => {
    if (!parseBookIds(batchBooks).length) {
      message.warning('请填写书籍 ID（多个可用逗号、空格或换行分隔，也可粘贴链接）');
      return;
    }
    // 批4C 自适应：逗号/空格/换行/粘贴链接混排都认，自动提取去重
    const ids = parseBookIds(batchBooks);
    
    // 平台/频道由作者选（此前写死番茄男频，女频/起点书全被按番茄男频拆）
    const bookItems: CartBookItem[] = ids.map(id => ({
      book_id: id,
      name: `Book ${id}`,
      author: '未知',
      category: '未知',
      gender: batchGender,
      platform: batchPlatform,
      heat: 0,
      cover_url: '',
      description: '',
    }));
    
    const newBooks = ids.map(id => ({
      id,
      title: `Book ${id}`,
      author: '未知',
      platform: batchPlatform,
      status: 'processing' as const,
      progress: 0,
    }));
    setBooks(prev => [...newBooks, ...prev]);
    setBatchBooks('');

    try {
      // V26.5: 批量拆书的每本书都注册进下载管理
      for (const bi of bookItems) {
        useDownloadStore.getState().registerTask(bi.book_id, bi.name);
      }
      const result = await deconstructBatch(bookItems, resolution);
      // 后端直接返回结果
      if (result?.results) {
        setBooks(prev => prev.map(b => {
          const genes = result.results[b.id];
          return genes ? { ...b, status: 'completed', progress: 100, result: genes } : b;
        }));
        const successCount = Object.keys(result.results).length;
        message.success(`批量拆解完成：成功 ${successCount} 本，失败 ${result.failed?.length || 0} 本`);
      } else {
        message.warning('批量拆解返回空结果');
      }
    } catch (e: any) {
      message.error(`批量拆解失败: ${e?.response?.data?.detail || e?.message}`);
      // 标记失败
      setBooks(prev => prev.map(b => 
        ids.includes(b.id) ? { ...b, status: 'failed', error: e?.response?.data?.detail || e?.message } : b
      ));
    }
  };

  const handleFullDeconstruct = async (bookId: string) => {
    const existing = books.find((b) => b.id === bookId);
    const bookTitle = existing?.title || `Book ${bookId}`;
    const bookAuthor = existing?.author || '未知';
    try {
      const bookItems: CartBookItem[] = [{
        book_id: bookId,
        name: bookTitle,
        author: bookAuthor,
        category: '未知',
        gender: project?.blueprint?.channel === 'female' ? 'female' : 'male',
        platform: (existing?.platform && existing.platform !== 'local' ? existing.platform : batchPlatform) as PlatformType,
        heat: 0,
        cover_url: '',
        description: '',
      }];
      // V26.5: 注册进下载管理
      useDownloadStore.getState().registerTask(bookId, bookTitle);
      const customDeconPrompt = useSettingsStore.getState().deconstructPrompt;
      await deconstructFull(bookItems, customDeconPrompt || undefined);
      message.success(`《${bookTitle}》全文深度拆解完成`);
      loadCachedResults();
    } catch (e: any) {
      message.error(`全文拆解失败: ${e?.response?.data?.detail || e?.message}`);
    }
  };

  // V26.5: 来源分离——扫榜拆书（origin='ranking'）的卡不进「拆书分析」面板的
  // 拆解历史列表。project.ai_content.source_cards 里的归属标记是唯一事实来源。
  const rankingOriginBookIds = (() => {
    const cards = ((project as any)?.ai_content?.source_cards ?? []) as any[];
    return new Set(
      cards
        .filter((c) => c?.type === 'book_analysis' && c?.origin === 'ranking')
        .map((c) => String(c.book_id ?? '')),
    );
  })();
  const visibleBooks = books.filter((b) => !rankingOriginBookIds.has(String(b.id)));

  const handleView = (book: DeconstructBook) => {
    setSelectedBook(book);
    setShowDetailModal(true);
  };

  const handleAddToPool = async (book: DeconstructBook) => {
    if (!book.result) return;
    try {
      // 结构化存储：不再使用字符串拼接；走 store 原子追加防丢卡
      const sourceCard = {
        type: 'book_analysis' as const,
        id: `bk_${book.id}_${Date.now().toString(36)}`,
        book_id: book.id,
        book_title: book.title,
        book_author: book.author,
        platform: book.platform,
        resolution,
        // V26.5: 来源标记——用户上传/手动拆书，归属「拆书分析」面板
        origin: 'upload',
        genes: book.result,
        // V26.3: 覆盖报告（含实体/关系/伏笔/角色轨迹）随卡入库，
        // 扫榜面板/排行榜的知识资产展示与这里读取同一份
        coverage: (book as any).coverage || undefined,
        added_at: new Date().toISOString(),
      };

      const appended = await appendSourceCards(projectId!, [sourceCard as any]);
      if (!appended.ok) {
        message.error(`加入失败：${appended.reason ?? '素材未写入项目'}`);
        return;
      }
      message.success('已加入素材库（结构化存储）');
    } catch (e: any) {
      message.error(`加入失败: ${e?.message || String(e)}`);
    }
  };

  const handleDownloadResult = async (book: DeconstructBook) => {
    if (!book.result) return;
    const blob = new Blob([JSON.stringify(book.result, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${book.title}_deconstruct.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleComplete = () => {
    const hasValidResults = books.some(b => b.status === 'completed' && b.result);
    if (!hasValidResults) {
      // 内嵌 WebView 会静默拦截 window.confirm（直接返回 undefined），于是这个
      // "跳过"永远走取消分支，点完成像没反应——确认门一律用 antd 的 modal 实例。
      modal.confirm({
        title: '暂无有效拆书分析结果',
        content: '确定要跳过这一步吗？跳过不会写入任何拆解结论，之后可回到本阶段补做。',
        okText: '仍要跳过',
        cancelText: '留在这一步',
        onOk: () => onComplete(),
      });
      return;
    }
    onComplete();
  };

  const getStatusColor = (status: string) => {
    switch (status) {
      case 'processing': return 'processing';
      case 'completed': return 'success';
      case 'failed': return 'error';
      default: return 'default';
    }
  };

  const getStatusIcon = (status: string) => {
    switch (status) {
      case 'processing': return <Spin size="small" />;
      case 'completed': return <CheckCircleFilled style={{ color: 'var(--ds-success-500)' }} />;
      case 'failed': return <CloseCircleOutlined style={{ color: 'var(--ds-error-500)' }} />;
      default: return <ClockCircleOutlined style={{ color: 'var(--ds-neutral-300)' }} />;
    }
  };

  /** 从上传文件内容中提取书籍 ID（JSON 数组 / book_id 字段 / 每行一个 ID） */
  const extractBookIds = (text: string): string[] => {
    const ids = new Set<string>();
    try {
      const json = JSON.parse(text);
      const arr = Array.isArray(json) ? json : (Array.isArray(json.books) ? json.books : []);
      arr.forEach((b: any) => {
        const bid = typeof b === 'string' ? b : (b?.book_id ?? b?.id ?? b?.bookId);
        if (typeof bid === 'string' || typeof bid === 'number') ids.add(String(bid).trim());
      });
    } catch {
      /* 非 JSON，走纯文本行解析 */
    }
    text.split(/\r?\n/)
      .map((l) => l.trim())
      .filter((l) => /^\d+([,，、\s]\d+)*$/.test(l))
      .forEach((l) => l.split(/[,，、\s]+/).forEach((id) => ids.add(id)));
    return Array.from(ids).slice(0, 50);
  };

  /** 打开资源管理器选择本地小说 txt 的隐藏文件输入 */
  const localFileInputRef = useRef<HTMLInputElement>(null);
  // 正在本地拆解的书名（用于 loading 态）
  const [localAnalyzing, setLocalAnalyzing] = useState<string | null>(null);
  // 本地拆解已用时（秒）——L2 深度拆解耗时较长，给用户可感知的进度
  const [localSeconds, setLocalSeconds] = useState(0);
  // 全本分块进度：{ current, total, chars }——total>0 说明走的是分块全本模式
  const [localProgress, setLocalProgress] = useState<{
    current: number;
    total: number;
    chars: number;
  }>({ current: 0, total: 0, chars: 0 });
  // 当前正在拆解的章节（如「第12章 风雪夜 ~ 第15章 孤城」）
  const [localChapter, setLocalChapter] = useState('');
  // 模型思考增量尾段（流式回调，约 2 秒一跳）
  const [localThinking, setLocalThinking] = useState('');

  /** 根据书名粗判分类，供本地拆解的 tag 兜底 */
  const guessCategory = useCallback((name: string): string => {
    if (/末世|末日|废土|丧尸|灾变/.test(name)) return '末世';
    if (/星际|机甲|科幻|宇宙|异星/.test(name)) return '科幻';
    if (/都市|高武|直播|首富/.test(name)) return '都市';
    if (/玄幻|仙侠|修仙|宗门/.test(name)) return '玄幻';
    if (/游戏|竞技|副本/.test(name)) return '游戏';
    if (/悬疑|推理|探案/.test(name)) return '悬疑';
    if (/历史|朝堂|穿越|三国/.test(name)) return '历史';
    return '';
  }, []);

  /** 判断是否为「小说正文」而非「书籍 ID 清单」：正文足够长，或含章节目录特征 */
  const isNovelText = useCallback((text: string): boolean => {
    if (text.length >= 3000) return true;
    return /第\s*[0-9一二三四五六七八九十百千零]+[章节回卷]\s*/.test(text);
  }, []);

  /** 读取本地小说 txt 正文并提交后端做 L2 真实文本拆解 */
  const handleLocalNovel = useCallback(async (file: File) => {
    if (!file) return;
    const name = file.name.replace(/\.txt$/i, '').trim();
    const author = ''; // txt 文件名一般不含作者；可由用户后续在【单本拆解】用书名补全
    const text = (await file.text()).trim();
    if (!text || text.length < 200) {
      message.warning(`「${file.name}」内容过短，无法拆解`);
      return;
    }
    // 全书规模提示：字数 + 章节数
    const chapterCount = (text.match(/第\s*[0-9零一二三四五六七八九十百千两]+\s*[章节]/g) || []).length;
    setLocalAnalyzing(name);
    setLocalSeconds(0);
    setLocalProgress({ current: 0, total: 0, chars: text.length });
    setLocalChapter('');
    setLocalThinking('');
    const startedAt = Date.now();
    const timer = setInterval(
      () => setLocalSeconds(Math.round((Date.now() - startedAt) / 1000)),
      1000,
    );
    try {
      // 走流式端点：全本按章节分块逐块分析，SSE 推送「第 i/N 块」真实进度 + 思考增量
      const result = await deconstructLocalStream(
        {
          name,
          author,
          category: guessCategory(name),
          full_text: text,
          mode: 'full',
        },
        (current, total, chars, chapter) => {
          setLocalProgress({ current, total, chars });
          if (chapter) setLocalChapter(chapter);
        },
        undefined,
        (chapter, tail) => {
          if (chapter) setLocalChapter(chapter);
          setLocalThinking(tail);
        },
      );
      const genes = result?.genes;
      if (!genes) {
        message.error('拆解未返回结果，请重试');
        return;
      }
      const entry: DeconstructBook = {
        id: result?.book_id || `local_${name}`,
        title: name,
        author: author || '本地 txt',
        platform: 'local',
        status: 'completed',
        progress: 100,
        result: genes,
        coverage: result?.coverage,
        created_at: new Date().toISOString(),
      };
      setBooks((prev) => [entry, ...prev]);
      const blocks = result?.coverage?.chunks || localProgress.total;
      const cov = result?.coverage;
      const cachedNote = cov?.cached_chunks && cov.cached_chunks > 0
        ? `，其中 ${cov.cached_chunks} 段命中缓存（未再消耗 token）`
        : '';
      const summary =
        `《${name}》全本拆解完成：${(text.length / 10000).toFixed(1)} 万字`
        + (chapterCount ? ` / ${chapterCount} 章` : '')
        + (blocks > 1 ? `，分 ${blocks} 段分析后汇总` : '')
        + cachedNote
        + `，生成 ${genes.trope_tags?.length || 0} 个套路标签，可点「加入素材库」写入孵化素材`;
      if (cov?.truncated) {
        // 超出可处理上限时如实告知，不假装覆盖了全文
        message.warning({
          content: `${summary}。注意：该书超出单次可处理上限，本次只覆盖前 ${(cov.covered_chars / 10000).toFixed(1)} 万字（${Math.round((cov.covered_chars / cov.chars) * 100)}%）`,
          duration: 8,
        });
      } else {
        message.success(summary);
      }
    } catch (e: any) {
      message.error(`本地拆解失败: ${e?.response?.data?.detail || e?.message || '未知错误'}`);
    } finally {
      clearInterval(timer);
      setLocalSeconds(0);
      setLocalAnalyzing(null);
      setLocalProgress({ current: 0, total: 0, chars: 0 });
      setLocalChapter('');
      setLocalThinking('');
    }
  }, [deconstructLocalStream, guessCategory, message]);

  const handleBeforeUpload = (file: File) => {
    const reader = new FileReader();
    reader.onload = async () => {
      const text = String(reader.result || '');
      setUploadedFiles((prev) => (prev.includes(file.name) ? prev : [...prev, file.name]));
      // 小说正文（长文本/含章节目录）→ 直接做本地 L2 真实文本拆解
      if (isNovelText(text)) {
        await handleLocalNovel(file);
        return;
      }
      // 否则视作书籍 ID 清单 / 参考文本
      const ids = extractBookIds(text);
      if (ids.length > 0) {
        setBatchBooks((prev) => (prev.trim() ? `${prev.trim()},${ids.join(',')}` : ids.join(',')));
        message.success(`已从「${file.name}」读取 ${ids.length} 本书籍 ID 并填入批量拆解`);
      } else {
        message.info(`已选择「${file.name}」作为拆书素材参考（未识别到书籍 ID，可手动填写或作为参考文本）`);
      }
    };
    reader.readAsText(file);
    return false; // 阻止自动上传：拆书复用后端 deconstruct 接口，文件本地解析后喂给已有流程
  };

  return (
    <div style={{ padding: '8px 0' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10, flexWrap: 'wrap' }}>
        <BulbOutlined style={{ color: 'var(--ds-accent)', fontSize: 16 }} />
        <Title level={4} style={{ margin: 0 }}>拆书分析</Title>
        <Tag color="cyan" style={{ margin: 0, fontSize: 11 }}>来源处理 · 真实接入</Tag>
      </div>
      <Text type="secondary" style={{ fontSize: 13, display: 'block', marginBottom: 16 }}>
        对已有书籍进行结构化拆解。按 ID 拆只看简介与分类；要读正文深度拆，请上传 txt 或用全文拆解。结果将作为素材库素材进入后续孵化阶段。
      </Text>

      {/* 上传位置：选择书籍清单 / 拆书素材文件 */}
      <Card style={{ marginBottom: 16 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8, flexWrap: 'wrap' }}>
          <InboxOutlined style={{ color: 'var(--ds-info-bright)', fontSize: 15 }} />
          <Title level={5} style={{ margin: 0, fontSize: 14 }}>上传拆书素材</Title>
          <Text type="secondary" style={{ fontSize: 12 }}>
            选择本地小说 txt 正文，或书籍 ID 清单（JSON / 每行一个 ID）
          </Text>
        </div>
        {/* 显式「打开资源管理器」入口：触发原生系统文件选择框 */}
        <input
          ref={localFileInputRef}
          type="file"
          accept=".txt,.json,.md,.csv,text/plain,application/json"
          multiple
          style={{ display: 'none' }}
          onChange={(e) => {
            const files = Array.from(e.target.files || []);
            files.forEach(handleBeforeUpload);
            if (e.target) e.target.value = ''; // 允许重复选择同一文件
          }}
        />
        <Space style={{ marginBottom: 12 }} wrap>
          <Button
            type="primary"
            icon={<FolderOpenOutlined />}
            loading={!!localAnalyzing}
            onClick={() => localFileInputRef.current?.click()}
          >
            {localAnalyzing
              ? `正在拆解《${localAnalyzing}》… ${localSeconds}s`
              : '打开资源管理器选择小说 TXT'}
          </Button>
          {/* 全本分析进度：显示真实「第 i/N 段」+ 当前章节名，而不是让用户干等 */}
          {localAnalyzing && localProgress.total > 0 && (
            <div style={{ flex: 1, minWidth: 220 }}>
              <Progress
                size="small"
                percent={Math.round((localProgress.current / localProgress.total) * 100)}
                status={localProgress.current >= localProgress.total ? 'success' : 'active'}
                format={() =>
                  localProgress.current >= localProgress.total
                    ? '正在汇总全书…'
                    : `第 ${localProgress.current}/${localProgress.total} 段`
                }
              />
              <Text type="secondary" style={{ fontSize: 11, display: 'block' }}>
                全本模式：{(localProgress.chars / 10000).toFixed(1)} 万字按章节分 {localProgress.total} 段分析，逐段完成后汇总为一份全书拆解报告
              </Text>
              {localChapter && (
                <Text style={{ fontSize: 11, display: 'block', color: 'var(--ds-accent, var(--ds-brand-500))' }}>
                  正在拆解：{localChapter}
                </Text>
              )}
              {localThinking && (
                <Text
                  type="secondary"
                  style={{ fontSize: 11, display: 'block', whiteSpace: 'pre-wrap', wordBreak: 'break-all', lineHeight: '16px', marginTop: 2 }}
                >
                  💭 {localThinking}
                </Text>
              )}
            </div>
          )}
          <Upload.Dragger
            accept=".txt,.json,.md,.csv,text/plain,application/json"
            showUploadList={false}
            multiple
            beforeUpload={handleBeforeUpload}
            style={{ flex: 1, minWidth: 220 }}
          >
            <p className="ant-upload-drag-icon">
              <InboxOutlined style={{ color: 'var(--ds-info-bright)' }} />
            </p>
            <p className="ant-upload-text" style={{ fontSize: 13 }}>或点击 / 拖拽文件到此处上传</p>
            <p className="ant-upload-hint" style={{ fontSize: 12 }}>
              小说 txt 会自动做全文深度拆解；JSON / ID 清单会识别书籍 ID 填入批量拆解
            </p>
          </Upload.Dragger>
        </Space>
        {localAnalyzing && (
          <Alert
            message={
              localProgress.total > 0
                ? `正在全本拆解《${localAnalyzing}》… 第 ${Math.min(localProgress.current + 1, localProgress.total)}/${localProgress.total} 段`
                : `正在深度拆解《${localAnalyzing}》…已用时 ${localSeconds} 秒`
            }
            description={
              localProgress.total > 0
                ? `全书 ${(localProgress.chars / 10000).toFixed(1)} 万字，按章节边界切成 ${localProgress.total} 段逐段分析（已用时 ${localSeconds} 秒），全部完成后再汇总成一份覆盖全书的拆解报告。请保持页面打开。`
                : '深度拆解会分析正文文本，短文本通常十几秒完成。'
            }
            type="info"
            showIcon
            style={{ marginBottom: 8 }}
          />
        )}
        {uploadedFiles.length > 0 && (
          <div style={{ marginTop: 8, fontSize: 12, color: 'var(--ds-muted, var(--ds-neutral-500))' }}>
            已选文件：{uploadedFiles.map(f => <Tag key={f} color="cyan" style={{ marginRight: 6 }}>{f}</Tag>)}
          </div>
        )}
      </Card>

      <Card style={{ marginBottom: 16 }}>
        <Space wrap style={{ marginBottom: 12 }}>
          <Text type="secondary" style={{ fontSize: 12 }}>
            按 ID 拆书只依据简介与分类；深度拆正文请上传 txt
          </Text>
          <Button onClick={loadCachedResults} loading={loading} icon={<ReloadOutlined />}>刷新历史</Button>
        </Space>

        <Alert
          message="单本拆解"
          description="输入书籍 ID（可粘贴链接），启动拆解（只看简介与分类）；书名、作者可不填"
          type="info"
          style={{ marginBottom: 12 }}
        />

        <Form
          layout="inline"
          initialValues={{ platform: 'fanqie' }}
          onValuesChange={(_changed, values) => setSingleForm(prev => ({ ...prev, ...values }))}
        >
          <Space wrap style={{ marginBottom: 12 }}>
            <Form.Item name="bookId" rules={[{ required: true, message: '请输入书籍 ID' }]}>
              <Input placeholder="书籍 ID" style={{ width: 180 }} />
            </Form.Item>
            <Form.Item name="title">
              <Input placeholder="书名（可不填）" style={{ width: 160 }} />
            </Form.Item>
            <Form.Item name="author">
              <Input placeholder="作者（可选）" style={{ width: 140 }} />
            </Form.Item>
            <Form.Item name="platform">
              <Select style={{ width: 140 }} placeholder="选择平台">
                {PLATFORM_OPTIONS.map(opt => (
                  <Select.Option key={opt.value} value={opt.value}>{opt.label}</Select.Option>
                ))}
              </Select>
            </Form.Item>
            <Form.Item>
              <Button
                type="primary"
                htmlType="submit"
                icon={<PlayCircleOutlined />}
                onClick={(e) => {
                  e.preventDefault();
                  handleSingleDeconstruct();
                }}
              >
                启动拆解
              </Button>
            </Form.Item>
          </Space>
        </Form>

        <Divider style={{ margin: '16px 0' }} />

        <Alert
          message="批量拆解"
          description="多个书籍 ID 一键提交批量任务（逗号、空格、换行或粘贴链接都认）；先选这批书的平台与频道（不同平台分批提交）"
          type="info"
          style={{ marginBottom: 12 }}
        />

        <Space direction="vertical" style={{ width: '100%', marginBottom: 12 }}>
          <Space wrap>
            <Text type="secondary" style={{ fontSize: 12 }}>这批书的平台</Text>
            <Select value={batchPlatform} onChange={setBatchPlatform} style={{ width: 140 }}
              options={PLATFORM_OPTIONS} aria-label="批量拆书平台" />
            <Text type="secondary" style={{ fontSize: 12 }}>频道</Text>
            <Select value={batchGender} onChange={setBatchGender} style={{ width: 100 }}
              options={[{ value: 'male', label: '男频' }, { value: 'female', label: '女频' }]}
              aria-label="批量拆书频道" />
          </Space>
          <Input.TextArea
            placeholder="书籍 ID 列表，逗号/空格/换行分隔，也可粘贴链接"
            rows={2}
            value={batchBooks}
            onChange={e => setBatchBooks(e.target.value)}
            style={{ width: '100%' }}
          />
          <Space>
            <Button
              type="primary"
              icon={<PlayCircleOutlined />}
              onClick={handleBatchDeconstruct}
              disabled={!batchBooks.trim()}
            >
              批量提交
            </Button>
            <Button icon={<FileTextOutlined />} onClick={() => {
              // V26.5: 移除 window.prompt（内嵌 WebView 静默失效），复用上方表单的书籍 ID
              const bookId = singleForm.bookId.trim();
              if (!bookId) {
                message.warning('请先在上方填写书籍 ID，再点「单本全文深度拆解」');
                return;
              }
              handleFullDeconstruct(bookId);
            }}>
              单本全文深度拆解
            </Button>
          </Space>
        </Space>
      </Card>

      <Card style={{ marginBottom: 16 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
          <Title level={5} style={{ margin: 0 }}>拆解历史</Title>
          <Button onClick={loadCachedResults} loading={loading} icon={<ReloadOutlined />} size="small">
            刷新
          </Button>
        </div>

        <List
          dataSource={visibleBooks}
          renderItem={book => (
            <List.Item
              actions={[
                book.result && (
                  <Button type="link" size="small" icon={<EyeOutlined />} onClick={() => handleView(book)}>
                    查看结果
                  </Button>
                ),
                book.result && (
                  <Button type="link" size="small" icon={<CopyOutlined />} onClick={() => handleAddToPool(book)}>
                    加入素材库
                  </Button>
                ),
                book.result && (
                  <Button type="link" size="small" icon={<DownloadOutlined />} onClick={() => handleDownloadResult(book)}>
                    下载 JSON
                  </Button>
                ),
                book.status === 'processing' && book.task_id && (
                  <Tooltip title="正在后台处理中，结果将自动刷新">
                    <span style={{ color: 'var(--ds-accent)' }}>
                      <Spin size="small" /> 处理中{book.progress > 0 && book.progress < 100 ? ` ${book.progress}%` : '…'}
                    </span>
                  </Tooltip>
                ),
              ].filter(Boolean)}
            >
              <List.Item.Meta
                title={
                  <Space>
                    <Text strong>{book.title}</Text>
                    <Tag color={book.platform === 'fanqie' ? 'gold' : book.platform === 'qidian' ? 'blue' : book.platform === 'hongxiu' ? 'pink' : book.platform === 'local' ? 'green' : 'cyan'}>
                      {book.platform === 'local' ? '本地上传' : (PLATFORM_OPTIONS.find(p => p.value === book.platform)?.label || book.platform)}
                    </Tag>
                    <Tag color={getStatusColor(book.status)}>{getStatusIcon(book.status)} {book.status}</Tag>
                  </Space>
                }
                description={
                  <Space direction="vertical" style={{ width: '100%' }}>
                    <Text type="secondary">作者: {book.author} | ID: {book.id}</Text>
                    {book.error && <Text type="danger" style={{ fontSize: 12 }}>错误: {book.error}</Text>}
                    {book.created_at && <Text type="secondary" style={{ fontSize: 11 }}>创建: {new Date(book.created_at).toLocaleString()}</Text>}
                  </Space>
                }
              />
            </List.Item>
          )}
          locale={{ emptyText: <Empty description="暂无拆解记录，请在上方输入书籍 ID 启动拆解" /> }}
        />
      </Card>

      <Card>
        <Space>
          <Button
            type="primary"
            onClick={handleComplete}
            style={{ background: 'var(--ds-accent)', borderColor: 'var(--ds-accent)' }}
          >
            完成「拆书分析」处理
          </Button>
        </Space>
      </Card>

      <Modal
        title={`${selectedBook?.title} - 拆解结果`}
        open={showDetailModal}
        onCancel={() => { setShowDetailModal(false); setSelectedBook(null); }}
        width={panelWidth(900)}
        footer={null}
      >
        {selectedBook?.result && (
          <div style={{ padding: 16, maxHeight: 600, overflow: 'auto' }}>
            {/* V26.3: 知识资产结构化展示（与扫榜面板/排行榜同一份组件） */}
            <DeconAssetsCards cov={(selectedBook as any).coverage} />
            <Divider plain style={{ fontSize: 12, margin: '8px 0' }}>原始数据</Divider>
            <pre style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word', fontSize: 12 }}>
              {JSON.stringify(selectedBook.result, null, 2)}
            </pre>
          </div>
        )}
      </Modal>
    </div>
  );
};

export default BookAnalysisSourceProcessor;