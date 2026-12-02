/**
 * 书库导出/导入 API 客户端
 * 提供 .lybook 格式的导出和导入功能
 */

import client from './client';

export interface ExportBookRequest {
  novel_id: string;
}

export interface ExportBookResponse {
  code: number;
  message: string;
  data: {
    novel_id: string;
    file_path: string;
    filename: string;
  };
}

export interface ImportBookResponse {
  code: number;
  message: string;
  data: {
    novel_id: string;
    title: string;
    chapter_count: number;
    total_words: number;
  };
}

/**
 * 导出小说为 .lybook 格式
 */
export async function exportBook(novelId: string): Promise<ExportBookResponse> {
  const response = await client.post('/book/export', { novel_id: novelId });
  return response as unknown as ExportBookResponse;
}

/**
 * 导入 .lybook 文件
 */
export async function importBook(file: File): Promise<ImportBookResponse> {
  const formData = new FormData();
  formData.append('file', file);
  const response = await client.post('/book/import', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  });
  return response as unknown as ImportBookResponse;
}

/**
 * 下载导出的 .lybook 文件
 */
export function downloadLybook(filename: string, blob: Blob): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}
