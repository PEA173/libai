import { describe, it, expect, vi, beforeEach } from 'vitest';
import { mcpApi } from '../mcp';
import client from '../client';

vi.mock('../client', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
    delete: vi.fn(),
  },
}));

describe('mcpApi', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('lists servers without /api double prefix', async () => {
    (client.get as any).mockResolvedValueOnce({
      code: 0,
      data: { servers: [], stats: {} },
    });

    const res = await mcpApi.listServers();
    expect(client.get).toHaveBeenCalledWith('/mcp/servers');
    expect(res.data.servers).toEqual([]);
  });

  it('adds server with correct parameters', async () => {
    (client.post as any).mockResolvedValueOnce({
      code: 0,
      message: 'success',
      data: { name: 'test_srv', connected: true },
    });

    const res = await mcpApi.addServer({
      name: 'test_srv',
      transport_type: 'stdio',
      command: 'npx',
      args: ['-y', '@modelcontextprotocol/server-everything'],
    });

    expect(client.post).toHaveBeenCalledWith('/mcp/servers', expect.objectContaining({
      name: 'test_srv',
      transport_type: 'stdio',
    }));
    expect(res.data.name).toBe('test_srv');
  });

  it('deletes server with URI encoded name', async () => {
    (client.delete as any).mockResolvedValueOnce({
      code: 0,
      message: 'deleted',
    });

    await mcpApi.deleteServer('my server');
    expect(client.delete).toHaveBeenCalledWith('/mcp/servers/my%20server');
  });

  it('lists mcp tools correctly', async () => {
    (client.get as any).mockResolvedValueOnce({
      code: 0,
      data: { total: 2, tools: [] },
    });

    const res = await mcpApi.listTools();
    expect(client.get).toHaveBeenCalledWith('/mcp/tools');
    expect(res.data.total).toBe(2);
  });
});
