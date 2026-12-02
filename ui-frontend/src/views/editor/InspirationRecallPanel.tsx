/**
 * 灵感暂存箱 - 编辑器右侧静默召回区
 *
 * 冻结方案约束：
 * - 静默：不弹窗、不打断写作；仅当 tab 可见时以当前章节尾部文本触发召回
 * - 宁缺毋滥：后端无高质量匹配返回空，绝不硬推
 * - 短解释：每条附一句「为什么匹配」
 * - 手动收藏：选中文本 → 收藏为灵感（T1 原文定位）
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { Button, Space, Typography, Empty, Spin, Tag, Input } from 'antd';
import { BulbOutlined, SearchOutlined, PlusOutlined } from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import { recommendInspirations, createInspiration } from '../../api/inspirationBox';
import { message } from 'antd';
import { zhErr } from '../../api/client';
import type { ThemeColors } from './editorTypes';

const { Text } = Typography;

interface RecallItem {
  id: string;
  title: string;
  reason: string;
  evidence_excerpt: string;
  source_work_id: string;
  chapter_id: string;
}

interface InspirationRecallPanelProps {
  theme: ThemeColors;
  /** 当前作品 id（桥接 reader 作品 id，供硬过滤排除同源） */
  workId?: string;
  chapterId?: string;
  /** 实时获取编辑器当前文本（不订阅更新，避免打字时频繁渲染） */
  getEditorText: () => string;
}

const excerpt = (t: string, max = 90): string => {
  const s = (t || '').replace(/\s+/g, ' ').trim();
  return s.length > max ? `${s.slice(0, max)}…` : s;
};

export default function InspirationRecallPanel({
  theme,
  workId,
  chapterId,
  getEditorText,
}: InspirationRecallPanelProps) {
  const navigate = useNavigate();
  const [items, setItems] = useState<RecallItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [manualText, setManualText] = useState('');
  const [saving, setSaving] = useState(false);
  // 去抖：编辑器连续输入 2.5s 后自动刷新召回（静默）
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const doRecommend = useCallback(async (silent: boolean) => {
    const text = getEditorText().trim();
    if (!text) {
      setItems([]);
      return;
    }
    if (silent) setLoading(true); else setRefreshing(true);
    try {
      const res = await recommendInspirations({
        work_id: workId,
        chapter_id: chapterId,
        context: text.slice(-600), // 只取章节尾部，模拟「正在写的位置」
        limit: 3,
      });
      setItems(Array.isArray(res?.items) ? res.items : []);
    } catch (e) {
      // 静默区降级：召回失败不打扰作者
      if (!silent) message.warning(`灵感召回失败：${zhErr(e)}`);
      setItems([]);
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [getEditorText, workId, chapterId]);

  // 首次进入面板时召回一次
  useEffect(() => {
    void doRecommend(true);
    return () => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
    };
  }, [doRecommend]);

  // 选中文本收藏为灵感（T1 原文定位：editor 选中后从 onUpdate 透传）
  const saveSelection = async () => {
    // 优先取面板内手动粘贴的文本；未粘贴时回退到编辑器选中区
    const selected = (manualText.trim() || window.getSelection()?.toString()?.trim() || '');
    if (!selected || selected.length > 2000) {
      message.info('请先在编辑器内选中一段文字再收藏');
      return;
    }
    setSaving(true);
    try {
      const title = selected.slice(0, 20) + (selected.length > 20 ? '…' : '');
      const res = await createInspiration({
        title: `灵感：${title}`,
        source_type: 'manual',
        evidence: [{ raw_text: selected, source_work_id: workId, chapter_id: chapterId }],
      });
      message.success(`已收藏灵感（${res.id.slice(-6)}），AI 理解后台进行中`);
      setManualText('');
      void doRecommend(true);
    } catch (e) {
      message.error(`收藏失败：${zhErr(e)}`);
    } finally {
      setSaving(false);
    }
  };

  const openBox = (id?: string) => {
    navigate(id ? `/inspirations?open=${id}` : '/inspirations');
  };

  return (
    <div style={{ flex: 1, overflow: 'auto', padding: 16, display: 'flex', flexDirection: 'column', gap: 12 }}>
      <Space style={{ justifyContent: 'space-between', width: '100%' }}>
        <Text style={{ color: theme.textTertiary, fontSize: 12 }}>
          灵感暂存 · 根据当前写作内容静默候补
        </Text>
        <Space size={4}>
          <Button
            size="small"
            type="text"
            icon={<SearchOutlined />}
            onClick={() => openBox()}
            title="打开灵感箱"
          >
            灵感箱
          </Button>
          <Button
            size="small"
            type="text"
            icon={refreshing ? undefined : <BulbOutlined />}
            loading={refreshing}
            onClick={() => void doRecommend(false)}
            title="手动刷新召回"
          >
            刷新
          </Button>
        </Space>
      </Space>

      {/* 选中文本快速收藏 */}
      <div
        style={{
          border: `1px dashed ${theme.border}`,
          borderRadius: 8,
          padding: 8,
          background: theme.cardBg,
        }}
      >
        <Space direction="vertical" size={6} style={{ width: '100%' }}>
          <Input.TextArea
            rows={2}
            placeholder="在编辑器中选中文字会自动填入；也可手动粘贴要收藏的片段"
            value={manualText}
            onChange={(e) => setManualText(e.target.value)}
          />
          <Button
            size="small"
            type="primary"
            ghost
            icon={<PlusOutlined />}
            loading={saving}
            onClick={() => void saveSelection()}
            block
          >
            收藏为灵感
          </Button>
        </Space>
      </div>

      {/* 召回结果（宁缺毋滥） */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        {loading ? (
          <div style={{ textAlign: 'center', padding: 24 }}>
            <Spin size="small" />
          </div>
        ) : items.length === 0 ? (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={
              <Text type="secondary" style={{ fontSize: 12 }}>
                暂无特别匹配的灵感（宁缺毋滥）
              </Text>
            }
          />
        ) : (
          items.map((it) => (
            <div
              key={it.id}
              onClick={() => openBox(it.id)}
              style={{
                border: `1px solid ${theme.border}`,
                borderRadius: 8,
                padding: 10,
                cursor: 'pointer',
                background: theme.cardBg,
              }}
            >
              <Space direction="vertical" size={4} style={{ width: '100%' }}>
                <Text strong style={{ fontSize: 13, color: theme.textPrimary }}>
                  <BulbOutlined style={{ marginRight: 4, color: 'var(--ds-warning)' }} />
                  {it.title}
                </Text>
                {it.reason && (
                  <Text style={{ fontSize: 12, color: theme.textTertiary }}>匹配：{it.reason}</Text>
                )}
                {it.evidence_excerpt && (
                  <Text style={{ fontSize: 12, color: theme.textSecondary }}>
                    {excerpt(it.evidence_excerpt)}
                  </Text>
                )}
                {(it.source_work_id || it.chapter_id) && (
                  <Space size={4}>
                    {it.source_work_id && <Tag style={{ fontSize: 11 }}>{it.source_work_id}</Tag>}
                    {it.chapter_id && <Tag style={{ fontSize: 11 }}>第{it.chapter_id}章</Tag>}
                  </Space>
                )}
              </Space>
            </div>
          ))
        )}
      </div>
    </div>
  );
}
