import React, { useState, useEffect, useCallback, useMemo } from 'react';
import {
  Card,
  Button,
  Spin,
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
  Slider,
  Tooltip,
} from 'antd';
import {
  RobotOutlined,
  CopyOutlined,
  BulbOutlined,
  ShakeOutlined,
  CopyOutlined as CopyIcon,
  EyeOutlined,
  StarOutlined,
} from '@ant-design/icons';
import { useParams } from 'react-router-dom';
import { fetchPoolSource } from '@/api/incubate';
import { useIncubationStore } from '@/stores/useIncubationStore';
import { useRankingStore } from '@/stores/useRankingStore';
import type { PoolSourceCard } from '@/api/incubate';

const { Title, Text, Paragraph } = Typography;

interface AIIdeationSourceProcessorProps {
  sourceKey: 'ai_ideation';
  onComplete: () => void;
  project: any;
}

export const AIIdeationSourceProcessor: React.FC<AIIdeationSourceProcessorProps> = ({
  onComplete,
  project,
}) => {
  const { projectId: routeProjectId } = useParams<{ projectId: string }>();
  const projectId = routeProjectId || project?.project_id;
  const updateProject = useIncubationStore((s) => s.updateProject);
  const [cards, setCards] = useState<PoolSourceCard[]>([]);
  const [generating, setGenerating] = useState(false);
  // 宁缺毋滥阻断：AI/数据不可用时不产占位内容，展示明确原因
  const [blocked, setBlocked] = useState<any>(null);
  const [count, setCount] = useState(6);
  const [temperature, setTemperature] = useState<number>(() => {
    try {
      const saved = Number(window.localStorage.getItem('libai_ideation_temperature'));
      if (Number.isFinite(saved) && saved >= 0.1 && saved <= 1.0) return saved;
    } catch (err) {
      console.warn('[AIIdeationSourceProcessor] 读取创造性偏好失败:', err);
    }
    return 0.8;
  });
  useEffect(() => {
    try {
      window.localStorage.setItem('libai_ideation_temperature', String(temperature));
    } catch (err) {
      console.warn('[AIIdeationSourceProcessor] 保存创造性偏好失败:', err);
    }
  }, [temperature]);
  const [customPrompt, setCustomPrompt] = useState('');
  const [selectedCards, setSelectedCards] = useState<string[]>([]);
  const [showDetailModal, setShowDetailModal] = useState(false);
  const [selectedCard, setSelectedCard] = useState<PoolSourceCard | null>(null);
  // 本轮生成策略（灵感构思 v2：后端每次自动轮换，「重新生成」= 换视角而非重摇骰子）
  const [strategyLabel, setStrategyLabel] = useState('');

  const blueprint = project.blueprint || {};
  // 蓝图字段兼容：分类与标签面板按 string[] 写入 core_genres/key_tags，
  // 历史数据可能是逗号字符串；统一归一化，避免 .split 崩溃。
  const toList = (v: unknown): string[] =>
    Array.isArray(v)
      ? v.map(String).map((s) => s.trim()).filter(Boolean)
      : typeof v === 'string'
        ? v.split(',').map((s) => s.trim()).filter(Boolean)
        : [];
  const anchors = {
    channel: blueprint.channel || '',
    category: blueprint.category || '',
    genres: toList(blueprint.core_genres),
    tags: toList(blueprint.key_tags),
  };
  // 注入真实市场热度（扫榜/灵感箱已采集的榜单热标签），让纯创意贴合市场，避免脱离趋势空想
  const hotTags = useRankingStore((s) => s.hotTags);
  const market = useMemo(() => {
    const m: Record<string, number> = {};
    hotTags.slice(0, 10).forEach((t) => { if (t.name) m[t.name] = t.heat; });
    return m;
  }, [hotTags]);

  const generateCards = useCallback(async () => {
    setGenerating(true);
    try {
      const result = await fetchPoolSource('ai', anchors, market, [], {
        count,
        temperature,
        custom_prompt: customPrompt,
      });
      // 宁缺毋滥：AI/数据不可用 → 明确阻断并展示原因，不产占位方案
      if (result?.blocked) {
        const reason = result.reason;
        const blockedMsg = reason?.msg || 'AI 服务暂不可用';
        setBlocked({ msg: blockedMsg, suggestion: reason?.suggestion });
        setCards([]);
        message.error(blockedMsg);
        return;
      }
      if (result?.cards?.length) {
        setBlocked(null);
        setCards(result.cards);
        setStrategyLabel(result.strategy_label || '');
        message.success(`生成了 ${result.cards.length} 张创作灵感卡（基于 ${result.evidence?.length || 0} 本真实榜单书）`);
      } else {
        setBlocked({ msg: 'AI 未返回方案，请重试' });
        message.warning('AI 未返回方案，请重试');
      }
    } catch (e: any) {
      setBlocked({ msg: e?.response?.data?.detail || e?.message || 'AI 服务异常' });
      message.error(`生成失败: ${e?.response?.data?.detail || e?.message}`);
    } finally {
      setGenerating(false);
    }
  }, [anchors, market, count, temperature, customPrompt]);

  useEffect(() => {
    if (cards.length === 0) {
      generateCards();
    }
  }, [generateCards]);

  const handleAddToPool = async (card: PoolSourceCard) => {
    try {
      await updateProject(projectId!, {
        ai_content: {
          ...project.ai_content,
          sources_text: (project.ai_content?.sources_text || '') + `\n\n[AI构思] ${card.title}: ${card.content}`,
        },
      });
      message.success('已加入素材库素材');
    } catch (e: any) {
      message.error('加入失败');
    }
  };

  const handleView = (card: PoolSourceCard) => {
    setSelectedCard(card);
    setShowDetailModal(true);
  };

  const handleBatchAdd = async () => {
    if (selectedCards.length === 0) {
      message.warning('请先选择方案');
      return;
    }
    const selected = cards.filter(c => selectedCards.includes(c.title));
    if (selected.length === 0) return;
    const appendedText = selected
      .map((card) => `[AI构思] ${card.title}: ${card.content}`)
      .join('\n\n');
    try {
      await updateProject(projectId!, {
        ai_content: {
          ...project.ai_content,
          sources_text: `${project.ai_content?.sources_text || ''}\n\n${appendedText}`.trim(),
        },
      });
      message.success(`已批量加入 ${selected.length} 份素材`);
      setSelectedCards([]);
    } catch {
      message.error('批量加入失败');
    }
  };

  const handleRegenerate = async () => {
    setCards([]);
    await generateCards();
  };

  const handleComplete = () => {
    if (cards.length === 0) {
      // 内嵌 WebView 会静默拦截 window.confirm（返回 undefined），必须用 antd Modal
      Modal.confirm({
        title: '暂无 AI 生成方案',
        content: '确定要在没有灵感卡的情况下跳过本阶段吗？',
        okText: '确定跳过',
        cancelText: '返回生成',
        onOk: () => onComplete(),
      });
      return;
    }
    onComplete();
  };

  const categoryColors: Record<string, string> = {
    world_variable: 'blue',
    gold_finger: 'purple',
    character: 'cyan',
    conflict: 'red',
    plot: 'green',
    satisfaction: 'gold',
    genre: 'geekblue',
    tag: 'orange',
  };

  return (
    <div style={{ padding: '8px 0' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 10, flexWrap: 'wrap' }}>
        <RobotOutlined style={{ color: 'var(--ds-accent)', fontSize: 16 }} />
        <Title level={4} style={{ margin: 0 }}>AI 构思</Title>
        <Tag color="purple" style={{ margin: 0, fontSize: 11 }}>来源处理 · 真实接入</Tag>
      </div>
      <Text type="secondary" style={{ fontSize: 13, display: 'block', marginBottom: 16 }}>
        基于当前锚点（频道/分类/流派/标签）由 AI 生成创作灵感卡。可调整参数重新生成，选中方案加入素材库。
      </Text>

      <Card style={{ marginBottom: 16 }}>
        <Space wrap style={{ marginBottom: 12 }}>
          <Text type="secondary">锚点:</Text>
          <Tag color="blue">{anchors.channel || '未设置'}</Tag>
          <Tag color="cyan">{anchors.category || '未设置'}</Tag>
          {anchors.genres.map((g: string) => <Tag key={g} color="green">{g}</Tag>)}
          {anchors.tags.map((t: string) => <Tag key={t} color="orange">{t}</Tag>)}
        </Space>

        <Alert
          message="生成参数"
          description="锚点来自「分类与标签」阶段的蓝图。如需调整，请返回工作区修改蓝图后重新生成。"
          type="info"
          style={{ marginBottom: 12 }}
        />

        {blocked && (
          <Alert
            type="error"
            showIcon
            style={{ marginBottom: 12 }}
            message="灵感卡未能生成：AI 或数据不可用（宁缺毋滥，不产出占位内容）"
            description={`${blocked.msg || 'AI 服务暂不可用'}。${blocked.suggestion ? `建议：${blocked.suggestion}` : '建议：稍后点击「重新生成」重试，或前往「AI 工具箱 → 模型配置」检查默认模型已连接。'}`}
          />
        )}

        <Space wrap style={{ marginBottom: 12 }}>
          <Slider
            min={3}
            max={10}
            value={count}
            onChange={setCount}
            marks={{ 3: '3', 6: '6', 10: '10' }}
            style={{ width: 200 }}
          />
          <Text>生成数量: {count}</Text>
          <Slider
            min={0.1}
            max={1.5}
            step={0.1}
            value={temperature}
            onChange={setTemperature}
            marks={{ 0.1: '0.1', 0.8: '0.8', 1.5: '1.5' }}
            style={{ width: 200 }}
          />
          <Text>创造性: {temperature}</Text>
        </Space>

        <Space style={{ marginBottom: 12 }}>
          <Input.TextArea
            placeholder="自定义提示词（可选，追加到系统提示词后）"
            rows={2}
            value={customPrompt}
            onChange={e => setCustomPrompt(e.target.value)}
            style={{ width: 400 }}
          />
        </Space>

        <Space style={{ marginBottom: 12 }}>
          <Button
            type="primary"
            icon={generating ? <Spin size="small" /> : <StarOutlined />}
            onClick={generateCards}
            loading={generating}
          >
            {generating ? '生成中...' : 'AI 生成灵感卡'}
          </Button>
          <Button icon={<ShakeOutlined />} onClick={handleRegenerate} disabled={generating}>
            重新生成
          </Button>
          <Button icon={<BulbOutlined />} onClick={() => message.info('请先在「分类与标签」阶段设置频道/分类/流派/标签')}>
            查看锚点来源
          </Button>
        </Space>
      </Card>

      <Card style={{ marginBottom: 16 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12, flexWrap: 'wrap', gap: 8 }}>
          <Title level={5} style={{ margin: 0 }}>
            生成的灵感卡 ({cards.length})
          </Title>
          <Space>
            {strategyLabel && (
              <Tooltip title="每次生成/重新生成会自动轮换一条创作策略（What-If 递进、混搭嫁接、翻转套路等），让「再来一组」真正换视角而不是换汤不换药">
                <Tag color="purple" style={{ margin: 0, fontSize: 12 }}>策略 · {strategyLabel}</Tag>
              </Tooltip>
            )}
            {selectedCards.length > 0 && (
              <>
                <Text type="secondary">已选 {selectedCards.length} 张</Text>
                <Button type="primary" size="small" onClick={handleBatchAdd} icon={<CopyIcon />}>
                  批量加入素材库
                </Button>
              </>
            )}
          </Space>
        </div>

        <List
          dataSource={cards}
          renderItem={card => (
            <List.Item
              actions={[
                <Button
                  type={selectedCards.includes(card.title) ? 'primary' : 'default'}
                  size="small"
                  icon={<CopyOutlined />}
                  onClick={() => {
                    setSelectedCards(prev => prev.includes(card.title)
                      ? prev.filter(t => t !== card.title)
                      : [...prev, card.title]
                    );
                  }}
                >
                  {selectedCards.includes(card.title) ? '已选' : '加入素材库'}
                </Button>,
                <Button type="link" size="small" icon={<EyeOutlined />} onClick={() => handleView(card)}>
                  详情
                </Button>,
              ]}
            >
              <List.Item.Meta
                title={
                  <Space wrap size={4}>
                    <Text strong>{card.title}</Text>
                    <Tag color={categoryColors[card.category] || 'blue'}>{card.category}</Tag>
                    {card.familiar && (
                      <Tooltip title="熟悉感：沿用的已验证套路（90% 套路保证读者能识别类型）">
                        <Tag color="default" style={{ margin: 0, fontSize: 11 }}>熟 · {card.familiar}</Tag>
                      </Tooltip>
                    )}
                    {card.novelty && (
                      <Tooltip title="陌生感：具体新在哪里（10% 微创新制造差异）">
                        <Tag color="volcano" style={{ margin: 0, fontSize: 11 }}>新 · {card.novelty}</Tag>
                      </Tooltip>
                    )}
                  </Space>
                }
                description={
                  <>
                    <Paragraph style={{ margin: 0, fontSize: 13 }}>{card.content}</Paragraph>
                    {card.pitch && (
                      <Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 4 }}>
                        卖点：{card.pitch}
                      </Text>
                    )}
                  </>
                }
              />
            </List.Item>
          )}
          locale={{ emptyText: <Empty description="点击上方按钮让 AI 生成创作灵感卡" /> }}
        />
      </Card>

      <Card>
        <Space>
          <Button
            type="primary"
            onClick={handleComplete}
            style={{ background: 'var(--ds-accent)', borderColor: 'var(--ds-accent)' }}
          >
            完成「AI 构思」处理
          </Button>
        </Space>
      </Card>

      <Modal
        title={selectedCard?.title}
        open={showDetailModal}
        onCancel={() => { setShowDetailModal(false); setSelectedCard(null); }}
        width={600}
        footer={null}
      >
        {selectedCard && (
          <div style={{ padding: 16 }}>
            <Space direction="vertical" style={{ width: '100%' }}>
              <Space>
                <Tag color={categoryColors[selectedCard.category] || 'blue'}>{selectedCard.category}</Tag>
              </Space>
              <Divider>内容</Divider>
              <Paragraph>{selectedCard.content}</Paragraph>
              <Divider>操作</Divider>
              <Space>
                <Button type="primary" onClick={() => { handleAddToPool(selectedCard!); setShowDetailModal(false); }}>
                  加入素材库
                </Button>
              </Space>
            </Space>
          </div>
        )}
      </Modal>
    </div>
  );
};

export default AIIdeationSourceProcessor;