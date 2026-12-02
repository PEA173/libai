/**
 * 漫剧工坊 · 正文闸门
 *
 * 榜上选完书，"正文从哪来"有三种真实状态，处理方式必须不一样：
 *   1. 下载书库里已有且下全了  → 直接绑定，一个网络请求都不该发；
 *   2. 书库里有但缺章/残章      → 补缺章（`download/retry-missing`，不重复下载已有章节）；
 *   3. 两个库都没有            → 才向番茄发起整本抓取。
 * 上一版只会"没有就整本抓"，而且只查了创作侧 app.db —— 榜上 8 本其实早就在
 * `novel_assistant.db` 里（357MB / 3923 章），照旧去抓等于把用户的钱和平台配额花在重复下载上。
 *
 * 刻意**不硬拦**：正文没齐也允许立项、允许看台账（用户口径：资格类一律不硬拦），
 * 只有真的往下走生产时才需要它。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, Button, Space, Tag, Tooltip, Typography } from 'antd';
import {
  getDownloadProgress, retryMissingChaptersApi, startDownload,
} from '../../api/downloader';
import client, { unwrapData } from '../../api/client';

const { Text } = Typography;

/** 下载进度表的键是**裸 book_id**（novel_downloader 会剥掉 fanqie_/qidian_/jjwxc_ 前缀） */
const rawId = (id: string) => id.replace(/^(fanqie|qidian|jjwxc)_/, '');
const RUNNING = new Set(['starting', 'fetching_toc', 'downloading', 'cancelling']);
const DONE_OK = new Set(['completed', 'partial']);

interface Props {
  /** 榜上作品 id（带前缀的原样）；A 源/C 源不需要传 */
  bookId?: string | null;
  title?: string;
  author?: string;
  /** 有 projectId 时抓完顺手绑定；没有（立项前）就只抓，绑定等立项那一下自动做 */
  projectId?: string | null;
  hasText: boolean;
  textComplete?: boolean;
  chapterCount?: number;
  missingChapters?: number;
  store?: 'app' | 'library' | null;
  onLinked?: () => void;
}

export default function SourceTextGate({
  bookId, title = '', author = '', projectId, hasText, textComplete = true,
  chapterCount = 0, missingChapters = 0, store, onLinked,
}: Props) {
  const [phase, setPhase] = useState<'idle' | 'starting' | 'running' | 'done' | 'failed'>('idle');
  const [detail, setDetail] = useState('');
  const [err, setErr] = useState<string | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const aliveRef = useRef(true);

  useEffect(() => () => {
    aliveRef.current = false;
    if (timerRef.current) clearTimeout(timerRef.current);
  }, []);

  const link = useCallback(async () => {
    if (!projectId) return;
    try {
      await client.post(`/creative/drama/projects/${encodeURIComponent(projectId)}/link-text`, {});
      onLinked?.();
    } catch (exc) {
      // 抓完了但绑不上（比如同名的另一本先落库）必须点名，不能静默当成功
      setErr(`正文已入库但没能绑定到本项目：${exc instanceof Error ? exc.message : String(exc)}`);
      setPhase('failed');
    }
  }, [projectId, onLinked]);

  const poll = useCallback(async () => {
    if (!bookId) return;
    try {
      const resp = await getDownloadProgress(rawId(bookId));
      const p = (unwrapData<Record<string, any>>(resp) ?? resp) as Record<string, any>;
      const status = String(p?.status ?? 'idle');
      if (!aliveRef.current) return;
      const n = Number(p?.current_chapter ?? 0);
      const t = Number(p?.total_chapters ?? 0);
      setDetail(`${status}｜${n}/${t} 章${p?.message ? `｜${p.message}` : ''}`);
      if (RUNNING.has(status) || status === 'idle') {
        timerRef.current = setTimeout(() => void poll(), 2000);
        setPhase('running');
        return;
      }
      if (DONE_OK.has(status)) {
        setPhase('done');
        void link();
        return;
      }
      setPhase('failed');
      setErr(`下载停在 ${status}：${p?.message || '下载器没有给出原因'}`);
    } catch (exc) {
      if (!aliveRef.current) return;
      setPhase('failed');
      setErr(`进度读取失败：${exc instanceof Error ? exc.message : String(exc)}`);
    }
  }, [bookId, link]);

  /** mode=heal 只补缺章/残章（不重下已有章节）；mode=full 整本抓取 */
  const run = async (mode: 'heal' | 'full') => {
    if (!bookId) return;
    if (timerRef.current) clearTimeout(timerRef.current);
    setErr(null);
    setPhase('starting');
    try {
      const resp = mode === 'heal'
        ? await retryMissingChaptersApi(rawId(bookId), 0)
        : await startDownload(rawId(bookId), undefined, title, author);
      const data = (unwrapData<Record<string, any>>(resp) ?? resp) as Record<string, any>;
      if (data && data.success === false) throw new Error(String(data?.message || '下载器拒绝了任务'));
      setPhase('running');
      timerRef.current = setTimeout(() => void poll(), 1500);
    } catch (exc) {
      setPhase('failed');
      setErr(exc instanceof Error ? exc.message : String(exc));
    }
  };

  const busy = phase === 'starting' || phase === 'running';
  const running = (
    <Space wrap>
      <Button size="small" loading disabled>
        {phase === 'starting' ? '排队中…' : '抓取中…'}
      </Button>
      <Tooltip title="整本抓取按书源逐章下，几十章到几百章不等；关掉本页任务照跑，回来点「重新探测」">
        <Text type="secondary">{detail || '等待进度…'}</Text>
      </Tooltip>
    </Space>
  );

  if (hasText && textComplete) {
    return (
      <Alert type="success" showIcon
        message={`正文已在库（${chapterCount} 章${store === 'library' ? '·下载书库' : store === 'app' ? '·站内作品' : ''}）`}
        description="解析原著直接读这份正文；不会再向平台发起抓取。抽样章数只影响送给模型的结构分析，台词字数是全书实测。" />
    );
  }

  if (hasText && !textComplete) {
    return (
      <Alert type="warning" showIcon
        message={`书库里有正文但缺章（已 ${chapterCount} 章，缺 ${missingChapters} 章）`}
        description={(
          <Space direction="vertical" size={6} style={{ width: '100%' }}>
            <Text>
              缺章不影响立项，但改编只看得到已下载的部分。这里只补缺章，
              <Text strong>不重下已有章节</Text>；不补也能先做前几集的试改编。
            </Text>
            <Space wrap>
              {busy ? running : (
                <Button size="small" type="primary" onClick={() => void run('heal')}>
                  补缺章（{missingChapters} 章）
                </Button>
              )}
              {phase === 'done' && <Text type="success">补齐任务已结束{projectId ? '，正在重新绑定' : ''}</Text>}
              {projectId && (
                <Button size="small" onClick={() => void link()}>重新绑定</Button>
              )}
            </Space>
            {err && <Text type="danger">{err}</Text>}
          </Space>
        )} />
    );
  }

  return (
    <Alert type="warning" showIcon
      message="正文还没入库（黄牌，不阻断立项）"
      description={(
        <Space direction="vertical" size={6} style={{ width: '100%' }}>
          <Text>
            {bookId
              ? <>创作侧作品库与下载书库里都没有这本书的正文。<Tag>先查书库再抓</Tag>
                这里点「整本抓取」会向番茄发起下载并把书新增进下载书库。</>
              : '本地章节表里读不到正文，「解析原著」会因为没有原文而失败。'}
          </Text>
          {bookId && (
            <Space wrap>
              {busy ? running : (
                <Button size="small" type="primary" onClick={() => void run('full')}>
                  整本抓取入库
                </Button>
              )}
              {phase === 'done' && <Text type="success">抓取完成{projectId ? '，已绑定到本项目' : '，可以立项了'}</Text>}
            </Space>
          )}
          {err && <Text type="danger">{err}</Text>}
        </Space>
      )} />
  );
}
