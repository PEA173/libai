import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
// 用本机 wrangler 登录凭据拉线上 Worker 代码存档；凭据不打印、不外传
const cfg = fs.readFileSync(path.join(os.homedir(), 'AppData/Roaming/xdg.config/.wrangler/config/default.toml'), 'utf8');
const m = cfg.match(/oauth_token\s*=\s*"([^"]+)"/);
if (!m) { console.error('no oauth token in wrangler config'); process.exit(2); }
const account = 'ffe3b58165e719d35f517ecc9cbb53df';
const r = await fetch(`https://api.cloudflare.com/client/v4/accounts/${account}/workers/scripts/libai-feedback`, {
  headers: { Authorization: `Bearer ${m[1]}` },
});
const body = await r.text();
if (!r.ok) { console.error('download failed', r.status, body.slice(0, 300)); process.exit(3); }
fs.writeFileSync('deploy/feedback-worker/.tmp_worker_backup.js', body);
console.log('backup bytes', Buffer.byteLength(body), 'content-type', r.headers.get('content-type'));
