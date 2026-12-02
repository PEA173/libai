import { useState, useEffect } from 'react';
import {
  Card, Button, Typography, Space, Tag, Statistic, Row, Col,
  List, Avatar, Empty, Spin, Alert, Tooltip, Tabs, App,
} from 'antd';
import {
  BookOutlined, ExperimentOutlined,
  TeamOutlined, BulbOutlined, ReloadOutlined,
  FileTextOutlined,
} from '@ant-design/icons';
import { useNovelStore } from '@/stores/useNovelStore';
import { novelApi } from '@/api/novel';
import LearningSources from './LearningSources';
import MethodCards from './MethodCards';
import { PageHeader } from '@/design-system';

const { Text, Paragraph } = Typography;

interface LearningItem {
  id: string;
  category: 'foreshadowing' | 'relation' | 'card' | 'skill';
  label: string;
  title: string;
  content: string;
  source: string;
  color: string;
}

interface LearningStats {
  foreshadowings: number;
  relations: number;
  cards: number;
  skills: number;
}

export default function LearningEngine() {
  const { message } = App.useApp();
  const currentNovel = useNovelStore((state) => state.currentNovel);
  const novelId = currentNovel?.id || '';

  const [loading, setLoading] = useState(false);
  const [pipelineRunning, setPipelineRunning] = useState(false);
  // 顶层 tab 受控：来源行的「提炼方法」要把人带到方法卡那一屏，并预选这篇来源。
  // 只放组件局部状态——按仓库规矩，当前视图/当前作品一律不进 store。
  const [topTab, setTopTab] = useState('sources');
  const [presetSourceId, setPresetSourceId] = useState<number | null>(null);
  const [learningItems, setLearningItems] = useState<LearningItem[]>([]);
  const [stats, setStats] = useState<LearningStats>({
    foreshadowings: 0,
    relations: 0,
    cards: 0,
    skills: 0,
  });

  // 获取学习结果
  const fetchLearningResults = async () => {
    if (!novelId) return;
    setLoading(true);
    try {
      const res = await novelApi.getLearningResults(novelId);
      const data = res?.data;
      const items: LearningItem[] = [];

      // 伏笔
      (data?.foreshadowings || []).forEach((fs: any) => {
        items.push({
          id: `fs-${fs.id}`,
          category: 'foreshadowing',
          label: '伏笔',
          title: fs.title || '未命名伏笔',
          content: fs.description || '',
          source: `第${fs.plant_chapter || '?'}章 → 第${fs.resolve_chapter || '?'}章`,
          color: 'var(--ds-primary)',
        });
      });

      // 人物关系
      (data?.character_relations || []).forEach((rel: any) => {
        items.push({
          id: `rel-${rel.id}`,
          category: 'relation',
          label: '关系',
          title: `${rel.source_character || '?'} ↔ ${rel.target_character || '?'}`,
          content: rel.description || '',
          source: rel.relation_type || '',
          color: 'var(--ds-info-bright)',
        });
      });

      // 学习卡片
      (data?.learning_cards || []).forEach((card: any) => {
        items.push({
          id: `card-${card.id}`,
          category: 'card',
          label: '学习卡片',
          title: card.title || '学习卡片',
          content: card.content || '',
          source: card.chapter_range || '',
          color: 'var(--ds-warning-500)',
        });
      });

      // GEPA 技能
      (data?.gepa_skills || []).forEach((skill: any) => {
        items.push({
          id: `gepa-${skill.id}`,
          category: 'skill',
          label: 'GEPA技能',
          title: skill.name || '自动学习技能',
          content: skill.description || '',
          source: `置信度 ${(skill.confidence || 0).toFixed(2)}`,
          color: 'var(--ds-success)',
        });
      });

      setLearningItems(items);
      setStats({
        foreshadowings: (data?.foreshadowings || []).length,
        relations: (data?.character_relations || []).length,
        cards: (data?.learning_cards || []).length,
        skills: (data?.gepa_skills || []).length,
      });
    } catch (e: any) {
      console.error('获取学习结果失败:', e);
      message.error('获取学习结果失败');
    } finally {
      setLoading(false);
    }
  };

  // 触发学习流水线
  const triggerPipeline = async () => {
    if (!novelId) {
      message.warning('请先选择一本小说');
      return;
    }
    setPipelineRunning(true);
    try {
      const res = await novelApi.learnPipeline(novelId, {
        max_sample_chapters: 50,
      });
      const data = res?.data;
      message.success(
        data?.msg || `分析完成：伏笔 ${data?.foreshadowings_found || 0} 条、关系 ${data?.relations_found || 0} 条`,
      );
      await fetchLearningResults();
    } catch (e: any) {
      message.error(`学习流水线执行失败：${e?.message || '网络错误'}`);
    } finally {
      setPipelineRunning(false);
    }
  };

  // 初始加载
  useEffect(() => {
    if (novelId) {
      fetchLearningResults();
    }
  }, [novelId]);

  const getCategoryIcon = (category: string) => {
    switch (category) {
      case 'foreshadowing': return <BulbOutlined />;
      case 'relation': return <TeamOutlined />;
      case 'card': return <FileTextOutlined />;
      case 'skill': return <ExperimentOutlined />;
      default: return <BookOutlined />;
    }
  };

  const tabItems = [
    {
      key: 'all',
      label: `全部 (${learningItems.length})`,
      children: (
        <List
          itemLayout="vertical"
          dataSource={learningItems}
          renderItem={(item) => (
            <List.Item key={item.id}>
              <List.Item.Meta
                avatar={
                  <Avatar style={{ backgroundColor: item.color }} icon={getCategoryIcon(item.category)} />
                }
                title={
                  <Space>
                    <Text strong>{item.title}</Text>
                    <Tag color={item.color}>{item.label}</Tag>
                  </Space>
                }
                description={item.source}
              />
              <Paragraph ellipsis={{ rows: 3, expandable: true }}>{item.content}</Paragraph>
            </List.Item>
          )}
        />
      ),
    },
    {
      key: 'foreshadowing',
      label: `伏笔 (${stats.foreshadowings})`,
      children: (
        <List
          itemLayout="vertical"
          dataSource={learningItems.filter((i) => i.category === 'foreshadowing')}
          renderItem={(item) => (
            <List.Item key={item.id}>
              <List.Item.Meta
                avatar={<Avatar style={{ backgroundColor: item.color }} icon={<BulbOutlined />} />}
                title={<Text strong>{item.title}</Text>}
                description={item.source}
              />
              <Paragraph ellipsis={{ rows: 3, expandable: true }}>{item.content}</Paragraph>
            </List.Item>
          )}
        />
      ),
    },
    {
      key: 'relation',
      label: `人物关系 (${stats.relations})`,
      children: (
        <List
          itemLayout="vertical"
          dataSource={learningItems.filter((i) => i.category === 'relation')}
          renderItem={(item) => (
            <List.Item key={item.id}>
              <List.Item.Meta
                avatar={<Avatar style={{ backgroundColor: item.color }} icon={<TeamOutlined />} />}
                title={<Text strong>{item.title}</Text>}
                description={item.source}
              />
              <Paragraph ellipsis={{ rows: 3, expandable: true }}>{item.content}</Paragraph>
            </List.Item>
          )}
        />
      ),
    },
    {
      key: 'card',
      label: `学习卡片 (${stats.cards})`,
      children: (
        <List
          itemLayout="vertical"
          dataSource={learningItems.filter((i) => i.category === 'card')}
          renderItem={(item) => (
            <List.Item key={item.id}>
              <List.Item.Meta
                avatar={<Avatar style={{ backgroundColor: item.color }} icon={<FileTextOutlined />} />}
                title={<Text strong>{item.title}</Text>}
                description={item.source}
              />
              <Paragraph ellipsis={{ rows: 3, expandable: true }}>{item.content}</Paragraph>
            </List.Item>
          )}
        />
      ),
    },
  ];

  return (
    <div style={{ padding: '20px 24px 48px', maxWidth: 1200, margin: '0 auto' }}>
      <PageHeader
        eyebrow="素材与灵感"
        title="学习引擎"
        description="从范文与经典文本提炼写作方法卡，确认后沉淀为可复用的创作技能"
      />
      <Space direction="vertical" size="middle" style={{ width: '100%' }}>

        {/* 顶层分域：方法来源（原文库）→ 方法卡（提炼结果，人工确认后才成技能）→ 作品分析（流水线产物）。
            「学习经典 → 提炼方法 → 应用于作品」这条链路的前三格各占一屏。 */}
        <Tabs
          activeKey={topTab}
          onChange={setTopTab}
          items={[
            {
              key: 'sources',
              label: '方法来源',
              children: (
                <LearningSources
                  onDistill={(id) => {
                    setPresetSourceId(id);
                    setTopTab('cards');
                  }}
                />
              ),
            },
            {
              key: 'cards',
              label: '方法卡',
              // key 带着来源 id：从不同来源跳进来时重挂面板，否则还停在上一篇的选中态。
              // 注意 tab 的 key 必须恒为 'cards'——把它拼上 id 会让 activeKey 认不出这一屏
              children: <MethodCards key={`cards-${presetSourceId ?? 'any'}`} initialSourceId={presetSourceId} />,
            },
            {
              key: 'pipeline',
              label: '作品分析',
              children: (
        <Space direction="vertical" size="large" style={{ width: '100%' }}>
        {/* 当前小说信息 */}
        {!novelId ? (
          <Alert
            title="这一屏跟着作品走"
            description="先在「作品」里打开一本要学的小说，再回本页；方法来源与方法卡两屏不受影响，现在就能用。"
            type="info"
            showIcon
          />
        ) : (
          <>
            {/* 操作区 */}
            <Card>
              <Space direction="vertical" size="middle" style={{ width: '100%' }}>
                <div>
                  <Text strong>当前小说：</Text>
                  <Text>{currentNovel?.title || '未命名'}</Text>
                </div>
                <Space>
                  <Button
                    type="primary"
                    icon={<ExperimentOutlined />}
                    loading={pipelineRunning}
                    onClick={triggerPipeline}
                    size="large"
                  >
                    {pipelineRunning ? '分析中...' : '启动战略分析'}
                  </Button>
                  <Tooltip title="重新加载学习结果">
                    <Button
                      icon={<ReloadOutlined />}
                      onClick={fetchLearningResults}
                      loading={loading}
                    >
                      刷新
                    </Button>
                  </Tooltip>
                </Space>
                {pipelineRunning && (
                  <Alert
                    description="正在深度解析作品结构、伏笔线索与写作技法，请稍候..."
                    type="info"
                    showIcon
                    icon={<Spin size="small" />}
                  />
                )}
              </Space>
            </Card>

            {/* 统计概览 */}
            <Card title="学习成果统计">
              <Row gutter={16}>
                <Col span={6}>
                  <Statistic
                    title="伏笔"
                    value={stats.foreshadowings}
                    prefix={<BulbOutlined style={{ color: 'var(--ds-primary)' }} />}
                    suffix="条"
                  />
                </Col>
                <Col span={6}>
                  <Statistic
                    title="人物关系"
                    value={stats.relations}
                    prefix={<TeamOutlined style={{ color: 'var(--ds-info-bright)' }} />}
                    suffix="条"
                  />
                </Col>
                <Col span={6}>
                  <Statistic
                    title="学习卡片"
                    value={stats.cards}
                    prefix={<FileTextOutlined style={{ color: 'var(--ds-warning-500)' }} />}
                    suffix="张"
                  />
                </Col>
                <Col span={6}>
                  <Statistic
                    title="已沉淀技能"
                    value={stats.skills}
                    prefix={<ExperimentOutlined style={{ color: 'var(--ds-success)' }} />}
                    suffix="个"
                  />
                </Col>
              </Row>
            </Card>

            {/* 学习结果列表 */}
            <Card title="学习内容详情">
              {loading ? (
                <div style={{ textAlign: 'center', padding: 40 }}>
                  <Spin size="large" />
                  <div style={{ marginTop: 16 }}>
                    <Text type="secondary">加载学习结果中...</Text>
                  </div>
                </div>
              ) : learningItems.length === 0 ? (
                <Empty
                  description={
                    <Space direction="vertical">
                      <Text>暂无学习数据</Text>
                      <Text type="secondary">点击「启动战略分析」开始学习引擎分析</Text>
                    </Space>
                  }
                />
              ) : (
                <Tabs items={tabItems} />
              )}
            </Card>
          </>
        )}

        {/* 使用说明 */}
        <Card title="使用说明" size="small">
          <Space direction="vertical" size="small">
            <Paragraph>
              <Text strong>学习引擎工作流程：</Text>
            </Paragraph>
            <Paragraph>
              <ol>
                <li><Text strong>战略抽样：</Text>从百万字小说中选取黄金 10% 章节（前 10 章 + 付费转化点 + 分卷高潮 + 结尾）</li>
                <li><Text strong>FTS5 伏笔追索：</Text>利用全文索引毫秒级定位伏笔埋设章节</li>
                <li><Text strong>AI 深度提炼：</Text>对抽样章节提取核心叙事要素与节奏技巧</li>
                <li><Text strong>叙事工程学入库：</Text>伏笔、人物关系、学习卡片自动入库</li>
              </ol>
            </Paragraph>
            <Alert
              message="学习成果将自动应用于 AI 创作"
              description="学习引擎提取的写作模式、风格特征将在 AI 续写、润色时自动参考，保持风格一致性"
              type="success"
              showIcon
            />
          </Space>
        </Card>
        </Space>
              ),
            },
          ]}
        />
      </Space>
    </div>
  );
}
