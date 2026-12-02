/**
 * 章节摘要面板
 * 支持 AI 单章生成、批量生成、手动编辑摘要
 */
import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { Button, Input, Spin, Tag, Tooltip, message, Progress, Pagination } from 'antd';
import {
  RobotOutlined,
  ThunderboltOutlined,
  EditOutlined,
  SaveOutlined,
  CloseOutlined,
  CheckCircleOutlined,
  LoadingOutlined,
} from '@ant-design/icons';
import { novelApi } from '../../api/novel';

interface ChapterSummaryItem {
  id: string;
  title: string;
  order: number;
  wordCount: number;
  summary?: string;
  status?: string;
}

interface ChapterSummaryPanelProps {
  novelId: string;
  theme: {
    bg: string;
    cardBg: string;
    border: string;
    textPrimary: string;
    textSecondary: string;
    textTertiary: string;
    accent: string;
    accentHover: string;
    hoverBg: string;
  };
  chapters: ChapterSummaryItem[];
  onSummaryUpdate?: (chapterId: string, summary: string) => void;
}

export const ChapterSummaryPanel: React.FC<ChapterSummaryPanelProps> = ({
  novelId,
  theme,
  chapters,
  onSummaryUpdate,
}) => {
  const [batchLoading, setBatchLoading] = useState(false);
  const [batchTotal, setBatchTotal] = useState(0);
  const [batchCurrent, setBatchCurrent] = useState(0);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editText, setEditText] = useState('');
  const [generatingId, setGeneratingId] = useState<string | null>(null);
  const [summaries, setSummaries] = useState<Record<string, string>>({});
  const [currentPage, setCurrentPage] = useState(1);
  const pageSize = 15;

  const pagedChapters = useMemo(() => {
    const start = (currentPage - 1) * pageSize;
    return chapters.slice(start, start + pageSize);
  }, [chapters, currentPage, pageSize]);

  // 初始化摘要映射
  useEffect(() => {
    const map: Record<string, string> = {};
    chapters.forEach((ch) => {
      if (ch.summary) map[ch.id] = ch.summary;
    });
    setSummaries(map);
  }, [chapters]);

  // 单章生成摘要
  const handleGenerateOne = useCallback(
    async (chapterId: string) => {
      setGeneratingId(chapterId);
      try {
        const res = await novelApi.generateChapterSummary(novelId, chapterId);
        if (res.data) {
          setSummaries((prev) => ({ ...prev, [chapterId]: res.data!.summary }));
          onSummaryUpdate?.(chapterId, res.data.summary);
          message.success(`「${res.data.title}」摘要已生成`);
        }
      } catch (err: any) {
        message.error(`摘要生成失败: ${err?.message || '未知错误'}`);
      } finally {
        setGeneratingId(null);
      }
    },
    [novelId, onSummaryUpdate]
  );

  // 批量生成摘要
  const handleBatchGenerate = useCallback(async () => {
    setBatchLoading(true);
    setBatchCurrent(0);
    setBatchTotal(chapters.length);
    try {
      const res = await novelApi.batchGenerateSummaries(novelId);
      if (res.data) {
        const map: Record<string, string> = {};
        res.data.summaries.forEach((s) => {
          map[s.chapter_id] = s.summary;
        });
        setSummaries((prev) => ({ ...prev, ...map }));
        message.success(
          `批量生成完成：${res.data.generated} 章已生成，${res.data.skipped} 章跳过`
        );
      }
    } catch (err: any) {
      message.error(`批量生成失败: ${err?.message || '未知错误'}`);
    } finally {
      setBatchLoading(false);
    }
  }, [novelId, chapters.length]);

  // 开始编辑摘要
  const handleStartEdit = (chapterId: string) => {
    setEditingId(chapterId);
    setEditText(summaries[chapterId] || '');
  };

  // 保存编辑
  const handleSaveEdit = async (chapterId: string) => {
    try {
      await novelApi.updateChapterSummary(novelId, chapterId, editText);
      setSummaries((prev) => ({ ...prev, [chapterId]: editText }));
      onSummaryUpdate?.(chapterId, editText);
      message.success('摘要已保存');
      setEditingId(null);
    } catch (err: any) {
      message.error(`保存失败: ${err?.message || '未知错误'}`);
    }
  };

  // 取消编辑
  const handleCancelEdit = () => {
    setEditingId(null);
    setEditText('');
  };

  const hasSummary = chapters.filter((ch) => summaries[ch.id]).length;
  const summaryRate = chapters.length > 0 ? Math.round((hasSummary / chapters.length) * 100) : 0;

  return (
    <div style={{ flex: 1, overflow: 'auto', padding: 12 }}>
      {/* 顶部统计与批量操作 */}
      <div
        style={{
          background: theme.cardBg,
          border: `1px solid ${theme.border}`,
          borderRadius: 8,
          padding: 12,
          marginBottom: 12,
        }}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
          <span style={{ color: theme.textSecondary, fontSize: 12 }}>
            摘要覆盖率：{hasSummary}/{chapters.length} 章
          </span>
          <Tag color={summaryRate === 100 ? 'success' : summaryRate > 50 ? 'warning' : 'default'}>
            {summaryRate}%
          </Tag>
        </div>
        <Progress
          percent={summaryRate}
          size="small"
          strokeColor={theme.accent}
          style={{ marginBottom: 8 }}
        />
        <Button
          type="primary"
          icon={batchLoading ? <LoadingOutlined /> : <ThunderboltOutlined />}
          onClick={handleBatchGenerate}
          loading={batchLoading}
          disabled={batchLoading || chapters.length === 0}
          block
          size="small"
        >
          {batchLoading ? `批量生成中... (${batchCurrent}/${batchTotal})` : '批量生成全部摘要'}
        </Button>
      </div>

      {/* 章节列表 */}
      <Spin spinning={batchLoading}>
        {chapters.length === 0 ? (
          <div style={{ textAlign: 'center', padding: 24, color: theme.textTertiary, fontSize: 13 }}>
            暂无章节数据
          </div>
        ) : (
          pagedChapters.map((ch) => {
            const summary = summaries[ch.id] || '';
            const isEditing = editingId === ch.id;
            const isGenerating = generatingId === ch.id;

            return (
              <div
                key={ch.id}
                style={{
                  background: theme.cardBg,
                  border: `1px solid ${theme.border}`,
                  borderRadius: 8,
                  padding: 10,
                  marginBottom: 8,
                }}
              >
                {/* 章节标题行 */}
                <div
                  style={{
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    marginBottom: 6,
                  }}
                >
                  <span style={{ fontSize: 13, fontWeight: 500, color: theme.textPrimary }}>
                    第{ch.order}章 {ch.title}
                  </span>
                  <div style={{ display: 'flex', gap: 4 }}>
                    {!isEditing && (
                      <>
                        <Tooltip title="AI生成摘要">
                          <Button
                            type="text"
                            size="small"
                            icon={isGenerating ? <LoadingOutlined /> : <RobotOutlined />}
                            onClick={() => handleGenerateOne(ch.id)}
                            disabled={isGenerating}
                            style={{ color: theme.accent }}
                          />
                        </Tooltip>
                        <Tooltip title="编辑摘要">
                          <Button
                            type="text"
                            size="small"
                            icon={<EditOutlined />}
                            onClick={() => handleStartEdit(ch.id)}
                            style={{ color: theme.textSecondary }}
                          />
                        </Tooltip>
                      </>
                    )}
                    {isEditing && (
                      <>
                        <Tooltip title="保存">
                          <Button
                            type="text"
                            size="small"
                            icon={<SaveOutlined />}
                            onClick={() => handleSaveEdit(ch.id)}
                            style={{ color: 'var(--ds-success)' }}
                          />
                        </Tooltip>
                        <Tooltip title="取消">
                          <Button
                            type="text"
                            size="small"
                            icon={<CloseOutlined />}
                            onClick={handleCancelEdit}
                            style={{ color: theme.textSecondary }}
                          />
                        </Tooltip>
                      </>
                    )}
                  </div>
                </div>

                {/* 摘要内容 */}
                {isEditing ? (
                  <Input.TextArea
                    value={editText}
                    onChange={(e) => setEditText(e.target.value)}
                    autoSize={{ minRows: 3, maxRows: 8 }}
                    style={{
                      fontSize: 12,
                      color: theme.textPrimary,
                      background: theme.bg,
                      borderColor: theme.border,
                    }}
                    placeholder="输入章节摘要..."
                  />
                ) : isGenerating ? (
                  <div style={{ fontSize: 12, color: theme.textTertiary, padding: '4px 0' }}>
                    <LoadingOutlined style={{ marginRight: 6 }} />
                    AI 正在分析章节内容并生成摘要...
                  </div>
                ) : summary ? (
                  <div
                    style={{
                      fontSize: 12,
                      color: theme.textSecondary,
                      lineHeight: 1.6,
                      padding: '4px 0',
                      whiteSpace: 'pre-wrap',
                    }}
                  >
                    {summary}
                  </div>
                ) : (
                  <div style={{ fontSize: 12, color: theme.textTertiary, padding: '4px 0' }}>
                    暂无摘要，点击 AI 按钮生成
                  </div>
                )}

                {/* 状态标签 */}
                {summary && !isEditing && !isGenerating && (
                  <div style={{ marginTop: 4 }}>
                    <Tag
                      style={{
                        fontSize: 10,
                        margin: 0,
                        padding: '0 4px',
                        lineHeight: '18px',
                        border: 'none',
                      }}
                      color="success"
                    >
                      <CheckCircleOutlined style={{ fontSize: 10, marginRight: 2 }} />
                      已生成
                    </Tag>
                  </div>
                )}
              </div>
            );
          })
        )}
        {chapters.length > pageSize && (
          <div style={{ display: 'flex', justifyContent: 'center', marginTop: 12, marginBottom: 8 }}>
            <Pagination
              size="small"
              current={currentPage}
              pageSize={pageSize}
              total={chapters.length}
              onChange={(page) => setCurrentPage(page)}
              showSizeChanger={false}
            />
          </div>
        )}
      </Spin>
    </div>
  );
};
