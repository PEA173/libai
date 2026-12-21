import { useState, useEffect, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Input, Typography, Space, List, Tag, Tooltip, Alert,
  Empty, Spin, Button, message, Checkbox,
} from 'antd';
import {
  SearchOutlined, QuestionCircleOutlined,
  FileTextOutlined, BookOutlined, CheckOutlined, CloseOutlined,
  ExportOutlined, UpOutlined, DownOutlined,
} from '@ant-design/icons';
import { useSettingsStore } from '@/stores/useSettingsStore';
import { useNovelStore } from '@/stores/useNovelStore';
import { crossBookSearch, type QueryUnderstanding, type AdjacentChapter, type CrossBookGroup, type SearchStatus } from '@/api/search';

const { Text, Paragraph } = Typography;

interface SearchResult {
  id: string;
  novelId: string;
  novelTitle: string;
  chapterTitle: string;
  chapterNumber: number;
  snippet: string;
  score: number;
  wordCount: number;
  status: string;
  matchLabels: string[];
  paragraphIndex: number;
  chunkId: string;
  prevChapter: AdjacentChapter | null;
  nextChapter: AdjacentChapter | null;
}

const getThemedStyles = (_isDark?: boolean): Record<string, React.CSSProperties> => ({
  wrapper: {
    display: 'flex',
    flexDirection: 'column',
    height: '100%',
    overflow: 'hidden',
  },
  header: {
    padding: '12px 16px',
    borderBottom: '1px solid var(--ds-border)',
    flexShrink: 0,
  },
  searchSection: {
    padding: '12px 16px',
    borderBottom: '1px solid var(--ds-border)',
    flexShrink: 0,
  },
  filterSection: {
    padding: '8px 12px',
    borderBottom: '1px solid var(--ds-border)',
    flexShrink: 0,
  },
  novelList: {
    maxHeight: 140,
    overflowY: 'auto',
    display: 'flex',
    flexDirection: 'column' as const,
    gap: 4,
    padding: '4px 0',
  },
  novelItem: {
    display: 'flex',
    alignItems: 'center',
    gap: 8,
    padding: '4px 4px',
    borderRadius: 4,
    cursor: 'pointer',
  },
  quStrip: {
    padding: '8px 16px',
    borderBottom: '1px solid var(--ds-border)',
    flexShrink: 0,
    display: 'flex',
    flexDirection: 'column' as const,
    gap: 6,
  },
  resultsSection: {
    flex: 1,
    overflow: 'auto',
    padding: '12px 16px',
  },
  textMuted: { color: 'var(--ds-text-secondary)', fontSize: 13 },
  textSecondary: { color: 'var(--ds-text-tertiary)', fontSize: 12 },
  resultItem: {
    background: 'var(--ds-surface)',
    borderRadius: 8,
    padding: 12,
    marginBottom: 10,
    border: '1px solid var(--ds-border)',
    cursor: 'pointer',
  },
  novelBadge: {
    display: 'inline-flex',
    alignItems: 'center',
    gap: 4,
    padding: '2px 8px',
    borderRadius: 4,
    fontSize: 11,
    background: 'var(--ds-surface-selected)',
    color: 'var(--ds-accent)',
    border: '1px solid var(--ds-accent)',
  },
  filterRow: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 6,
  },
  evidenceFooter: {
    display: 'flex',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginTop: 6,
    flexWrap: 'wrap' as const,
    gap: 6,
  },
});

const labelColor = (label: string): string => {
  switch (label) {
    case '精确命中': return 'green';
    case '实体': return 'blue';
    case '人物关系': return 'purple';
    case '事件': return 'magenta';
    case '语义': return 'cyan';
    default: return 'default';
  }
};

export default function RAGSearch() {
  const navigate = useNavigate();
  const { theme } = useSettingsStore();
  const { novels, loadNovels } = useNovelStore();
  const isDark = theme === 'dark';
  const styles = getThemedStyles(isDark);

  const [searchText, setSearchText] = useState('');
  const [loading, setLoading] = useState(false);
  const [results, setResults] = useState<SearchResult[]>([]);
  const [hasSearched, setHasSearched] = useState(false);
  const [selectedNovelIds, setSelectedNovelIds] = useState<string[]>([]);
  const [novelTitleMap, setNovelTitleMap] = useState<Record<string, string>>({});
  const [qu, setQu] = useState<QueryUnderstanding | null>(null);
  const [lowConfidence, setLowConfidence] = useState(false);
  const [groups, setGroups] = useState<CrossBookGroup[]>([]);
  const [searchStatus, setSearchStatus] = useState<SearchStatus | null>(null);
  const [scopeCollapsed, setScopeCollapsed] = useState(true);

  useEffect(() => {
    if (novels.length === 0) loadNovels();
  }, []);

  useEffect(() => {
    const map: Record<string, string> = {};
    novels.forEach((n) => { map[n.id] = n.title; });
    setNovelTitleMap(map);
  }, [novels]);

  const toggleAll = useCallback((checked: boolean) => {
    setSelectedNovelIds(checked ? novels.map((n) => n.id) : []);
  }, [novels]);

  const toggleOne = useCallback((id: string) => {
    setSelectedNovelIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id],
    );
  }, []);

  const handleSearch = useCallback(async () => {
    if (!searchText.trim()) {
      message.warning('请输入搜索内容');
      return;
    }
    // 未手动选择时，默认使用全部作品
    const scopeAll = selectedNovelIds.length === 0;
    const novelIds = scopeAll ? novels.map((n) => n.id) : selectedNovelIds;
    if (novelIds.length === 0) {
      message.warning('书架暂无作品');
      return;
    }
    setLoading(true);
    setHasSearched(true);
    try {
      const data = await crossBookSearch(searchText.trim(), novelIds, 30, scopeAll);
      const mapped: SearchResult[] = (data.results || []).map((r) => ({
        id: r.id,
        novelId: r.novel_id,
        novelTitle: r.novel_title || novelTitleMap[r.novel_id] || r.novel_id,
        chapterTitle: r.title,
        chapterNumber: r.chapter_number,
        snippet: (r.snippet || '').replace(/<\/?mark>/g, ''),
        score: r.score || 0,
        wordCount: r.word_count || 0,
        status: r.status || '',
        matchLabels: r.match_labels || ['全文'],
        paragraphIndex: r.paragraph_index ?? 0,
        chunkId: r.chunk_id || `${r.id}#p${r.paragraph_index ?? 0}`,
        prevChapter: r.prev_chapter || null,
        nextChapter: r.next_chapter || null,
      }));
      setResults(mapped);
      setQu(data.qu || null);
      setLowConfidence(!!data.low_confidence);
      setGroups(data.groups || []);
      setSearchStatus(data.status || null);
    } catch (e) {
      console.error('跨书检索失败:', e);
      message.error('跨书检索失败，请稍后重试');
      setResults([]);
      setQu(null);
      setLowConfidence(false);
      setGroups([]);
      setSearchStatus(null);
    } finally {
      setLoading(false);
    }
  }, [searchText, selectedNovelIds, novels, novelTitleMap]);

  const handleClearResults = () => {
    setSearchText('');
    setResults([]);
    setHasSearched(false);
    setQu(null);
    setLowConfidence(false);
    setGroups([]);
    setSearchStatus(null);
  };

  // 批4D：后端 score 量纲随召回路而变、不是百分比；只按本次结果内相对位置说人话
  const scoreLabel = (score: number, rank: number, total: number) =>
    !Number.isFinite(score) ? '相关程度未知' : total <= 1 || rank < Math.ceil(total / 3) ? '很相关' : rank < Math.ceil((total * 2) / 3) ? '比较相关' : '可能相关';

  const isAllSelected = novels.length > 0 && selectedNovelIds.length === novels.length;
  const displayCount = selectedNovelIds.length > 0 ? selectedNovelIds.length : novels.length;

  return (
    <div style={styles.wrapper}>
      {/* Header */}
      <div style={styles.header}>
        <Space align="center" size={8}>
          <SearchOutlined style={{ fontSize: 18, color: 'var(--ds-accent)' }} />
          <Text strong style={{ fontSize: 15, color: 'var(--ds-text-primary)' }}>
            跨书检索
          </Text>
          <Text style={styles.textMuted}>在你所有书里找原文出处（不调用大模型），点结果能跳回章节</Text>
          <Tooltip title="会按原词、同义说法、人名地名和人物关系一起找，再按相关程度排好；每条结果都可跳回章节。">
            <QuestionCircleOutlined style={{ color: 'var(--ds-text-tertiary)', fontSize: 14, cursor: 'pointer' }} />
          </Tooltip>
        </Space>
      </div>

      {/* Search Bar */}
      <div style={styles.searchSection}>
        <Input
          size="large"
          placeholder="例如：哪些作品里出现过师徒反目？"
          prefix={<SearchOutlined style={{ color: 'var(--ds-text-tertiary)' }} />}
          value={searchText}
          onChange={(e) => setSearchText(e.target.value)}
          onPressEnter={handleSearch}
          suffix={
            <Button
              type="primary"
              size="small"
              autoInsertSpace={false}
              onClick={handleSearch}
              loading={loading}
              style={{ marginRight: 2, height: 28, paddingInline: 14 }}
            >
              搜索
            </Button>
          }
          style={{
            background: 'var(--ds-surface)',
            borderColor: 'var(--ds-border)',
            color: 'var(--ds-text-primary)',
            height: 40,
            fontSize: 14,
          }}
        />
      </div>

      {/* Filter: Novel Selection */}
      <div style={styles.filterSection}>
        <div style={styles.filterRow}>
          <Space align="center" size={6}>
            <Button
              type="text"
              size="small"
              icon={scopeCollapsed ? <DownOutlined /> : <UpOutlined />}
              style={{ fontSize: 11, padding: '0 2px', color: 'var(--ds-text-tertiary)' }}
              onClick={() => setScopeCollapsed((v) => !v)}
              title={scopeCollapsed ? '展开书单' : '折叠书单'}
            />
            <BookOutlined style={{ color: 'var(--ds-accent)', fontSize: 13 }} />
            <Text style={{ fontSize: 12, color: 'var(--ds-text-secondary)', fontWeight: 500 }}>
              检索范围（{displayCount}/{novels.length} 部）
            </Text>
          </Space>
          <Space size={4}>
            <Button
              type="text"
              size="small"
              icon={<CheckOutlined />}
              style={{ fontSize: 11, padding: '0 4px', color: 'var(--ds-text-tertiary)' }}
              onClick={() => toggleAll(true)}
              disabled={isAllSelected}
            >
              全选
            </Button>
            <Button
              type="text"
              size="small"
              icon={<CloseOutlined />}
              style={{ fontSize: 11, padding: '0 4px', color: 'var(--ds-text-tertiary)' }}
              onClick={() => toggleAll(false)}
              disabled={selectedNovelIds.length === 0}
            >
              清空
            </Button>
            {hasSearched && (
              <Button
                type="text"
                size="small"
                style={{ fontSize: 11, padding: '0 4px', color: 'var(--ds-text-tertiary)' }}
                onClick={handleClearResults}
              >
                清空结果
              </Button>
            )}
          </Space>
        </div>
        {scopeCollapsed ? (
          <Text style={{ ...styles.textSecondary, fontSize: 11 }}>
            书单已折叠，点击左上箭头展开勾选（不勾选则检索全部）
          </Text>
        ) : novels.length === 0 ? (
          <Text style={styles.textSecondary}>暂无作品</Text>
        ) : (
          <div style={styles.novelList}>
            {novels.map((n) => (
              <div
                key={n.id}
                style={styles.novelItem}
              >
                <Checkbox
                  checked={selectedNovelIds.includes(n.id)}
                  onChange={() => toggleOne(n.id)}
                />
                <Text style={{ fontSize: 12, color: 'var(--ds-text-primary)', flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {n.title}
                </Text>
                <Tag color="default" style={{ fontSize: 10, margin: 0, padding: '0 4px', height: 18, lineHeight: '18px' }}>
                  {n.chapterCount ?? 0}章
                </Tag>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* QU strip：问题理解（只展示理解结果，不展示 AI 答案） */}
      {qu && hasSearched && !loading && (
        <div style={styles.quStrip}>
          <Space size={6} wrap>
            <Tag color="geekblue" style={{ fontSize: 11 }}>识别为：{qu.type_label}</Tag>
            {(qu.entities || []).map((e, i) => (
              <Tag key={`${e.novel_id}-${e.name}-${i}`} color="blue" style={{ fontSize: 11 }}>
                {e.name}
              </Tag>
            ))}
            {(qu.relations || []).map((r) => (
              <Tag key={`rel-${r}`} color="purple" style={{ fontSize: 11 }}>{r}</Tag>
            ))}
            {(qu.events || []).filter((e) => !(qu.relations || []).includes(e)).map((e) => (
              <Tag key={`evt-${e}`} color="magenta" style={{ fontSize: 11 }}>{e}</Tag>
            ))}
          </Space>
          {(qu.expanded_terms || []).length > 0 && (
            <Text style={{ ...styles.textSecondary, fontSize: 11 }}>
              已扩展同义：{(qu.expanded_terms || []).join(' / ')}
            </Text>
          )}
        </div>
      )}

      {/* Results */}
      <div style={styles.resultsSection}>
        {loading ? (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', padding: '16px 0' }}>
            <Spin size="large" />
            <Text style={{ ...styles.textMuted, marginTop: 12 }}>正在检索 {displayCount} 部作品...</Text>
          </div>
        ) : hasSearched && results.length > 0 ? (
          <>
            <div style={{ marginBottom: 12, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <Text style={styles.textMuted}>
                找到 <Text style={{ color: 'var(--ds-accent)', fontWeight: 600 }}>{results.length}</Text> 条相关结果
                <Text style={{ ...styles.textSecondary, marginLeft: 8 }}>
                  来自 {new Set(results.map((r) => r.novelId)).size} 部作品
                </Text>
              </Text>
              <Text style={styles.textSecondary}>越靠前越相关</Text>
            </div>
            {lowConfidence && (
              <Alert
                type="warning"
                showIcon
                style={{ marginBottom: 12, fontSize: 12 }}
                description="只找到可能相关的内容，建议换更具体的关键词或人名再试。"
              />
            )}
            {/* Book → Chapter → Evidence 分组 */}
            {(groups.length > 0 ? groups : [{ novel_id: '__all__', novel_title: '', count: results.length, results: results.map((r) => ({
              id: r.id,
              novel_id: r.novelId,
              novel_title: r.novelTitle,
              title: r.chapterTitle,
              chapter_number: r.chapterNumber,
              word_count: r.wordCount,
              status: r.status,
              snippet: r.snippet,
              score: r.score,
              source_types: [],
              match_labels: r.matchLabels,
              paragraph_index: r.paragraphIndex,
              hit_term: '',
              chunk_id: r.chunkId,
              document_id: r.id,
              matched_terms: [],
              prev_chapter: r.prevChapter,
              next_chapter: r.nextChapter,
              fallback: false,
            })) }]).map((group) => (
              <div key={group.novel_id} style={{ marginBottom: 16 }}>
                {groups.length > 0 && (
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
                    <BookOutlined style={{ color: 'var(--ds-accent)', fontSize: 13 }} />
                    <Text strong style={{ fontSize: 13, color: 'var(--ds-text-primary)' }}>
                      《{group.novel_title}》
                    </Text>
                    <Tag style={{ fontSize: 10 }}>{group.count} 条证据</Tag>
                  </div>
                )}
                <List
                  dataSource={group.results}
                  locale={{ emptyText: null }}
                  renderItem={(item) => (
                    <List.Item style={{ border: 'none', padding: 0, marginBottom: 4 }}>
                      <div style={styles.resultItem}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                      <Space size={6} wrap>
                        <span style={styles.novelBadge}>
                          <BookOutlined style={{ fontSize: 10 }} />
                          {item.novel_title}
                        </span>
                        <Tag color={item.status === 'completed' ? 'green' : item.status === 'in_progress' ? 'blue' : 'default'} style={{ fontSize: 10 }}>
                          第{item.chapter_number}章
                        </Tag>
                        <Text strong style={{ fontSize: 13, color: 'var(--ds-text-primary)' }}>
                          {item.title}
                        </Text>
                      </Space>
                      <Tag
                        color="default"
                        style={{ fontSize: 11 }}
                      >
                        {scoreLabel(item.score, Math.max(0, results.findIndex((r) => r.id === item.id)), results.length)}
                      </Tag>
                    </div>
                    <Space size={4} wrap style={{ marginBottom: 6 }}>
                      <Text style={{ ...styles.textSecondary, fontSize: 11 }}>匹配：</Text>
                      {(item.match_labels || []).map((lb) => (
                        <Tag key={lb} color={labelColor(lb)} style={{ fontSize: 10, margin: 0 }}>
                          {{ '精确命中': '原词出现', '实体': '人名地名', '人物关系': '人物关系', '事件': '事件', '语义': '意思相近', '全文': '正文里有' }[lb] || lb}
                        </Tag>
                      ))}
                    </Space>
                    <Paragraph
                      style={{ color: 'var(--ds-text-secondary)', fontSize: 12, marginBottom: 6, lineHeight: 1.7, margin: 0 }}
                      ellipsis={{ rows: 3, expandable: true, symbol: '展开全部' }}
                    >
                      {item.snippet || '（无匹配片段）'}
                    </Paragraph>
                    <div style={styles.evidenceFooter}>
                      <Text style={{ ...styles.textSecondary, fontSize: 11 }}>
                        <FileTextOutlined style={{ marginRight: 4 }} />
                        第{(item.paragraph_index ?? 0) + 1}段 · {item.word_count}字
                        {item.prev_chapter && ` · 上章：第${item.prev_chapter.chapter_number}章`}
                        {item.next_chapter && ` · 下章：第${item.next_chapter.chapter_number}章`}
                      </Text>
                      <Button
                        type="link"
                        size="small"
                        icon={<ExportOutlined />}
                        style={{ fontSize: 12, padding: 0, height: 'auto' }}
                        onClick={() => navigate(`/chapters/${item.novel_id}?chapter=${item.id}`)}
                      >
                        查看原文
                      </Button>
                    </div>
                  </div>
                </List.Item>
              )}
            />
              </div>
            ))}
          </>
        ) : hasSearched && results.length === 0 ? (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', padding: '16px 0' }}>
            <Empty description={
              <span style={{ color: 'var(--ds-text-secondary)' }}>
                {searchStatus === 'NO_RESULT'
                  ? '未找到与当前查询足够相关的内容，检索不到就是检索不到，请换关键词或人名再试'
                  : '未找到与当前查询足够相关的内容，请换关键词或人名再试'}
              </span>
            } />
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', padding: '16px 0' }}>
            <Empty
              image={Empty.PRESENTED_IMAGE_SIMPLE}
              description={
                <span style={{ color: 'var(--ds-text-secondary)', fontSize: 13 }}>
                  输入自然语言问题，从全部作品中定位相关原文证据
                </span>
              }
            />
          </div>
        )}
      </div>
    </div>
  );
}
