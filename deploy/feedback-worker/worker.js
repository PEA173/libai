/**
 * 梨白 · 笔最好使 — 免费无服务器中转（Cloudflare Workers）
 *
 * 合二为一，客户端零密钥：
 * 1. POST /                    : 接收用户图文与附件反馈，经 Resend 转发至 915376513@qq.com
 * 2. GET  /updates/latest-meta : 返回最新版本元数据 JSON（兼容私有 GitHub 仓库）
 * 3. GET  /updates/<file>      : 代理 electron-updater 拉取私有/公开 GitHub Releases 里的
 *                                latest.yml / *.blockmap / *.exe（大文件 302 跳转至 GitHub 临时签名直链）
 *
 * Cloudflare 环境变量配置（Settings -> Variables and Secrets）：
 *   RESEND_API_KEY    : Resend API Key（Secret）
 *   GITHUB_READ_TOKEN : 仅限 PEA173/libai 的只读 Token（Secret，Contents: Read-only；公开仓库可留空）
 *   FEEDBACK_TO       : 915376513@qq.com（可选）
 */
const MAX_BODY_BYTES = 46 * 1024 * 1024;
const GITHUB_OWNER = 'PEA173';
const GITHUB_REPO = 'libai';

const CORS_HEADERS = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
  'Access-Control-Allow-Headers': 'Content-Type',
};

function escapeHtml(str) {
  return String(str || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function githubHeaders(env, accept = 'application/vnd.github+json') {
  const headers = {
    'User-Agent': 'libai-update-proxy',
    Accept: accept,
    'X-GitHub-Api-Version': '2022-11-28',
  };
  if (env.GITHUB_READ_TOKEN) {
    headers.Authorization = `Bearer ${env.GITHUB_READ_TOKEN}`;
  }
  return headers;
}

async function handleUpdates(pathname, env) {
  const relResp = await fetch(
    `https://api.github.com/repos/${GITHUB_OWNER}/${GITHUB_REPO}/releases/latest`,
    { headers: githubHeaders(env) },
  );
  if (relResp.status === 404) {
    return new Response(JSON.stringify({ ok: false, error: 'No release published' }), {
      status: 404,
      headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
    });
  }
  if (!relResp.ok) {
    return new Response(JSON.stringify({ ok: false, error: `GitHub API ${relResp.status}` }), {
      status: 502,
      headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
    });
  }
  const release = await relResp.json();
  const assets = Array.isArray(release.assets) ? release.assets : [];

  if (pathname === '/updates/latest-meta') {
    const version = String(release.tag_name || '').replace(/^v/i, '');
    const exeAsset = assets.find((a) => String(a.name || '').endsWith('.exe'));
    return new Response(
      JSON.stringify({
        ok: true,
        version,
        releaseNotes: String(release.body || ''),
        publishedAt: release.published_at || '',
        downloadUrl: exeAsset ? `/updates/${encodeURIComponent(exeAsset.name)}` : '',
      }),
      {
        status: 200,
        headers: { ...CORS_HEADERS, 'Content-Type': 'application/json', 'Cache-Control': 'no-cache' },
      },
    );
  }

  const requestedFile = decodeURIComponent(pathname.replace(/^\/updates\//, '')).trim();
  const asset = assets.find((a) => a.name === requestedFile);
  if (!asset) {
    return new Response('Asset not found', { status: 404, headers: CORS_HEADERS });
  }

  // 请求 GitHub Asset API 拿到临时免密签名直链（302），不占 Worker 带宽与内存
  const assetResp = await fetch(asset.url, {
    headers: githubHeaders(env, 'application/octet-stream'),
    redirect: 'manual',
  });

  if (assetResp.status >= 300 && assetResp.status < 400) {
    const signedUrl = assetResp.headers.get('location');
    if (signedUrl) {
      if (requestedFile.endsWith('.yml') || requestedFile.endsWith('.yaml')) {
        const ymlResp = await fetch(signedUrl);
        return new Response(ymlResp.body, {
          status: ymlResp.status,
          headers: { ...CORS_HEADERS, 'Content-Type': 'text/yaml; charset=utf-8', 'Cache-Control': 'no-cache' },
        });
      }
      return Response.redirect(signedUrl, 302);
    }
  }

  return new Response(assetResp.body, {
    status: assetResp.status,
    headers: { ...CORS_HEADERS, 'Content-Type': assetResp.headers.get('content-type') || 'application/octet-stream' },
  });
}

export default {
  async fetch(request, env) {
    if (request.method === 'OPTIONS') {
      return new Response(null, { status: 204, headers: CORS_HEADERS });
    }

    const url = new URL(request.url);
    if (request.method === 'GET' && url.pathname.startsWith('/updates/')) {
      try {
        return await handleUpdates(url.pathname, env);
      } catch (err) {
        return new Response(JSON.stringify({ ok: false, error: String(err?.message || err) }), {
          status: 500,
          headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
        });
      }
    }

    if (request.method !== 'POST') {
      return new Response(JSON.stringify({ ok: false, error: 'Method Not Allowed' }), {
        status: 405,
        headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
      });
    }

    const contentLength = Number(request.headers.get('content-length') || 0);
    if (contentLength > MAX_BODY_BYTES) {
      return new Response(JSON.stringify({ ok: false, error: 'Payload too large' }), {
        status: 413,
        headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
      });
    }

    try {
      const data = await request.json();
      const content = String(data?.content || '').trim();
      const contact = String(data?.contact || '').trim();
      const envMeta = data?.env && typeof data.env === 'object' ? data.env : null;
      const rawFiles =
        Array.isArray(data?.attachments) && data.attachments.length > 0
          ? data.attachments
          : Array.isArray(data?.images)
            ? data.images
            : [];

      if (!content && rawFiles.length === 0) {
        return new Response(JSON.stringify({ ok: false, error: 'Empty feedback' }), {
          status: 400,
          headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
        });
      }

      const attachments = [];
      for (let i = 0; i < rawFiles.length; i++) {
        const item = rawFiles[i];
        const dataUrl = String(item?.dataUrl || '');
        const match = dataUrl.match(/^data:([^;]*);base64,(.+)$/);
        if (!match) continue;
        const safeName = String(item?.name || `attachment-${i + 1}`).replace(/[^a-zA-Z0-9._\u4e00-\u9fa5-]/g, '_');
        attachments.push({
          filename: safeName,
          content: match[2],
        });
      }

      const versionTag = envMeta?.version ? `v${envMeta.version}` : '未知版本';
      const html = `
        <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; line-height: 1.7; color: #1f2937;">
          <h2 style="margin: 0 0 12px;">梨白 · 笔最好使 — 用户问题反馈</h2>
          <div style="padding: 12px 14px; background: #f9fafb; border-radius: 8px; white-space: pre-wrap;">${escapeHtml(content || '（无文字描述，仅附文件）')}</div>
          <p style="margin: 14px 0 6px;"><strong>联系方式：</strong>${escapeHtml(contact || '未填写')}</p>
          <p style="margin: 0 0 6px;"><strong>附带文件：</strong>${attachments.length} 个（见邮件附件）</p>
          ${
            envMeta
              ? `<hr style="border: none; border-top: 1px solid #e5e7eb; margin: 14px 0;" />
                 <div style="font-size: 12px; color: #6b7280;">
                   <div>软件版本：${escapeHtml(envMeta.version || '')}</div>
                   <div>系统平台：${escapeHtml(envMeta.platform || '')}</div>
                   <div>提交时间：${escapeHtml(envMeta.time || '')}</div>
                 </div>`
              : ''
          }
        </div>
      `;

      const apiKey = env.RESEND_API_KEY;
      if (!apiKey) {
        return new Response(JSON.stringify({ ok: false, error: 'Worker RESEND_API_KEY not configured' }), {
          status: 500,
          headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
        });
      }

      const resendResp = await fetch('https://api.resend.com/emails', {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${apiKey}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          from: env.FEEDBACK_FROM || '梨白反馈 <onboarding@resend.dev>',
          to: [env.FEEDBACK_TO || '915376513@qq.com'],
          subject: `[梨白 · 笔最好使 ${versionTag}] 用户反馈${attachments.length > 0 ? `（含 ${attachments.length} 个附件）` : ''}`,
          html,
          ...(attachments.length > 0 ? { attachments } : {}),
        }),
      });

      if (!resendResp.ok) {
        const errText = await resendResp.text();
        return new Response(JSON.stringify({ ok: false, error: `Upstream ${resendResp.status}: ${errText.slice(0, 200)}` }), {
          status: 502,
          headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
        });
      }

      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
      });
    } catch (err) {
      return new Response(JSON.stringify({ ok: false, error: String(err?.message || err) }), {
        status: 500,
        headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
      });
    }
  },
};
