# 梨白 · 笔最好使 — 免费图文反馈中转部署指南（3 分钟）

本中转跑在 **Cloudflare Workers 免费版**（每天免费 10 万次请求），邮件发送走 **Resend 免费版**（每月 3,000 封，支持多图附件直达 `915376513@qq.com`），**客户端零密钥，防逆向泄露**。

## 部署步骤

1. 打开 [resend.com](https://resend.com) 免费注册，创建一个 API Key（`re_xxxx...`）。
2. 打开 [dash.cloudflare.com](https://dash.cloudflare.com) → **Workers & Pages** → **Create Worker**（名字如 `libai-feedback`）。
3. 点击 **Edit code**，把本目录下的 `worker.js` 全部粘贴进去并点 **Deploy**。
4. 进入该 Worker 的 **Settings → Variables and Secrets**，添加环境变量：
   - `RESEND_API_KEY` = 你刚才的 Resend API Key（选 Encrypt 加密）
   - `FEEDBACK_TO` = `915376513@qq.com`
5. 复制生成的 Worker 地址（例如 `https://libai-feedback.xxx.workers.dev`），打包发版时传入环境变量：
   ```powershell
   $env:VITE_FEEDBACK_ENDPOINT = "https://libai-feedback.xxx.workers.dev"
   .\scripts\release.ps1 -Version "1.0.0" -Publish
   ```
