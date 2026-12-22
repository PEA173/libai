import React, { useEffect, useRef, useState } from 'react';
import { Button, Input, Popover, Tag, Typography } from 'antd';
import { DeleteOutlined, SearchOutlined } from '@ant-design/icons';
import { useNavigate } from 'react-router-dom';
import { useRankingStore } from '../stores/useRankingStore';
import { openWorkspaceTab } from '@/utils/openWorkspaceTab';
import {
  addFanqieSearchHistory, clearFanqieSearchHistory,
  getFanqieSearchHistory, removeFanqieSearchHistory,
} from '../utils/fanqieSearchHistory';

const { Search } = Input;
const { Text } = Typography;

/** 扫榜搜书入口：输入即联动——停顿 500ms 自动打开独立搜索页并实时出结果，
 * 回车立即打开。结果页单一真源 /ranking/search，不再有弹窗/抽屉两套。 */
export const UnifiedSearchBar: React.FC = () => {
  const navigate = useNavigate();
  const selectedPlatform = useRankingStore((s) => s.selectedPlatform);
  const [query, setQuery] = useState('');
  const [history, setHistory] = useState<string[]>(() => getFanqieSearchHistory());
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const openSearchPage = (kw: string) => {
    const q = kw.trim();
    if (!q) return;
    setHistory(addFanqieSearchHistory(q));
    openWorkspaceTab(
      navigate,
      `/ranking/search?q=${encodeURIComponent(q)}&platform=${encodeURIComponent(selectedPlatform || 'fanqie')}`,
      '搜索榜单作品',
      'page:/ranking/search',
    );
  };

  useEffect(() => () => { if (timerRef.current) clearTimeout(timerRef.current); }, []);

  const onChange = (value: string) => {
    setQuery(value);
    if (timerRef.current) clearTimeout(timerRef.current);
    if (value.trim()) {
      timerRef.current = setTimeout(() => openSearchPage(value), 500);
    }
  };

  return (
    <div style={{ display: 'flex', gap: 6, alignItems: 'center', marginRight: 8 }}>
      <Popover
        trigger="focus"
        placement="bottomRight"
        open={history.length > 0 ? undefined : false}
        content={(
          <div style={{ width: 240 }} onMouseDown={(e) => e.preventDefault()}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
              <Text type="secondary" style={{ fontSize: 12 }}>搜索记录</Text>
              <Button type="link" size="small" icon={<DeleteOutlined />}
                onClick={() => setHistory(clearFanqieSearchHistory())} style={{ padding: 0, fontSize: 12 }}>清空</Button>
            </div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
              {history.map((item) => (
                <Tag key={item} closable
                  onClose={(e) => { e.preventDefault(); e.stopPropagation(); setHistory(removeFanqieSearchHistory(item)); }}
                  onClick={() => { setQuery(item); openSearchPage(item); }}
                  style={{ cursor: 'pointer', margin: 0 }}>{item}</Tag>
              ))}
            </div>
          </div>
        )}
      >
        <Search
          placeholder="搜榜单作品或作者，支持拼音..."
          enterButton={<SearchOutlined />}
          value={query}
          onChange={(e) => onChange(e.target.value)}
          onSearch={(v) => { if (timerRef.current) clearTimeout(timerRef.current); openSearchPage(v); }}
          size="small"
          allowClear
          style={{ width: 240 }}
        />
      </Popover>
    </div>
  );
};
