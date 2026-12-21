/**
 * 双流派融合⑤：创作后回写人物库 / 世界观
 *
 * 写完一章（或采纳一次 AI 改动）后，正文里往往冒出了新名字、新地名，
 * 但人物库和世界观里还是空的——等写第三十章再回头补，就已经对不上了。
 * 所以创作一停就自动扫一遍正文，把「库里还没有的设定」摊开给作者勾选回写。
 *
 * 设计上刻意不做自动入库：AI 会把「那个黑袍人」也当人物，
 * 静默写进去只会污染设定库。勾选权必须在作者手上。
 */
import { useEffect, useMemo, useState } from 'react';
import { Button, Checkbox, Empty, Tag } from 'antd';
import { DatabaseOutlined, UserAddOutlined } from '@ant-design/icons';
import type { ThemeColors } from './editorTypes';
import type { ExtractedCharacter, ExtractedWorldNode } from '../../api/creative';

export interface EntityWritebackCardProps {
  theme: ThemeColors;
  characters: ExtractedCharacter[];
  worldNodes: ExtractedWorldNode[];
  existingSkipped?: string[];
  /** 正在抽取（首次弹出时显示骨架感） */
  analyzing?: boolean;
  /** 正在回写落库 */
  submitting?: boolean;
  onWriteback: (characters: ExtractedCharacter[], worlds: ExtractedWorldNode[]) => Promise<void>;
  onDismiss: () => void;
}

const CHAR_KEY = (c: ExtractedCharacter) => `c:${c.name}`;
const WORLD_KEY = (w: ExtractedWorldNode) => `w:${w.name}`;

// 去重合并：同一人物/设定出现两次只留一条，标注提及次数，避免重复回写
function dedupeMerge<T extends { name: string }>(items: T[]): (T & { mentions: number })[] {
  const map = new Map<string, T & { mentions: number }>();
  for (const it of items) {
    const key = (it.name || '').trim();
    if (!key) continue;
    const prev = map.get(key);
    if (prev) {
      prev.mentions += 1;
      for (const k of Object.keys(it) as (keyof T)[]) {
        if (!prev[k] && it[k]) (prev as any)[k] = it[k];
      }
    } else {
      map.set(key, { ...it, mentions: 1 });
    }
  }
  return [...map.values()];
}

export default function EntityWritebackCard({
  theme,
  characters: rawCharacters,
  worldNodes: rawWorldNodes,
  existingSkipped,
  analyzing,
  submitting,
  onWriteback,
  onDismiss,
}: EntityWritebackCardProps) {
  const characters = useMemo(() => dedupeMerge(rawCharacters), [rawCharacters]);
  const worldNodes = useMemo(() => dedupeMerge(rawWorldNodes), [rawWorldNodes]);
  const [checked, setChecked] = useState<Record<string, boolean>>({});

  // 新一批抽取结果到达时，默认全选（作者再取消，比让他一张张勾快）
  useEffect(() => {
    const next: Record<string, boolean> = {};
    characters.forEach((c) => { next[CHAR_KEY(c)] = true; });
    worldNodes.forEach((w) => { next[WORLD_KEY(w)] = true; });
    setChecked(next);
  }, [characters, worldNodes]);

  const selectedChars = useMemo(() => characters.filter((c) => checked[CHAR_KEY(c)]), [characters, checked]);
  const selectedWorlds = useMemo(() => worldNodes.filter((w) => checked[WORLD_KEY(w)]), [worldNodes, checked]);
  const total = characters.length + worldNodes.length;
  const selectedCount = selectedChars.length + selectedWorlds.length;

  const toggle = (key: string) => setChecked((prev) => ({ ...prev, [key]: !prev[key] }));
  const toggleAll = () => {
    if (selectedCount === total && total > 0) {
      setChecked({});
    } else {
      const next: Record<string, boolean> = {};
      characters.forEach((c) => { next[CHAR_KEY(c)] = true; });
      worldNodes.forEach((w) => { next[WORLD_KEY(w)] = true; });
      setChecked(next);
    }
  };

  if (analyzing) {
    return (
      <div
        data-testid="entity-writeback-card"
        data-state="analyzing"
        style={{
          padding: '10px 12px',
          borderRadius: 8,
          border: `1px solid ${theme.border}`,
          background: 'var(--ds-success-50, var(--ds-bg-layout))',
          fontSize: 12,
          color: theme.textSecondary,
        }}
      >
        刚写完的这段正在扫设定…
      </div>
    );
  }

  if (total === 0) return null;

  return (
    <div
      data-testid="entity-writeback-card"
      data-state="ready"
      style={{
        border: `1px solid ${theme.border}`,
        borderLeft: '3px solid var(--ds-success-500)',
        borderRadius: 8,
        background: 'var(--ds-success-50, var(--ds-bg-layout))',
        padding: '10px 12px',
        marginBottom: 8,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
        <DatabaseOutlined style={{ color: 'var(--ds-success-500)' }} />
        <span style={{ fontSize: 12.5, fontWeight: 600, color: theme.textPrimary }}>
          这段里出现了 {total} 个设定库里还没有的新设定
        </span>
        <Tag color="green" style={{ marginInlineStart: 2, fontSize: 11 }}>
          创作后回写
        </Tag>
        <span style={{ marginLeft: 'auto', display: 'flex', gap: 4 }}>
          <Button size="small" type="text" onClick={toggleAll}>
            {selectedCount === total ? '全不选' : '全选'}
          </Button>
          <Button
            size="small"
            type="primary"
            icon={<UserAddOutlined />}
            disabled={selectedCount === 0}
            loading={submitting}
            onClick={() => void onWriteback(selectedChars, selectedWorlds)}
          >
            回写 {selectedCount} 项
          </Button>
          <Button size="small" type="text" onClick={onDismiss}>
            忽略
          </Button>
        </span>
      </div>

      {characters.length > 0 && (
        <div style={{ marginBottom: worldNodes.length > 0 ? 6 : 0 }}>
          <div style={{ fontSize: 11.5, color: theme.textTertiary, marginBottom: 4 }}>
            人物（{characters.length}）
          </div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 10px' }}>
            {characters.map((c) => (
              <Checkbox
                key={CHAR_KEY(c)}
                checked={!!checked[CHAR_KEY(c)]}
                onChange={() => toggle(CHAR_KEY(c))}
                style={{ fontSize: 12.5 }}
              >
                <span style={{ color: theme.textPrimary }}>{c.name}</span>
                {c.mentions > 1 && (
                  <span style={{ color: theme.textTertiary, fontSize: 11.5, marginLeft: 4 }}>提及{c.mentions}次</span>
                )}
                {(c.identity || c.faction) && (
                  <span style={{ color: theme.textTertiary, fontSize: 11.5, marginLeft: 4 }}>
                    {[c.identity, c.faction].filter(Boolean).join('·')}
                  </span>
                )}
              </Checkbox>
            ))}
          </div>
        </div>
      )}

      {worldNodes.length > 0 && (
        <div>
          <div style={{ fontSize: 11.5, color: theme.textTertiary, marginBottom: 4 }}>
            世界观（{worldNodes.length}）
          </div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px 10px' }}>
            {worldNodes.map((w) => (
              <Checkbox
                key={WORLD_KEY(w)}
                checked={!!checked[WORLD_KEY(w)]}
                onChange={() => toggle(WORLD_KEY(w))}
                style={{ fontSize: 12.5 }}
              >
                <span style={{ color: theme.textPrimary }}>{w.name}</span>
                {w.mentions > 1 && (
                  <span style={{ color: theme.textTertiary, fontSize: 11.5, marginLeft: 4 }}>提及{w.mentions}次</span>
                )}
                {w.category && (
                  <span style={{ color: theme.textTertiary, fontSize: 11.5, marginLeft: 4 }}>
                    {w.category}
                  </span>
                )}
              </Checkbox>
            ))}
          </div>
        </div>
      )}

      {existingSkipped && existingSkipped.length > 0 && (
        <div style={{ marginTop: 6, fontSize: 11, color: theme.textTertiary }}>
          已在设定库中的 {existingSkipped.length} 项已跳过：
          {existingSkipped.slice(0, 6).join('、')}
          {existingSkipped.length > 6 ? ' 等' : ''}
        </div>
      )}

      {total > 0 && characters.length === 0 && worldNodes.length === 0 && (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="" />
      )}
    </div>
  );
}
