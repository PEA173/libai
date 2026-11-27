<div align="center">

<img src="./assets/logo.png" width="116" height="116" alt="梨白 · 笔最好使" />

# 梨白 · 笔最好使

**面向长篇网文与故事创作者的一体化 AI 桌面创作工作台**

[![Release](https://img.shields.io/github/v/release/PEA173/libai?style=flat-square&label=最新版本&color=4f46e5)](https://github.com/PEA173/libai/releases/latest)
[![Platform](https://img.shields.io/badge/平台-Windows%2010%20%2F%2011%20(x64)-0ea5e9?style=flat-square)](https://github.com/PEA173/libai/releases/latest)
[![Auto Update](https://img.shields.io/badge/更新方式-应用内自动静默更新-10b981?style=flat-square)](https://github.com/PEA173/libai/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/PEA173/libai/total?style=flat-square&label=累计下载&color=f59e0b)](https://github.com/PEA173/libai/releases)

[立即下载最新版](https://github.com/PEA173/libai/releases/latest) · [更新日志](#-更新日志) · [反馈与建议](#-问题反馈与交流)

</div>

---

## ✨ 为什么做「梨白 · 笔最好使」？

写长篇小说最耗心力的从来不只是打字，而是**世界观设定记不住、伏笔埋了忘回收、人设前后矛盾、资料分散在几十个网页里**。

**梨白 · 笔最好使** 把「灵感孵化 → 三层大纲 → 角色与因果图谱 → 沉浸式写作 → 审读改写 → 资料考据浏览器」整合成一款**完全本地运行、数据 100% 归你所有**的桌面端创作工作台。

---

## 🚀 核心功能

| 模块 | 能力亮点 |
| :--- | :--- |
| **📖 沉浸式写作与书架** | 支持多部作品管理、章节树、实时字数统计、专注写作模式、TXT / Markdown 等多格式导出 |
| **🧠 全局 AI 创作助手** | 支持多云端模型自由切换与内置本地模型引擎（`ollama` / `llama-server`）；自适应深度思考；支持结构化分步提问与自由补充；支持 MCP 外部工具扩展 |
| **🕸️ 设定、因果链与伏笔** | 角色档案与 3D 关系图谱、世界观设定库、跨章节伏笔追踪、剧情弧线与物理/情感连续性检查 |
| **💡 灵感孵化与大纲工程** | 灵感暂存箱、从一句话点子孵化到卷纲/章纲/细纲、大纲多版本对比与一键回滚 |
| **🌐 内置创作浏览器** | 真 Chromium 内核，支持网页划词入库、拆书雷达、**系统级加密密码保存与自动填充**、实时站点登录态管理 |
| **📊 市场雷达与创作工坊** | 番茄 / 七猫 / 起点 / 飞卢 / 晋江 / 知乎盐言六大平台扫榜与趋势分析、小说封面创作工坊、漫剧工坊、素材与灵感管理 |

---

## 📥 下载与安装

1. 前往 [**Releases 页面**](https://github.com/PEA173/libai/releases/latest) 下载最新的 Windows 安装包（`libai-setup-x.x.x.exe`）。
2. 双击安装（支持自由选择非系统盘安装目录），完成后桌面会自动生成 **`梨白 · 笔最好使`** 快捷方式。
3. **开箱即用**：已内置运行环境与本地模型引擎，无需额外安装 Python 或 Node.js。
4. **自动更新**：启动后后台自动检测并静默下载新版本，顶栏出现绿色「更新」按钮后点击即可一键更新重启（或在退出软件时自动完成更新）。

---

## 🔒 本地数据与隐私安全

所有作品正文、设定、数据库、配置与模型文件均自包含保存在你的**软件安装目录**内，**覆盖安装与自动更新不会覆盖或删除你的个人数据**（主动卸载时默认保留，需手动确认才会删除）：

```text
<软件安装目录>/
├── data/        # 作品库、数据库、个人配置与浏览器登录态
├── downloads/   # 下载素材与参考资料
├── exports/     # 导出的小说文稿
├── models/      # 本地模型文件
├── mcp/         # MCP 外部连接配置
└── plugins/     # 扩展插件目录
```

- 内置浏览器保存的账号密码使用 Windows 系统级加密（DPAPI）存储在本地，绝不上传云端。
- 你的 AI API Key 与创作内容仅存于本机。

---

## 📋 更新日志

### `v1.0.23`（2026-11-28）
- **错误提示全面中文化**：将桌面端自动更新及全站网络请求中的 `net::ERR_CONNECTION_CLOSED`、`ERR_CONNECTION_TIMED_OUT`、`ERR_PROXY_*` 等底层英文错误码统一翻译为清晰的中文人话提示（原始错误码仅保留在后台日志中），不再向用户裸露底层技术错误码。
- 包含 v1.0.22 全部功能与修复（AI 推荐流派与标签修复及榜单随机碰撞融合、AI 榜单解读全量样本双模式与鲁棒性加固、解读报告一键新建孵化项目/存入灵感箱、盐言故事直达阅读页、开机/子进程防弹黑窗、AI 助手快捷指令区瘦身）。

---

## 📮 问题反馈与交流

使用过程中遇到任何 Bug、卡顿或有想要的新功能，欢迎通过以下任意方式告诉我：

- **软件内直发（推荐）**：打开 **`系统设置 → 通用 → 关于与更新`**，支持直接粘贴截图、拖入日志或压缩包附件，一键反馈。
- **GitHub Issues**：在本仓库 [提交 Issue](https://github.com/PEA173/libai/issues) 讨论或追踪进度。

---

<div align="center">
  <sub>本仓库为「梨白 · 笔最好使」官方发行仓库（Releases & 文档），不包含闭源软件源代码。</sub>
</div>
