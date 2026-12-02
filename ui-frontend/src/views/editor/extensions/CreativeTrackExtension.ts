import { Extension } from '@tiptap/core';
import client from '@/api/client';

// ============================================================
// 类型定义
// ============================================================

export interface CreativeTrackOptions {
  novelId: string | (() => string);
  chapterId: string | (() => string);
  debounceMs: number;
}

// novelId/chapterId 支持惰性函数：编辑器创建瞬间 currentNovel 可能未水合，
// 发送时再求值可保证创作轨归属正确的作品上下文
const resolveId = (v: string | (() => string)): string =>
  typeof v === 'function' ? v() : v;

interface CreativeTrackStorage {
  lastSentText: string;
  timer: ReturnType<typeof setTimeout> | null;
  flushHandler: (() => void) | null;
}

// 句末标点：中英文句号、问号、感叹号
const SENTENCE_END_RE = /[。！？\?!]/;
const ACTIVE_CHUNK_LEN = 300;

// ============================================================
// TipTap Extension
// ============================================================

export const CreativeTrackExtension = Extension.create<CreativeTrackOptions, CreativeTrackStorage>({
  name: 'creativeTrack',

  addOptions() {
    return {
      novelId: '',
      chapterId: '',
      debounceMs: 2500,
    };
  },

  addStorage() {
    return {
      lastSentText: '',
      timer: null,
      flushHandler: null,
    };
  },

  onCreate() {
    this.storage.timer = null;
    // P1-1 上下文完整性：章节加载/切换走 editor.commands.setContent，
    // TipTap 默认 emitUpdate=false（不触发 update 事件/onUpdate），创作轨不会随
    // 程序化加载发送。ChapterEditor 在 setContent 后派发 creative-track:flush，
    // 这里立即按当前文档快照发送一次（幂等：同章节重复加载仍写同一记录 id）。
    this.storage.flushHandler = () => {
      const { editor } = this;
      if (!editor || !editor.isEditable) return;
      const text = editor.getText();
      if (!text.trim()) return;
      sendChunk(this, text);
    };
    window.addEventListener('creative-track:flush', this.storage.flushHandler);
  },

  onDestroy() {
    if (this.storage.timer !== null) {
      clearTimeout(this.storage.timer);
      this.storage.timer = null;
    }
    if (this.storage.flushHandler) {
      window.removeEventListener('creative-track:flush', this.storage.flushHandler);
      this.storage.flushHandler = null;
    }
  },

  onUpdate() {
    const { editor, options, storage } = this;

    if (!editor.isEditable) return;

    const text = editor.getText();

    // 内容被清空（切换作品 setContent('')）时取消在途定时发送，
    // 避免空载荷 + 残留 chapterId 产生错归属的创作轨记录
    if (!text.trim()) {
      if (storage.timer !== null) {
        clearTimeout(storage.timer);
        storage.timer = null;
      }
      return;
    }

    const activeChunk = text.slice(-ACTIVE_CHUNK_LEN);

    const endsSentence = SENTENCE_END_RE.test(activeChunk.slice(-1));

    if (endsSentence) {
      if (storage.timer !== null) {
        clearTimeout(storage.timer);
        storage.timer = null;
      }
      sendChunk(this, text);
    } else {
      if (storage.timer !== null) clearTimeout(storage.timer);
      storage.timer = setTimeout(() => {
        storage.timer = null;
        sendChunk(this, text);
      }, options.debounceMs);
    }
  },
});

// 发送当前文档尾部快照（去重：仅当尾部 300 字窗口变化时发送）
function sendChunk(ext: any, text: string) {
  const { options, storage } = ext;
  const activeChunk = text.slice(-ACTIVE_CHUNK_LEN);
  if (activeChunk === storage.lastSentText) return;
  storage.lastSentText = activeChunk;
  sendPayload(resolveId(options.novelId), resolveId(options.chapterId), activeChunk, text.length).catch(() => {});
}

// ============================================================
// 发送 payload
// ============================================================

async function sendPayload(
  novelId: string,
  chapterId: string,
  activeChunk: string,
  charCount: number,
): Promise<void> {
  await client.post('/discovery/creative-track', {
    novel_id: novelId,
    chapter_id: chapterId,
    active_chunk: activeChunk,
    char_count: charCount,
  });
}