/**
 * 漫剧工坊 store
 *
 * 只持有「生产侧」状态（项目/详情/候选源）。小说、章节、角色、世界观一律从
 * useNovelStore 读，不在此复制一份（2026-10-04 用户拍板：useDramaStore 独立但只装任务视图）。
 * 所有失败必须落到 error 字段并写到脸上，禁止静默 catch。
 */
import { create } from 'zustand';
import * as api from '../api/drama';
import { zhErr } from '../api/client';
import type {
  CreateProjectPayload,
  DramaAnalyzeResult,
  DramaBibleResult,
  DramaCandidate,
  DramaEpisodeProduction,
  DramaProject,
  DramaProjectDetail,
  NovelSourceRow,
} from '../api/drama';

interface DramaState {
  projects: DramaProject[];
  detail: DramaProjectDetail | null;
  detailId: string | null;
  novelSources: NovelSourceRow[];
  loadingList: boolean;
  loadingSources: boolean;
  loadingDetail: boolean;
  submitting: boolean;
  error: string | null;
  /** 内容自动化产物 */
  analyze: DramaAnalyzeResult | null;
  candidates: DramaCandidate[];
  bible: DramaBibleResult | null;
  episodes: DramaEpisodeProduction[];
  /** 正在跑的步骤名；null=空闲。四个步骤互斥，同时只允许一个在烧钱 */
  running: 'analyze' | 'plan' | 'choose' | 'bible' | 'script' | null;
  runningEpisodeId: string | null;
  pickedLabel: string | null;
  loadProjects: () => Promise<void>;
  loadSources: () => Promise<void>;
  submitProject: (payload: CreateProjectPayload) => Promise<string | null>;
  openProject: (projectId: string) => Promise<void>;
  hydrate: (projectId: string) => Promise<void>;
  setPickedLabel: (label: string | null) => void;
  runAnalyze: (projectId: string, sampleChapters: number) => Promise<boolean>;
  runPlanEpisodes: (projectId: string) => Promise<boolean>;
  runChoosePlan: (projectId: string, label: string) => Promise<boolean>;
  runBuildBible: (projectId: string) => Promise<boolean>;
  runWriteScript: (episodeId: string) => Promise<boolean>;
  loadEpisodes: (projectId: string) => Promise<void>;
  clearError: () => void;
}

const readErr = (exc: unknown) => (exc instanceof Error ? zhErr(exc.message) : zhErr(exc));

export const useDramaStore = create<DramaState>((set, get) => ({
  projects: [],
  detail: null,
  detailId: null,
  novelSources: [],
  loadingList: false,
  loadingSources: false,
  loadingDetail: false,
  submitting: false,
  error: null,
  analyze: null,
  candidates: [],
  bible: null,
  episodes: [],
  running: null,
  runningEpisodeId: null,
  pickedLabel: null,

  clearError: () => set({ error: null }),

  loadProjects: async () => {
    set({ loadingList: true, error: null });
    try {
      const projects = await api.listProjects();
      set({ projects, loadingList: false });
    } catch (exc) {
      set({ loadingList: false, error: `项目列表读取失败：${readErr(exc)}` });
    }
  },

  loadSources: async () => {
    set({ loadingSources: true, error: null });
    try {
      // B 源（AI 扫榜）的候选不在这里读：由 RankingPicker 走 services/rankingApi，
      // 与孵化共用同一份四级降级/新鲜度口径。这里只读 A 源。
      const novelSources = await api.listNovelSources();
      set({ novelSources, loadingSources: false });
    } catch (exc) {
      set({ loadingSources: false, error: `输入源候选读取失败：${readErr(exc)}` });
    }
  },

  submitProject: async (payload) => {
    set({ submitting: true, error: null });
    try {
      const projectId = await api.createProject(payload);
      set({ submitting: false });
      await get().loadProjects();
      return projectId;
    } catch (exc) {
      set({ submitting: false, error: `立项失败：${readErr(exc)}` });
      return null;
    }
  },

  openProject: async (projectId) => {
    set({ loadingDetail: true, error: null, detailId: projectId });
    try {
      const detail = await api.getProject(projectId);
      if (!detail) {
        set({ loadingDetail: false, detail: null, error: `项目不存在：${projectId}` });
        return;
      }
      set({ detail, loadingDetail: false });
      await Promise.all([get().loadEpisodes(projectId), get().hydrate(projectId)]);
    } catch (exc) {
      set({ loadingDetail: false, detail: null, error: `项目详情读取失败：${readErr(exc)}` });
    }
  },

  /** 已落库的图谱/候选/圣经回读：重开页面不该看起来像什么都没做过 */
  hydrate: async (projectId) => {
    try {
      const [storyGraph, plans, latestBible] = await Promise.all([
        api.getStoryGraph(projectId),
        api.getEpisodePlans(projectId),
        api.getBible(projectId),
      ]);
      set({
        analyze: storyGraph,
        candidates: plans,
        bible: latestBible,
        pickedLabel: plans.find((p) => p.chosen)?.candidate_label ?? null,
      });
    } catch (exc) {
      set({ error: `已落库产物回读失败：${readErr(exc)}` });
    }
  },

  setPickedLabel: (label) => set({ pickedLabel: label }),

  loadEpisodes: async (projectId) => {
    try {
      set({ episodes: await api.listProjectEpisodes(projectId) });
    } catch (exc) {
      set({ error: `分集清单读取失败：${readErr(exc)}` });
    }
  },

  runAnalyze: async (projectId, sampleChapters) => {
    if (get().running) return false;
    set({ running: 'analyze', error: null });
    try {
      const analyze = await api.runAnalyze(projectId, { sample_chapters: sampleChapters });
      set({ analyze, running: null });
      await get().openProject(projectId);
      return true;
    } catch (exc) {
      set({ running: null, error: `原著解析失败：${readErr(exc)}` });
      return false;
    }
  },

  runPlanEpisodes: async (projectId) => {
    if (get().running) return false;
    set({ running: 'plan', error: null });
    try {
      const candidates = await api.runPlanEpisodes(projectId);
      set({ candidates, running: null });
      return true;
    } catch (exc) {
      set({ running: null, error: `分集候选失败：${readErr(exc)}` });
      return false;
    }
  },

  runChoosePlan: async (projectId, label) => {
    if (get().running) return false;
    set({ running: 'choose', error: null });
    try {
      await api.runChoosePlan(projectId, label);
      set({ running: null });
      await get().loadEpisodes(projectId);
      // created=0 不一定是失败：集已按该方案存在时后端就是不再新建。以有没有抛错为准。
      return true;
    } catch (exc) {
      set({ running: null, error: `选定方案失败：${readErr(exc)}` });
      return false;
    }
  },

  runBuildBible: async (projectId) => {
    if (get().running) return false;
    set({ running: 'bible', error: null });
    try {
      const bible = await api.runBuildBible(projectId);
      set({ bible, running: null });
      return true;
    } catch (exc) {
      set({ running: null, error: `改编圣经失败：${readErr(exc)}` });
      return false;
    }
  },

  runWriteScript: async (episodeId) => {
    if (get().running) return false;
    const projectId = get().detailId;
    set({ running: 'script', runningEpisodeId: episodeId, error: null });
    try {
      await api.runWriteScript(episodeId);
      set({ running: null, runningEpisodeId: null });
      if (projectId) await get().loadEpisodes(projectId);
      return true;
    } catch (exc) {
      set({ running: null, runningEpisodeId: null, error: `单集剧本失败：${readErr(exc)}` });
      return false;
    }
  },
}));
