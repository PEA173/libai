import React, { useState, useEffect, useMemo } from 'react';
import { Modal, Input, Radio, Button, Tag, Space, Typography, Spin, message } from 'antd';
import { DS_Z } from '../../../design-system/tokens/layers';
import { Icon } from '../../../design-system/icons';
import type { ThemeColors } from '../editorTypes';
import type { HighlightEntity } from '../extensions/EntityHighlighter';
import { charactersApi, worldApi, foreshadowingsApi, causalityApi } from '@/api/creative';
import { novelApi } from '@/api/novel';
import { zhErr } from '@/api/client';

const { Text, Paragraph } = Typography;
const { TextArea } = Input;

interface BacklinkChapterItem {
  chapterId: string;
  chapterNumber: number;
  title: string;
  count: number;
  snippets: string[];
}

function renderHighlightedSnippet(snippet: string, keyword: string): React.ReactNode {
  if (!keyword || !snippet.includes(keyword)) return snippet;
  const parts = snippet.split(keyword);
  return parts.map((part, idx) => (
    <React.Fragment key={idx}>
      {part}
      {idx < parts.length - 1 && <span className="ds-highlight-match">{keyword}</span>}
    </React.Fragment>
  ));
}

export interface EntityQuickPeekModalProps {
  visible: boolean;
  onClose: () => void;
  mode: 'peek' | 'sink';
  entity?: HighlightEntity | null;
  initialName?: string;
  /** 沉淀模式预选类型（左栏伏笔「+」直达 foreshadow；缺省 character） */
  initialSinkType?: HighlightEntity['type'];
  contextText?: string;
  novelId: string | number;
  theme: ThemeColors;
  isDark?: boolean;
  onEntityUpdated?: (entity: HighlightEntity) => void;
  onEntityCreated?: (entity: HighlightEntity) => void;
  onSendToChat?: (text: string) => void;
  onJumpToOccurrence?: (keyword: string) => void;
  onJumpToChapter?: (chapterNum: number, keyword?: string) => void;
}

const WORLD_CATEGORIES = ['宗门势力', '地理秘境', '功法秘籍', '法宝神兵', '境界体系', '天道法则', '其他'];
const CHARACTER_ROLES = ['主角', '主要配角', '反派对手', '导师长辈', '同门道友', '路人配角'];
const FORESHADOW_IMPORTANCE = [
  { value: 'critical', label: '核心主线' },
  { value: 'normal', label: '支线剧情' },
  { value: 'minor', label: '人物细节' },
];

/** 题材化设定卡字段模板（一键填充结构化骨架，兼顾作者查阅与 AI 上下文召回） */
const GENRE_ENTITY_TEMPLATES: Record<
  HighlightEntity['type'],
  Array<{ label: string; skeleton: string }>
> = {
  character: [
    { label: '玄幻修仙', skeleton: '【境界修为】\n【所属宗门】\n【核心功法/法宝】\n【性格与软肋】\n【隐藏执念】' },
    { label: '都市异能', skeleton: '【公开身份】\n【真实异能/金手指】\n【所属势力】\n【核心利益诉求】\n【致命弱点】' },
    { label: '科幻星际', skeleton: '【所属阵营】\n【职级与专长】\n【义体/装备】\n【立场与底线】' },
    { label: '古言权谋', skeleton: '【家世爵位】\n【朝堂立场】\n【核心谋算】\n【情感羁绊与软肋】' },
  ],
  world: [
    { label: '玄幻修仙', skeleton: '【品阶/等级划分】\n【核心法则】\n【主要势力格局】\n【禁忌与代价】' },
    { label: '都市异能', skeleton: '【异能体系】\n【表里世界规则】\n【隐秘组织】\n【使用代价】' },
    { label: '科幻星际', skeleton: '【科技树/物理约束】\n【星域势力】\n【社会制度】\n【资源与冲突焦点】' },
    { label: '古言权谋', skeleton: '【官制与礼法】\n【世家/皇权格局】\n【地理疆域】\n【隐秘旧案】' },
  ],
  foreshadow: [
    { label: '标准伏笔卡', skeleton: '【埋设语境】\n【表面误导】\n【真实真相】\n【预计回收节点】\n【关联人物】' },
  ],
  causality: [
    { label: '标准因果卡', skeleton: '【触发诱因】\n【关键转折】\n【连锁后果】\n【波及势力/人物】' },
  ],
};

export const EntityQuickPeekModal: React.FC<EntityQuickPeekModalProps> = ({
  visible,
  onClose,
  mode,
  entity,
  initialName = '',
  initialSinkType,
  contextText = '',
  novelId,
  theme,
  onEntityUpdated,
  onEntityCreated,
  onSendToChat,
  onJumpToOccurrence,
  onJumpToChapter,
}) => {
  // ===== 沉淀模式表单状态 =====
  const [sinkType, setSinkType] = useState<HighlightEntity['type']>('character');
  const [sinkName, setSinkName] = useState('');
  const [sinkSubTag, setSinkSubTag] = useState('');
  const [sinkDesc, setSinkDesc] = useState('');
  const [submitting, setSubmitting] = useState(false);

  // ===== 速览模式编辑状态 =====
  const [isEditing, setIsEditing] = useState(false);
  const [editName, setEditName] = useState('');
  const [editSubTag, setEditSubTag] = useState('');
  const [editDesc, setEditDesc] = useState('');
  const [updating, setUpdating] = useState(false);

  // ===== 全书反向出场索引（Backlinks）状态 =====
  const [backlinksLoading, setBacklinksLoading] = useState(false);
  const [backlinksError, setBacklinksError] = useState<string | null>(null);
  const [backlinksStats, setBacklinksStats] = useState({ totalChapters: 0, totalMentions: 0 });
  const [backlinksItems, setBacklinksItems] = useState<BacklinkChapterItem[]>([]);

  // 速览模式拉取全书出场索引
  useEffect(() => {
    if (!visible || mode !== 'peek' || !entity?.name || !novelId) {
      setBacklinksItems([]);
      setBacklinksStats({ totalChapters: 0, totalMentions: 0 });
      setBacklinksError(null);
      setBacklinksLoading(false);
      return;
    }
    let cancelled = false;
    setBacklinksLoading(true);
    setBacklinksError(null);
    novelApi
      .getEntityBacklinks(String(novelId), entity.name, 20)
      .then((res) => {
        if (cancelled) return;
        setBacklinksStats({
          totalChapters: res.totalChapters,
          totalMentions: res.totalMentions,
        });
        setBacklinksItems(Array.isArray(res.items) ? res.items : []);
      })
      .catch((err) => {
        if (cancelled) return;
        console.error('[EntityQuickPeekModal] 查询反向出场索引失败:', err);
        setBacklinksError('出场记录加载失败，请稍后再试');
        setBacklinksItems([]);
      })
      .finally(() => {
        if (!cancelled) setBacklinksLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [visible, mode, entity?.name, novelId]);

  // 初始化重置
  useEffect(() => {
    if (!visible) {
      setIsEditing(false);
      setSubmitting(false);
      setUpdating(false);
      return;
    }

    if (mode === 'sink') {
      const cleanName = (initialName || '').trim().slice(0, 30);
      setSinkName(cleanName);
      const sinkType0 = initialSinkType || 'character';
      setSinkType(sinkType0);
      setSinkSubTag(
        sinkType0 === 'foreshadow'
          ? FORESHADOW_IMPORTANCE[1].value
          : sinkType0 === 'world'
            ? WORLD_CATEGORIES[WORLD_CATEGORIES.length - 1]
            : CHARACTER_ROLES[0],
      );
      // 自动以划词所在句子作为出场语境初始描述
      const cleanContext = (contextText || '').trim();
      setSinkDesc(cleanContext ? `首次出场语境：${cleanContext}` : '');
    } else if (entity) {
      setEditName(entity.name);
      setEditSubTag(entity.role || entity.category || entity.status || '');
      setEditDesc(entity.description || entity.rules || entity.personality || '');
    }
  }, [visible, mode, entity, initialName, initialSinkType, contextText]);

  // 类型元数据
  const typeMeta = useMemo(() => {
    const currentType = mode === 'peek' ? (entity?.type || 'character') : sinkType;
    switch (currentType) {
      case 'character':
        return { label: '角色设定', color: 'var(--ds-accent)' };
      case 'world':
        return { label: '世界观法则', color: 'var(--ds-success)' };
      case 'foreshadow':
        return { label: '剧情伏笔', color: 'var(--ds-warning)' };
      case 'causality':
        return { label: '因果链条', color: 'var(--ds-info-500)' };
      default:
        return { label: '设定', color: 'var(--ds-neutral-500)' };
    }
  }, [mode, entity, sinkType]);

  // ===== 一键沉淀提交 =====
  const handleSinkSubmit = async () => {
    const name = sinkName.trim();
    if (!name || name.length < 2 || name.length > 30) {
      message.warning('设定名称需为 2-30 个字符');
      return;
    }
    if (!novelId) {
      message.error('未关联作品，无法沉淀设定');
      return;
    }

    setSubmitting(true);
    try {
      let createdEntity: HighlightEntity | null = null;
      if (sinkType === 'character') {
        const res: any = await charactersApi.create({
          novel_id: String(novelId),
          name,
          role: sinkSubTag,
          description: sinkDesc.trim(),
        } as any);
        const data = res?.data;
        createdEntity = {
          id: String(data?.id ?? name),
          name,
          type: 'character',
          role: sinkSubTag,
          description: sinkDesc.trim(),
        };
      } else if (sinkType === 'world') {
        const res: any = await worldApi.create({
          novel_id: Number(novelId),
          name,
          category: sinkSubTag || '其他',
          description: sinkDesc.trim(),
          rules: sinkDesc.trim(),
        } as any);
        const data = res?.data;
        createdEntity = {
          id: String(data?.id ?? name),
          name,
          type: 'world',
          category: sinkSubTag,
          description: sinkDesc.trim(),
          rules: sinkDesc.trim(),
        };
      } else if (sinkType === 'causality') {
        const res: any = await causalityApi.create({
          novel_id: Number(novelId),
          title: name,
          cause: name,
          effect: sinkDesc.trim(),
        } as any);
        const data = res?.data;
        createdEntity = {
          id: String(data?.id ?? name),
          name,
          type: 'causality',
          description: sinkDesc.trim(),
        };
      } else {
        const res: any = await foreshadowingsApi.create({
          novel_id: Number(novelId),
          title: name,
          importance: sinkSubTag || 'normal',
          description: sinkDesc.trim(),
          status: 'planted',
        } as any);
        const data = res?.data;
        createdEntity = {
          id: String(data?.id ?? name),
          name,
          type: 'foreshadow',
          importance: sinkSubTag,
          description: sinkDesc.trim(),
          status: 'planted',
        };
      }

      message.success(`已沉淀${typeMeta.label}「${name}」并同步高亮`);
      if (createdEntity && onEntityCreated) {
        onEntityCreated(createdEntity);
      }
      onClose();
    } catch (err) {
      console.error('沉淀设定失败:', err);
      message.error(`沉淀设定失败：${zhErr(err)}`);
    } finally {
      setSubmitting(false);
    }
  };

  // ===== 速览模式：原地编辑保存 =====
  const handleUpdateSubmit = async () => {
    if (!entity || !entity.id) return;
    const name = editName.trim();
    if (!name || name.length < 2 || name.length > 30) {
      message.warning('设定名称需为 2-30 个字符');
      return;
    }

    setUpdating(true);
    try {
      const updatedEntity: HighlightEntity = {
        ...entity,
        name,
        description: editDesc.trim(),
      };

      if (entity.type === 'character') {
        updatedEntity.role = editSubTag;
        await charactersApi.update(entity.id, {
          name,
          role: editSubTag,
          description: editDesc.trim(),
        } as any);
      } else if (entity.type === 'world') {
        updatedEntity.category = editSubTag;
        updatedEntity.rules = editDesc.trim();
        await worldApi.update(entity.id, {
          name,
          category: editSubTag,
          description: editDesc.trim(),
          rules: editDesc.trim(),
        } as any);
      } else if (entity.type === 'causality') {
        await causalityApi.update(entity.id, {
          title: name,
          cause: name,
          effect: editDesc.trim(),
        } as any);
      } else {
        updatedEntity.status = editSubTag;
        await foreshadowingsApi.update(entity.id, {
          title: name,
          description: editDesc.trim(),
          status: editSubTag,
        } as any);
      }

      message.success(`已更新设定「${name}」`);
      setIsEditing(false);
      if (onEntityUpdated) {
        onEntityUpdated(updatedEntity);
      }
    } catch (err) {
      console.error('更新设定失败:', err);
      message.error(`更新设定失败：${zhErr(err)}`);
    } finally {
      setUpdating(false);
    }
  };

  // ===== 发送给右侧 AI 助手 =====
  const handleSendToAI = () => {
    if (!onSendToChat) return;
    const targetName = mode === 'peek' ? entity?.name : sinkName;
    const targetDesc = mode === 'peek'
      ? (entity?.description || entity?.rules || '')
      : sinkDesc;
    const targetSub = mode === 'peek'
      ? (entity?.role || entity?.category || '')
      : sinkSubTag;

    const promptText = `【${typeMeta.label}探针】\n名称：${targetName}\n类型/定位：${targetSub || '无'}\n设定详情：${targetDesc || '暂无详细描述'}\n请结合当前章节内容，分析该设定的出场合理性或提供后续情节延伸建议。`;
    onSendToChat(promptText);
    onClose();
  };

  return (
    <Modal
      open={visible}
      onCancel={onClose}
      zIndex={DS_Z.modal}
      footer={null}
      destroyOnHidden
      width={480}
      title={
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <Tag color={typeMeta.color} style={{ margin: 0 }}>
            {typeMeta.label}
          </Tag>
          <span style={{ fontSize: 15, fontWeight: 600, color: theme.textPrimary }}>
            {mode === 'peek' ? (entity?.name || '设定速览') : '沉淀为设定卡片'}
          </span>
        </div>
      }
      styles={{
        body: {
          background: theme.cardBg,
          color: theme.textPrimary,
          borderRadius: 12,
        },
        header: {
          background: theme.cardBg,
          borderBottom: `1px solid ${theme.border}`,
          paddingBottom: 12,
        },
      }}
    >
      {mode === 'peek' && entity ? (
        /* ===== 速览模式 (Quick Peek) ===== */
        <div style={{ paddingTop: 8 }}>
          {!isEditing ? (
            /* 查看态 */
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <Text strong style={{ fontSize: 16, color: theme.textPrimary }}>
                  {entity.name}
                </Text>
                {(entity.role || entity.category || entity.status) && (
                  <Tag style={{ background: theme.hoverBg, color: theme.accent, border: 'none' }}>
                    {entity.role || entity.category || entity.status}
                  </Tag>
                )}
                {entity.importance && (
                  <Tag style={{ background: theme.hoverBg, color: theme.textSecondary, border: 'none' }}>
                    {entity.importance === 'critical' ? '核心' : '普通'}
                  </Tag>
                )}
              </div>

              <div
                style={{
                  background: theme.hoverBg,
                  borderRadius: 8,
                  padding: '10px 12px',
                  maxHeight: 220,
                  overflowY: 'auto',
                }}
              >
                <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 4 }}>
                  设定规则 / 描述：
                </Text>
                <Paragraph
                  style={{
                    margin: 0,
                    fontSize: 13,
                    lineHeight: 1.6,
                    color: theme.textPrimary,
                    whiteSpace: 'pre-wrap',
                  }}
                >
                  {entity.description || entity.rules || entity.personality || '（暂无详细说明，点击下方按钮就地补充）'}
                </Paragraph>
              </div>

              {/* ===== 全书反向出场索引 ===== */}
              <div
                data-testid="entity-backlinks-section"
                style={{
                  background: theme.hoverBg,
                  border: `1px solid ${theme.border}`,
                  borderRadius: 8,
                  padding: '10px 12px',
                }}
              >
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    marginBottom: 8,
                  }}
                >
                  <Text strong style={{ fontSize: 12, color: theme.textPrimary }}>
                    全书出场索引
                  </Text>
                  {!backlinksLoading && !backlinksError && (
                    <Text type="secondary" style={{ fontSize: 11 }}>
                      共 {backlinksStats.totalChapters} 章 · {backlinksStats.totalMentions} 次提及
                    </Text>
                  )}
                </div>

                {backlinksLoading ? (
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '8px 0' }}>
                    <Spin size="small" />
                    <Text type="secondary" style={{ fontSize: 12 }}>正在检索全书出场记录…</Text>
                  </div>
                ) : backlinksError ? (
                  <Text type="secondary" style={{ fontSize: 12 }}>{backlinksError}</Text>
                ) : backlinksItems.length === 0 ? (
                  <Text type="secondary" style={{ fontSize: 12 }}>暂未在已保存章节中检索到出场记录</Text>
                ) : (
                  <div
                    style={{
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 6,
                      maxHeight: 180,
                      overflowY: 'auto',
                    }}
                  >
                    {backlinksItems.map((item) => (
                      <button
                        key={item.chapterId || String(item.chapterNumber)}
                        type="button"
                        onClick={() => {
                          if (onJumpToChapter) {
                            onJumpToChapter(item.chapterNumber, entity.name);
                            onClose();
                          } else if (onJumpToOccurrence) {
                            onJumpToOccurrence(entity.name);
                          }
                        }}
                        style={{
                          textAlign: 'left',
                          width: '100%',
                          padding: '6px 8px',
                          borderRadius: 6,
                          border: `1px solid ${theme.border}`,
                          background: theme.cardBg,
                          cursor: 'pointer',
                          display: 'flex',
                          flexDirection: 'column',
                          gap: 3,
                        }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                          <span style={{ fontSize: 12, fontWeight: 500, color: theme.textPrimary }}>
                            第 {item.chapterNumber} 章 · {item.title}
                          </span>
                          <Tag style={{ margin: 0, fontSize: 11 }}>{item.count} 次</Tag>
                        </div>
                        {item.snippets[0] && (
                          <span
                            style={{
                              fontSize: 11,
                              color: theme.textSecondary,
                              lineHeight: 1.5,
                              overflow: 'hidden',
                              textOverflow: 'ellipsis',
                              whiteSpace: 'nowrap',
                            }}
                          >
                            {renderHighlightedSnippet(item.snippets[0], entity.name)}
                          </span>
                        )}
                      </button>
                    ))}
                  </div>
                )}
              </div>

              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 8 }}>
                <Space>
                  {onJumpToOccurrence && (
                    <Button
                      size="small"
                      onClick={() => onJumpToOccurrence(entity.name)}
                      icon={<Icon name="search" size={13} tone="accent" />}
                    >
                      跳查出场
                    </Button>
                  )}
                  {onSendToChat && (
                    <Button
                      size="small"
                      onClick={handleSendToAI}
                      icon={<Icon name="send" size={13} tone="accent" />}
                    >
                      问 AI 建议
                    </Button>
                  )}
                </Space>
                <Button type="primary" size="small" onClick={() => setIsEditing(true)}>
                  编辑设定
                </Button>
              </div>
            </div>
          ) : (
            /* 原地编辑态 */
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <div>
                <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 4 }}>
                  设定名称
                </Text>
                <Input
                  value={editName}
                  onChange={(e) => setEditName(e.target.value)}
                  maxLength={30}
                />
              </div>

              <div>
                <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 4 }}>
                  {entity.type === 'character' ? '角色身份 / 定位' : entity.type === 'world' ? '法则类别' : '伏笔状态'}
                </Text>
                {entity.type === 'character' ? (
                  <Radio.Group
                    size="small"
                    value={editSubTag}
                    onChange={(e) => setEditSubTag(e.target.value)}
                  >
                    {CHARACTER_ROLES.map((r) => (
                      <Radio.Button key={r} value={r}>
                        {r}
                      </Radio.Button>
                    ))}
                  </Radio.Group>
                ) : entity.type === 'world' ? (
                  <Radio.Group
                    size="small"
                    value={editSubTag}
                    onChange={(e) => setEditSubTag(e.target.value)}
                  >
                    {WORLD_CATEGORIES.map((c) => (
                      <Radio.Button key={c} value={c}>
                        {c}
                      </Radio.Button>
                    ))}
                  </Radio.Group>
                ) : (
                  <Input
                    value={editSubTag}
                    onChange={(e) => setEditSubTag(e.target.value)}
                    placeholder="状态，例如：planted/resolved"
                  />
                )}
              </div>

              <div>
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4, gap: 8, flexWrap: 'wrap' }}>
                  <Text type="secondary" style={{ fontSize: 12 }}>
                    设定详述 / 规则
                  </Text>
                  <Space size={4} wrap>
                    {(GENRE_ENTITY_TEMPLATES[entity.type] || []).map((tpl) => (
                      <Button
                        key={tpl.label}
                        size="small"
                        type="dashed"
                        onClick={() =>
                          setEditDesc((prev) => (prev.trim() ? `${prev.trim()}\n\n${tpl.skeleton}` : tpl.skeleton))
                        }
                        style={{ fontSize: 11, height: 22, padding: '0 6px' }}
                      >
                        + {tpl.label}模板
                      </Button>
                    ))}
                  </Space>
                </div>
                <TextArea
                  rows={5}
                  value={editDesc}
                  onChange={(e) => setEditDesc(e.target.value)}
                  placeholder="录入背景、特点、生平或具体世界观法则..."
                />
              </div>

              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 4 }}>
                <Button size="small" onClick={() => setIsEditing(false)}>
                  取消
                </Button>
                <Button
                  type="primary"
                  size="small"
                  loading={updating}
                  onClick={handleUpdateSubmit}
                >
                  保存更新
                </Button>
              </div>
            </div>
          )}
        </div>
      ) : (
        /* ===== 沉淀模式 (Lore Sinker) ===== */
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14, paddingTop: 8 }}>
          <div>
            <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 4 }}>
              设定类型
            </Text>
            <Radio.Group
              value={sinkType}
              onChange={(e) => {
                const nextType = e.target.value;
                setSinkType(nextType);
                if (nextType === 'character') setSinkSubTag(CHARACTER_ROLES[0]);
                else if (nextType === 'world') setSinkSubTag(WORLD_CATEGORIES[0]);
                else if (nextType === 'causality') setSinkSubTag('主线因果');
                else setSinkSubTag('normal');
              }}
            >
              <Radio.Button value="character">角色</Radio.Button>
              <Radio.Button value="world">世界观法则</Radio.Button>
              <Radio.Button value="foreshadow">剧情伏笔</Radio.Button>
              <Radio.Button value="causality">因果链</Radio.Button>
            </Radio.Group>
          </div>

          <div>
            <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 4 }}>
              设定名称（划词自动填入）
            </Text>
            <Input
              value={sinkName}
              onChange={(e) => setSinkName(e.target.value)}
              placeholder="请输入设定名称"
              maxLength={30}
            />
          </div>

          <div>
            <Text type="secondary" style={{ fontSize: 12, display: 'block', marginBottom: 4 }}>
              {sinkType === 'character' ? '角色身份定位' : sinkType === 'world' ? '法则分类' : sinkType === 'causality' ? '因果关联' : '伏笔重要度'}
            </Text>
            {sinkType === 'character' ? (
              <Radio.Group
                size="small"
                value={sinkSubTag}
                onChange={(e) => setSinkSubTag(e.target.value)}
              >
                {CHARACTER_ROLES.map((r) => (
                  <Radio.Button key={r} value={r}>
                    {r}
                  </Radio.Button>
                ))}
              </Radio.Group>
            ) : sinkType === 'world' ? (
              <Radio.Group
                size="small"
                value={sinkSubTag}
                onChange={(e) => setSinkSubTag(e.target.value)}
              >
                {WORLD_CATEGORIES.map((c) => (
                  <Radio.Button key={c} value={c}>
                    {c}
                  </Radio.Button>
                ))}
              </Radio.Group>
            ) : sinkType === 'causality' ? (
              <Radio.Group
                size="small"
                value={sinkSubTag}
                onChange={(e) => setSinkSubTag(e.target.value)}
              >
                {['主线因果', '次级因果', '隐藏伏脉'].map((c) => (
                  <Radio.Button key={c} value={c}>
                    {c}
                  </Radio.Button>
                ))}
              </Radio.Group>
            ) : (
              <Radio.Group
                size="small"
                value={sinkSubTag}
                onChange={(e) => setSinkSubTag(e.target.value)}
              >
                {FORESHADOW_IMPORTANCE.map((imp) => (
                  <Radio.Button key={imp.value} value={imp.value}>
                    {imp.label}
                  </Radio.Button>
                ))}
              </Radio.Group>
            )}
          </div>

          <div>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4, gap: 8, flexWrap: 'wrap' }}>
              <Text type="secondary" style={{ fontSize: 12 }}>
                初出场语境与设定备忘
              </Text>
              <Space size={4} wrap>
                {(GENRE_ENTITY_TEMPLATES[sinkType] || []).map((tpl) => (
                  <Button
                    key={tpl.label}
                    size="small"
                    type="dashed"
                    onClick={() =>
                      setSinkDesc((prev) => (prev.trim() ? `${prev.trim()}\n\n${tpl.skeleton}` : tpl.skeleton))
                    }
                    style={{ fontSize: 11, height: 22, padding: '0 6px' }}
                  >
                    + {tpl.label}模板
                  </Button>
                ))}
              </Space>
            </div>
            <TextArea
              rows={4}
              value={sinkDesc}
              onChange={(e) => setSinkDesc(e.target.value)}
              placeholder="自动截取当前句子作为出场语境，也可点击上方题材模板一键生成结构化字段..."
            />
          </div>

          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 4 }}>
            <Button onClick={onClose}>取消</Button>
            <Button
              type="primary"
              loading={submitting}
              onClick={handleSinkSubmit}
              icon={<Icon name="save" size={13} />}
            >
              立即沉淀并高亮
            </Button>
          </div>
        </div>
      )}
    </Modal>
  );
};

export default EntityQuickPeekModal;
