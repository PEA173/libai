/**
 * 创作数据桥接 API（融合专属）
 *
 * 将创作软件书架/章节同步到 AI-Reader 分析库（reader.db）：
 * - 无需重新上传 TXT
 * - 幂等：内容 hash 增量更新
 */

export interface BrdigeImportStatus {
  reader_novel_id: string;
  creative_novel_id: string;
  title: string;
  imported: boolean;
  total_chapters: number;
  total_words: number;
  /** 作品用途标签：creative=创作作品（逐章写，可自动分析）/ reference=参考作品（导入的大神书，永不自动分析） */
  purpose?: 'creative' | 'reference';
}

export interface BridgeImportResult {
  reader_novel_id: string;
  creative_novel_id: string;
  title: string;
  author: string | null;
  total_chapters: number;
  total_words: number;
  imported: number;
  updated: number;
  skipped: number;
  removed: number;
  /** 作品用途标签（与请求一致） */
  purpose?: 'creative' | 'reference';
}

/** 作品用途标签中文释义（UI 展示用） */
export const PURPOSE_LABEL: Record<'creative' | 'reference', string> = {
  creative: '创作作品',
  reference: '参考作品',
};

export const PURPOSE_DESC: Record<'creative' | 'reference', string> = {
  creative: '我自己在写的小说，可自动分析图谱/时间线等工具',
  reference: '导入的大神作品，仅作检索参考，永不自动分析、不消耗模型用量',
};

/** 创作小说 id → reader 库小说 id（确定性映射，与后端 bridge_service 一致） */
export function readerIdFor(creativeNovelId: string): string {
  return `bridge-${creativeNovelId}`;
}

/** reader 库小说 id → 创作小说 id（无 bridge- 前缀时原样返回） */
export function creativeIdFor(readerNovelId: string): string {
  return readerNovelId.startsWith("bridge-")
    ? readerNovelId.slice("bridge-".length)
    : readerNovelId;
}

/** 查询创作小说是否已同步到 reader 库；创作库不存在时返回 null */
export async function getImportStatus(
  creativeNovelId: string,
): Promise<BrdigeImportStatus | null> {
  const res = await fetch(`/api/reader/import-status/${creativeNovelId}`)
  if (res.status === 404) return null
  if (!res.ok) throw new Error(`查询同步状态失败: ${res.status}`)
  return res.json() as Promise<BrdigeImportStatus>
}

/** 一键同步创作小说章节到 reader 库（幂等）。
 * purpose 只在用户明确选择用途时传；不传 = 保持 reader 库里已有的用途
 * （批2B：原默认 'creative'，自动同步会把已标「参考作品」覆盖回创作作品）。 */
export async function importFromNovel(
  creativeNovelId: string,
  purpose?: 'creative' | 'reference',
): Promise<BridgeImportResult> {
  const res = await fetch("/api/reader/import-from-novel", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(purpose ? { novel_id: creativeNovelId, purpose } : { novel_id: creativeNovelId }),
  })
  if (!res.ok) {
    let detail = `同步失败: ${res.status}`
    try {
      const body = await res.json()
      if (body?.detail) detail = body.detail
      else if (body?.msg) detail = body.msg
    } catch {
      /* 保持 status 兜底文案 */
    }
    throw new Error(detail)
  }
  return res.json() as Promise<BridgeImportResult>
}