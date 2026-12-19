import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { EmptyState } from '@/design-system/feedback';
import {
  App,
  Button,
  Card,
  Input,
  InputNumber,
  Popconfirm,
  Select,
  Space,
  Spin,
  Switch,
  Typography,
} from 'antd';
import {
  FolderOpenOutlined,
  ReloadOutlined,
} from '@ant-design/icons';
import {
  getDownloadSettings,
  openDownloadFolder,
  resetDownloadSettings,
  updateDownloadSettings,
  type DownloadExportSettings,
} from '../../api/downloader';

const { Text } = Typography;

const DEFAULT_SETTINGS: DownloadExportSettings = {
  download_dir: '',
  export_dir: '',
  export_ask_save_path: true,
  export_include_comments: false,
  comment_min_likes: 0,
  comment_max_per_paragraph: 5,
  comment_marker_style: 'blue_badge',
  comment_divider: 'none',
  comment_heading_style: 'index_with_orig',
  comment_write_chapter_note: true,
  comment_show_exported_count: false,
  epub_include_book_reviews: false,
  epub_keep_volume_toc: true,
  epub_embed_illustrations: true,
  epub_image_compat_mode: 'off',
  epub_split_mode: 'none',
  epub_line_height: 'default',
  epub_paragraph_spacing: 'default',
  epub_embed_cover: true,
  export_save_cover_image: false,
  retry_count: 0,
  retry_interval_seconds: 30,
  notify_on_download_failure: false,
};

interface SettingRowProps {
  title: string;
  subLabel?: string;
  description: string;
  control: React.ReactNode;
  stacked?: boolean;
}

const SettingRow: React.FC<SettingRowProps> = ({
  title,
  subLabel,
  description,
  control,
  stacked = false,
}) => (
  <div
    style={{
      padding: '12px 0',
      borderBottom: '1px solid var(--ds-border-light)',
      display: 'flex',
      flexDirection: stacked ? 'column' : 'row',
      alignItems: stacked ? 'stretch' : 'center',
      justifyContent: 'space-between',
      gap: stacked ? 8 : 16,
    }}
  >
    <div style={{ flex: 1, minWidth: 0 }}>
      {subLabel && (
        <div
          style={{
            fontSize: 11,
            color: 'var(--ds-text-tertiary)',
            marginBottom: 2,
          }}
        >
          {subLabel}
        </div>
      )}
      <div
        style={{
          fontSize: 13,
          fontWeight: 500,
          color: 'var(--ds-text-primary)',
          lineHeight: 1.45,
        }}
      >
        {title}
      </div>
      {!stacked && (
        <div
          style={{
            fontSize: 12,
            color: 'var(--ds-text-tertiary)',
            marginTop: 4,
            lineHeight: 1.5,
          }}
        >
          {description}
        </div>
      )}
    </div>
    <div style={{ flexShrink: 0 }}>{control}</div>
    {stacked && (
      <div
        style={{
          fontSize: 12,
          color: 'var(--ds-text-tertiary)',
          lineHeight: 1.5,
        }}
      >
        {description}
      </div>
    )}
  </div>
);

interface SectionItemDef {
  id: string;
  keywords: string;
  render: () => React.ReactNode;
}

interface SectionGroupDef {
  id: string;
  title: string;
  items: SectionItemDef[];
}

export const DownloadExportSettingsSection: React.FC = () => {
  const { message } = App.useApp();
  const [settings, setSettings] = useState<DownloadExportSettings>(DEFAULT_SETTINGS);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [resetting, setResetting] = useState(false);
  const saveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // 保存竞态防护：待保存字段累积合并（防抖期间改别的字段不再丢前一个）、
  // 请求串行发送、旧响应不覆盖更新的本地编辑、卸载时把待保存字段发出去。
  const pendingPatchRef = useRef<Partial<DownloadExportSettings>>({});
  const saveChainRef = useRef<Promise<void>>(Promise.resolve());
  const editSeqRef = useRef(0);

  const flushPending = useCallback(() => {
    const patch = pendingPatchRef.current;
    if (Object.keys(patch).length === 0) return;
    pendingPatchRef.current = {};
    const seqAtSend = editSeqRef.current;
    saveChainRef.current = saveChainRef.current.then(async () => {
      setSaving(true);
      try {
        const res = await updateDownloadSettings(patch);
        // 发送后又有新编辑时不套用旧响应（新编辑的响应会随后到达并套用）
        if (res?.settings && editSeqRef.current === seqAtSend) {
          setSettings({ ...DEFAULT_SETTINGS, ...res.settings });
        }
      } catch (err) {
        console.warn('保存下载与导出设置失败:', err);
        // 失败字段放回待保存队列（新编辑优先），下次修改/卸载时重试
        pendingPatchRef.current = { ...patch, ...pendingPatchRef.current };
        message.error('保存设置失败，请稍后再试');
      } finally {
        setSaving(false);
      }
    });
  }, [message]);

  const loadSettings = useCallback(async () => {
    const seqAtLoad = editSeqRef.current;
    setLoading(true);
    try {
      const data = await getDownloadSettings();
      if (data && typeof data === 'object' && editSeqRef.current === seqAtLoad) {
        setSettings({ ...DEFAULT_SETTINGS, ...data });
      }
    } catch (err) {
      console.warn('加载下载与导出设置失败，使用默认值:', err);
      message.warning('加载下载与导出设置失败，当前显示默认配置');
    } finally {
      setLoading(false);
    }
  }, [message]);

  useEffect(() => {
    void loadSettings();
    return () => {
      if (saveTimerRef.current) {
        clearTimeout(saveTimerRef.current);
      }
      flushPending();
    };
  }, [loadSettings, flushPending]);

  const patchField = useCallback(
    <K extends keyof DownloadExportSettings>(
      key: K,
      value: DownloadExportSettings[K],
      debounceMs = 0
    ) => {
      setSettings((prev) => ({ ...prev, [key]: value }));
      editSeqRef.current += 1;
      pendingPatchRef.current = { ...pendingPatchRef.current, [key]: value };
      if (saveTimerRef.current) {
        clearTimeout(saveTimerRef.current);
      }
      if (debounceMs > 0) {
        saveTimerRef.current = setTimeout(flushPending, debounceMs);
      } else {
        flushPending();
      }
    },
    [flushPending]
  );


  const handleReset = async () => {
    setResetting(true);
    // 恢复默认前丢弃待保存的字段修改，并让在途保存的响应失效
    if (saveTimerRef.current) {
      clearTimeout(saveTimerRef.current);
    }
    pendingPatchRef.current = {};
    editSeqRef.current += 1;
    const seqAtReset = editSeqRef.current;
    try {
      await saveChainRef.current;
      const res = await resetDownloadSettings();
      if (editSeqRef.current !== seqAtReset) return;
      if (res?.settings) {
        setSettings({ ...DEFAULT_SETTINGS, ...res.settings });
      } else {
        setSettings(DEFAULT_SETTINGS);
      }
      message.success('已恢复下载与导出默认设置');
    } catch (err) {
      console.warn('恢复默认下载设置失败:', err);
      message.error('恢复默认失败，请稍后再试');
    } finally {
      setResetting(false);
    }
  };

  const handleOpenFolder = async (folderPath?: string) => {
    try {
      await openDownloadFolder(folderPath || settings.download_dir);
      message.success('已在文件管理器中打开保存目录');
    } catch (err) {
      console.warn('打开保存目录失败:', err);
      message.error('无法打开目录，请确认路径有效');
    }
  };

  const handlePickFolder = async (field: 'download_dir' | 'export_dir') => {
    const shellPick = (
      window as unknown as {
        __LIZUI_SHELL__?: { pickDirectory?: (defaultPath?: string) => Promise<string | null> };
      }
    ).__LIZUI_SHELL__?.pickDirectory;
    if (!shellPick) {
      message.info('请直接在输入框中填写目录路径');
      return;
    }
    try {
      const picked = await shellPick(settings[field]);
      if (picked && picked.trim()) {
        patchField(field, picked.trim());
      }
    } catch (err) {
      console.warn('选择目录失败:', err);
      message.error('选择目录失败，请稍后再试');
    }
  };

  const hasShellPicker = Boolean(
    typeof window !== 'undefined' &&
      (window as unknown as { __LIZUI_SHELL__?: { pickDirectory?: unknown } }).__LIZUI_SHELL__?.pickDirectory
  );

  const groups: SectionGroupDef[] = useMemo(
    () => [
      {
        id: 'storage',
        title: '存储位置',
        items: [
          {
            id: 'download_dir',
            keywords: '保存目录 存储 路径 文件夹 novels 下载目录',
            render: () => (
              <SettingRow
                title="保存位置（下载与导出）"
                description="下载的小说、导出的 TXT / EPUB 都存到这里（按书名分文件夹）。默认位于软件根目录下的 novels 文件夹；对话记录想单独放，在下方「高级微调」里改。"
                stacked
                control={
                  <Space.Compact style={{ width: '100%', maxWidth: 720 }}>
                    <Input
                      value={settings.download_dir}
                      onChange={(e) => patchField('download_dir', e.target.value, 500)}
                      placeholder="请输入保存目录路径"
                      title={settings.download_dir}
                    />
                    {hasShellPicker && (
                      <Button onClick={() => void handlePickFolder('download_dir')}>
                        选择目录
                      </Button>
                    )}
                    <Button icon={<FolderOpenOutlined />} onClick={() => void handleOpenFolder(settings.download_dir)}>
                      打开目录
                    </Button>
                  </Space.Compact>
                }
              />
            ),
          },
          {
            id: 'export_dir',
            keywords: '导出目录 对话导出 下载目录 exports 路径 文件夹 另存为',
            render: () => (
              <SettingRow
                title="默认导出目录"
                description="AI 对话记录导出（Markdown）的默认保存目录，默认位于软件根目录下的 exports 专属文件夹。小说下载与 TXT / EPUB 导出走上方的小说下载目录，不走这里。"
                stacked
                control={
                  <Space.Compact style={{ width: '100%', maxWidth: 720 }}>
                    <Input
                      value={settings.export_dir}
                      onChange={(e) => patchField('export_dir', e.target.value, 500)}
                      placeholder="请输入默认导出目录路径"
                      title={settings.export_dir}
                    />
                    {hasShellPicker && (
                      <Button onClick={() => void handlePickFolder('export_dir')}>
                        选择目录
                      </Button>
                    )}
                    <Button icon={<FolderOpenOutlined />} onClick={() => void handleOpenFolder(settings.export_dir)}>
                      打开目录
                    </Button>
                  </Space.Compact>
                }
              />
            ),
          },
          {
            id: 'export_ask_save_path',
            keywords: '另存为 弹窗 自选目录 导出路径 询问 保存位置',
            render: () => (
              <SettingRow
                title="导出对话记录时弹出「另存为」对话框"
                description="只对 AI 对话记录导出（Markdown）生效：开启后弹出系统「另存为」窗口自选目录，关闭后直接保存到上方默认导出目录。小说下载与 TXT / EPUB 导出不受此开关影响，始终存到小说下载目录（或导出时选的目录）。"
                control={
                  <Switch
                    checked={settings.export_ask_save_path}
                    onChange={(v) => patchField('export_ask_save_path', v)}
                  />
                }
              />
            ),
          },
        ],
      },
      {
        id: 'comments',
        title: '段评导出',
        items: [
          {
            id: 'export_include_comments',
            keywords: '段评 导出 txt epub 热门段评 开关',
            render: () => (
              <SettingRow
                title="导出 TXT / EPUB 时附带热门段评"
                description="默认关闭，无需登录。仅番茄来源的书可取段评：每章按正文顺序最多收录 30 个有评段落，每段热门前若干条（默认 5 条，可在下方调整），非全量；不含回复和头像。非番茄书或抓取失败时，导出文件里会明示未附带段评。"
                control={
                  <Switch
                    checked={settings.export_include_comments}
                    onChange={(v) => patchField('export_include_comments', v)}
                  />
                }
              />
            ),
          },
          {
            id: 'comment_min_likes',
            keywords: '段评 最低点赞数 过滤 点赞',
            render: () => (
              <SettingRow
                title="段评最低点赞数"
                description="0 表示不过滤。例如填写 100，只收录热门段评中点赞数不少于 100 的评论。仅在开启段评导出后生效。"
                stacked
                control={
                  <InputNumber
                    min={0}
                    max={1000000}
                    style={{ width: 180 }}
                    value={settings.comment_min_likes}
                    onChange={(v) => patchField('comment_min_likes', Number(v ?? 0), 400)}
                  />
                }
              />
            ),
          },
          {
            id: 'comment_max_per_paragraph',
            keywords: '段评 每段最多导出条数 数量 脚注',
            render: () => (
              <SettingRow
                title="每段最多导出段评条数"
                description="默认 5 条，可填 1-20，按热度从高到低收录。EPUB 中段评以脚注形式附在对应段落后，阅读器支持时点击段末角标即可弹出查看。仅在开启段评导出后生效。"
                stacked
                control={
                  <InputNumber
                    min={1}
                    max={20}
                    style={{ width: 180 }}
                    value={settings.comment_max_per_paragraph}
                    onChange={(v) => patchField('comment_max_per_paragraph', Number(v ?? 5), 400)}
                  />
                }
              />
            ),
          },
          {
            id: 'comment_marker_style',
            keywords: '段评 标记样式 角标 气泡 epub',
            render: () => (
              <SettingRow
                title="段评标记样式"
                description="仅 EPUB。气泡里的数字是这一段上的实际段评数，点击后和数字角标一样弹出脚注。"
                stacked
                control={
                  <Select
                    style={{ width: 180 }}
                    value={settings.comment_marker_style}
                    onChange={(v) => patchField('comment_marker_style', v)}
                    options={[
                      { value: 'blue_badge', label: '蓝色数字角标（默认）' },
                      { value: 'bubble_count', label: '段评数气泡徽章' },
                      { value: 'plain_bracket', label: '纯文本 [段评N]' },
                    ]}
                  />
                }
              />
            ),
          },
          {
            id: 'comment_divider',
            keywords: '段评 分隔线 虚线 实线 空行',
            render: () => (
              <SettingRow
                title="每条段评之间的分隔线"
                description="分隔线对 TXT 和 EPUB 均生效。"
                stacked
                control={
                  <Select
                    style={{ width: 180 }}
                    value={settings.comment_divider}
                    onChange={(v) => patchField('comment_divider', v)}
                    options={[
                      { value: 'none', label: '不加（默认）' },
                      { value: 'dashed', label: '虚线分隔（---）' },
                      { value: 'solid', label: '实线分隔' },
                      { value: 'blank_line', label: '空行分隔' },
                    ]}
                  />
                }
              />
            ),
          },
          {
            id: 'comment_heading_style',
            keywords: '段评 标题 原始段索引 txt epub',
            render: () => (
              <SettingRow
                title="段评标题"
                description="分隔线和标题对 TXT 和 EPUB 都生效；TXT 里选择“不显示”仍保留“[段评N]”，方便对应正文。"
                stacked
                control={
                  <Select
                    style={{ width: 180 }}
                    value={settings.comment_heading_style}
                    onChange={(v) => patchField('comment_heading_style', v)}
                    options={[
                      { value: 'index_with_orig', label: '段评3（原始段索引：7）（默认）' },
                      { value: 'index_only', label: '段评3（仅序号）' },
                      { value: 'none', label: '不显示' },
                    ]}
                  />
                }
              />
            ),
          },
          {
            id: 'comment_write_chapter_note',
            keywords: '段评 导出说明 每章 说明',
            render: () => (
              <SettingRow
                title="每章写入“段评导出说明”"
                description="关掉后不再写收录范围这些说明；段评没取全或失败时，仍会写出问题，方便发现漏了评论。"
                control={
                  <Switch
                    checked={settings.comment_write_chapter_note}
                    onChange={(v) => patchField('comment_write_chapter_note', v)}
                  />
                }
              />
            ),
          },
          {
            id: 'comment_show_exported_count',
            keywords: '段评 实际导出 数量 统计',
            render: () => (
              <SettingRow
                title="单独显示实际导出的段评数量"
                description="独立于上方说明开关：开启后每章单独显示筛选后实际收录的段落数和段评条数（两个开关可同时开）。"
                control={
                  <Switch
                    checked={settings.comment_show_exported_count}
                    onChange={(v) => patchField('comment_show_exported_count', v)}
                  />
                }
              />
            ),
          },
          {
            id: 'epub_include_book_reviews',
            keywords: 'epub 书评 书评页 评论',
            render: () => (
              <SettingRow
                title="EPUB 附带书评页"
                description="不用开启段评导出也能单独使用。仅番茄来源的书：书籍信息页末尾加一行“查看更多书评”，点进去是按点赞数排序的热门书评（最多 50 条）。非番茄书或抓取失败时，书评页会明示原因。"
                control={
                  <Switch
                    checked={settings.epub_include_book_reviews}
                    onChange={(v) => patchField('epub_include_book_reviews', v)}
                  />
                }
              />
            ),
          },
        ],
      },
      {
        id: 'epub_layout',
        title: 'EPUB 排版',
        items: [
          {
            id: 'epub_keep_volume_toc',
            keywords: 'epub 卷目录 分组 目录',
            render: () => (
              <SettingRow
                subLabel="EPUB 卷目录"
                title="导出 EPUB 时保留卷目录分组"
                description="关闭后 EPUB 目录不按卷分组，章节直接列出。"
                control={
                  <Switch
                    checked={settings.epub_keep_volume_toc}
                    onChange={(v) => patchField('epub_keep_volume_toc', v)}
                  />
                }
              />
            ),
          },
          {
            id: 'epub_embed_illustrations',
            keywords: 'epub 插图 内嵌 图片 墨水屏',
            render: () => (
              <SettingRow
                subLabel="EPUB 插图"
                title="导出 EPUB 时下载并内嵌插图"
                description="关闭后 EPUB 不嵌插图，文件小得多，适合墨水屏。"
                control={
                  <Switch
                    checked={settings.epub_embed_illustrations}
                    onChange={(v) => patchField('epub_embed_illustrations', v)}
                  />
                }
              />
            ),
          },
          {
            id: 'epub_image_compat_mode',
            keywords: 'epub 图片兼容 kindle webp jpeg png',
            render: () => (
              <SettingRow
                title="EPUB 图片兼容模式"
                description="Kindle 等老阅读器显示不了 WebP 插图时打开。转不了的图保留原样。"
                stacked
                control={
                  <Select
                    style={{ width: 180 }}
                    value={settings.epub_image_compat_mode}
                    onChange={(v) => patchField('epub_image_compat_mode', v)}
                    options={[
                      { value: 'off', label: '关闭（保留原图）' },
                      { value: 'jpeg', label: '转为 JPEG（通用兼容，推荐 Kindle）' },
                      { value: 'png', label: '转为 PNG（无损兼容）' },
                    ]}
                  />
                }
              />
            ),
          },
          {
            id: 'epub_split_mode',
            keywords: 'epub 分册 拆分 大文件 章节数 大小',
            render: () => (
              <SettingRow
                title="EPUB 分册导出"
                description="阅读器打不开大文件时，按章数或大小分册，文件名后加“（第 N 册）”，尽量在卷首分开。"
                stacked
                control={
                  <Select
                    style={{ width: 180 }}
                    value={settings.epub_split_mode}
                    onChange={(v) => patchField('epub_split_mode', v)}
                    options={[
                      { value: 'none', label: '不分册' },
                      { value: 'by_chapters_500', label: '每 500 章分一册' },
                      { value: 'by_chapters_1000', label: '每 1000 章分一册' },
                      { value: 'by_size_10mb', label: '每 10 MB 分一册' },
                      { value: 'by_size_20mb', label: '每 20 MB 分一册' },
                    ]}
                  />
                }
              />
            ),
          },
          {
            id: 'epub_line_height',
            keywords: 'epub 行距 排版 字体',
            render: () => (
              <SettingRow
                title="EPUB 行距"
                description="留空则用阅读器自己的行距。"
                stacked
                control={
                  <Select
                    style={{ width: 180 }}
                    value={settings.epub_line_height}
                    onChange={(v) => patchField('epub_line_height', v)}
                    options={[
                      { value: 'default', label: '不指定（跟随阅读器）' },
                      { value: '1.5', label: '1.5 倍行距' },
                      { value: '1.6', label: '1.6 倍行距' },
                      { value: '1.8', label: '1.8 倍行距' },
                      { value: '2.0', label: '2.0 倍行距' },
                    ]}
                  />
                }
              />
            ),
          },
          {
            id: 'epub_paragraph_spacing',
            keywords: 'epub 段间距 段落 排版',
            render: () => (
              <SettingRow
                title="EPUB 段间距"
                description="默认 0.6em，0 表示段落之间不留空。"
                stacked
                control={
                  <Select
                    style={{ width: 180 }}
                    value={settings.epub_paragraph_spacing}
                    onChange={(v) => patchField('epub_paragraph_spacing', v)}
                    options={[
                      { value: 'default', label: '不指定（默认 0.6）' },
                      { value: '0', label: '0（段落间不留空）' },
                      { value: '0.4', label: '0.4em（紧凑）' },
                      { value: '0.6', label: '0.6em（标准）' },
                      { value: '0.8', label: '0.8em（舒适）' },
                      { value: '1.0', label: '1.0em（宽松）' },
                    ]}
                  />
                }
              />
            ),
          },
          {
            id: 'epub_embed_cover',
            keywords: 'epub 封面 内嵌 第一页',
            render: () => (
              <SettingRow
                subLabel="EPUB 封面"
                title="将封面内嵌到 EPUB 并作为第一页"
                description="关闭后 EPUB 不含封面页，可以和“另存封面图片”分开控制。"
                control={
                  <Switch
                    checked={settings.epub_embed_cover}
                    onChange={(v) => patchField('epub_embed_cover', v)}
                  />
                }
              />
            ),
          },
        ],
      },
      {
        id: 'cover_and_update',
        title: '封面与更新',
        items: [
          {
            id: 'export_save_cover_image',
            keywords: '封面 图片 另存 导出 书籍封面',
            render: () => (
              <SettingRow
                subLabel="书籍封面"
                title="导出时同时保存封面图片"
                description="导出时在同一目录另存一张封面图片，没有封面的书会跳过。"
                control={
                  <Switch
                    checked={settings.export_save_cover_image}
                    onChange={(v) => patchField('export_save_cover_image', v)}
                  />
                }
              />
            ),
          },
        ],
      },
      {
        id: 'retry_and_notify',
        title: '出错重试与通知',
        items: [
          {
            id: 'retry_count',
            keywords: '重试 次数 出错 断点 续传',
            render: () => (
              <SettingRow
                title="重试次数"
                description="整本下载任务失败后自动重试几次（番茄与多平台通道都生效），从断点继续，不会重下已完成的章节。默认 0，不自动重试；可填 0-10。"
                stacked
                control={
                  <InputNumber
                    min={0}
                    max={10}
                    style={{ width: 180 }}
                    value={settings.retry_count}
                    onChange={(v) => patchField('retry_count', Number(v ?? 0), 400)}
                  />
                }
              />
            ),
          },
          {
            id: 'retry_interval_seconds',
            keywords: '重试 间隔 等待 秒数',
            render: () => (
              <SettingRow
                title="重试间隔（秒）"
                description="每次重试前等待的秒数，默认 30，可填 5-3600。等待时任务上会显示第几次重试，取消下载可立即终止等待。"
                stacked
                control={
                  <InputNumber
                    min={5}
                    max={3600}
                    style={{ width: 180 }}
                    value={settings.retry_interval_seconds}
                    onChange={(v) => patchField('retry_interval_seconds', Number(v ?? 30), 400)}
                  />
                }
              />
            ),
          },
          {
            id: 'notify_on_download_failure',
            keywords: '失败 通知 系统通知 弹窗 提醒',
            render: () => (
              <SettingRow
                subLabel="失败通知"
                title="下载失败时弹浏览器通知"
                description="仅在番茄书籍详情弹窗打开期间、且已允许浏览器通知时生效：下载任务最终失败时弹一条浏览器通知，写明书名和出错原因。关闭弹窗或从其他入口下载时不会通知。默认关闭。"
                control={
                  <Switch
                    checked={settings.notify_on_download_failure}
                    onChange={(v) => {
                      if (v && typeof Notification !== 'undefined' && Notification.permission === 'default') {
                        void Notification.requestPermission();
                      }
                      patchField('notify_on_download_failure', v);
                    }}
                  />
                }
              />
            ),
          },
        ],
      },
    ],
    [settings, patchField]
  );


  return (
    <Spin spinning={loading}>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
        {/* 顶部操作栏 + 搜索过滤 */}
        <Card
          size="small"
          style={{
            background: 'var(--ds-surface)',
            borderColor: 'var(--ds-border)',
          }}
          styles={{ body: { padding: 16 } }}
        >
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              flexWrap: 'wrap',
              gap: 12,
              marginBottom: 12,
            }}
          >
            <Text style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
              小说保存目录、段评导出、EPUB 排版、封面更新与出错重试
            </Text>
            <Space size={8}>
              <Text style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                {saving ? '正在保存...' : '修改后自动保存'}
              </Text>
              <Popconfirm
                title="确认恢复全部下载与导出设置为默认值？"
                okText="恢复默认"
                cancelText="取消"
                onConfirm={() => void handleReset()}
              >
                <Button size="small" icon={<ReloadOutlined />} loading={resetting}>
                  恢复本页默认
                </Button>
              </Popconfirm>
            </Space>
          </div>
        </Card>

        {groups.length === 0 ? (
          <Card
            size="small"
            style={{
              background: 'var(--ds-surface)',
              borderColor: 'var(--ds-border)',
            }}
          >
            <EmptyState icon="library" title="未找到匹配的设置项，请尝试其他关键词" size="compact" />
          </Card>
        ) : (
          groups.map((group) => (
            <Card
              key={group.id}
              size="small"
              title={<span style={{ fontSize: 14, fontWeight: 600 }}>{group.title}</span>}
              style={{
                background: 'var(--ds-surface)',
                borderColor: 'var(--ds-border)',
              }}
              styles={{ body: { padding: '4px 16px 8px 16px' } }}
            >
              {(() => {
                /* 批4A 收敛：常用项常显，微调项（段评样式/EPUB 排版细节/重试/对话导出目录）
                   折进「高级微调」，默认值即推荐值，一般不用改；已改过的值原样保留。 */
                const ADVANCED = new Set([
                  'export_dir', 'export_ask_save_path',
                  'comment_min_likes', 'comment_max_per_paragraph', 'comment_marker_style',
                  'comment_divider', 'comment_heading_style', 'comment_write_chapter_note',
                  'comment_show_exported_count',
                  'epub_keep_volume_toc', 'epub_image_compat_mode', 'epub_split_mode',
                  'epub_line_height', 'epub_paragraph_spacing',
                  'retry_count', 'retry_interval_seconds', 'notify_on_download_failure',
                ]);
                const visible = group.id === 'comments' && !settings.export_include_comments
                  ? group.items.filter((item) => item.id === 'export_include_comments' || item.id === 'epub_include_book_reviews')
                  : group.items;
                const main = visible.filter((item) => !ADVANCED.has(item.id));
                const advanced = visible.filter((item) => ADVANCED.has(item.id));
                return (
                  <>
                    {main.map((item) => (
                      <React.Fragment key={item.id}>{item.render()}</React.Fragment>
                    ))}
                    {advanced.length > 0 && (
                      <details>
                        <summary style={{ cursor: 'pointer', fontSize: 12, color: 'var(--ds-text-tertiary)', padding: '10px 0 2px' }}>
                          高级微调（{advanced.length} 项，默认就是推荐值，一般不用改）
                        </summary>
                        {advanced.map((item) => (
                          <React.Fragment key={item.id}>{item.render()}</React.Fragment>
                        ))}
                      </details>
                    )}
                  </>
                );
              })()}
            </Card>
          ))
        )}
      </div>
    </Spin>
  );
};
