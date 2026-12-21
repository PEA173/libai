/**
 * 梨白 · 笔最好使 — 免费无服务器中转（Cloudflare Workers）
 *
 * 合二为一，客户端零密钥：
 * 1. POST /                    : 接收用户图文与附件反馈，经 Resend 转发至 915376513@qq.com
 * 2. GET  /updates/latest-meta : 返回最新版本元数据 JSON（兼容私有 GitHub 仓库）
 * 3. GET  /updates/hot-meta    : 返回热更新补丁元数据（代理 latest Release 的 hot-meta.json
 *                                资产，由 scripts/release/publish_hot_patch.py 上传到基线版
 *                                Release；无补丁时 404 {ok:false,error:"No hot patch published"}）
 * 4. GET  /updates/<file>      : 代理 electron-updater 拉取私有/公开 GitHub Releases 里的
 *                                latest.yml / *.blockmap / *.exe / hotpatch-*.lzhupd
 *                                （大文件 302 跳转至 GitHub 临时签名直链）
 *
 * 部署说明：改完本文件须部署才生效——在 deploy/feedback-worker 目录执行
 * `wrangler deploy`，或把本文件全文粘贴到 Cloudflare 控制台对应 Worker 后保存部署。
 * 未部署前客户端查 /updates/hot-meta 会 404、查不到补丁，属预期（整包更新不受影响）。
 *
 * Cloudflare 环境变量配置（Settings -> Variables and Secrets）：
 *   RESEND_API_KEY    : Resend API Key（Secret）
 *   GITHUB_READ_TOKEN : 仅限 PEA173/libai 的只读 Token（Secret，Contents: Read-only；公开仓库可留空）
 *   FEEDBACK_TO       : 915376513@qq.com（可选）
 */
const MAX_BODY_BYTES = 46 * 1024 * 1024;
const MAX_CONTENT_CHARS = 20000;
const MAX_ATTACHMENTS = 5;
const MAX_SINGLE_ATTACHMENT_BYTES = 5 * 1024 * 1024;
const BLOCKED_ATTACHMENT_EXTS = new Set([
  '.exe', '.bat', '.cmd', '.ps1', '.vbs', '.js', '.mjs', '.cjs',
  '.msi', '.scr', '.com', '.pif', '.html', '.htm', '.hta',
]);
const GITHUB_OWNER = 'PEA173';
const GITHUB_REPO = 'libai';

function sanitizeSensitiveText(input) {
  return String(input || '')
    .replace(/\b(sk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,})\b/g, '[REDACTED_KEY]')
    .replace(/\b(github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9]{20,})\b/g, '[REDACTED_TOKEN]')
    .replace(/\b(re_[A-Za-z0-9_]{20,})\b/g, '[REDACTED_KEY]')
    .replace(/[A-Za-z]:\\Users\\[^\\\s"'<>]+/g, '[USER_PATH]');
}

async function checkRateLimit(request, env) {
  const kv = env.RATE_LIMIT_KV;
  if (!kv) return { allowed: true };
  const ip = request.headers.get('CF-Connecting-IP') || 'unknown';
  const hourBucket = Math.floor(Date.now() / 3600000);
  const dayBucket = Math.floor(Date.now() / 86400000);
  const hourKey = `rl:h:${ip}:${hourBucket}`;
  const dayKey = `rl:d:${ip}:${dayBucket}`;
  const [hCount, dCount] = await Promise.all([
    kv.get(hourKey).then((v) => Number(v || 0)),
    kv.get(dayKey).then((v) => Number(v || 0)),
  ]);
  if (hCount >= 5 || dCount >= 20) {
    return { allowed: false };
  }
  await Promise.all([
    kv.put(hourKey, String(hCount + 1), { expirationTtl: 3700 }),
    kv.put(dayKey, String(dCount + 1), { expirationTtl: 86500 }),
  ]);
  return { allowed: true };
}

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

function parseLatestYml(ymlText) {
  const text = String(ymlText || '');
  const verMatch = text.match(/^version:\s*['"]?([^\s'"]+)['"]?/m);
  const pathMatch = text.match(/^path:\s*['"]?([^\s'"]+)['"]?/m);
  const dateMatch = text.match(/^releaseDate:\s*['"]?([^\r\n'"]+)['"]?/m);
  let notes = '';
  const notesMatch = text.match(/^releaseNotes:\s*\|\s*\r?\n([\s\S]*)$/m);
  if (notesMatch) {
    notes = notesMatch[1]
      .split(/\r?\n/)
      .map((ln) => ln.replace(/^  /, ''))
      .join('\n')
      .trim();
  }
  return {
    version: verMatch ? verMatch[1].trim() : '',
    path: pathMatch ? pathMatch[1].trim() : '',
    publishedAt: dateMatch ? dateMatch[1].trim() : '',
    releaseNotes: notes,
  };
}

function hotMetaNotFound() {
  return new Response(JSON.stringify({ ok: false, error: 'No hot patch published' }), {
    status: 404,
    headers: { ...CORS_HEADERS, 'Content-Type': 'application/json', 'Cache-Control': 'no-cache' },
  });
}

// hot-meta.json 原样返回（缺 ok 时补 ok:true）；内容不是合法 JSON 视为上游损坏
function hotMetaResponse(text) {
  let data;
  try {
    data = JSON.parse(text);
  } catch {
    return new Response(JSON.stringify({ ok: false, error: 'Invalid hot-meta.json' }), {
      status: 502,
      headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
    });
  }
  if (data && typeof data === 'object' && data.ok === undefined) {
    data = { ok: true, ...data };
  }
  return new Response(JSON.stringify(data), {
    status: 200,
    headers: { ...CORS_HEADERS, 'Content-Type': 'application/json', 'Cache-Control': 'no-cache' },
  });
}

async function handleUpdates(pathname, env) {
  const publicBase = `https://github.com/${GITHUB_OWNER}/${GITHUB_REPO}/releases/latest/download`;

  // 公开仓库直走 releases/latest/download（不消耗 api.github.com 60次/小时匿名配额，彻底告别共享 IP 403）
  if (!env.GITHUB_READ_TOKEN) {
    if (pathname === '/updates/latest-meta') {
      const ymlResp = await fetch(`${publicBase}/latest.yml`, {
        headers: { 'User-Agent': 'libai-update-proxy', 'Cache-Control': 'no-cache' },
        redirect: 'follow',
      });
      if (!ymlResp.ok) {
        return new Response(JSON.stringify({ ok: false, error: `Upstream ${ymlResp.status}` }), {
          status: ymlResp.status === 404 ? 404 : 502,
          headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
        });
      }
      const parsed = parseLatestYml(await ymlResp.text());
      return new Response(
        JSON.stringify({
          ok: true,
          version: parsed.version,
          releaseNotes: parsed.releaseNotes,
          publishedAt: parsed.publishedAt,
          downloadUrl: parsed.path ? `/updates/${encodeURIComponent(parsed.path)}` : '',
        }),
        {
          status: 200,
          headers: { ...CORS_HEADERS, 'Content-Type': 'application/json', 'Cache-Control': 'no-cache' },
        },
      );
    }

    if (pathname === '/updates/hot-meta') {
      const metaResp = await fetch(`${publicBase}/hot-meta.json`, {
        headers: { 'User-Agent': 'libai-update-proxy', 'Cache-Control': 'no-cache' },
        redirect: 'follow',
      });
      if (metaResp.status === 404) {
        return hotMetaNotFound();
      }
      if (!metaResp.ok) {
        return new Response(JSON.stringify({ ok: false, error: `Upstream ${metaResp.status}` }), {
          status: 502,
          headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
        });
      }
      return hotMetaResponse(await metaResp.text());
    }

    const requestedFile = decodeURIComponent(pathname.replace(/^\/updates\//, '')).trim();
    if (!requestedFile || requestedFile.includes('/') || requestedFile.includes('..')) {
      return new Response('Asset not found', { status: 404, headers: CORS_HEADERS });
    }
    const directUrl = `${publicBase}/${encodeURIComponent(requestedFile)}`;
    if (requestedFile.endsWith('.yml') || requestedFile.endsWith('.yaml')) {
      const ymlResp = await fetch(directUrl, {
        headers: { 'User-Agent': 'libai-update-proxy', 'Cache-Control': 'no-cache' },
        redirect: 'follow',
      });
      return new Response(ymlResp.body, {
        status: ymlResp.status,
        headers: { ...CORS_HEADERS, 'Content-Type': 'text/yaml; charset=utf-8', 'Cache-Control': 'no-cache' },
      });
    }
    return Response.redirect(directUrl, 302);
  }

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

  if (pathname === '/updates/hot-meta') {
    const metaAsset = assets.find((a) => a.name === 'hot-meta.json');
    if (!metaAsset) {
      return hotMetaNotFound();
    }
    const metaResp = await fetch(metaAsset.url, {
      headers: githubHeaders(env, 'application/octet-stream'),
      redirect: 'manual',
    });
    if (metaResp.status >= 300 && metaResp.status < 400) {
      const signedUrl = metaResp.headers.get('location');
      if (signedUrl) {
        const signedResp = await fetch(signedUrl);
        if (!signedResp.ok) {
          return new Response(JSON.stringify({ ok: false, error: `Upstream ${signedResp.status}` }), {
            status: 502,
            headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
          });
        }
        return hotMetaResponse(await signedResp.text());
      }
    }
    if (!metaResp.ok) {
      return new Response(JSON.stringify({ ok: false, error: `GitHub API ${metaResp.status}` }), {
        status: 502,
        headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
      });
    }
    return hotMetaResponse(await metaResp.text());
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

    const rl = await checkRateLimit(request, env);
    if (!rl.allowed) {
      return new Response(JSON.stringify({ ok: false, error: 'Too many requests' }), {
        status: 429,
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

    let rawBody = '';
    try {
      rawBody = await request.text();
    } catch {
      return new Response(JSON.stringify({ ok: false, error: 'Failed to read request body' }), {
        status: 400,
        headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
      });
    }
    if (new TextEncoder().encode(rawBody).byteLength > MAX_BODY_BYTES) {
      return new Response(JSON.stringify({ ok: false, error: 'Payload too large' }), {
        status: 413,
        headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
      });
    }

    let data;
    try {
      data = JSON.parse(rawBody);
    } catch {
      return new Response(JSON.stringify({ ok: false, error: 'Invalid JSON payload' }), {
        status: 400,
        headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
      });
    }

    try {
      const content = sanitizeSensitiveText(String(data?.content || '').trim().slice(0, MAX_CONTENT_CHARS));
      const contact = sanitizeSensitiveText(String(data?.contact || '').trim().slice(0, 200));
      const envMeta = data?.env && typeof data.env === 'object' ? data.env : null;
      const rawFiles =
        Array.isArray(data?.attachments) && data.attachments.length > 0
          ? data.attachments
          : Array.isArray(data?.images)
            ? data.images
            : [];

      if (rawFiles.length > MAX_ATTACHMENTS) {
        return new Response(JSON.stringify({ ok: false, error: `Too many attachments (max ${MAX_ATTACHMENTS})` }), {
          status: 400,
          headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
        });
      }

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
        const estimatedBytes = Math.ceil((match[2].length * 3) / 4);
        if (estimatedBytes > MAX_SINGLE_ATTACHMENT_BYTES) {
          return new Response(JSON.stringify({ ok: false, error: 'Single attachment exceeds 5MB limit' }), {
            status: 413,
            headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
          });
        }
        const safeName = String(item?.name || `attachment-${i + 1}`).replace(/[^a-zA-Z0-9._\u4e00-\u9fa5-]/g, '_');
        const extMatch = safeName.toLowerCase().match(/(\.[a-z0-9]+)$/);
        if (extMatch && BLOCKED_ATTACHMENT_EXTS.has(extMatch[1])) {
          return new Response(JSON.stringify({ ok: false, error: 'Unsupported attachment file type' }), {
            status: 400,
            headers: { ...CORS_HEADERS, 'Content-Type': 'application/json' },
          });
        }
        attachments.push({
          filename: safeName,
          content: match[2],
          ...(match[1] ? { content_type: match[1] } : {}),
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

      const resendController = new AbortController();
      const resendTimer = setTimeout(() => resendController.abort(), 15000);
      let resendResp;
      try {
        resendResp = await fetch('https://api.resend.com/emails', {
          method: 'POST',
          signal: resendController.signal,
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
      } finally {
        clearTimeout(resendTimer);
      }

      if (!resendResp.ok) {
        return new Response(JSON.stringify({ ok: false, error: 'Mail relay temporarily unavailable' }), {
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
