import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { novelApi } from '../api';
import { useNovelStore } from '../stores';
import { message } from 'antd';

export function useNovels(params?: { status?: string }) {
  const { setNovels, setLoading } = useNovelStore();
  
  return useQuery({
    queryKey: ['novels', params],
    queryFn: async () => {
      setLoading(true);
      const result = await novelApi.list(params);
      setNovels(result.items);
      setLoading(false);
      return result;
    },
  });
}

export function useNovel(id: string) {
  const { setCurrentNovel } = useNovelStore();
  
  return useQuery({
    queryKey: ['novel', id],
    queryFn: async () => {
      const result = await novelApi.get(id);
      setCurrentNovel(result.data);
      return result.data;
    },
    enabled: !!id,
  });
}

export function useCreateNovel() {
  const queryClient = useQueryClient();
  const { addNovel } = useNovelStore();
  
  return useMutation({
    mutationFn: (data: Parameters<typeof novelApi.create>[0]) => novelApi.create(data),
    onSuccess: (result) => {
      addNovel(result.data);
      queryClient.invalidateQueries({ queryKey: ['novels'] });
      message.success('作品创建成功');
    },
  });
}

export function useUpdateNovel() {
  const queryClient = useQueryClient();
  const { updateNovel } = useNovelStore();
  
  return useMutation({
    mutationFn: ({ id, data }: { id: string; data: Parameters<typeof novelApi.update>[1] }) =>
      novelApi.update(id, data),
    onSuccess: (result, { id }) => {
      updateNovel(id, result.data);
      queryClient.invalidateQueries({ queryKey: ['novels'] });
      queryClient.invalidateQueries({ queryKey: ['novel', id] });
      message.success('作品更新成功');
    },
  });
}

export function useDeleteNovel() {
  const queryClient = useQueryClient();
  const { deleteNovel } = useNovelStore();
  
  return useMutation({
    mutationFn: (id: string) => novelApi.delete(id),
    onSuccess: (_, id) => {
      deleteNovel(id);
      queryClient.invalidateQueries({ queryKey: ['novels'] });
      message.success('作品删除成功');
    },
  });
}

export function useChapters(novelId: string) {
  const { setChapters } = useNovelStore();
  
  return useQuery({
    queryKey: ['chapters', novelId],
    queryFn: async () => {
      const result = await novelApi.listChapters(novelId);
      setChapters(result);
      return result;
    },
    enabled: !!novelId,
  });
}
