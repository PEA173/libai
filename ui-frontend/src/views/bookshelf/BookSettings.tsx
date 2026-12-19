import React, { useState, useCallback, useEffect, useRef, Suspense } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { usePageCapability } from '../../hooks/usePageCapability';
import {
  Typography,
  Tooltip,
  Form,
  Input,
  Select,
  Button,
  Upload,
  Card,
  Space,
  message,
  Modal,
  Spin,
  Alert,
} from 'antd';
import { showGuidance } from '../../utils/guidance';
import {
  DeleteOutlined,
  QuestionCircleOutlined,
  BookOutlined,
  PictureOutlined,
  WarningOutlined,
  ExportOutlined,
  ImportOutlined,
  ArrowLeftOutlined,
} from '@ant-design/icons';
import { useSettingsStore } from '../../stores/useSettingsStore';
import { useNovelStore } from '../../stores/useNovelStore';
import { exportBook, importBook } from '../../api/book';
import client from '../../api/client';
import { NOVEL_INIT_CONFIG } from '../../data/novelInitConfig';
import NovelBackToIncubation from '../../components/incubation/NovelBackToIncubation';

const { Title, Text, Paragraph } = Typography;
const { TextArea } = Input;

// 主题感知样式函数
function getStyles(_isDark: boolean) {
  return {
    container: {
      padding: 24,
      minHeight: '100%',
      background: 'var(--ds-canvas)',
    },
    header: {
      marginBottom: 24,
      display: 'flex',
      alignItems: 'flex-start',
      justifyContent: 'space-between',
      gap: 16,
    },
    titleRow: {
      display: 'flex',
      alignItems: 'center',
      gap: 8,
    },
    card: {
      background: 'var(--ds-surface-card)',
      border: '1px solid var(--ds-border-subtle)',
      borderRadius: 8,
    },
    dangerCard: {
      background: 'var(--ds-surface-card)',
      border: '1px solid var(--ds-border-subtle)',
      borderRadius: 8,
      marginTop: 24,
    },
    dangerZone: {
      padding: 16,
      borderRadius: 8,
      border: '1px solid var(--ds-error)',
      background: 'var(--ds-error-bg)',
    },
    coverArea: {
      display: 'flex',
      alignItems: 'center',
      gap: 16,
    },
    coverPlaceholder: {
      width: 120,
      height: 160,
      borderRadius: 8,
      background: 'var(--ds-surface-hover)',
      border: '2px dashed var(--ds-border)',
      display: 'flex',
      flexDirection: 'column',
      alignItems: 'center',
      justifyContent: 'center',
      cursor: 'pointer',
      flexShrink: 0,
    },
    inputDark: {
      background: 'var(--ds-surface)',
      borderColor: 'var(--ds-border)',
      color: 'var(--ds-text-primary)',
    },
    textPrimary: 'var(--ds-text-primary)',
    textSecondary: 'var(--ds-text-secondary)',
    textTertiary: 'var(--ds-text-tertiary)',
    buttonSecondary: {
      background: 'var(--ds-surface-hover)',
      borderColor: 'var(--ds-border)',
      color: 'var(--ds-text-primary)',
    },
  };
}

const bookTypes = NOVEL_INIT_CONFIG.genres.map((g) => ({ value: g, label: g }));

/**
 * AI 封面创作（/cover）内嵌进本页：封面是「作品的属性」，不是独立功能。
 * 懒加载——不点开就不下载这 1400 行组件。
 */
const CoverStudio = React.lazy(() => import('../cover/CoverStudio'));

export default function BookSettings() {
  const [form] = Form.useForm();
  const [selectedTags, setSelectedTags] = useState<string[]>([]);
  const [coverUrl, setCoverUrl] = useState<string>('');
  /** AI 封面创作是否展开（默认收起：进来只为改封面的用户不该先看到一整屏生成器） */
  const [showCoverStudio, setShowCoverStudio] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [importing, setImporting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [savedAt, setSavedAt] = useState('');
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const selectedTagsRef = useRef<string[]>([]);
  selectedTagsRef.current = selectedTags;

  usePageCapability(
    '/books/:id/settings',
    'BookSettings',
    'bookshelf',
    [
      { id: 'book_settings.view', description: '查看书籍设置', type: 'query', permission: 'auto' },
      { id: 'book_settings.modify', description: '修改设置', type: 'mutation', permission: 'confirm' },
      { id: 'book_settings.save', description: '保存设置', type: 'mutation', permission: 'confirm' },
      { id: 'book_settings.back', description: '返回上一页或作品详情', type: 'navigation', permission: 'auto' },
    ],
    () => []
  );

  const navigate = useNavigate();

  // 主题感知
  const { theme: currentTheme } = useSettingsStore();
  const { currentNovel, loadNovels, updateNovel, novels, setCurrentNovel } = useNovelStore();
  const isDark = currentTheme === 'dark';
  const styles = getStyles(isDark);

  /**
   * 本页此前只认 store 里的 currentNovel（sessionStorage 持久化）。
   * 直接打开 /books/:id/settings（书签、刷新、侧栏跳转、从别处导航）时它是空的：
   * 表单整页空白、保存按钮 disabled，页面等于打不开——地址栏明明带着作品 id。
   * 所以这里按 URL 的 :id 自己定位：列表里有就用，没有先拉一次列表再找。
   */
  const { id: routeNovelId } = useParams<{ id: string }>();

  const handleBack = useCallback(() => {
    if (window.history.state && window.history.state.idx > 0) {
      navigate(-1);
    } else if (routeNovelId) {
      navigate(`/chapters/${routeNovelId}`);
    } else {
      navigate('/');
    }
  }, [navigate, routeNovelId]);
  const loadedForRef = useRef<string | null>(null);
  useEffect(() => {
    if (!routeNovelId) return;
    if (currentNovel?.id === routeNovelId) return;
    const found = novels.find((n) => n.id === routeNovelId);
    if (found) {
      setCurrentNovel(found);
      return;
    }
    // 同一个 id 只补拉一次列表：拉完还是找不到就是真没有，不反复打接口
    if (loadedForRef.current === routeNovelId) return;
    loadedForRef.current = routeNovelId;
    void loadNovels();
  }, [routeNovelId, currentNovel?.id, novels, loadNovels, setCurrentNovel]);

  // 随 currentNovel 水合表单，避免硬编码与跨作品残留
  useEffect(() => {
    if (currentNovel) {
      const genres = Array.isArray(currentNovel.genre)
        ? currentNovel.genre
        : (currentNovel.genre ? [currentNovel.genre as any] : []);
      form.setFieldsValue({
        name: currentNovel.title || '',
        type: genres,
        synopsis: (currentNovel as any).description || (currentNovel as any).synopsis || '',
      });
      setSelectedTags(Array.isArray(currentNovel.tags) ? currentNovel.tags : []);
      setCoverUrl((currentNovel as any).cover || (currentNovel as any).coverUrl || '');
    } else {
      form.resetFields();
      setSelectedTags([]);
      setCoverUrl('');
    }
  }, [currentNovel?.id]);

  const handleSave = async () => {
    if (!currentNovel?.id) {
      message.warning('没有选中的作品');
      return;
    }
    try {
      const values = await form.validateFields();
      setSaving(true);
      const genreVal = Array.isArray(values.type) ? values.type : (values.type ? [values.type] : []);
      const ok = await updateNovel(currentNovel.id, {
        title: values.name?.trim(),
        genre: genreVal as any,
        description: values.synopsis?.trim(),
        tags: selectedTagsRef.current,
      } as any);
      if (ok) {
        setSavedAt(new Date().toLocaleTimeString());
      } else {
        message.error('保存失败，请重试');
      }
    } catch (err: any) {
      if (err?.errorFields) return;
      message.error(err?.message || '保存失败');
    } finally {
      setSaving(false);
    }
  };

  /* 即时保存（B60）：改动即存（防抖 600ms），不再需要点保存按钮 */
  const scheduleSave = useCallback(() => {
    if (saveTimerRef.current) clearTimeout(saveTimerRef.current);
    saveTimerRef.current = setTimeout(() => { void handleSave(); }, 600);
  }, [currentNovel, selectedTags]);

  /** 导出作品为 .lybook 格式 */
  const handleExportLybook = useCallback(async () => {
    if (!currentNovel?.id) {
      message.warning('没有选中的作品');
      return;
    }
    setExporting(true);
    try {
      const res = await exportBook(currentNovel.id);
      if (res.code === 0 && res.data) {
        message.success(`作品「${res.data.filename}」导出成功`);
        // 触发下载
        const blobData = await client.get(`/exports/${res.data.filename}`, {
          responseType: 'blob',
        });
        const blob = new Blob([blobData as any], { type: 'application/zip' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = res.data.filename;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        URL.revokeObjectURL(url);
      } else {
        showGuidance(res.message || '导出失败');
      }
    } catch (err: any) {
      showGuidance(err.message || '导出失败');
    } finally {
      setExporting(false);
    }
  }, [currentNovel]);

  /** 导入备份 (.lybook) 文件 */
  const handleImportLybook = useCallback(async (file: File) => {
    if (!file.name.endsWith('.lybook')) {
      showGuidance('仅支持 .lybook 格式文件');
      return false;
    }
    setImporting(true);
    try {
      const res = await importBook(file);
      if (res.code === 0 && res.data) {
        message.success(`导入成功！「${res.data.title}」共 ${res.data.chapter_count} 章`);
        await loadNovels();
      } else {
        showGuidance(res.message || '导入失败');
      }
    } catch (err: any) {
      showGuidance(err.message || '导入失败');
    } finally {
      setImporting(false);
    }
    return false;
  }, [loadNovels]);

  const handleDelete = () => {
    if (!currentNovel?.id) {
      message.warning('没有选中的作品');
      return;
    }
    const targetId = currentNovel.id;
    Modal.confirm({
      title: '移入回收站',
      content: `确定要把作品"${currentNovel.title || '未命名作品'}"移入回收站吗？作品和全部章节保留 30 天，期间可随时恢复。`,
      okText: '移入回收站',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          // 批2B 删除语义统一：设置页与书架单删/批量全走回收站，
          // 原走物理删除不可恢复，与书架可恢复自相矛盾。
          await client.post(`/novel/${encodeURIComponent(targetId)}/trash`);
          await loadNovels();
          setCurrentNovel(null);
          try {
            localStorage.removeItem(`lzh_last_chapter_${targetId}`);
          } catch (storageErr) {
            console.warn('[BookSettings] 清理最后章节记忆失败:', storageErr);
          }
          message.success('作品已移入 30 天回收站，可随时恢复');
          // 安全导航回书架主页，杜绝 history.back() 倒退回已删除详情页导致白屏或404
          navigate('/', { replace: true });
        } catch (err) {
          console.warn('[BookSettings] 删除作品异常:', err);
          showGuidance('移入回收站失败，作品未删除');
        }
      },
    });
  };

  // 处理封面上传
  const handleCoverUpload = useCallback(async (file: File) => {
    // 验证文件类型
    const isJpgOrPng = file.type === 'image/jpeg' || file.type === 'image/png' || file.type === 'image/webp';
    if (!isJpgOrPng) {
      showGuidance('只支持上传 JPG/PNG/WEBP 格式的图片!');
      return false;
    }
    
    // 验证文件大小 (2MB)
    const isLt2M = file.size / 1024 / 1024 < 2;
    if (!isLt2M) {
      showGuidance('图片大小不能超过 2MB!');
      return false;
    }

    if (!currentNovel?.id) {
      message.warning('没有选中的作品');
      return false;
    }
    const novelId = currentNovel.id;

    const formData = new FormData();
    formData.append('file', file);

    setUploading(true);
    try {
      message.loading({ content: '正在上传封面...', key: 'cover' });
      const res = await client.post(`/novel/${novelId}/upload-cover`, formData, {
        headers: { 'Content-Type': 'multipart/form-data' }
      }) as any;
      
      if (res.code === 0) {
        const url = res.data?.coverUrl || res.data?.url || '';
        message.success({ content: '封面上传成功!', key: 'cover' });
        if (url) {
          setCoverUrl(url);
          // 同步到 store，避免刷新后回退
          await updateNovel(novelId, { cover: url } as any);
        }
      } else {
        showGuidance({ content: res.message || '上传失败', key: 'cover' });
      }
    } catch (err: any) {
      showGuidance({ content: err.response?.data?.detail || '封面上传失败，请稍后重试', key: 'cover' });
    } finally {
      setUploading(false);
    }
    return false; // 阻止 AntD Upload 的默认 Action 提交
  }, [currentNovel]);

  const presetTags = ['热血', '爽文', '种田', '升级', '重生', '穿越', '系统', '无敌', '搞笑', '虐心', '后宫', '单女主'];

  return (
    <div style={styles.container}>
      {/* 页面标题与返回 */}
      <div style={styles.header}>
        <div>
          <div style={styles.titleRow}>
            <Button
              type="text"
              icon={<ArrowLeftOutlined />}
              onClick={handleBack}
              title="返回"
              style={{
                padding: '4px 6px',
                color: styles.textSecondary,
                fontSize: 16,
                display: 'inline-flex',
                alignItems: 'center',
                justifyContent: 'center',
              }}
            />
            <Title level={4} style={{ margin: 0, color: styles.textPrimary }}>作品设置</Title>
            <Tooltip title="管理作品的基本信息、分类标签和封面，这些信息将用于AI辅助创作参考">
              <QuestionCircleOutlined style={{ color: styles.textTertiary, cursor: 'pointer' }} />
            </Tooltip>
          </div>
          <Paragraph type="secondary" style={{ margin: '4px 0 0 38px', fontSize: 13 }}>
            管理作品基本信息和全局配置，包括名称、类型、简介、标签和封面
          </Paragraph>
        </div>
      </div>

      {/* T-220：这本作品若是从孵化项目转来的，给一条"回去改设定"的真实出口。
          找不到对应孵化项目时该组件整块不渲染，不留点不动的入口。 */}
      <NovelBackToIncubation novelId={routeNovelId ?? currentNovel?.id ?? null} isDark={isDark} />

      {/* 地址里带着作品 id 却定位不到（已删除/不在本库）时说清楚，而不是留一屏空表单 */}
      {routeNovelId && !currentNovel && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message="未找到该作品"
          description="这部作品不在当前书库中，可能已被删除。设置暂时不可用，请返回书架重新选择。"
        />
      )}

      {/* 基本信息表单 */}
      <Card style={styles.card} styles={{ body: { padding: '24px 32px' } }}>
        <Form
          form={form}
          layout="vertical"
          onValuesChange={scheduleSave}
        >
          <Form.Item label="作品名称" name="name" rules={[{ required: true, message: '请输入作品名称' }]}>
            <Input
              prefix={<BookOutlined style={{ color: styles.textTertiary }} />}
              placeholder="请输入作品名称"
              style={styles.inputDark}
            />
          </Form.Item>

          <Form.Item label="作品类型" name="type" rules={[{ required: true, message: '请选择作品类型' }]}>
            <Select
              mode="multiple"
              placeholder="请选择作品类型（可多选）"
              options={bookTypes}
              style={{ background: 'var(--ds-surface)' }}
            />
          </Form.Item>

          <Form.Item label="作品简介" name="synopsis">
            <TextArea
              rows={4}
              placeholder="请输入作品简介，用于AI理解作品背景"
              style={styles.inputDark}
              showCount
            />
          </Form.Item>

          <Form.Item label="作品标签">
            <Select
              mode="tags"
              placeholder="输入或选择标签"
              value={selectedTags}
              onChange={(v) => { setSelectedTags(v); setTimeout(scheduleSave, 0); }}
              style={{ width: '100%' }}
              options={presetTags.map((t) => ({ value: t, label: t }))}
              tokenSeparators={[',']}
            />
            <Text type="secondary" style={{ fontSize: 12, marginTop: 4, display: 'block' }}>
              可输入自定义标签，按回车添加
            </Text>
          </Form.Item>

          <Form.Item label="封面图片">
            <div style={styles.coverArea}>
              <Upload
                accept=".jpg,.jpeg,.png,.webp"
                showUploadList={false}
                beforeUpload={handleCoverUpload}
                disabled={uploading}
                aria-label="上传封面图片"
              >
                <div style={{
                  ...styles.coverPlaceholder,
                  backgroundImage: coverUrl ? `url(${coverUrl})` : undefined,
                  backgroundSize: 'cover',
                  backgroundPosition: 'center',
                } as React.CSSProperties}>
                  {uploading ? (
                    <Spin size="small" />
                  ) : coverUrl ? null : (
                    <>
                      <PictureOutlined style={{ fontSize: 28, color: styles.textTertiary, marginBottom: 8 }} />
                      <Text type="secondary" style={{ fontSize: 12 }}>上传封面</Text>
                    </>
                  )}
                </div>
              </Upload>
              <div>
                <Text style={{ color: styles.textPrimary, display: 'block', marginBottom: 4 }}>
                  {coverUrl ? '点击更换封面' : '点击左侧区域上传封面'}
                </Text>
                <Text type="secondary" style={{ fontSize: 12 }}>建议尺寸 600×800（3:4），支持 JPG/PNG/WEBP，最大 2MB；发各平台的尺寸在封面创作页按平台导出</Text>
                <Button
                  size="small"
                  style={{ marginTop: 8 }}
                  onClick={() => setShowCoverStudio((v) => !v)}
                  aria-expanded={showCoverStudio}
                >
                  {showCoverStudio ? '收起 AI 封面创作' : '用 AI 生成封面'}
                </Button>
              </div>
            </div>
          </Form.Item>
          {showCoverStudio && (
            <Form.Item label=" " colon={false}>
              <Suspense fallback={<div style={{ padding: 24, textAlign: 'center' }}><Spin /></div>}>
                <CoverStudio embedded novelId={currentNovel?.id} />
              </Suspense>
            </Form.Item>
          )}

          <Form.Item style={{ marginTop: 24, marginBottom: 0 }}>
            <Text type="secondary" style={{ fontSize: 12 }} data-testid="book-settings-save-status">
              {saving ? '保存中…' : savedAt ? `已保存 ${savedAt}（改动自动保存）` : '改动自动保存'}
            </Text>
          </Form.Item>
        </Form>
      </Card>

      {/* 书库导出/导入 */}
      <Card style={{ ...styles.card, marginTop: 24 }} styles={{ body: { padding: '24px 32px' } }}>
        <Space style={{ marginBottom: 16 }}>
          <ExportOutlined style={{ color: 'var(--ds-accent)' }} />
          <Title level={5} style={{ margin: 0, color: styles.textPrimary }}>备份与迁移</Title>
        </Space>
        <Text type="secondary" style={{ display: 'block', marginBottom: 16 }}>
          整书备份/迁移用 .lybook；正文导出（TXT/Word/投稿打包）在编辑器「格式与导出」里，全站只此一处正文导出入口。
        </Text>
        <div style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap' }}>
          <Button
            type="primary"
            icon={<ExportOutlined />}
            loading={exporting}
            onClick={handleExportLybook}
            disabled={!currentNovel?.id}
          >
            导出备份 (.lybook)
          </Button>
          <Upload
            accept=".lybook"
            showUploadList={false}
            beforeUpload={handleImportLybook}
            disabled={importing}
          >
            <Button
              icon={<ImportOutlined />}
              loading={importing}
              style={styles.buttonSecondary}
            >
              导入备份 (.lybook)
            </Button>
          </Upload>
        </div>
      </Card>

      {/* 危险区域 */}
      <Card style={styles.dangerCard} styles={{ body: { padding: '24px 32px' } }}>
        <Space style={{ marginBottom: 16 }}>
          <WarningOutlined style={{ color: 'var(--ds-error)' }} />
          <Title level={5} style={{ color: 'var(--ds-error)', margin: 0 }}>危险区域</Title>
        </Space>
        <Text type="secondary" style={{ display: 'block', marginBottom: 16 }}>
          移入回收站后保留 30 天，期间可随时恢复
        </Text>
        <div style={styles.dangerZone}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <div>
              <Text style={{ color: styles.textPrimary }}>移入回收站</Text>
              <br />
              <Text type="secondary" style={{ fontSize: 12 }}>
                作品和全部章节保留 30 天，可在书架回收站恢复；30 天后自动彻底清除
              </Text>
            </div>
            {/* 批2B：原 Popconfirm+Modal 双重确认且文案说不可撤销（与实际
                走回收站可恢复相反），只留 handleDelete 的一次确认 */}
            <Button danger icon={<DeleteOutlined />} onClick={handleDelete}>
              移入回收站
            </Button>
          </div>
        </div>
      </Card>
    </div>
  );
}
