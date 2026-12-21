import { useState, useEffect } from 'react';
import {
  Card, Button, Typography, Space, Tag, Statistic, Row, Col,
  List, Avatar, Empty, Spin, Alert, Tabs, App,
} from 'antd';
import {
  BookOutlined, ExperimentOutlined,
  TeamOutlined, BulbOutlined,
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
  const [resultWarnings, setResultWarnings] = useState<string[]>([]);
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
      const res: any = await novelApi.getLearningResults(novelId);
      if (res?.code !== undefined && res.code !== 0) throw new Error(res?.message || '获取学习结果失败');
      const data = res?.data;
      setResultWarnings(Array.isArray(data?.warnings) ? data.warnings.map(String) : []);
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
          title: card.chapter_title || card.book_title || '学习卡片',
          content: card.structure_analysis || card.content || '',
          source: card.book_title ? `《${card.book_title}》` : '',
          color: 'var(--ds-warning-500)',
        });
      });

      // GEPA 技能
      (data?.gepa_skills || []).forEach((skill: any) => {
        items.push({
          id: `gepa-${skill.id}`,
          category: 'skill',
          label: '全局技能（非本书）',
          title: skill.name || '自动学习技能',
          content: skill.description || '',
          source: typeof skill.confidence === 'number' ? `可靠程度：${skill.confidence >= 0.8 ? '高' : skill.confidence >= 0.5 ? '中' : '低'}（仅供参考）` : '可靠程度未记录',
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
      const data = (res as any)?.data;
      if ((res as any)?.code !== undefined && (res as any).code !== 0) {
        message.error((res as any)?.message || '分析未完成，没有产出');
      } else if (data?.success !== true) {
        // 没拿到明确 success=true 不许报「分析完成」
        message.error(data?.msg || '分析未完成，没有产出');
      } else if (Array.isArray(data?.failed_chapters) && data.failed_chapters.length > 0) {
        message.warning(data?.msg || `分析完成，但有 ${data.failed_chapters.length} 章失败`);
      } else {
        message.success(
          data?.msg || `分析完成：伏笔 ${data?.foreshadowings_found || 0} 条、关系 ${data?.relations_found || 0} 条`,
        );
      }
      await fetchLearningResults();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || `分析失败：${e?.message || '网络错误'}`);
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
      key: 'skill',
      label: `全局技能 (${stats.skills})`,
      children: (
        <List
          itemLayout="vertical"
          dataSource={learningItems.filter((i) => i.category === 'skill')}
          renderItem={(item) => (
            <List.Item key={item.id}>
              <List.Item.Meta
                avatar={<Avatar style={{ backgroundColor: item.color }} icon={<ExperimentOutlined />} />}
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
    <div style={{ padding: '20px 24px 48px' }}>
      <PageHeader
        eyebrow="素材与灵感"
        title="从书里学写法"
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
                    {pipelineRunning ? '分析中...' : '开始分析本书'}
                  </Button>
                </Space>
                {pipelineRunning && (
                  <Alert
                    description="正在逐章分析抽样章节的伏笔与人物关系，请稍候..."
                    type="info"
                    showIcon
                    icon={<Spin size="small" />}
                  />
                )}
              </Space>
            </Card>

            {resultWarnings.length > 0 && (
              <Alert type="warning" showIcon title="部分学习结果没读到（下方数字不完整）"
                description={resultWarnings.join('；')} />
            )}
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
                    title="全局技能（非本书成果）"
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
                      <Text type="secondary">点击「开始分析本书」抽样分析这本书的伏笔与人物关系</Text>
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
                <li><Text strong>抽样选章：</Text>不逐章全读，只挑有代表性的章节（前 10 章、上架前后、分卷收尾、结尾），最多 50 章</li>
                <li><Text strong>关键词追索：</Text>用全文检索把埋伏笔的章节也补进抽样</li>
                <li><Text strong>逐章提炼：</Text>AI 对抽样章节提取伏笔、人物关系与世界观要素</li>
                <li><Text strong>存入本机库：</Text>伏笔、人物关系、学习卡片存下来供查看（失败的章节会在结果里点名）</li>
              </ol>
            </Paragraph>
            <Alert
              message="学习成果目前只入库展示"
              description="伏笔/关系/学习卡会存入本机库供查看；AI 续写、润色暂不会自动引用它们，需要时请在对话里显式提及。"
              type="info"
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
