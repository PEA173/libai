import React, { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { openBookReadTab } from '@/utils/openBookReadTab';
import {
  Modal,
  Button,
  Input,
  Tag,
  Segmented,
  Dropdown,
  Image,
  App,
  Spin,
  Progress,
  Switch,
} from 'antd';
import {
  ReadOutlined,
  DownloadOutlined,
  BookOutlined,
  MoreOutlined,
  FolderOpenOutlined,
  CopyOutlined,
  ExperimentOutlined,
  FileTextOutlined,
} from '@ant-design/icons';
import {
  getNovelDetailExtended,
  exportNovelEpub,
  exportNovelTxt,
  getDownloadDirPreference,
  setDownloadDirPreference,
  getDownloadSettings,
  updateDownloadSettings,
  downloadWithProgress,
  getDownloadProgress,
  openDownloadFolder,
  importNovelToBookshelf,
  type NovelDetailExtended,
} from '../../api/downloader';
import { NovelReaderModal } from './NovelReaderModal';
import { DS_Z } from '../../design-system/tokens/layers';
import { bookCoverSrc } from '@/utils/cover';

interface FanqieNovelDetailModalProps {
  open: boolean;
  bookId: string;
  initialTitle?: string;
  initialAuthor?: string;
  initialCover?: string;
  onClose: () => void;
  onAddedToBookshelf?: (novelId: string) => void;
  onStartDeconstruct?: (book: any) => void;
}

export const FanqieNovelDetailModal: React.FC<FanqieNovelDetailModalProps> = ({
  open,
  bookId,
  initialTitle = '',
  initialAuthor = '',
  initialCover = '',
  onClose,
  onAddedToBookshelf,
  onStartDeconstruct,
}) => {
  const { message } = App.useApp();
  const navigate = useNavigate();
  const cleanId = String(bookId || '').replace(/^fanqie_/, '');

  const [detail, setDetail] = useState<NovelDetailExtended | null>(null);
  const [loading, setLoading] = useState(false);

  // 下载偏好（默认保存在软件根目录中专门保存下载小说的 novels 文件夹）
  const [saveDir, setSaveDir] = useState('G:\\梨最好食\\梨最好食小说创作软件开发项目\\梨最好食小说创作\\novels');
  const [exportFormat, setExportFormat] = useState<'TXT' | 'EPUB'>('TXT');
  const [filenameTemplate, setFilenameTemplate] = useState('');
  const [includeComments, setIncludeComments] = useState<boolean>(() => {
    try {
      return localStorage.getItem('fanqie_export_include_comments') === 'true';
    } catch (e) {
      console.warn('读取段评导出开关失败:', e);
      return false;
    }
  });

  const [notifyOnFailure, setNotifyOnFailure] = useState(false);

  const handleToggleIncludeComments = (checked: boolean) => {
    setIncludeComments(checked);
    try {
      localStorage.setItem('fanqie_export_include_comments', String(checked));
    } catch (e) {
      console.warn('保存段评导出开关失败:', e);
    }
    void updateDownloadSettings({ export_include_comments: checked }).catch((e) => {
      console.warn('同步段评导出开关到后端失败:', e);
    });
  };

  // 进度与状态
  const [downloading, setDownloading] = useState(false);
  const [downloadPercent, setDownloadPercent] = useState(0);
  const [downloadMsg, setDownloadMsg] = useState('');

  // 阅读器弹窗与阅读进度文本
  const [readerOpen, setReaderOpen] = useState(false);
  const [readProgressText, setReadProgressText] = useState('本机阅读 17 秒');

  const updateReadProgressText = useCallback(() => {
    try {
      const saved = localStorage.getItem(`fanqie_reader_progress_${cleanId}`);
      if (saved) {
        const parsed = JSON.parse(saved);
        if (typeof parsed?.totalSeconds === 'number' && parsed.totalSeconds > 0) {
          const sec = parsed.totalSeconds;
          if (sec < 60) {
            setReadProgressText(`本机阅读 ${sec} 秒`);
          } else if (sec < 3600) {
            setReadProgressText(`本机阅读 ${Math.floor(sec / 60)} 分 ${sec % 60} 秒`);
          } else {
            setReadProgressText(`本机阅读 ${Math.floor(sec / 3600)} 小时 ${Math.floor((sec % 3600) / 60)} 分`);
          }
        } else if (parsed?.chapterNum) {
          setReadProgressText(`已读至第 ${parsed.chapterNum} 章`);
        }
      }
    } catch (err) {
      console.warn('读取本地阅读记录失败:', err);
    }
  }, [cleanId]);

  const fetchDetail = useCallback(async () => {
    if (!cleanId) return;
    setLoading(true);
    try {
      const data = await getNovelDetailExtended(cleanId);
      setDetail(data);
      const title = data.title || initialTitle || '未命名小说';
      const author = data.author || initialAuthor || '佚名';
      setFilenameTemplate(`${title} - ${author}`);
    } catch (e) {
      console.warn('获取扩展详情失败，使用降级数据:', e);
      // 降级使用传入字段
      setDetail({
        book_id: cleanId,
        title: initialTitle || '未知书籍',
        author: initialAuthor || '未知作者',
        cover_url: initialCover || '',
        description: '',
        status: '未知',
        score: '9.0',
        read_count_text: '',
        chapter_count: 0,
        last_chapter_title: '',
        last_chapter_time: 0,
        category: '',
        tags: [],
        offline_available: false,
      });
      setFilenameTemplate(`${initialTitle || '书籍'} - ${initialAuthor || '作者'}`);
    } finally {
      setLoading(false);
    }
  }, [cleanId, initialTitle, initialAuthor, initialCover]);

  // 加载目录设置与阅读进度
  useEffect(() => {
    if (open) {
      void fetchDetail();
      updateReadProgressText();

      getDownloadSettings()
        .then((cfg) => {
          if (cfg?.download_dir) setSaveDir(cfg.download_dir);
          if (typeof cfg?.export_include_comments === 'boolean') {
            setIncludeComments(cfg.export_include_comments);
          }
          if (typeof cfg?.notify_on_download_failure === 'boolean') {
            setNotifyOnFailure(cfg.notify_on_download_failure);
          }
        })
        .catch(() => {
          getDownloadDirPreference()
            .then((res) => {
              if (res?.download_dir) setSaveDir(res.download_dir);
            })
            .catch((err) => {
              console.warn('获取默认下载目录失败:', err);
            });
        });
    }
  }, [open, cleanId, fetchDetail, updateReadProgressText]);

  const handleSelectDirectory = async () => {
    try {
      await openDownloadFolder(saveDir);
      message.success('已在文件管理器中打开当前保存目录');
    } catch (e) {
      console.warn('无法调起本地资源管理器:', e);
      message.info('当前已设置为保存路径，可直接修改输入框调整');
    }
  };

  const handleSaveDirChange = (val: string) => {
    setSaveDir(val);
    void setDownloadDirPreference(val);
  };

  // 点击【阅读】：关闭弹窗并在顶部标签栏独立打开阅读页
  const handleRead = () => {
    if (!cleanId) return;
    onClose();
    openBookReadTab(navigate, {
      bookId: cleanId,
      title: detail?.title || initialTitle || '小说阅读',
    });
  };

  // 点击【下载】
  const handleDownload = async () => {
    if (!cleanId) return;
    setDownloading(true);
    setDownloadPercent(0);
    setDownloadMsg('正在建立连接并准备下载...');
    let pollTimer: any = null;

    try {
      message.loading({ content: '正在创建高速下载任务...', key: 'dl_task' });
      await downloadWithProgress(
        cleanId,
        detail?.title || initialTitle || '未命名书籍',
        detail?.author || initialAuthor,
        detail?.description
      );

      // 启动实时下载进度轮询
      pollTimer = setInterval(async () => {
        try {
          const pRes: any = await getDownloadProgress(cleanId);
          const p = pRes?.data ?? pRes;
          if (p) {
            const pct = Math.min(100, Math.max(0, Math.round(p.percent || 0)));
            setDownloadPercent(pct);
            if (p.message) {
              setDownloadMsg(`${p.message} (${p.current_chapter || 0}/${p.total_chapters || 0})`);
            }
            if (p.status === 'completed' || pct >= 100) {
              if (pollTimer) clearInterval(pollTimer);
              setDownloading(false);
              setDownloadPercent(100);
              message.success({ content: `《${detail?.title || initialTitle}》全本下载完成！`, key: 'dl_task' });
              if (exportFormat === 'TXT') {
                try {
                  await exportNovelTxt(cleanId, {
                    custom_dir: saveDir,
                    custom_filename: filenameTemplate ? `${filenameTemplate}.txt` : undefined,
                  });
                } catch (txtErr) {
                  console.warn('TXT 自动生成失败:', txtErr);
                }
              }
            } else if (p.status === 'failed') {
              if (pollTimer) clearInterval(pollTimer);
              setDownloading(false);
              const errMsg = p.message || '未知错误';
              message.error({ content: `下载中断: ${errMsg}`, key: 'dl_task' });
              if (
                notifyOnFailure &&
                typeof Notification !== 'undefined' &&
                Notification.permission === 'granted'
              ) {
                new Notification(`《${detail?.title || initialTitle || '小说'}》下载失败`, {
                  body: errMsg,
                });
              }
            }
          }
        } catch (pollErr) {
          console.warn('轮询下载进度异常:', pollErr);
        }
      }, 800);

      // 如果选了 EPUB，同步导出
      if (exportFormat === 'EPUB') {
        try {
          const epubRes = await exportNovelEpub(cleanId, {
            custom_dir: saveDir,
            custom_filename: filenameTemplate ? `${filenameTemplate}.epub` : undefined,
            include_comments: includeComments,
          });
          message.success(`EPUB 电子书已同步生成: ${epubRes.file_name}`);
        } catch (epubErr) {
          console.warn('EPUB 自动生成失败:', epubErr);
        }
      }
    } catch (e: any) {
      if (pollTimer) clearInterval(pollTimer);
      setDownloading(false);
      message.error({ content: `下载出错: ${e?.message || '请稍后重试'}`, key: 'dl_task' });
    }
  };

  // 点击【加入书架】
  const handleAddToBookshelf = async () => {
    if (!cleanId) return;
    try {
      message.loading({ content: '正在将作品与章节导入本地工作台书架...', key: 'shelf_task' });
      const res = await importNovelToBookshelf(cleanId, {
        title: detail?.title || initialTitle,
        author: detail?.author || initialAuthor,
        description: detail?.description,
        cover_url: detail?.cover_url || initialCover,
      });

      // 刷新全局小说 Store
      try {
        const { useNovelStore } = await import('../../stores/useNovelStore');
        await useNovelStore.getState().loadNovels();
      } catch (storeErr) {
        console.warn('刷新小说列表失败:', storeErr);
      }

      if (onAddedToBookshelf) {
        onAddedToBookshelf(res.novel_id || cleanId);
      }
      message.success({
        content: `已成功将《${detail?.title || initialTitle}》加入书架！（已导入 ${res.total_chapters} 章节）`,
        key: 'shelf_task',
        duration: 3,
      });
    } catch (err: any) {
      message.error({
        content: `加入书架失败: ${err?.message || '请稍后再试'}`,
        key: 'shelf_task',
      });
    }
  };

  // 更多菜单
  const moreMenuItems = [
    {
      key: 'deconstruct',
      icon: <ExperimentOutlined />,
      label: 'AI 拆书解构',
      onClick: async () => {
        try {
          // 拆书前确保已加入书架
          await importNovelToBookshelf(cleanId, {
            title: detail?.title || initialTitle,
            author: detail?.author || initialAuthor,
            description: detail?.description,
            cover_url: detail?.cover_url || initialCover,
          });
          const { useNovelStore } = await import('../../stores/useNovelStore');
          await useNovelStore.getState().loadNovels();
        } catch (e) {
          console.warn('拆书前入库异常:', e);
        }
        if (onStartDeconstruct && detail) {
          onStartDeconstruct(detail);
        } else {
          message.success(`已为《${detail?.title || initialTitle}》开启 AI 拆书分析！`);
        }
      },
    },
    {
      key: 'export_txt',
      icon: <FileTextOutlined />,
      label: '导出纯文本 (TXT)',
      onClick: async () => {
        try {
          message.loading({ content: '正在导出 TXT...', key: 'exp_txt' });
          await exportNovelTxt(cleanId, {
            custom_dir: saveDir,
            custom_filename: filenameTemplate ? `${filenameTemplate}.txt` : undefined,
          });
          message.success({ content: 'TXT 导出成功！', key: 'exp_txt' });
        } catch (err) {
          console.warn('导出 TXT 失败:', err);
          message.error({ content: 'TXT 导出失败', key: 'exp_txt' });
        }
      },
    },
    {
      key: 'export_epub',
      icon: <BookOutlined />,
      label: '导出电子书 (EPUB)',
      onClick: async () => {
        try {
          message.loading({ content: '正在打包 EPUB...', key: 'exp_epub' });
          const res = await exportNovelEpub(cleanId, {
            custom_dir: saveDir,
            custom_filename: filenameTemplate ? `${filenameTemplate}.epub` : undefined,
            include_comments: includeComments,
          });
          message.success({ content: `EPUB 导出成功: ${res.file_name}`, key: 'exp_epub' });
        } catch (err) {
          console.warn('导出 EPUB 失败:', err);
          message.error({ content: 'EPUB 打包失败', key: 'exp_epub' });
        }
      },
    },
    {
      key: 'copy_id',
      icon: <CopyOutlined />,
      label: '复制书籍 ID',
      onClick: () => {
        navigator.clipboard.writeText(cleanId);
        message.success('书籍 ID 已复制到剪贴板');
      },
    },
  ];

  const formatLastTime = (ts: number) => {
    if (!ts) return '';
    try {
      const d = new Date(ts * 1000);
      return `${d.getFullYear()}/${(d.getMonth() + 1).toString().padStart(2, '0')}/${d.getDate().toString().padStart(2, '0')} ${d.getHours().toString().padStart(2, '0')}:${d.getMinutes().toString().padStart(2, '0')}`;
    } catch {
      return '';
    }
  };

  const [coverBroken, setCoverBroken] = useState(false);

  const rawCover =
    detail?.cover_url ||
    (detail as any)?.coverUrl ||
    initialCover ||
    (cleanId ? `/api/ranking/cover/${encodeURIComponent(cleanId)}` : '');
  const rawAltCover =
    detail?.alt_cover_url ||
    (detail as any)?.altCoverUrl ||
    rawCover;

  const coverSrc = bookCoverSrc(rawCover);
  const altCoverSrc = bookCoverSrc(rawAltCover);

  useEffect(() => {
    setCoverBroken(false);
  }, [coverSrc, cleanId, open]);

  const wordCountText = detail?.word_count
    ? `${(detail.word_count / 10000).toFixed(1)} 万字`
    : '';

  return (
    <>
      <Modal
        open={open}
        onCancel={onClose}
        footer={null}
        width={680}
        zIndex={DS_Z.inPanel}
        styles={{
          body: {
            backgroundColor: 'var(--ds-bg-surface)',
            color: 'var(--ds-text-primary)',
            borderRadius: 12,
            padding: '20px 24px',
            maxHeight: '85vh',
            overflowY: 'auto',
          },
        }}
        title={
          <span style={{ color: 'var(--ds-text-primary)', fontSize: 18, fontWeight: 600 }}>
            详情
          </span>
        }
      >
        {loading ? (
          <div style={{ textAlign: 'center', padding: '60px 0' }}>
            <Spin />
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
            {/* 顶部元数据胶囊区 */}
            <div style={{ display: 'flex', gap: 16, alignItems: 'flex-start' }}>
              {coverSrc && !coverBroken ? (
                <Image
                  src={coverSrc}
                  alt="cover"
                  width={98}
                  height={134}
                  onError={() => setCoverBroken(true)}
                  style={{
                    borderRadius: 6,
                    objectFit: 'cover',
                    boxShadow: '0 4px 12px var(--ds-bg-scrim)',
                    flexShrink: 0,
                  }}
                  preview={false}
                />
              ) : (
                <div
                  style={{
                    width: 98,
                    height: 134,
                    borderRadius: 6,
                    backgroundColor: 'var(--ds-bg-canvas-secondary)',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    color: 'var(--ds-text-tertiary)',
                    flexShrink: 0,
                  }}
                >
                  无封面
                </div>
              )}

              <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: 6 }}>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    <span style={{ fontSize: 18, fontWeight: 700, color: 'var(--ds-text-primary)' }}>
                      {detail?.title || initialTitle}
                    </span>
                    <Tag color="purple" style={{ margin: 0 }}>
                      {(detail as any)?.platform_label || '番茄原创'}
                    </Tag>
                    {(detail as any)?.source_url && (
                      <Button
                        type="link"
                        size="small"
                        style={{ padding: 0, height: 'auto', fontSize: 12 }}
                        onClick={() => window.open((detail as any).source_url, '_blank')}
                      >
                        前往原平台
                      </Button>
                    )}
                  </div>
                  <span style={{ color: 'var(--ds-text-secondary)', fontSize: 13, flexShrink: 0 }}>
                    {detail?.status || '连载中'}
                  </span>
                </div>
                <div style={{ color: 'var(--ds-text-secondary)', fontSize: 14 }}>
                  {detail?.author || initialAuthor}
                </div>

                {/* 状态与标签 Pills（严格对齐原版详情页） */}
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginTop: 2 }}>
                  {wordCountText && (
                    <Tag style={{ backgroundColor: 'var(--ds-bg-canvas-secondary)', color: 'var(--ds-text-primary)', border: '1px solid var(--ds-border-default)', margin: 0 }}>
                      {wordCountText}
                    </Tag>
                  )}
                  {detail?.chapter_count ? (
                    <Tag style={{ backgroundColor: 'var(--ds-bg-canvas-secondary)', color: 'var(--ds-text-primary)', border: '1px solid var(--ds-border-default)', margin: 0 }}>
                      {detail.chapter_count} 章
                    </Tag>
                  ) : null}
                  {detail?.score && detail.score !== '0.0' && (
                    <Tag color="purple" style={{ margin: 0 }}>
                      评分 {detail.score}
                    </Tag>
                  )}
                  {detail?.read_count_text && (
                    <Tag style={{ backgroundColor: 'var(--ds-bg-canvas-secondary)', color: 'var(--ds-text-primary)', border: '1px solid var(--ds-border-default)', margin: 0 }}>
                      {detail.read_count_text}
                    </Tag>
                  )}
                  {(detail?.tags || []).slice(0, 6).map((t) => (
                    <Tag key={t} style={{ backgroundColor: 'var(--ds-bg-canvas-secondary)', color: 'var(--ds-text-secondary)', border: '1px solid var(--ds-border-default)', margin: 0 }}>
                      {t}
                    </Tag>
                  ))}
                  <Tag style={{ backgroundColor: 'var(--ds-bg-canvas-secondary)', color: 'var(--ds-text-primary)', border: '1px solid var(--ds-border-default)', margin: 0 }}>
                    书籍 ID {cleanId}
                  </Tag>
                  <Tag style={{ backgroundColor: 'var(--ds-bg-canvas-secondary)', color: 'var(--ds-text-primary)', border: '1px solid var(--ds-border-default)', margin: 0 }}>
                    {readProgressText}
                  </Tag>
                  <Tag style={{ backgroundColor: 'var(--ds-bg-canvas-secondary)', color: 'var(--ds-text-secondary)', border: '1px solid var(--ds-border-default)', margin: 0 }}>
                    官方进度待同步
                  </Tag>
                  <Tag
                    style={{
                      backgroundColor: detail?.offline_available ? 'var(--ds-status-success-bg)' : 'var(--ds-bg-canvas-secondary)',
                      color: detail?.offline_available ? 'var(--ds-status-success-fg)' : 'var(--ds-text-secondary)',
                      border: '1px solid var(--ds-border-default)',
                      margin: 0,
                    }}
                  >
                    {detail?.offline_available ? '离线可读' : '在线可读'}
                  </Tag>
                </div>

                {/* 最新章节 */}
                <div style={{ color: 'var(--ds-text-secondary)', fontSize: 13, marginTop: 2 }}>
                  最新章节 {detail?.last_chapter_title || '全本收录'}{' '}
                  {formatLastTime(detail?.last_chapter_time || 0)}
                </div>
              </div>
            </div>

            {/* 另一版本封面卡片（双封面说明框） */}
            <div
              style={{
                display: 'flex',
                gap: 14,
                padding: '12px 16px',
                borderRadius: 8,
                border: '1px dashed var(--ds-border-strong)',
                backgroundColor: 'var(--ds-bg-canvas)',
                alignItems: 'center',
              }}
            >
              <div style={{ textAlign: 'center', flexShrink: 0 }}>
                {altCoverSrc ? (
                  <Image
                    src={altCoverSrc}
                    width={46}
                    height={64}
                    style={{ borderRadius: 4, objectFit: 'cover' }}
                    preview={false}
                  />
                ) : (
                  <div
                    style={{
                      width: 46,
                      height: 64,
                      borderRadius: 4,
                      backgroundColor: 'var(--ds-bg-canvas-secondary)',
                    }}
                  />
                )}
                <div style={{ fontSize: 11, color: 'var(--ds-text-tertiary)', marginTop: 4 }}>
                  另一版本封面
                </div>
              </div>

              <div style={{ color: 'var(--ds-text-secondary)', fontSize: 13, lineHeight: 1.6 }}>
                番茄会给同一本书试用不同的书名和封面，你在番茄 App
                或网页上看到的可能和这里不一样。书籍 ID
                相同就是同一本书，内容完全一样。
                {detail?.original_title && (
                  <span style={{ color: 'var(--ds-interactive-text)', display: 'block', marginTop: 2 }}>
                    （原名：《{detail.original_title}》）
                  </span>
                )}
              </div>
            </div>

            {/* 作品简介 */}
            <div
              style={{
                maxHeight: 120,
                overflowY: 'auto',
                color: 'var(--ds-text-primary)',
                fontSize: 13.5,
                lineHeight: 1.75,
                padding: '8px 4px',
                whiteSpace: 'pre-line',
              }}
            >
              {detail?.description || '暂无作品简介。'}
            </div>

            {/* 保存目录 */}
            <div>
              <div style={{ color: 'var(--ds-text-secondary)', fontSize: 13, marginBottom: 6 }}>
                保存目录
              </div>
              <div style={{ display: 'flex', gap: 10 }}>
                <Button
                  onClick={handleSelectDirectory}
                  style={{
                    backgroundColor: 'var(--ds-bg-canvas-secondary)',
                    borderColor: 'var(--ds-border-strong)',
                    color: 'var(--ds-text-primary)',
                    borderRadius: 6,
                  }}
                  icon={<FolderOpenOutlined />}
                >
                  选择目录
                </Button>
                <Input
                  value={saveDir}
                  onChange={(e) => handleSaveDirChange(e.target.value)}
                  style={{
                    backgroundColor: 'var(--ds-bg-canvas-secondary)',
                    borderColor: 'var(--ds-border-strong)',
                    color: 'var(--ds-text-primary)',
                    borderRadius: 6,
                  }}
                />
              </div>
            </div>

            {/* 导出格式 */}
            <div>
              <div style={{ color: 'var(--ds-text-secondary)', fontSize: 13, marginBottom: 6 }}>
                导出格式
              </div>
              <Segmented
                value={exportFormat}
                onChange={(val) => setExportFormat(val as 'TXT' | 'EPUB')}
                options={['TXT', 'EPUB']}
                style={{
                  backgroundColor: 'var(--ds-bg-canvas-secondary)',
                  color: 'var(--ds-text-primary)',
                  padding: 3,
                }}
              />
            </div>

            {/* 文件名 + 包含段评开关（1:1 对齐截图） */}
            <div>
              <div style={{ color: 'var(--ds-text-secondary)', fontSize: 13, marginBottom: 6 }}>
                文件名
              </div>
              <Input
                value={filenameTemplate}
                onChange={(e) => setFilenameTemplate(e.target.value)}
                style={{
                  backgroundColor: 'var(--ds-bg-canvas-secondary)',
                  borderColor: 'var(--ds-border-strong)',
                  color: 'var(--ds-text-primary)',
                  borderRadius: 6,
                }}
              />
              <div style={{ color: 'var(--ds-text-primary)', fontSize: 12, fontWeight: 600, marginTop: 4 }}>
                .{exportFormat.toLowerCase()}
              </div>
              <div style={{ color: 'var(--ds-text-tertiary)', fontSize: 12, marginTop: 4 }}>
                默认按“导出文件名格式”生成；在这里改名只影响这一本，扩展名会自动加上。
              </div>

              {/* 包含段评开关 */}
              <div
                style={{
                  marginTop: 12,
                  padding: '10px 14px',
                  borderRadius: 8,
                  backgroundColor: 'var(--ds-bg-canvas)',
                  border: '1px solid var(--ds-border-default)',
                  display: 'flex',
                  flexDirection: 'column',
                  alignItems: 'center',
                  gap: 6,
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                  <Switch checked={includeComments} onChange={handleToggleIncludeComments} />
                  <span style={{ color: 'var(--ds-text-primary)', fontSize: 14, fontWeight: 500 }}>
                    包含段评
                  </span>
                </div>
                <span style={{ color: 'var(--ds-text-tertiary)', fontSize: 12 }}>
                  开启后导出电子书或阅读时同步加载官方段评，也可在阅读器正文右侧直接点击段评气泡查看。
                </span>
              </div>
            </div>

            {/* 下载进度条与动态消息 */}
            {downloading && (
              <div style={{ marginBottom: 6 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, marginBottom: 4 }}>
                  <span style={{ color: 'var(--ds-text-secondary)' }}>
                    {downloadMsg || '正在高速下载并解析正文...'}
                  </span>
                  <span style={{ color: 'var(--ds-interactive-text)', fontWeight: 600 }}>{downloadPercent}%</span>
                </div>
                <Progress
                  percent={downloadPercent}
                  status="active"
                  showInfo={false}
                  strokeColor="var(--ds-interactive-bg)"
                  trailColor="var(--ds-bg-canvas-secondary)"
                />
              </div>
            )}

            {/* 底部四动作栏 */}
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: '1.2fr 1fr 1fr 0.8fr',
                gap: 12,
                marginTop: 4,
              }}
            >
              <Button
                type="primary"
                size="large"
                icon={<ReadOutlined />}
                onClick={handleRead}
                style={{
                  backgroundColor: 'var(--ds-interactive-bg)',
                  borderColor: 'var(--ds-interactive-bg)',
                  color: 'var(--ds-text-on-brand)',
                  fontWeight: 600,
                  borderRadius: 6,
                }}
              >
                阅读
              </Button>

              <Button
                size="large"
                icon={<DownloadOutlined />}
                onClick={handleDownload}
                loading={downloading}
                style={{
                  backgroundColor: 'var(--ds-bg-canvas-secondary)',
                  borderColor: 'var(--ds-border-strong)',
                  color: 'var(--ds-text-primary)',
                  borderRadius: 6,
                }}
              >
                下载
              </Button>

              <Button
                size="large"
                icon={<BookOutlined />}
                onClick={handleAddToBookshelf}
                style={{
                  backgroundColor: 'var(--ds-bg-canvas-secondary)',
                  borderColor: 'var(--ds-border-strong)',
                  color: 'var(--ds-text-primary)',
                  borderRadius: 6,
                }}
              >
                加入书架
              </Button>

              <Dropdown menu={{ items: moreMenuItems }} trigger={['click']}>
                <Button
                  size="large"
                  icon={<MoreOutlined />}
                  style={{
                    backgroundColor: 'var(--ds-bg-canvas-secondary)',
                    borderColor: 'var(--ds-border-strong)',
                    color: 'var(--ds-text-primary)',
                    borderRadius: 6,
                  }}
                >
                  更多
                </Button>
              </Dropdown>
            </div>
          </div>
        )}
      </Modal>

      {/* 阅读器全屏层 */}
      <NovelReaderModal
        open={readerOpen}
        novelId={cleanId}
        bookTitle={detail?.title || initialTitle || '小说阅读'}
        onClose={() => {
          setReaderOpen(false);
          updateReadProgressText();
        }}
      />
    </>
  );
};
