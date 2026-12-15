/**
 * 漫剧工坊 · AI 扫榜选书抽屉
 *
 * 形态照抄孵化侧的 AI 扫榜（views/incubation/RankingSourceLink）：
 * 按钮 → 右侧 Drawer(580) → 竖排 RankingBookCard，筛选三件＝频道/榜型/分类。
 * 数据一律走 services/rankingApi（/api/v1/ranking/fanqie 的四级降级 + isFresh/dataAsOf 同一份口径），
 * **不在漫剧后端再开一份 crawler.db 直读** —— 那样同一个界面上会有两个"榜的真相"。
 *
 * 与孵化唯一的实质差别：这里选完不是"加入卡池"而是"用它立项"，
 * 所以每张卡必须当场说清**本地有没有正文**。没正文的书解析原著一定失败，
 * 让人选完才撞墙等于假入口。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert, Button, Empty, Modal, Segmented, Select, Space, Spin, Tag, Tooltip, Typography,
} from 'antd';
import { getCategories, getRanking, type Book } from '../../services/rankingApi';
import { RankingBookCard, type RankingBook } from '../../components/ranking/RankingBookCard';
import { useSettingsStore } from '../../stores/useSettingsStore';
import { probeRankingAvailability, type RankingAvailability as Availability } from '../../api/drama';

const { Text } = Typography;

const PLATFORM = 'fanqie';
const RANK_TYPES = ['阅读榜', '新书榜'];
const PAGE = 30;
const ALL_CATEGORIES = '__all__';

interface Props {
  onPick: (book: RankingBook) => void;
  pickedId?: string | null;
}

export default function RankingPicker({ onPick, pickedId }: Props) {
  const theme = useSettingsStore((s) => s.theme);
  const isDark = theme === 'dark';
  const [open, setOpen] = useState(false);
  const [gender, setGender] = useState<'male' | 'female'>('male');
  const [rankType, setRankType] = useState(RANK_TYPES[0]);
  const [category, setCategory] = useState<string>(ALL_CATEGORIES);
  const [categories, setCategories] = useState<string[]>([]);
  const [books, setBooks] = useState<Book[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [meta, setMeta] = useState<{ isFresh?: boolean; dataAsOf?: string | null }>({});
  const [avail, setAvail] = useState<Record<string, Availability>>({});
  /** 竞态守卫：换分类/换榜型时迟到的旧响应不许覆盖新结果（孵化侧实测踩过覆盖事故） */
  const seqRef = useRef(0);

  const load = useCallback(async () => {
    const seq = ++seqRef.current;
    setLoading(true);
    setLoadError(null);
    try {
      const resp = await getRanking(
        PLATFORM, rankType, category === ALL_CATEGORIES ? undefined : category, gender, undefined, PAGE, 0,
      );
      if (seq !== seqRef.current) return;
      const list = Array.isArray(resp?.books) ? resp.books : [];
      setBooks(list);
      setTotal(resp?.total ?? list.length);
      setMeta({ isFresh: resp?.isFresh, dataAsOf: resp?.dataAsOf });
      setAvail({});
      if (list.length > 0) {
        // 匹配规则只在后端有一份（find_local_novel），这里要就是一次批量问，不在前端重算
        const ids = list.map((b) => b.bookId || b.id).filter(Boolean);
        try {
          const items = await probeRankingAvailability(ids);
          if (seq !== seqRef.current) return;
          const map: Record<string, Availability> = {};
          items.forEach((it) => { map[it.book_id] = it; });
          setAvail(map);
        } catch {
          // 探测失败只影响"能不能一眼看出有没有正文"，不该把榜单本身判死
          if (seq === seqRef.current) setLoadError('正文入库状态探测失败（榜单已加载，可继续选书）');
        }
      }
    } catch (exc) {
      if (seq !== seqRef.current) return;
      setBooks([]);
      setTotal(0);
      setLoadError(exc instanceof Error ? exc.message : String(exc));
    } finally {
      if (seq === seqRef.current) setLoading(false);
    }
  }, [rankType, category, gender]);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    getCategories(gender)
      .then((resp) => {
        if (cancelled) return;
        const list = Array.isArray(resp?.categories) ? resp.categories : [];
        setCategories(list.map((c) => c.name).filter(Boolean));
      })
      .catch((exc: unknown) => {
        if (!cancelled) setLoadError(`分类列表读取失败：${exc instanceof Error ? exc.message : String(exc)}`);
      });
    return () => { cancelled = true; };
  }, [open, gender]);

  useEffect(() => { if (open) void load(); }, [open, load]);

  const onGenderChange = (next: 'male' | 'female') => {
    setGender(next);
    setCategory(ALL_CATEGORIES);  // 频道换了，分类表也换了，旧分类必然不在新列表里
  };

  return (
    <>
      <Button size="small" onClick={() => setOpen(true)}>
        选择书籍 · 打开扫榜面板
      </Button>
      <Modal
        open={open}
        onCancel={() => setOpen(false)}
        footer={null}
        centered
        width={620}
        maskClosable={false}
        title="AI 扫榜 · 选一本改编成漫剧"
      >
        <Space direction="vertical" size={10} style={{ width: '100%' }}>
          <Space wrap>
            <Segmented
              size="small"
              value={gender}
              onChange={(v) => onGenderChange(v as 'male' | 'female')}
              options={[{ label: '男频', value: 'male' }, { label: '女频', value: 'female' }]}
            />
            <Segmented
              size="small"
              value={rankType}
              onChange={(v) => setRankType(String(v))}
              options={RANK_TYPES.map((t) => ({ label: t, value: t }))}
            />
            <Select
              size="small"
              style={{ minWidth: 180 }}
              showSearch
              value={category}
              onChange={setCategory}
              options={[
                { value: ALL_CATEGORIES, label: '全部（跨分类排行）' },
                ...categories.map((c) => ({ value: c, label: c })),
              ]}
            />
          </Space>

          <Space size={6} wrap>
            <Text type="secondary">共 {total} 本，本页 {books.length} 本</Text>
            {meta.isFresh === false && (
              <Tooltip title="后端判定这批不是当天数据；名次可能已变，改编选题前请先去榜单页同步">
                <Tag color="orange">旧榜</Tag>
              </Tooltip>
            )}
            <Text type="secondary">
              更新：{meta.dataAsOf ? new Date(meta.dataAsOf).toLocaleString('zh-CN') : '时间未知'}
            </Text>
          </Space>

          {loadError && (
            <Alert type="error" showIcon message="榜单读取失败" description={loadError}
              action={<Button size="small" onClick={() => void load()}>重试</Button>} />
          )}

          {loading && books.length === 0 && !loadError && (
            <div style={{ textAlign: 'center', padding: 32 }}><Spin /></div>
          )}

          {/* 空与失败分开说：读取失败上面已经红了，这里只剩"这个榜真的没有书目" */}
          {!loading && !loadError && books.length === 0 && (
            <Empty
              description={(
                <span>
                  「{category === ALL_CATEGORIES ? '全部' : category}」的{rankType}没有返回任何书目
                  —— 通常是这个分类还没同步过，可换分类、换另一榜，或到「AI 扫榜/排行榜」页立即同步
                </span>
              )}
            />
          )}

          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {books.map((b) => {
              const id = b.bookId || b.id;
              const a = avail[id];
              const isPicked = pickedId === id;
              return (
                <RankingBookCard
                  key={id}
                  isDark={isDark}
                  book={{
                    id, rank: b.rank, name: b.name, author: b.author, category: b.category,
                    subCategory: b.subCategory, words: b.words, status: b.status, heat: b.heat,
                    tags: b.tags, description: b.description, coverUrl: b.coverUrl,
                  } as RankingBook}
                  actions={(
                    <Space size={4} wrap>
                      {a === undefined
                        ? <Text type="secondary" style={{ fontSize: 12 }}>正文状态探测中…</Text>
                        : (!a.has_text
                          ? <Tooltip title="创作侧与下载书库都没有这本书，需要整本抓取"><Tag color="orange">未入库</Tag></Tooltip>
                          : a.text_complete
                            ? <Tag color="green">正文已入库 {a.chapter_count} 章{a.store === 'library' ? '（书库）' : ''}</Tag>
                            : <Tooltip title={`书库里有 ${a.chapter_count} 章，官方目录共 ${a.chapter_count + a.missing_chapters} 章；补缺章即可，不必重抓整本`}>
                              <Tag color="gold">缺 {a.missing_chapters} 章</Tag>
                            </Tooltip>)}
                      <Button
                        size="small"
                        type={isPicked ? 'primary' : 'default'}
                        onClick={() => onPick({
                          id, rank: b.rank, name: b.name, author: b.author, category: b.category,
                          words: b.words, status: b.status, heat: b.heat, tags: b.tags,
                          description: b.description, coverUrl: b.coverUrl,
                        } as RankingBook)}
                      >
                        {isPicked ? '已选' : '用它立项'}
                      </Button>
                    </Space>
                  )}
                />
              );
            })}
          </div>
        </Space>
      </Modal>
    </>
  );
}
