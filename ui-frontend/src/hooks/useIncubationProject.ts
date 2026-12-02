/**
 * useIncubationProject - 按 ID 读取孵化项目（store 未加载时先加载）
 */
import { useEffect, useState } from 'react';
import { useIncubationStore } from '@/stores/useIncubationStore';
import type { IncubationProject } from '@/types/incubation';

export function useIncubationProject(projectId?: string): {
  project: IncubationProject | null;
  loading: boolean;
} {
  const projects = useIncubationStore((s) => s.projects);
  const isLoaded = useIncubationStore((s) => s.isLoaded);
  const loadProjects = useIncubationStore((s) => s.loadProjects);
  const [loading, setLoading] = useState(!isLoaded);

  useEffect(() => {
    if (!isLoaded) {
      loadProjects().finally(() => setLoading(false));
    } else {
      setLoading(false);
    }
  }, [isLoaded, loadProjects]);

  const project = projectId ? projects.find((p) => p.project_id === projectId) ?? null : null;
  return { project, loading };
}