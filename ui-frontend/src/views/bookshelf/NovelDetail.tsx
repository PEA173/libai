import { useState, useEffect, useCallback } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { Skeleton, Empty, Spin } from 'antd';
import { ArrowLeftOutlined, BookOutlined, PictureOutlined, SettingOutlined } from '@ant-design/icons';
import { useSettingsStore } from '../../stores/useSettingsStore';
import { useNovelStore } from '../../stores/useNovelStore';
import { usePageCapability } from '../../hooks/usePageCapability';
import { novelApi } from '../../api/novel';
import type { NovelDetail as NovelDetailType } from '../../types/models';

export default function NovelDetail() {
  const { id: novelId } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const { theme } = useSettingsStore();
  const { setChaptersDirect } = useNovelStore();
  const isDark = theme === 'dark';

  const [novel, setNovel] = useState<NovelDetailType | null>(null);
  const [loading, setLoading] = useState(true);
  const [isNavigating, setIsNavigating] = useState(false);

  const loadDetail = useCallback(async () => {
    if (!novelId) return;
    setLoading(true);
    try {
      const res = await novelApi.get(novelId);
      if (res.code === 0 && res.data) {
        const raw = res.data as any;
        // 将后端 snake_case 字段转换为前端 camelCase 格式
        const data: NovelDetailType = {
          id: String(raw.id),
          title: raw.title,
          author: raw.author || '',
          genre: raw.genre ? (typeof raw.genre === 'string' ? raw.genre.split(',').filter(Boolean) : raw.genre) : [],
          tags: raw.tags || [],
          status: raw.status || 'draft',
          wordCount: raw.word_count || 0,
          chapterCount: raw.chapter_count || 0,
          createdAt: raw.created_at,
          updatedAt: raw.updated_at,
          description: raw.description,
          coverUrl: raw.cover_url || undefined,
          chapters: (raw.chapters || []).map((ch: any) => ({
            id: String(ch.id),
            novelId: String(novelId),
            volumeId: ch.volume_id || 'vol-1',
            title: ch.title,
            content: ch.content || '',
            wordCount: ch.word_count || 0,
            status: ch.status || 'draft',
            order: ch.chapter_number || 0,
            createdAt: ch.created_at || new Date().toISOString(),
            updatedAt: ch.updated_at || new Date().toISOString(),
            summary: ch.summary,
          })),
        };
        setNovel(data);
        // 预先将章节数据存入 store，避免 ChapterEditor 重复请求
        if (data.chapters?.length) {
          setChaptersDirect(String(novelId), data.chapters);
        }
      }
    } catch (e) {
      console.error('加载详情失败:', e);
    } finally {
      setLoading(false);
    }
  }, [novelId, setChaptersDirect]);

  useEffect(() => {
    loadDetail();
  }, [loadDetail]);

  // V15.0 Agent 页面能力注册
  usePageCapability(
    '/books/:id/detail',
    'NovelDetail',
    'bookshelf',
    [
      { id: 'novel.get_info', description: '获取小说详细信息', type: 'query', permission: 'auto' },
      { id: 'novel.list_chapters', description: '获取章节列表', type: 'query', permission: 'auto' },
      { id: 'novel.open_sidebar', description: '打开侧边栏（大纲/角色/伏笔等）', type: 'ui_control', permission: 'auto' },
      { id: 'novel.continue_write', description: '继续写作（跳转到编辑器）', type: 'navigation', permission: 'auto' },
      { id: 'novel.open_cover_studio', description: '打开封面创作', type: 'navigation', permission: 'auto' },
    ],
    () => [
      { name: 'novel.title', type: 'string', description: '小说标题', value: novel?.title || '' },
      { name: 'novel.chapterCount', type: 'number', description: '章节数', value: novel?.chapters?.length || 0 },
      { name: 'novel.genre', type: 'string', description: '小说类型', value: (novel as any)?.genre || '' },
    ]
  );

  const handleEditChapter = (chapterId: string) => {
    try {
      localStorage.setItem(`lzh_last_chapter_${novelId}`, chapterId);
    } catch (storageErr) {
      console.warn('[NovelDetail] 记忆章节失败:', storageErr);
    }
    navigate(`/chapters/${novelId}?chapter=${chapterId}`);
  };

  const handleBack = () => {
    navigate('/');
  };

  const handleContinueWrite = () => {
    if (isNavigating) return;
    setIsNavigating(true);
    let targetChapterId = '';
    try {
      const remembered = localStorage.getItem(`lzh_last_chapter_${novelId}`);
      if (remembered && novel?.chapters?.some((ch: any) => String(ch.id) === remembered)) {
        targetChapterId = remembered;
      }
    } catch (storageErr) {
      console.warn('[NovelDetail] 读取最后编辑章节失败:', storageErr);
    }
    if (!targetChapterId && novel?.chapters?.length) {
      targetChapterId = String(novel.chapters[novel.chapters.length - 1].id);
    }

    setTimeout(() => {
      if (targetChapterId) {
        navigate(`/chapters/${novelId}?chapter=${targetChapterId}`);
      } else {
        navigate(`/chapters/${novelId}`);
      }
    }, 50);
  };

  // ========== 加载态 ==========
  if (loading) {
    return (
      <div className="px-4 sm:px-8 py-6 max-w-[960px] mx-auto min-h-full">
        <Skeleton active paragraph={{ rows: 8 }} />
      </div>
    );
  }

  // ========== 空态 ==========
  if (!novel) {
    return (
      <div className="px-4 sm:px-8 py-6 text-center">
        <Empty description="作品不存在或已被删除" />
        <button
          onClick={handleBack}
          className="mt-4 px-6 py-2 bg-primary-500 text-white rounded-full text-sm font-medium hover:bg-primary-600 transition-colors"
        >
          返回书架
        </button>
      </div>
    );
  }

  // ========== 番茄风格主题色 ==========
  const bg = isDark ? 'bg-dark-900' : 'bg-white';
  const textPrimary = isDark ? 'text-gray-100' : 'text-gray-900';
  const textSecondary = isDark ? 'text-gray-400' : 'text-gray-500';
  const textMuted = isDark ? 'text-gray-500' : 'text-gray-400';
  const hoverBg = isDark ? 'hover:bg-dark-700' : 'hover:bg-orange-50';

  // 格式化字数
  const formatWordCount = (count: number | undefined) => {
    if (!count) return '0 字';
    if (count >= 10000) {
      return `${(count / 10000).toFixed(1)} 万字`;
    }
    return `${count.toLocaleString()} 字`;
  };

  const chapters = Array.isArray(novel?.chapters) ? novel.chapters : [];

  return (
    <div className="px-4 sm:px-8 py-6 max-w-[1440px] mx-auto min-h-full">
      {/* ====== 返回按钮 ====== */}
      <button
        onClick={handleBack}
        className={`flex items-center gap-1.5 mb-5 text-sm ${textSecondary} hover:text-primary-500 transition-colors`}
      >
        <ArrowLeftOutlined />
        <span>返回书架</span>
      </button>

      {/* ====== 1. 头部区域：封面 + 信息 ====== */}
      <div className={`flex gap-6 items-start p-6 ${bg} rounded-xl shadow-sm ${isDark ? 'shadow-none border border-dark-700' : ''}`}>
        {/* 左侧封面（支持点击直达封面创作） */}
        <div
          onClick={() => navigate(`/cover?novelId=${novel.id}`)}
          className="group relative w-36 sm:w-40 h-48 sm:h-52 flex-shrink-0 rounded-lg overflow-hidden shadow-md cursor-pointer"
          title="点击进入封面创作"
        >
          {novel.coverUrl ? (
            <img
              src={novel.coverUrl}
              alt={novel.title}
              className="w-full h-full object-cover transition-transform duration-300 group-hover:scale-105"
            />
          ) : (
            <div className="w-full h-full bg-gradient-to-br from-primary-500 to-secondary-500 flex items-center justify-center">
              <BookOutlined className="text-4xl text-white/70" />
            </div>
          )}
          <div className="absolute inset-0 bg-black/50 opacity-0 group-hover:opacity-100 transition-opacity flex flex-col items-center justify-center text-white text-xs gap-1.5">
            <PictureOutlined className="text-xl" />
            <span className="font-medium">封面创作</span>
          </div>
        </div>

        {/* 右侧信息区 */}
        <div className="flex-1 min-w-0">
          {/* 书名 */}
          <h1 className={`text-xl sm:text-2xl font-bold ${textPrimary} leading-tight`}>
            {novel.title}
          </h1>

          {/* 作者 - 紧贴书名下方 */}
          {novel.author && (
            <div className={`mt-2 text-sm ${isDark ? 'text-blue-400' : 'text-blue-500'}`}>
              作者：{novel.author}
            </div>
          )}

          {/* 标签行 */}
          <div className="flex flex-wrap gap-2 mt-4">
            {(Array.isArray(novel.genre) && novel.genre.length ? novel.genre : ['男频-传统玄幻']).map((g) => (
              <span
                key={g}
                className={`px-2 py-0.5 border text-xs rounded ${
                  isDark
                    ? 'border-primary-500/30 text-primary-300'
                    : 'border-orange-200 text-orange-500'
                }`}
              >
                {g}
              </span>
            ))}
            <span
              className={`px-2 py-0.5 border text-xs rounded ${
                novel.status === 'completed'
                  ? isDark
                    ? 'border-success-500/30 text-success-400'
                    : 'border-green-200 text-green-600'
                  : isDark
                    ? 'border-accent-500/30 text-accent-400'
                    : 'border-orange-200 text-orange-500'
              }`}
            >
              {novel.status === 'completed' ? '已完结' : '连载中'}
            </span>
          </div>

          {/* 字数统计 */}
          <div className={`mt-4 text-xl font-semibold ${textPrimary}`}>
            {formatWordCount(novel.wordCount)}
            <span className={`text-sm font-normal ${textMuted}`}>
              {' '}/ {novel.chapterCount || chapters.length} 章
            </span>
          </div>

          {/* 操作按钮组 */}
          <div className="flex gap-3 mt-6">
            <button
              onClick={handleContinueWrite}
              disabled={isNavigating}
              className="bg-orange-500 text-white px-6 py-2 rounded-full text-sm font-medium hover:bg-orange-600 transition-colors disabled:opacity-40 disabled:cursor-not-allowed flex items-center gap-2"
            >
              {isNavigating ? (
                <>
                  <Spin size="small" style={{ color: 'white' }} />
                  <span>加载中...</span>
                </>
              ) : (
                chapters.length > 0 ? '继续创作' : '开始写作'
              )}
            </button>
            <button
              onClick={() => navigate(`/cover?novelId=${novel.id}`)}
              className={`px-5 py-2 rounded-full text-sm font-medium transition-colors flex items-center gap-1.5 ${
                isDark
                  ? 'bg-primary-900/40 text-primary-300 border border-primary-500/30 hover:bg-primary-900/60'
                  : 'bg-orange-50 text-orange-600 border border-orange-200 hover:bg-orange-100'
              }`}
            >
              <PictureOutlined />
              <span>封面创作</span>
            </button>
            <button
              onClick={() => navigate(`/books/${novel.id}/settings`)}
              className={`px-5 py-2 rounded-full text-sm font-medium transition-colors flex items-center gap-1.5 ${
                isDark
                  ? 'bg-dark-700 text-gray-300 border border-dark-600 hover:bg-dark-600'
                  : 'bg-gray-100 text-gray-700 border border-gray-200 hover:bg-gray-200'
              }`}
            >
              <SettingOutlined />
              <span>作品设置</span>
            </button>
            <button
              onClick={handleBack}
              className={`px-6 py-2 rounded-full text-sm font-medium transition-colors ${
                isDark
                  ? 'bg-dark-700 text-gray-300 hover:bg-dark-600'
                  : 'bg-gray-100 text-gray-700 hover:bg-gray-200'
              }`}
            >
              返回书架
            </button>
          </div>
        </div>
      </div>

      {/* ====== 2. 简介区 ====== */}
      <div className={`mt-6 p-6 ${bg} rounded-xl shadow-sm ${isDark ? 'shadow-none border border-dark-700' : ''}`}>
        <h2 className={`text-base font-bold ${textPrimary} mb-3`}>作品简介</h2>
        <p className={`text-sm leading-relaxed ${textSecondary} whitespace-pre-line`}>
          {novel.description || '暂无简介'}
        </p>
      </div>

      {/* ====== 3. 目录区域 - 网格布局 ====== */}
      <div className={`mt-6 p-6 ${bg} rounded-xl shadow-sm ${isDark ? 'shadow-none border border-dark-700' : ''}`}>
        <h2 className={`text-base font-bold ${textPrimary} mb-5`}>
          目录 · 共 {chapters.length} 章
        </h2>

        {chapters.length > 0 ? (
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-x-8 gap-y-1">
            {chapters.map((chapter, idx) => (
              <div
                key={chapter.id}
                onClick={() => handleEditChapter(chapter.id)}
                className={`py-2.5 px-2 -mx-2 rounded cursor-pointer truncate text-sm transition-all duration-150
                  ${textSecondary}
                  ${hoverBg}
                  hover:text-orange-500
                `}
                title={chapter.title}
              >
                <span className={textMuted}>{idx + 1}. </span>
                {chapter.title}
              </div>
            ))}
          </div>
        ) : (
          <Empty description="暂无章节" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        )}
      </div>

      {/* 底部留白 */}
      <div className="h-12" />
    </div>
  );
}
