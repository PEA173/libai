import React, { useState, useEffect } from 'react';
import { App as AntdApp, Drawer, Button, Space, Tag, Input } from 'antd';
import {
  FileTextOutlined,
  CopyOutlined,
  DownloadOutlined,
  CheckOutlined,
  SendOutlined,
  CodeOutlined,
  EyeOutlined,
  CompassOutlined,
  ApartmentOutlined,
  LeftOutlined,
  RightOutlined,
  DiffOutlined,
  EditOutlined,
  RollbackOutlined,
  SaveOutlined,
  CloseOutlined,
} from '@ant-design/icons';
import { diffSegments } from '../../utils/textDiff';
import { DS_Z } from '../../design-system/tokens/layers';

export interface ArtifactVersion {
  versionIndex: number;
  content: string;
  createdAt: string;
  summary?: string;
}

export interface ArtifactDeliverable {
  id: string;
  title: string;
  type: 'chapter_text' | 'outline_draft' | 'character_card' | 'world_rule' | 'causality_graph' | 'code' | 'generic_doc';
  content: string;
  createdAt: string;
  wordCount?: number;
  versions?: ArtifactVersion[];
}

export interface AgentArtifactCanvasDrawerProps {
  open: boolean;
  artifacts: ArtifactDeliverable[];
  activeArtifactId?: string;
  isDark?: boolean;
  onClose: () => void;
  onUpdateArtifact?: (updated: ArtifactDeliverable) => void;
  onApplyToChapter?: (content: string) => void;
  onApplyToOutline?: (title: string, content: string) => void;
  onSaveAsCharacter?: (title: string, content: string) => void;
  onSaveAsWorldRule?: (title: string, content: string) => void;
  onSendToAssistant?: (content: string, title?: string) => void;
}

const TYPE_CONFIG: Record<string, { label: string; color: string; icon: React.ReactNode }> = {
  chapter_text: { label: '正文精修稿', color: 'var(--ds-success)', icon: <FileTextOutlined /> },
  outline_draft: { label: '分卷细纲', color: 'var(--ds-accent)', icon: <ApartmentOutlined /> },
  character_card: { label: '人物档案设定', color: 'var(--ds-warning)', icon: <CompassOutlined /> },
  world_rule: { label: '世界观法则', color: 'var(--ds-accent)', icon: <CodeOutlined /> },
  causality_graph: { label: '伏笔因果拓扑', color: 'var(--ds-info)', icon: <ApartmentOutlined /> },
  code: { label: '代码/MCP服务', color: 'var(--ds-accent)', icon: <CodeOutlined /> },
  generic_doc: { label: '结构化产物', color: 'var(--ds-info)', icon: <FileTextOutlined /> },
};

/**
 * 现代 Agent 成果物画布面板 (Artifact / Canvas Drawer)
 * 对标 WorkBuddy artifact-slot-panel / ChatGPT Canvas / Antigravity artifacts：
 * 让 AI 生成的结构化产物（小说分卷、精修稿、人设卡、脑图）拥有独立的画布工作空间，
 * 支持源码/预览切换、一键复制、下载导出，并可一键直连推送到正文或设定数据库。
 */
export const AgentArtifactCanvasDrawer: React.FC<AgentArtifactCanvasDrawerProps> = ({
  open,
  artifacts,
  activeArtifactId,
  isDark: _isDark = false,
  onClose,
  onUpdateArtifact,
  onApplyToChapter,
  onApplyToOutline,
  onSaveAsCharacter,
  onSaveAsWorldRule,
  onSendToAssistant,
}) => {
  const { message: antdMessage } = AntdApp.useApp();
  const [selectedId, setSelectedId] = useState<string>(activeArtifactId || artifacts[0]?.id || '');
  const [viewMode, setViewMode] = useState<'preview' | 'raw' | 'diff'>('preview');
  const [copied, setCopied] = useState(false);
  const [versionIndexMap, setVersionIndexMap] = useState<Record<string, number>>({});
  // 成果物修订与版本追加状态
  const [isEditing, setIsEditing] = useState(false);
  const [editContent, setEditContent] = useState('');
  const [revisionSummary, setRevisionSummary] = useState('');
  // 画布默认居左侧滑出，与右侧常驻的全局 AI 助手同屏并列展示，互不遮挡
  const [drawerPlacement, setDrawerPlacement] = useState<'left' | 'right'>('left');

  // 当外部激活的成果物 ID 变化时，自动同步选中当前产物
  useEffect(() => {
    if (activeArtifactId) {
      setSelectedId(activeArtifactId);
    }
  }, [activeArtifactId]);

  // 当成果物列表更新且当前选中 ID 不在列表中时，自动回退到第一个产物
  useEffect(() => {
    if (artifacts.length > 0 && !artifacts.some((a) => a.id === selectedId)) {
      setSelectedId(artifacts[0].id);
    }
  }, [artifacts, selectedId]);

  // 同步选中的成果物
  const currentArtifact = artifacts.find((a) => a.id === (selectedId || activeArtifactId)) || artifacts[0];

  const allVersions: ArtifactVersion[] = currentArtifact?.versions && currentArtifact.versions.length > 0
    ? currentArtifact.versions
    : currentArtifact
      ? [{ versionIndex: 1, content: currentArtifact.content, createdAt: currentArtifact.createdAt, summary: '初始版' }]
      : [];

  const activeVerIdx = currentArtifact ? (versionIndexMap[currentArtifact.id] ?? allVersions.length) : 1;
  const currentVersion = allVersions.find((v) => v.versionIndex === activeVerIdx) || allVersions[allVersions.length - 1];
  const prevVersion = activeVerIdx > 1 ? allVersions.find((v) => v.versionIndex === activeVerIdx - 1) : null;
  const displayContent = currentVersion ? currentVersion.content : (currentArtifact?.content || '');

  const handlePrevVersion = () => {
    if (activeVerIdx > 1 && currentArtifact) {
      setIsEditing(false);
      setVersionIndexMap((prev) => ({ ...prev, [currentArtifact.id]: activeVerIdx - 1 }));
    }
  };

  const handleNextVersion = () => {
    if (activeVerIdx < allVersions.length && currentArtifact) {
      setIsEditing(false);
      setVersionIndexMap((prev) => ({ ...prev, [currentArtifact.id]: activeVerIdx + 1 }));
    }
  };

  const handleStartEdit = () => {
    setEditContent(displayContent);
    setRevisionSummary('');
    setIsEditing(true);
  };

  const handleCancelEdit = () => {
    setIsEditing(false);
  };

  const handleSaveRevision = () => {
    if (!currentArtifact) return;
    const trimmed = editContent.trim();
    if (!trimmed) {
      antdMessage.warning('修订内容不能为空');
      return;
    }
    const newVerIdx = allVersions.length + 1;
    const newVersion: ArtifactVersion = {
      versionIndex: newVerIdx,
      content: trimmed,
      createdAt: new Date().toISOString(),
      summary: revisionSummary.trim() || `作者修订版本 v${newVerIdx}`,
    };
    const updated: ArtifactDeliverable = {
      ...currentArtifact,
      content: trimmed,
      wordCount: trimmed.length,
      versions: [...allVersions, newVersion],
    };
    if (onUpdateArtifact) {
      onUpdateArtifact(updated);
    }
    setVersionIndexMap((prev) => ({ ...prev, [currentArtifact.id]: newVerIdx }));
    setIsEditing(false);
    antdMessage.success(`成果物已追加新版本 v${newVerIdx}！`);
  };

  const handleRollbackVersion = () => {
    if (!currentArtifact || !currentVersion) return;
    const newVerIdx = allVersions.length + 1;
    const restoredVer: ArtifactVersion = {
      versionIndex: newVerIdx,
      content: currentVersion.content,
      createdAt: new Date().toISOString(),
      summary: `回滚恢复至版本 ${currentVersion.versionIndex}${currentVersion.summary ? ` (${currentVersion.summary})` : ''}`,
    };
    const updated: ArtifactDeliverable = {
      ...currentArtifact,
      content: currentVersion.content,
      wordCount: currentVersion.content.length,
      versions: [...allVersions, restoredVer],
    };
    if (onUpdateArtifact) {
      onUpdateArtifact(updated);
    }
    setVersionIndexMap((prev) => ({ ...prev, [currentArtifact.id]: newVerIdx }));
    setIsEditing(false);
    antdMessage.success(`已回滚至版本 ${currentVersion.versionIndex}，并沉淀为最新版 v${newVerIdx}！`);
  };

  const handleCopy = () => {
    if (!currentArtifact) return;
    navigator.clipboard.writeText(displayContent);
    setCopied(true);
    antdMessage.success('成果物内容已复制到剪贴板');
    setTimeout(() => setCopied(false), 2000);
  };

  const handleExportMd = () => {
    if (!currentArtifact) return;
    const blob = new Blob([displayContent], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${currentArtifact.title || 'agent-deliverable'}-v${activeVerIdx}.md`;
    a.click();
    URL.revokeObjectURL(url);
    antdMessage.success('Markdown 文件已导出');
  };

  const handlePushToChapter = () => {
    if (!currentArtifact) return;
    if (onApplyToChapter) {
      onApplyToChapter(displayContent);
    } else {
      handleCopy();
      antdMessage.info('已复制正文，请在编辑器中粘贴应用');
    }
  };

  const typeMeta = currentArtifact ? (TYPE_CONFIG[currentArtifact.type] || TYPE_CONFIG.chapter_text) : TYPE_CONFIG.chapter_text;

  return (
    <Drawer
      title={
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', width: '100%' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span style={{ fontWeight: 600 }}>成果画布</span>
            {artifacts.length > 0 && (
              <Tag color="blue" style={{ fontSize: 11, padding: '0 6px', borderRadius: 4, margin: 0 }}>
                {artifacts.length} 份
              </Tag>
            )}
          </div>
          <Button
            size="small"
            type="text"
            onClick={() => setDrawerPlacement((p) => (p === 'left' ? 'right' : 'left'))}
            style={{ fontSize: 11, color: 'var(--ds-text-secondary)' }}
          >
            {drawerPlacement === 'left' ? '👉 贴右显示' : '👈 贴左显示'}
          </Button>
        </div>
      }
      placement={drawerPlacement}
      size="large"
      rootStyle={{ zIndex: DS_Z.drawer }}
      open={open}
      onClose={onClose}
      styles={{
        body: {
          padding: 0,
          display: 'flex',
          flexDirection: 'column',
          height: '100%',
          background: 'var(--ds-canvas)',
          color: 'var(--ds-text-primary)',
        },
      }}
    >
      {artifacts.length === 0 ? (
        <div style={{ padding: 40, textAlign: 'center', color: 'var(--ds-text-tertiary)' }}>
          暂无生成的成果物，通过 Agent 指令生成章节、大纲或角色后将在此画布呈现。
        </div>
      ) : (
        <>
          {/* 多成果物标签切换 */}
          {artifacts.length > 1 && (
            <div
              style={{
                padding: '8px 16px',
                background: 'var(--ds-surface)',
                borderBottom: '1px solid var(--ds-border)',
                overflowX: 'auto',
                display: 'flex',
                gap: 8,
              }}
            >
              {artifacts.map((a) => {
                const isSelected = a.id === currentArtifact?.id;
                const meta = TYPE_CONFIG[a.type] || TYPE_CONFIG.chapter_text;
                return (
                  <button
                    key={a.id}
                    onClick={() => setSelectedId(a.id)}
                    style={{
                      border: `1px solid ${isSelected ? meta.color : 'var(--ds-border)'}`,
                      background: isSelected ? 'var(--ds-surface-selected)' : 'transparent',
                      color: isSelected ? meta.color : 'var(--ds-text-secondary)',
                      borderRadius: 6,
                      padding: '4px 10px',
                      fontSize: 12,
                      fontWeight: isSelected ? 600 : 400,
                      cursor: 'pointer',
                      display: 'flex',
                      alignItems: 'center',
                      gap: 6,
                      whiteSpace: 'nowrap',
                      transition: 'all 0.15s ease',
                    }}
                  >
                    {meta.icon}
                    <span>{a.title}</span>
                  </button>
                );
              })}
            </div>
          )}

          {/* 成果物头部控制条 */}
          {currentArtifact && (
            <div
              style={{
                padding: '12px 16px',
                background: 'var(--ds-surface-elevated)',
                borderBottom: '1px solid var(--ds-border)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                flexWrap: 'wrap',
                gap: 8,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <span style={{ fontSize: 14, fontWeight: 700 }}>{currentArtifact.title}</span>
                <Tag color={typeMeta.color} style={{ fontSize: 11, padding: '1px 6px', margin: 0 }}>
                  {typeMeta.label}
                </Tag>
                {currentVersion?.summary && (
                  <Tag color="default" style={{ fontSize: 10, margin: 0, borderRadius: 4, maxWidth: 180, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {currentVersion.summary}
                  </Tag>
                )}
                {allVersions.length > 1 && (
                  <div
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 2,
                      background: 'var(--ds-surface-hover)',
                      borderRadius: 6,
                      padding: '2px 4px',
                    }}
                  >
                    <button
                      onClick={handlePrevVersion}
                      disabled={activeVerIdx <= 1}
                      style={{
                        border: 'none',
                        background: 'transparent',
                        color: activeVerIdx <= 1 ? 'var(--ds-text-disabled)' : 'var(--ds-text-primary)',
                        cursor: activeVerIdx <= 1 ? 'not-allowed' : 'pointer',
                        padding: '2px 4px',
                        display: 'flex',
                        alignItems: 'center',
                      }}
                      title="上一个版本"
                    >
                      <LeftOutlined style={{ fontSize: 10 }} />
                    </button>
                    <span style={{ fontSize: 11, fontWeight: 600, padding: '0 4px', color: 'var(--ds-text-primary)' }}>
                      版本 {activeVerIdx} / {allVersions.length}
                    </span>
                    <button
                      onClick={handleNextVersion}
                      disabled={activeVerIdx >= allVersions.length}
                      style={{
                        border: 'none',
                        background: 'transparent',
                        color: activeVerIdx >= allVersions.length ? 'var(--ds-text-disabled)' : 'var(--ds-text-primary)',
                        cursor: activeVerIdx >= allVersions.length ? 'not-allowed' : 'pointer',
                        padding: '2px 4px',
                        display: 'flex',
                        alignItems: 'center',
                      }}
                      title="下一个版本"
                    >
                      <RightOutlined style={{ fontSize: 10 }} />
                    </button>
                  </div>
                )}
                <span style={{ fontSize: 11, color: 'var(--ds-text-secondary)' }}>
                  {displayContent.length.toLocaleString()} 字符
                </span>
              </div>

              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                {/* 视图模式切换 */}
                {!isEditing && (
                  <div
                    style={{
                      display: 'flex',
                      background: 'var(--ds-surface-hover)',
                      borderRadius: 6,
                      padding: 2,
                    }}
                  >
                    <button
                      onClick={() => setViewMode('preview')}
                      style={{
                        border: 'none',
                        background: viewMode === 'preview' ? 'var(--ds-surface-raised)' : 'transparent',
                        color: 'var(--ds-text-primary)',
                        borderRadius: 4,
                        padding: '2px 8px',
                        fontSize: 11,
                        cursor: 'pointer',
                        display: 'flex',
                        alignItems: 'center',
                        gap: 4,
                      }}
                    >
                      <EyeOutlined /> 预览
                    </button>
                    <button
                      onClick={() => setViewMode('raw')}
                      style={{
                        border: 'none',
                        background: viewMode === 'raw' ? 'var(--ds-surface-raised)' : 'transparent',
                        color: 'var(--ds-text-primary)',
                        borderRadius: 4,
                        padding: '2px 8px',
                        fontSize: 11,
                        cursor: 'pointer',
                        display: 'flex',
                        alignItems: 'center',
                        gap: 4,
                      }}
                    >
                      <CodeOutlined /> 源码
                    </button>
                    {allVersions.length > 1 && (
                      <button
                        onClick={() => setViewMode('diff')}
                        style={{
                          border: 'none',
                          background: viewMode === 'diff' ? 'var(--ds-surface-raised)' : 'transparent',
                          color: viewMode === 'diff' ? 'var(--ds-accent)' : 'var(--ds-text-primary)',
                          borderRadius: 4,
                          padding: '2px 8px',
                          fontSize: 11,
                          cursor: 'pointer',
                          display: 'flex',
                          alignItems: 'center',
                          gap: 4,
                        }}
                      >
                        <DiffOutlined /> 对比
                      </button>
                    )}
                  </div>
                )}

                {isEditing ? (
                  <>
                    <Button
                      size="small"
                      type="primary"
                      icon={<SaveOutlined />}
                      onClick={handleSaveRevision}
                      style={{ fontSize: 12 }}
                    >
                      保存新版本 (v{allVersions.length + 1})
                    </Button>
                    <Button
                      size="small"
                      icon={<CloseOutlined />}
                      onClick={handleCancelEdit}
                      style={{ fontSize: 12 }}
                    >
                      取消
                    </Button>
                  </>
                ) : (
                  <>
                    {activeVerIdx < allVersions.length && (
                      <Button
                        size="small"
                        icon={<RollbackOutlined />}
                        onClick={handleRollbackVersion}
                        style={{ fontSize: 12, color: 'var(--ds-warning)', borderColor: 'var(--ds-warning)' }}
                      >
                        恢复此版本
                      </Button>
                    )}
                    <Button
                      size="small"
                      icon={<EditOutlined />}
                      onClick={handleStartEdit}
                      style={{ fontSize: 12 }}
                    >
                      修订追加
                    </Button>
                    <Button
                      size="small"
                      icon={copied ? <CheckOutlined /> : <CopyOutlined />}
                      onClick={handleCopy}
                      style={{ fontSize: 12 }}
                    >
                      {copied ? '已复制' : '复制'}
                    </Button>
                    <Button size="small" icon={<DownloadOutlined />} onClick={handleExportMd} style={{ fontSize: 12 }}>
                      导出
                    </Button>
                  </>
                )}
              </div>
            </div>
          )}

          {/* 成果物展示画布 */}
          {currentArtifact && (
            <div
              style={{
                flex: 1,
                overflowY: 'auto',
                padding: '16px 20px',
                fontSize: 13,
                lineHeight: 1.8,
                color: 'var(--ds-text-primary)',
                fontFamily: viewMode === 'raw' ? 'var(--ds-font-mono, monospace)' : 'inherit',
                whiteSpace: viewMode === 'raw' ? 'pre-wrap' : 'normal',
                wordBreak: 'break-word',
              }}
            >
              {isEditing ? (
                <div style={{ display: 'flex', flexDirection: 'column', height: '100%', gap: 12 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--ds-text-secondary)', minWidth: 60 }}>
                      修订摘要:
                    </span>
                    <Input
                      placeholder={`例如：基于版本 ${activeVerIdx} 优化情节冲突与人物对话细节`}
                      value={revisionSummary}
                      onChange={(e) => setRevisionSummary(e.target.value)}
                      size="small"
                      style={{ flex: 1 }}
                    />
                  </div>
                  <Input.TextArea
                    value={editContent}
                    onChange={(e) => setEditContent(e.target.value)}
                    rows={18}
                    style={{
                      flex: 1,
                      fontFamily: 'var(--ds-font-mono, monospace)',
                      fontSize: 13,
                      lineHeight: 1.7,
                      background: 'var(--ds-surface)',
                      color: 'var(--ds-text-primary)',
                      borderColor: 'var(--ds-border)',
                      resize: 'none',
                    }}
                  />
                </div>
              ) : viewMode === 'raw' ? (
                <pre style={{ margin: 0, background: 'transparent', padding: 0 }}>
                  {displayContent}
                </pre>
              ) : viewMode === 'diff' && prevVersion ? (
                <div>
                  <div
                    style={{
                      marginBottom: 12,
                      padding: '6px 12px',
                      borderRadius: 6,
                      background: 'var(--ds-accent-soft)',
                      border: '1px solid var(--ds-border)',
                      fontSize: 12,
                      color: 'var(--ds-accent)',
                    }}
                  >
                    正在对比：版本 {activeVerIdx - 1}（基准） vs 版本 {activeVerIdx}（当前版本）
                  </div>
                  <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.8 }}>
                    {diffSegments(prevVersion.content, displayContent, { charLevel: true }).map((seg, idx) => {
                      if (seg.op === 'add') {
                        return (
                          <span
                            key={idx}
                            style={{
                              background: 'var(--ds-success-soft)',
                              color: 'var(--ds-success)',
                              padding: '1px 3px',
                              borderRadius: 3,
                            }}
                          >
                            {seg.text}
                          </span>
                        );
                      }
                      if (seg.op === 'del') {
                        return (
                          <span
                            key={idx}
                            style={{
                              background: 'var(--ds-error-soft)',
                              color: 'var(--ds-error)',
                              textDecoration: 'line-through',
                              padding: '1px 3px',
                              borderRadius: 3,
                            }}
                          >
                            {seg.text}
                          </span>
                        );
                      }
                      return <span key={idx}>{seg.text}</span>;
                    })}
                  </div>
                </div>
              ) : (
                <div style={{ whiteSpace: 'pre-wrap' }}>
                  {displayContent}
                </div>
              )}
            </div>
          )}

          {/* 底部一键沉淀/推送工具栏 */}
          {currentArtifact && (
            <div
              style={{
                padding: '12px 16px',
                background: 'var(--ds-surface-elevated)',
                borderTop: '1px solid var(--ds-border)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
              }}
            >
              <div style={{ fontSize: 12, color: 'var(--ds-text-tertiary)' }}>
                一键直连：直接沉淀为小说实际业务数据
              </div>

              <Space>
                {onSendToAssistant && (
                  <Button
                    icon={<SendOutlined />}
                    onClick={() => onSendToAssistant(displayContent, currentArtifact.title)}
                    style={{ borderRadius: 6, fontSize: 12 }}
                  >
                    送入 AI 润色
                  </Button>
                )}
                {currentArtifact.type === 'chapter_text' && (
                  <Button
                    type="primary"
                    icon={<SendOutlined />}
                    onClick={handlePushToChapter}
                    style={{ background: 'var(--ds-success)', border: 'none', borderRadius: 6, fontSize: 12 }}
                  >
                    一键推送到当前章节
                  </Button>
                )}
                {currentArtifact.type === 'outline_draft' && onApplyToOutline && (
                  <Button
                    type="primary"
                    icon={<ApartmentOutlined />}
                    onClick={() => onApplyToOutline(currentArtifact.title, displayContent)}
                    style={{ background: 'var(--ds-primary)', border: 'none', borderRadius: 6, fontSize: 12 }}
                  >
                    沉淀为当前大纲
                  </Button>
                )}
                {currentArtifact.type === 'character_card' && onSaveAsCharacter && (
                  <Button
                    type="primary"
                    icon={<CompassOutlined />}
                    onClick={() => onSaveAsCharacter(currentArtifact.title, displayContent)}
                    style={{ background: 'var(--ds-warning)', border: 'none', borderRadius: 6, fontSize: 12 }}
                  >
                    写入活跃角色库
                  </Button>
                )}
                {currentArtifact.type === 'world_rule' && onSaveAsWorldRule && (
                  <Button
                    type="primary"
                    icon={<CodeOutlined />}
                    onClick={() => onSaveAsWorldRule(currentArtifact.title, displayContent)}
                    style={{ background: 'var(--ds-accent)', border: 'none', borderRadius: 6, fontSize: 12 }}
                  >
                    写入世界观设定
                  </Button>
                )}
              </Space>
            </div>
          )}
        </>
      )}
    </Drawer>
  );
};
