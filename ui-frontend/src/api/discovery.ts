import client from './client';

// 发现引擎前端 API（对齐后端 /api/discovery/*）
export const discoveryApi = {
  startImportScan: (novelId: string): Promise<any> =>
    client.post('/discovery/import/start', { novel_id: String(novelId) }) as Promise<any>,
  cancelImportScan: (novelId: string): Promise<any> =>
    client.post(`/discovery/import/cancel/${novelId}`) as Promise<any>,
  getImportScanStatus: (novelId: string): Promise<any> =>
    client.get(`/discovery/import/status/${novelId}`) as Promise<any>,
  incrementalDiscovery: (payload: { novel_id: number | string; chapter_id: string; chapter_title: string; html_content: string }): Promise<any> =>
    client.post('/discovery/incremental', payload) as Promise<any>,
};
