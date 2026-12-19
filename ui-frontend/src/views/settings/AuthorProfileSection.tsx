/**
 * 关于你（作者档案）—— 自适应自动填充（2026-12-19 用户拍板）。
 * 对话里明确说过的（笔名/目标平台等）自动填入并标来源；没学到的
 * 折叠显示「还没学到」，不摆空框阵列。手动改 = 覆盖并锁定，
 * 自动学习不再覆盖；清空手动值恢复自动。失焦自动保存，无保存按钮。
 */
import { useCallback, useEffect, useState } from 'react';
import { Card, Input, Spin, Tag, Typography, message } from 'antd';
import { personaCenterApi, type AuthorProfile } from '@/api/personaCenter';

const { Text, Paragraph } = Typography;

const SOURCE_LABEL: Record<string, string> = {
  manual: '你手动填的',
  chat: '对话里学到的',
  work: '从作品学到的',
};

export default function AuthorProfileSection() {
  const [loading, setLoading] = useState(true);
  const [profile, setProfile] = useState<AuthorProfile | null>(null);
  const [draft, setDraft] = useState<Record<string, string>>({});

  const applyProfile = useCallback((p: AuthorProfile) => {
    setProfile(p);
    const next: Record<string, string> = {};
    Object.entries(p.fields).forEach(([k, v]) => {
      next[k] = Array.isArray(v) ? v.join('\n') : String(v || '');
    });
    setDraft(next);
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const p = await personaCenterApi.authorProfile();
        if (!cancelled) applyProfile(p.profile);
      } catch {
        if (!cancelled) setProfile(null);
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [applyProfile]);

  const saveField = async (field: string) => {
    if (!profile) return;
    const current = profile.fields[field];
    const currentText = Array.isArray(current) ? current.join('\n') : String(current || '');
    if ((draft[field] || '') === currentText) return;
    const value = profile.list_fields.includes(field)
      ? (draft[field] || '').split('\n').map((s) => s.trim()).filter(Boolean)
      : draft[field] || '';
    try {
      const r = await personaCenterApi.saveAuthorProfile({ [field]: value });
      applyProfile(r.profile);
      message.success(value ? '已记住（手动锁定，自动学习不覆盖）' : '已清空，恢复自动学习');
    } catch (e) {
      message.error(e instanceof Error ? e.message : '保存失败');
    }
  };

  if (loading) {
    return (
      <Card size="small" title="关于你" style={{ marginBottom: 12 }}>
        <Spin /> <Text type="secondary">正在加载…</Text>
      </Card>
    );
  }
  if (!profile) {
    return (
      <Card size="small" title="关于你" style={{ marginBottom: 12 }}>
        <Text type="secondary">暂时读不到，稍后再试。</Text>
      </Card>
    );
  }

  const allFields = [...profile.scalar_fields, ...profile.list_fields];
  const learned = allFields.filter((f) => {
    const v = profile.fields[f];
    return Array.isArray(v) ? v.length > 0 : Boolean(v);
  });
  const empty = allFields.filter((f) => !learned.includes(f));

  const renderField = (f: string) => {
    const meta = profile.field_meta?.[f];
    const isList = profile.list_fields.includes(f);
    return (
      <div key={f}>
        <Text type="secondary">{profile.field_labels[f] || f}{isList ? '（一行一条）' : ''}</Text>
        {meta ? (
          <Tag style={{ marginLeft: 6 }}>
            {SOURCE_LABEL[meta.source] || meta.source}
            {meta.manual_locked ? ' · 已锁定' : ''}
          </Tag>
        ) : null}
        {isList ? (
          <Input.TextArea
            rows={2}
            value={draft[f] || ''}
            placeholder="还没学到——对话里提到会自动填，你也可以直接写"
            onChange={(e) => setDraft((prev) => ({ ...prev, [f]: e.target.value }))}
            onBlur={() => void saveField(f)}
          />
        ) : (
          <Input
            value={draft[f] || ''}
            placeholder="还没学到——对话里提到会自动填，你也可以直接写"
            onChange={(e) => setDraft((prev) => ({ ...prev, [f]: e.target.value }))}
            onBlur={() => void saveField(f)}
            onPressEnter={(e) => (e.target as HTMLInputElement).blur()}
          />
        )}
      </div>
    );
  };

  return (
    <Card size="small" title="关于你" style={{ marginBottom: 12 }}>
      <Paragraph type="secondary" style={{ marginTop: 0, fontSize: 13 }}>
        Aris 会从对话里自动学这些，不用你填表；手动改过的会锁定，清空恢复自动。
      </Paragraph>
      {learned.length > 0 ? (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12 }}>
          {learned.map(renderField)}
        </div>
      ) : (
        <Text type="secondary">还没学到关于你的信息——聊到笔名、目标平台这些，它会自动记下来。</Text>
      )}
      {empty.length > 0 ? (
        <details style={{ marginTop: 12 }}>
          <summary style={{ fontSize: 12, cursor: 'pointer', color: 'var(--ds-text-secondary)' }}>
            还没学到的（{empty.length} 项，展开可手动补）
          </summary>
          <div style={{
            display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))',
            gap: 12, marginTop: 10,
          }}>
            {empty.map(renderField)}
          </div>
        </details>
      ) : null}
    </Card>
  );
}
