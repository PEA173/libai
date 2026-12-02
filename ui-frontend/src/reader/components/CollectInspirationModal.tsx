/**
 * 统一收藏弹窗（四种捕获入口共用同一个 Inspiration Object）
 *
 * 入口 A：阅读作品选中文字（ReaderPage）
 * 入口 B：AI-Reader 分析卡片（EntityCardDrawer / 百科条目）
 * 入口 C：自己编辑器选中（InlineAIPopup 复用本组件弹窗式收藏）
 * 入口 D：灵感箱手动新建
 *
 * 关键行为：
 * - 打开时后台静默检测相似灵感（AI 429/失败 → 检测区自动隐藏，收藏永不阻塞）
 * - 「加入已有灵感」：搜索已有灵感 → 作者选择 → 追加 Evidence（跨章节）
 * - 收藏立即成功，AI 理解后台异步
 */
import { useEffect, useState } from "react";
import { Button, Divider, Empty, Input, Modal, Space, Spin, Tag, Typography, message } from "antd";
import {
  FolderAddOutlined,
  PlusOutlined,
  SearchOutlined,
  CheckOutlined,
} from "@ant-design/icons";
import { useNavigate } from "react-router-dom";
import {
  appendInspirationEvidence,
  createInspiration,
  searchInspirations,
} from "@/api/inspirationBox";
import type { InspirationSearchItem } from "@/api/inspirationBox";
import { zhErr } from "@/api/client";

const { Text, Paragraph } = Typography;

export interface CollectDefaults {
  /** 默认标题（不传则从原文截取） */
  title?: string;
  /** 选中原文 / 实体证据原文 */
  text: string;
  /** 来源类型：imported_work / analysis_result / manual */
  source_type?: string;
  source_work_id?: string;
  chapter_id?: string;
  start_offset?: number;
  end_offset?: number;
  context_before?: string;
  context_after?: string;
}

interface CollectInspirationModalProps {
  open: boolean;
  defaults: CollectDefaults;
  onClose: () => void;
  /** 收藏成功回调（拿到 object_id） */
  onSaved?: (objectId: string) => void;
}

export default function CollectInspirationModal({
  open,
  defaults,
  onClose,
  onSaved,
}: CollectInspirationModalProps) {
  const navigate = useNavigate();
  const [title, setTitle] = useState("");
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);

  // 相似灵感检测（异步，失败静默）
  const [similar, setSimilar] = useState<InspirationSearchItem[]>([]);
  const [checking, setChecking] = useState(false);

  // 「加入已有灵感」搜索
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<InspirationSearchItem[]>([]);
  const [searching, setSearching] = useState(false);
  const [searchTouched, setSearchTouched] = useState(false);

  useEffect(() => {
    if (!open) return;
    // 每次打开重置
    const text = (defaults?.text || "").trim();
    setTitle(defaults?.title || (text.slice(0, 20) + (text.length > 20 ? "…" : "")));
    setNote("");
    setSimilar([]);
    setChecking(false);
    setSearchOpen(false);
    setSearchQuery("");
    setSearchResults([]);
    setSearchTouched(false);

    if (!text) return;
    // 后台静默相似检测（不阻塞收藏；失败自动隐藏）
    let cancelled = false;
    setChecking(true);
    searchInspirations({
      query: text.slice(0, 200),
      source_work_id: defaults?.source_work_id || undefined,
      limit: 3,
    })
      .then((res) => {
        if (cancelled) return;
        setSimilar(Array.isArray(res.items) ? res.items : []);
      })
      .catch(() => {
        if (!cancelled) setSimilar([]);
      })
      .finally(() => {
        if (!cancelled) setChecking(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, defaults]);

  const evidencePayload = () => ({
    source_work_id: defaults?.source_work_id,
    chapter_id: defaults?.chapter_id,
    start_offset: defaults?.start_offset,
    end_offset: defaults?.end_offset,
    raw_text: (defaults?.text || "").trim(),
    context_before: defaults?.context_before,
    context_after: defaults?.context_after,
  });

  /** 新建收藏（立即成功，AI 理解后台） */
  const handleCreate = async () => {
    const t = title.trim();
    if (!t) {
      message.warning("请填写灵感标题（一句话描述这个灵感的用法）");
      return;
    }
    setSaving(true);
    try {
      const res = await createInspiration({
        title: t,
        source_type: (defaults?.source_type as any) || "imported_work",
        user_note: note.trim(),
        evidence: [evidencePayload()],
      });
      message.success(`已收藏进灵感箱（${res.id.slice(-6)}），AI 理解后台进行中`);
      onSaved?.(res.id);
      onClose();
    } catch (e) {
      message.error(`收藏失败：${zhErr(e)}`);
    } finally {
      setSaving(false);
    }
  };

  /** 加入已有灵感（跨章节追加证据） */
  const handleJoin = async (item: InspirationSearchItem) => {
    setSaving(true);
    try {
      await appendInspirationEvidence(item.id, evidencePayload());
      message.success(`已追加到「${item.title}」（跨章节证据 +1）`);
      onSaved?.(item.id);
      onClose();
    } catch (e) {
      message.error(`加入失败：${zhErr(e)}`);
    } finally {
      setSaving(false);
    }
  };

  const handleSearch = async () => {
    const q = searchQuery.trim();
    if (!q) return;
    setSearching(true);
    setSearchTouched(true);
    try {
      const res = await searchInspirations({ query: q, limit: 6 });
      setSearchResults(Array.isArray(res.items) ? res.items : []);
    } catch (e) {
      message.warning(`搜索失败（已降级为全文检索）：${zhErr(e)}`);
      setSearchResults([]);
    } finally {
      setSearching(false);
    }
  };

  const rawText = (defaults?.text || "").trim();

  return (
    <Modal
      title={
        <Space>
          <span>💡 收藏为灵感</span>
          <Tag color="blue" style={{ fontWeight: 400 }}>
            长期创作记忆
          </Tag>
        </Space>
      }
      open={open}
      onCancel={onClose}
      footer={null}
      width={560}
      destroyOnClose
    >
      <div style={{ display: "flex", flexDirection: "column", gap: 12, paddingTop: 8 }}>
        {/* 原文证据（不可编辑，AI 永不改写） */}
        {rawText && (
          <div
            style={{
              background: "var(--ds-bg-layout)",
              borderRadius: 8,
              padding: "8px 12px",
              maxHeight: 96,
              overflow: "auto",
            }}
          >
            <Text type="secondary" style={{ fontSize: 12 }}>
              原文证据（来自
              {defaults?.chapter_id ? ` 第${defaults.chapter_id}章` : "当前章节"}
              ，AI 永不改写）
            </Text>
            <Paragraph style={{ marginTop: 4, marginBottom: 0, fontSize: 13, lineHeight: 1.6 }}>
              {rawText}
            </Paragraph>
          </div>
        )}

        <Input
          placeholder="灵感标题（例：退婚三年后，她已是中州第一剑仙）"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          maxLength={100}
          allowClear
        />
        <Input.TextArea
          placeholder="我的备注（一句话：为什么值得留？能用在什么场景？）"
          value={note}
          onChange={(e) => setNote(e.target.value)}
          rows={2}
          maxLength={300}
        />

        {/* 相似灵感提示（作者确认：查看/加入/忽略；AI 失败静默隐藏） */}
        {checking && (
          <div style={{ display: "flex", alignItems: "center", gap: 8, color: "var(--ds-text-tertiary)", fontSize: 13 }}>
            <Spin size="small" /> 正在检测是否与已有灵感相似…
          </div>
        )}
        {!checking && similar.length > 0 && (
          <div
            style={{
              border: "1px solid var(--ds-warning-200, var(--ds-border))",
              background: "var(--ds-warning-50, var(--ds-bg-layout))",
              borderRadius: 8,
              padding: "8px 12px",
            }}
          >
            <Text style={{ fontSize: 13, fontWeight: 500, color: "var(--ds-warning-600)" }}>
              🔗 可能与已有灵感相关（可加入已有，避免重复收藏）
            </Text>
            <div style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 6 }}>
              {similar.map((item) => (
                <div
                  key={item.id}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: 8,
                    fontSize: 13,
                  }}
                >
                  <span style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                    {item.title}
                    {item.chapter_id ? (
                      <Text type="secondary" style={{ fontSize: 12 }}>
                        {" "}
                        · 第{item.chapter_id}章
                      </Text>
                    ) : null}
                  </span>
                  <Space size={4}>
                    <Button
                      size="small"
                      type="link"
                      style={{ fontSize: 12 }}
                      onClick={() => {
                        onClose();
                        navigate(`/inspirations?open=${item.id}`);
                      }}
                    >
                      查看
                    </Button>
                    <Button size="small" type="link" style={{ fontSize: 12 }} onClick={() => handleJoin(item)} loading={saving}>
                      加入
                    </Button>
                    <Button
                      size="small"
                      type="text"
                      style={{ fontSize: 12 }}
                      onClick={() => setSimilar((prev) => prev.filter((p) => p.id !== item.id))}
                    >
                      忽略
                    </Button>
                  </Space>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* 主动「加入已有灵感」搜索（跨章节） */}
        {searchOpen ? (
          <div style={{ border: "1px solid var(--ds-border)", borderRadius: 8, padding: "8px 12px" }}>
            <div style={{ display: "flex", gap: 8 }}>
              <Input
                size="small"
                placeholder="搜索已有灵感（如：退婚 / 宗门驱逐）"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                onPressEnter={handleSearch}
                prefix={<SearchOutlined />}
                allowClear
              />
              <Button size="small" icon={<SearchOutlined />} onClick={handleSearch} loading={searching}>
                搜索
              </Button>
            </div>
            {searchTouched && !searching && searchResults.length === 0 && (
              <Empty description="没有找到匹配的灵感" image={Empty.PRESENTED_IMAGE_SIMPLE} style={{ margin: "12px 0 4px" }} />
            )}
            {searchResults.map((item) => (
              <div
                key={item.id}
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 8,
                  fontSize: 13,
                  marginTop: 8,
                }}
              >
                <span style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {item.title}
                  {item.chapter_id ? (
                    <Text type="secondary" style={{ fontSize: 12 }}>
                      {" "}
                      · 第{item.chapter_id}章
                    </Text>
                  ) : null}
                </span>
                <Button size="small" type="link" icon={<CheckOutlined />} onClick={() => handleJoin(item)} loading={saving}>
                  加入此灵感
                </Button>
              </div>
            ))}
          </div>
        ) : (
          <Button
            type="dashed"
            block
            icon={<FolderAddOutlined />}
            onClick={() => setSearchOpen(true)}
            style={{ fontSize: 13 }}
          >
            加入已有灵感（跨章节追加证据）
          </Button>
        )}

        <Divider style={{ margin: "4px 0" }} />

        <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
          <Button onClick={onClose}>取消</Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={handleCreate} loading={saving}>
            新建收藏
          </Button>
        </div>
      </div>
    </Modal>
  );
}
