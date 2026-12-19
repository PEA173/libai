/**
 * 全局右键菜单动作适配器。
 * 可由当前应用完成的操作直接调用现有 Store/API；创作类动作转交现有全局 AI 助手。
 * 不再向无人订阅的 app:context-action 事件发送后静默失败。
 */
import { createElement } from 'react';
import { Input, Modal, message as antdMessage } from 'antd';
import { useLocation, useNavigate } from 'react-router-dom';
import { scrollPageToTop } from '@/lib/scroll';
import { useNovelStore } from '@/stores/useNovelStore';

export const CTX_ACTION_EVENT = 'app:context-action';

export interface ContextActionDetail {
  action: string;
  payload: string;
}

/** 通过当前全局 AI 助手已使用的预填事件交接，不新建第二条 AI 调用链。 */
function prefillAssistant(text: string) {
  window.dispatchEvent(new CustomEvent('ai-assistant-prefill', { detail: { text } }));
}

/** 已完整构造的提示词直接预填；不要把它再次包装成“选中文本”。 */
export function prefillAssistantPrompt(prompt: string) {
  prefillAssistant(prompt);
}

/** 创作类动作统一交给全局助手；输出或修改正文前仍由用户确认。 */
const AI_ACTION_PROMPTS: Record<string, (payload: string) => string> = {
  'de-ai': (text) => text
    ? `请对以下选中文本进行深度【去除AI味】改写与净化：
1. 严禁章末刻意升华或虚浮哲理感慨；
2. 消除诡异机械排比，改用自然错落长短句；
3. 剔除多余比喻（宛如/仿佛等）与论文式说明腔（显而易见/客观而言）；
4. 严格限制破折号（——）；
5. 消除「不是...而是...」等辩证转折变体；
6. 剔除虚浮内心戏与公式化声音/气味感官堆砌；
7. 严禁水文车轱辘话，每句话必须提供新信息或新动作；
8. 保持原人物性格与剧情事实不变，直接输出去除AI味后的纯净小说正文。

${text}`
    : '请先在编辑器中选中需要去除AI味的正文，再重新使用右键菜单。',
  polish: (text) => text
    ? `请润色以下选中文本，保留原意、人物设定和情节事实，并说明关键调整。\n\n${text}`
    : '请先在编辑器中选中需要润色的正文，再重新使用右键菜单。',
  continue: (text) => text
    ? `请沿着以下正文自然续写，保持人称、时态、人物性格和叙事风格，不擅自改写已发生事实。\n\n${text}`
    : '请结合当前编辑器中的正文续写下一段，先给出草稿供我确认。',
  translate: (text) => text
    ? `请将以下选中文本准确翻译为中文，保留专有名词、语气和段落结构。\n\n${text}`
    : '请先选中需要翻译的文本，再重新使用右键菜单。',
  'ask-ai': (text) => text
    ? `请结合以下选中文本解释其含义、指出关键问题并给出可执行建议。\n\n${text}`
    : '我想就当前页面内容向你提问，请先查看当前可用上下文并告诉我可以如何协助。',
  'create-character': (text) => text
    ? `请从以下选中文本提炼候选角色资料（姓名、身份、目标、动机、性格、与情节的关系），仅生成待确认草案，不要直接写入作品。\n\n${text}`
    : '请根据当前作品的已知设定生成一份待确认的角色资料草案，不要直接写入作品。',
  'create-foreshadow': (text) => text
    ? `请从以下选中文本提炼可追踪的伏笔候选（埋设点、读者可见线索、预期回收方向、风险），只生成待确认草案。\n\n${text}`
    : '请结合当前章节内容提出可追踪的伏笔候选，并生成待确认草案。',
  'analyze-image': (url) => url
    ? `请分析这张图片，只依据图像可见证据描述主体、构图、文字和可能用途，并明确不确定之处。图片地址：${url}`
    : '请先右键一张图片，再选择 AI 分析。',
  'set-cover': (url) => url
    ? `我希望把这张图片作为当前作品封面。请检查当前作品上下文，并告知在封面工作室中完成设置的必要步骤；不要声称已经保存。图片地址：${url}`
    : '请先右键一张图片，再选择设为封面。',
};

/** 编辑器专属修改经由编辑器自己的保存/撤销/重排流程处理。 */
const EDITOR_OWNED_ACTIONS = new Set(['rename-chapter', 'delete-chapter', 'duplicate-chapter']);

/** 创作动作走全局助手；编辑器修改交给页面现有处理器；无人接管时明确提示。 */
export function dispatchContextAction(action: string, payload: string) {
  const makePrompt = AI_ACTION_PROMPTS[action];
  if (makePrompt) {
    prefillAssistant(makePrompt(payload));
    return;
  }
  if (EDITOR_OWNED_ACTIONS.has(action)) {
    const event = new CustomEvent<ContextActionDetail>(CTX_ACTION_EVENT, {
      detail: { action, payload },
      cancelable: true,
    });
    // 处理器调用 preventDefault() 表示编辑器已接管；
    // 若当前不在编辑器页面（无人接管），则直接通过 useNovelStore 执行真实章节操作。
    if (window.dispatchEvent(event)) {
      const store = useNovelStore.getState();
      const chapter = store.chapters.find((c) => String(c.id) === String(payload));
      if (!chapter) {
        antdMessage.info('请先在作品编辑器中打开该章节；本次操作未执行。');
        return;
      }
      if (action === 'rename-chapter') {
        let nextTitle = chapter.title;
        Modal.confirm({
          title: '重命名章节',
          content: createElement(Input, {
            autoFocus: true,
            defaultValue: chapter.title,
            'aria-label': '新章节名称',
            onChange: (ev: { target: { value: string } }) => { nextTitle = ev.target.value; },
          }),
          okText: '保存',
          cancelText: '取消',
          onOk: async () => {
            const title = nextTitle.trim();
            if (!title) {
              antdMessage.warning('章节名不能为空');
              throw new Error('empty chapter title');
            }
            const ok = await useNovelStore.getState().updateChapter(String(chapter.id), { title });
            if (!ok) throw new Error('rename chapter failed');
            antdMessage.success('章节已重命名');
          },
        });
      } else if (action === 'delete-chapter') {
        Modal.confirm({
          title: `删除章节「${chapter.title}」？`,
          content: '删除后该章节正文将被移除，此操作不可恢复。',
          okText: '确认删除',
          cancelText: '取消',
          okType: 'danger',
          onOk: async () => {
            const ok = await useNovelStore.getState().deleteChapter(String(chapter.id));
            if (!ok) throw new Error('delete chapter failed');
            antdMessage.success('章节已删除');
          },
        });
      } else if (action === 'duplicate-chapter') {
        void (async () => {
          const siblings = useNovelStore.getState().chapters.filter(
            (item) => String(item.novelId) === String(chapter.novelId),
          );
          const created = await useNovelStore.getState().addChapter({
            novelId: chapter.novelId,
            volumeId: chapter.volumeId || 'vol-1',
            title: `${chapter.title || '未命名章节'}（副本）`,
            content: chapter.content || '',
            wordCount: chapter.wordCount || 0,
            status: 'draft',
            order: siblings.reduce((max, item) => Math.max(max, item.order || 0), 0) + 1,
          });
          if (created) antdMessage.success(`已复制章节「${chapter.title}」`);
          else antdMessage.error('复制章节失败');
        })().catch((err) => {
          console.error('[ContextMenu] 复制章节失败:', err);
          antdMessage.error('复制章节失败');
        });
      }
    }
    return;
  }
  antdMessage.info('该操作在当前视图不可用');
}

function copyText(text: string) {
  if (!text) {
    antdMessage.info('请先选中要复制的文本，再使用右键菜单。');
    return;
  }
  const done = () => antdMessage.success('已复制');
  if (navigator.clipboard?.writeText) {
    navigator.clipboard.writeText(text).then(done).catch(() => fallbackCopy(text, done));
  } else {
    fallbackCopy(text, done);
  }
}

function fallbackCopy(text: string, done: () => void) {
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  ta.select();
  const copied = document.execCommand('copy');
  document.body.removeChild(ta);
  if (copied) done();
  else antdMessage.error('复制失败，请使用 Ctrl+C。');
}

function saveImage(url: string) {
  if (!url) {
    antdMessage.info('没有取得图片地址，无法下载。');
    return;
  }
  const filename = url.split('/').pop()?.split('?')[0] || 'image.png';
  void (async () => {
    try {
      const resp = await fetch(url);
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const blob = await resp.blob();
      const objUrl = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = objUrl;
      a.download = filename;
      a.click();
      setTimeout(() => URL.revokeObjectURL(objUrl), 5000);
      antdMessage.success('已开始保存图片。');
    } catch {
      // 跨域受限时改用新窗口打开，避免当前应用窗口被导航离开
      window.open(url, '_blank', 'noopener,noreferrer');
      antdMessage.info('跨域图片已在新标签页打开，可在图片上右键另存为。');
    }
  })();
}

function renameItem(id: string, type: 'chapter' | 'novel') {
  if (type === 'chapter') {
    dispatchContextAction('rename-chapter', id);
    return;
  }
  void (async () => {
    const store = useNovelStore.getState();
    if (type === 'novel' && !store.novels.some((novel) => novel.id === id)) {
      await store.loadNovels();
    }
    const target = useNovelStore.getState().novels.find((novel) => novel.id === id);
    if (!target) {
      antdMessage.warning('没有找到要重命名的作品，请刷新后重试。');
      return;
    }

    let nextTitle = target.title;
    Modal.confirm({
      title: type === 'novel' ? '重命名作品' : '重命名章节',
      content: createElement(Input, {
        autoFocus: true,
        defaultValue: target.title,
        'aria-label': '新名称',
        onChange: (event: { target: { value: string } }) => { nextTitle = event.target.value; },
      }),
      okText: '保存',
      cancelText: '取消',
      onOk: async () => {
        const title = nextTitle.trim();
        if (!title) {
          antdMessage.warning('名称不能为空。');
          throw new Error('empty name');
        }
        const success = await useNovelStore.getState().updateNovel(id, { title });
        if (!success) throw new Error('rename failed');
        antdMessage.success('作品已重命名');
      },
    });
  })().catch((error) => {
    console.error('[ContextMenu] 重命名失败:', error);
    antdMessage.error('无法打开重命名操作，请稍后重试。');
  });
}

function deleteItem(id: string, type: 'chapter' | 'novel', afterDelete?: () => void) {
  if (type === 'chapter') {
    dispatchContextAction('delete-chapter', id);
    return;
  }
  void (async () => {
    const store = useNovelStore.getState();
    if (type === 'novel' && !store.novels.some((novel) => novel.id === id)) {
      await store.loadNovels();
    }
    const target = useNovelStore.getState().novels.find((novel) => novel.id === id);
    if (!target) {
      antdMessage.warning('没有找到要删除的作品，请刷新后重试。');
      return;
    }

    Modal.confirm({
      title: `删除「${target.title}」？`,
      content: type === 'novel'
        ? '删除作品会同时删除它的章节内容，此操作不可恢复。'
        : '删除该章节后将从作品中移除其正文，此操作不可恢复。',
      okText: '确认删除',
      cancelText: '保留',
      okType: 'danger',
      onOk: async () => {
        const success = await useNovelStore.getState().deleteNovel(id);
        if (!success) throw new Error('delete failed');
        antdMessage.success('作品已删除');
        afterDelete?.();
      },
    });
  })().catch((error) => {
    console.error('[ContextMenu] 删除操作失败:', error);
    antdMessage.error('无法打开删除操作，请稍后重试。');
  });
}

/** 复制章节正文与元数据，但保留新 ID、新时间，并追加在同作品末尾。 */
function duplicateChapter(id: string) {
  dispatchContextAction('duplicate-chapter', id);
}

/** 复制作品时完整复制章节正文；若中途失败，尝试清理刚创建的副本。 */
function duplicateNovel(id: string) {
  void (async () => {
    const store = useNovelStore.getState();
    let source = store.novels.find((novel) => novel.id === id);
    if (!source) {
      await store.loadNovels();
      source = useNovelStore.getState().novels.find((novel) => novel.id === id);
    }
    if (!source) {
      antdMessage.warning('没有找到要复制的作品，请刷新书架后重试。');
      return;
    }

    await useNovelStore.getState().loadChapters(id);
    const sourceChapters = useNovelStore.getState().chapters
      .filter((chapter) => chapter.novelId === id)
      .sort((a, b) => a.order - b.order);
    const copy = await useNovelStore.getState().addNovel({
      title: `${source.title}（副本）`,
      author: source.author,
      genre: [...source.genre],
      tags: [...source.tags],
      status: 'draft',
      wordCount: 0,
      chapterCount: 0,
      description: source.description,
      cover: source.cover,
    });
    if (!copy) throw new Error('novel create failed');

    try {
      // addNovel 会创建默认第一章；用原作第一章替换它，后续章节再顺序复制。
      await useNovelStore.getState().loadChapters(copy.id);
      let copyChapters = useNovelStore.getState().chapters
        .filter((chapter) => chapter.novelId === copy.id)
        .sort((a, b) => a.order - b.order);

      if (sourceChapters.length > 0) {
        const firstSource = sourceChapters[0];
        const firstCopy = copyChapters[0];
        if (!firstCopy) throw new Error('new novel has no initial chapter');
        const replaced = await useNovelStore.getState().updateChapter(firstCopy.id, {
          title: firstSource.title,
          content: firstSource.content,
          status: firstSource.status,
          order: firstSource.order,
          volumeId: firstSource.volumeId,
        });
        if (!replaced) throw new Error('copy first chapter failed');

        for (const chapter of sourceChapters.slice(1)) {
          const created = await useNovelStore.getState().addChapter({
            novelId: copy.id,
            volumeId: chapter.volumeId,
            title: chapter.title,
            content: chapter.content,
            wordCount: chapter.wordCount,
            status: chapter.status,
            order: chapter.order,
          });
          if (!created) throw new Error(`copy chapter failed: ${chapter.id}`);
        }
        // Refresh so the final bookshelf count and chapter list use backend-confirmed state.
        await useNovelStore.getState().loadChapters(copy.id);
        copyChapters = useNovelStore.getState().chapters.filter((chapter) => chapter.novelId === copy.id);
        antdMessage.success(`已复制作品「${source.title}」及其 ${sourceChapters.length} 章正文`);
      } else {
        antdMessage.success(`已创建作品副本「${copy.title}」`);
      }
    } catch (error) {
      // Never leave a silently partial copy behind without telling the user.
      const removed = await useNovelStore.getState().deleteNovel(copy.id);
      if (!removed) {
        antdMessage.error(`复制中断；未能自动清理不完整副本「${copy.title}」，请在书架检查。`);
      }
      throw error;
    }
  })().catch((error) => {
    console.error('[ContextMenu] 复制作品失败:', error);
    antdMessage.error('复制作品失败，原作品未被修改。');
  });
}

/** 组装 GlobalContextMenu 的 actions。 */
export function useContextMenuActions() {
  const navigate = useNavigate();
  const location = useLocation();
  // 编辑器的 /chapters/:novelId 路由用作品 ID 定位目录数据。
  const routeMatch = location.pathname.match(/^\/chapters\/([^/]+)/);
  const routeNovelId = routeMatch?.[1] ? decodeURIComponent(routeMatch[1]) : undefined;

  return {
    onCopy: (text: string) => copyText(text),
    onCopyLink: (url: string) => copyText(url),
    onCopyControlLabel: (label: string) => copyText(label),
    onActivateControl: (element: HTMLElement) => {
      if (!element.isConnected) {
        antdMessage.info('这个控件已不在当前页面，请重新打开右键菜单。');
        return;
      }
      if (element.matches(':disabled, [aria-disabled="true"]')) {
        antdMessage.info('此控件当前不可用。');
        return;
      }
      // 不复制业务逻辑到菜单：复用控件原本的交互链（兼容监听 mousedown 的 Select/combobox 等复合控件）
      try {
        element.focus?.({ preventScroll: true });
      } catch (err) {
        console.warn('[ContextMenu] 控件聚焦跳过:', err);
      }
      if (element.matches('[role="combobox"], .ant-select, .ant-select-selector')) {
        element.dispatchEvent(new MouseEvent('mousedown', { bubbles: true, cancelable: true, button: 0 }));
        element.dispatchEvent(new MouseEvent('mouseup', { bubbles: true, cancelable: true, button: 0 }));
      }
      element.click();
    },

    onOpenLink: (url: string) => {
      if (!url) {
        antdMessage.info('没有取得链接地址。');
        return;
      }
      window.open(url, '_blank', 'noopener,noreferrer');
    },
    onSaveImage: (url: string) => saveImage(url),
    onRefresh: () => window.location.reload(),
    onBackToTop: () => scrollPageToTop(),
    onCut: (text: string) => {
      if (text) copyText(text);
      try {
        document.execCommand('cut');
      } catch {
        document.execCommand('delete');
      }
    },
    onPaste: () => {
      void (async () => {
        try {
          if (!navigator.clipboard?.readText) throw new Error('clipboard-read-unavailable');
          const txt = await navigator.clipboard.readText();
          if (txt) {
            document.execCommand('insertText', false, txt);
          }
        } catch {
          antdMessage.warning('剪贴板读取受限，请直接使用 Ctrl+V 粘贴。');
        }
      })();
    },
    onDeleteSelection: () => {
      try {
        document.execCommand('delete');
      } catch {
        antdMessage.info('请直接按 Delete / Backspace 删除选中内容。');
      }
    },

    onDeAI: (text: string) => dispatchContextAction('de-ai', text),
    onPolish: (text: string) => dispatchContextAction('polish', text),
    onContinue: (text: string) => dispatchContextAction('continue', text),
    onTranslate: (text: string) => dispatchContextAction('translate', text),
    onAskAI: (text: string) => dispatchContextAction('ask-ai', text),
    onAskAIPrompt: (prompt: string) => prefillAssistant(prompt),
    onCreateCharacter: (text: string) => dispatchContextAction('create-character', text),
    onCreateForeshadow: (text: string) => dispatchContextAction('create-foreshadow', text),
    onAnalyzeImage: (url: string) => dispatchContextAction('analyze-image', url),
    // There is no durable direct cover-url setter in the current Novel API. Hand off to the
    // existing cover workflow and do not claim that a simple URL assignment was saved.
    onSetCover: (url: string) => {
      if (!url) {
        antdMessage.info('没有取得图片地址，无法设置封面。');
        return;
      }
      const novelId = routeNovelId ||
        location.pathname.match(/^\/books\/([^/]+)/)?.[1] ||
        useNovelStore.getState().currentNovel?.id;
      const coverPath = novelId
        ? `/cover?novelId=${encodeURIComponent(novelId)}`
        : '/cover';
      navigate(coverPath, { state: { initialCoverImageUrl: url } });
      antdMessage.info('已打开封面工作室；请在工作室内确认并保存封面。');
    },
    onPageSettings: () => navigate('/settings'),

    onOpenItem: (id: string, type: 'chapter' | 'novel') => {
      if (!id) {
        antdMessage.warning('没有识别到作品或章节编号。');
        return;
      }
      if (type === 'novel') {
        // 与书架卡片左键同落点：直达编辑器（detail 旧路由只是重定向，多一跳）。
        navigate(`/chapters/${encodeURIComponent(id)}`);
        return;
      }
      const chapter = useNovelStore.getState().chapters.find((item) => item.id === id);
      const novelId = chapter?.novelId || routeNovelId;
      if (!novelId) {
        antdMessage.warning('无法确认该章节所属作品，请先从作品目录打开章节。');
        return;
      }
      navigate(`/chapters/${encodeURIComponent(novelId)}?chapter=${encodeURIComponent(id)}`);
    },
    onEditItem: (id: string, type: 'chapter' | 'novel') => {
      if (!id) {
        antdMessage.warning('没有识别到作品或章节编号。');
        return;
      }
      if (type === 'novel') {
        navigate(`/books/${encodeURIComponent(id)}/settings`);
        return;
      }
      const chapter = useNovelStore.getState().chapters.find((item) => item.id === id);
      const novelId = chapter?.novelId || routeNovelId;
      if (!novelId) {
        antdMessage.warning('无法确认该章节所属作品，请先从作品目录打开章节。');
        return;
      }
      navigate(`/chapters/${encodeURIComponent(novelId)}?chapter=${encodeURIComponent(id)}`);
    },
    onRenameItem: (id: string, type: 'chapter' | 'novel') => renameItem(id, type),
    onDeleteItem: (id: string, type: 'chapter' | 'novel') =>
      deleteItem(id, type, () => {
        if (
          type === 'novel' &&
          (routeNovelId === id || location.pathname.startsWith(`/books/${encodeURIComponent(id)}/`))
        ) {
          navigate('/');
        }
      }),
    onDuplicateItem: (id: string, type: 'chapter' | 'novel') =>
      type === 'novel' ? duplicateNovel(id) : duplicateChapter(id),

  };
}
