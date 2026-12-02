// ui-frontend/src/api/proseforgeApi.ts
import client, { aiClient } from './client';

// ========== Guard API ==========
export interface GuardCheckResult {
  status: string;
  mode: string;
  score: number;
  guards_run: number;
  results: Array<{
    guard: string;
    status: string;
    score: number;
    max_score: number;
    findings: Array<{
      level: string;
      message: string;
      evidence: string;
      suggestion: string;
      source: string;
    }>;
    metrics: Record<string, any>;
    summary: string;
  }>;
  findings: Array<{
    level: string;
    message: string;
    evidence: string;
    suggestion: string;
    source: string;
  }>;
  findings_count: { error: number; warning: number; info: number };
  summary: string;
}

export const guardApi = {
  list: () => client.get('/guard/list'),
  modes: () => client.get('/guard/modes'),
  check: (text: string, chapterNo: number, mode: string = 'standard', guardNames?: string[]) =>
    client.post('/guard/check', { text, chapter_no: chapterNo, mode, guard_names: guardNames }),
  runLevel: (text: string, chapterNo: number, level: number) =>
    client.post('/guard/run-level', { text, chapter_no: chapterNo, level }),
};

// ========== Revision API ==========
export interface RevisionFinding {
  source: string;
  code: string;
  severity: string;
  message: string;
  evidence: string;
  suggestion: string;
  location?: { paragraph_idx?: number; sentence_idx?: number; char_start?: number; char_end?: number };
}

export interface RevisionAction {
  op: string;
  location: { paragraph_idx?: number; sentence_idx?: number; char_start?: number; char_end?: number };
  args: Record<string, any>;
  source_findings: string[];
  reason: string;
}

export interface RevisionResult {
  original_length: number;
  revised_length: number;
  revised_text: string;
  log: Array<{ action: any; status: string; before?: string; after?: string }>;
  changes_count: number;
}

export const revisionApi = {
  adapt: (agentOutput: Record<string, any>, text: string) =>
    aiClient.post('/creative/revision/adapt', { agent_output: agentOutput, text }),
  plan: (text: string, findings: RevisionFinding[]) =>
    aiClient.post('/creative/revision/plan', { text, findings }),
  execute: (text: string, actions: RevisionAction[]) =>
    aiClient.post('/creative/revision/execute', { text, actions }),
  fullRun: (text: string, agentOutput?: Record<string, any>, findings?: RevisionFinding[]) =>
    aiClient.post('/creative/revision/full-run', { text, agent_output: agentOutput, findings }),
};

// ========== Arc Check API ==========
export interface ArcFinding {
  type: string;
  severity: string;
  message: string;
  chapter_from?: number;
  chapter_to?: number;
  details?: Record<string, any>;
}

export interface ArcCheckResult {
  status: string;
  total_findings: number;
  critical: ArcFinding[];
  warnings: ArcFinding[];
  infos: ArcFinding[];
  findings: ArcFinding[];
}

export const arcApi = {
  check: (novelId: number | string, minChapter?: number, maxChapter?: number, checkTypes?: string[]) =>
    aiClient.post('/creative/story/arc-check', { novel_id: novelId, min_chapter: minChapter, max_chapter: maxChapter, check_types: checkTypes }),
  physical: (novelId: number | string, minChapter?: number, maxChapter?: number) =>
    aiClient.post('/creative/story/arc-check/physical', { novel_id: novelId, min_chapter: minChapter, max_chapter: maxChapter }),
  emotional: (novelId: number | string, minChapter?: number, maxChapter?: number) =>
    aiClient.post('/creative/story/arc-check/emotional', { novel_id: novelId, min_chapter: minChapter, max_chapter: maxChapter }),
  items: (novelId: number | string, minChapter?: number, maxChapter?: number) =>
    aiClient.post('/creative/story/arc-check/items', { novel_id: novelId, min_chapter: minChapter, max_chapter: maxChapter }),
  promises: (novelId: number | string, minChapter?: number, maxChapter?: number) =>
    aiClient.post('/creative/story/arc-check/promises', { novel_id: novelId, min_chapter: minChapter, max_chapter: maxChapter }),
  threads: (novelId: number | string, minChapter?: number, maxChapter?: number) =>
    aiClient.post('/creative/story/arc-check/threads', { novel_id: novelId, min_chapter: minChapter, max_chapter: maxChapter }),
};

// ========== Story Health API ==========
export interface StoryHealthResult {
  status: string;
  contract_count: number;
  commit_count: number;
  warnings: string[];
  failures: string[];
  issues: Array<{ type?: string; message?: string; [key: string]: any }>;
  empty_hints: string[];
}

export const storyHealthApi = {
  get: (novelId: number | string) =>
    client.get<any, { code: number; message: string; data: StoryHealthResult }>(`/creative/story/health/${novelId}`),
};

// ========== Voice Pack API ==========
export interface VoicePack {
  pack_id: string;
  name: string;
  role_type: string;
  description?: string;
  tone?: Record<string, any>;
  sentence_style?: Record<string, any>;
  vocabulary?: Record<string, any>;
  dialogue_rules?: Record<string, any>;
  narration_levels?: Record<string, any>;
  meme_policy?: Record<string, any>;
  samples?: Record<string, any>;
  _source_file?: string;
  _bundle_id?: string;
}

export const voiceApi = {
  list: () => client.get('/creative/voice/list'),
  get: (packId: string) => client.get(`/creative/voice/packs/${packId}`),
  validate: (pack: Record<string, any>) =>
    client.post('/creative/voice/validate', { pack }),
  validateAll: () => client.post('/creative/voice/validate-all'),
};

// ========== Outline API ==========
export interface OutlineVersion {
  id: string;
  title: string;
  content: string;
  genre?: string;
  style?: string;
  tags?: string[];
  type: string;
  version_count?: number;
  created_at?: string;
}

export const outlineApi = {
  add: (novelId: number | string, content: string, title?: string, genre?: string, style?: string, tags?: string[]) =>
    client.post('/creative/outline-versions/add', { novel_id: novelId, content, title, genre, style, tags }),
  list: (novelId: number | string) => client.get(`/creative/outline-versions/list/${novelId}`),
  current: (novelId: number | string) => client.get(`/creative/outline-versions/current/${novelId}`),
  switch: (novelId: number | string, outlineId: string) =>
    client.post('/creative/outline-versions/switch', { novel_id: novelId, outline_id: outlineId }),
  diff: (novelId: number | string, id1: string, id2: string) =>
    client.post('/creative/outline-versions/diff', { novel_id: novelId, outline_id_1: id1, outline_id_2: id2 }),
  rollback: (novelId: number | string, outlineId: string) =>
    client.post('/creative/outline-versions/rollback', { novel_id: novelId, outline_id: outlineId }),
  similarity: (title1: string, content1: string, genre1: string, style1: string, title2: string, content2: string, genre2: string, style2: string) =>
    client.post('/creative/outline-versions/similarity', { title1, content1, genre1, style1, title2, content2, genre2, style2 }),
};
