// ui-frontend/src/api/v13.ts
// V13.0 时空图谱与圆桌干预 API 客户端

import client from './client';

// ==================== V13.1 时空图谱 ====================

export interface Timeline {
  id: number;
  name: string;
  branch_type: string;
  parent_timeline_id: number | null;
  description: string;
  is_active: boolean;
  created_at: string;
}

export interface STNode {
  id: number;
  timeline_id: number;
  chapter_id: number | null;
  event_title: string;
  event_description: string;
  time_label: string;
  spatial_location: string;
  character_ids: number[];
  event_metadata: Record<string, any>;
}

export interface STConflict {
  id: number;
  conflict_type: string;
  node_a_id: number;
  node_b_id: number;
  description: string;
  severity: string;
  resolved: boolean;
}

export interface STGraphData {
  timelines: Timeline[];
  nodes: STNode[];
  conflicts: STConflict[];
  edges: { source: number; target: number; type: string; timeline_id: number }[];
}

export const spatiotemporalApi = {
  createTimeline: (data: {
    novel_id: number;
    name: string;
    branch_type?: string;
    parent_timeline_id?: number | null;
    description?: string;
  }) => client.post('/v13/spatiotemporal/timelines', data),

  listTimelines: (novelId: number) =>
    client.get(`/v13/spatiotemporal/timelines/${novelId}`),

  addNode: (data: {
    novel_id: number;
    timeline_id: number;
    chapter_id?: number | null;
    event_title: string;
    event_description?: string;
    time_label?: string;
    spatial_location?: string;
    character_ids?: number[];
    event_metadata?: Record<string, any>;
  }) => client.post('/v13/spatiotemporal/nodes', data),

  getGraph: (novelId: number) =>
    client.get(`/v13/spatiotemporal/graph/${novelId}`),

  detectConflicts: (novelId: number) =>
    client.post(`/v13/spatiotemporal/detect-conflicts/${novelId}`),

  resolveConflict: (conflictId: number, resolution: string) =>
    client.post(`/v13/spatiotemporal/resolve-conflict/${conflictId}`, { resolution }),

  autoDetect: (novelId: number, chapterText: string) =>
    client.post(`/v13/spatiotemporal/auto-detect/${novelId}`, { chapter_text: chapterText }),
};

// ==================== V13.2 圆桌干预 ====================

export interface AgentStatus {
  status: 'active' | 'silenced' | 'expelled';
  silenced_until_round: number | null;
  role: string;
  color: string;
  can_silence: boolean;
}

export interface Intervention {
  id: number;
  type: string;
  target_agent: string | null;
  content: string;
  created_at: string;
}

export interface DebateMessage {
  id: number;
  agent_name: string;
  avatar_color: string;
  content: string;
  round_number: number;
  created_at: string;
  agent_status: string;
}

export interface DebateStatus {
  success: boolean;
  debate: {
    id: number;
    novel_id: number;
    topic: string;
    status: string;
    created_at: string;
  };
  agents: Record<string, AgentStatus>;
  interventions: Intervention[];
  messages: DebateMessage[];
}

export const roundtableApi = {
  intervene: (data: {
    debate_id: number;
    intervention_type: string;
    target_agent?: string | null;
    content?: string;
  }) => client.post('/v13/roundtable/intervene', data),

  getStatus: (debateId: number) =>
    client.get(`/v13/roundtable/status/${debateId}`),
};
