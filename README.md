# GitHub 热门项目速览

把 GitHub Trending 榜单变成**看得懂的项目卡片**：不打开原仓库，就能快速了解每个项目在做什么、能用来干什么、长什么样、怎么上手。

线上预览：[https://haomiaoyan.github.io/github-trending-showcase/](https://haomiaoyan.github.io/github-trending-showcase/)

## 收录内容

每个项目展示以下信息：

- **一句话定位** — 不点开就知道它解决什么问题
- **核心功能** — 从 README 提炼的主要能力
- **适用场景** — 什么情况下该用它
- **效果预览** — 自动抓取并展示 README 中的截图、GIF 与演示图
- **详细介绍** — 结构化整理项目作用与设计思路
- **主要特点** — 区别于同类项目的亮点
- **使用方法** — 带编号的上手步骤
- **项目地址** — GitHub 主页与 README 直达链接

页面采用小红书式瀑布流排布，支持**按日期回看历史期次**、关键词搜索、领域筛选、仅看有预览图、卡片/列表视图切换、勾选 2–4 个项目并排对比，以及深浅主题。

## 数据来源与口径

- 榜单来自 GitHub Trending 周榜，按 **本周真实新增 star** 排序（不是总星数）
- 项目元数据来自 GitHub REST API，图片与结构化要点来自各项目 README；抓取时**优先中文 README**（`README.zh-CN.md` 等），原文摘录会剔除徽章与 Markdown 语法，呈现为可读正文
- 当前数据快照日期见页面顶部「榜单日期」
- 每日自动更新由 GitHub Actions 完成，已有项目的中文结构化解读会被保留，新进项目会标记「待补充解读」并附 README 原文摘录
- **历史榜单无需后端**：每期数据独立保存为 `data/snapshots/YYYY-MM-DD.json`，由 `data/index.json` 索引；Git 仓库本身就是归档存储，页面顶部可直接切换任意日期回看

## 本地运行

纯静态站点，无需构建工具和依赖：

```bash
python -m http.server 8765
```

打开 [http://127.0.0.1:8765/](http://127.0.0.1:8765/)。不要直接双击 `index.html`，否则浏览器会阻止 `fetch('data/projects.json')`。

## 更新数据

### 自动更新（已启用）

`.github/workflows/update.yml` 每天 UTC 01:00（北京时间 09:00）自动运行，也可在 Actions 页手动点击 `Run workflow`。流程：抓取当前 Trending 周榜 → 刷新排名与元数据 → 提取 README 图片 → 更新 `data/projects.json` 并新增当日快照 `data/snapshots/YYYY-MM-DD.json` → 重建 `data/index.json` → 自动提交推送 → Pages 自动发布。

### 手动更新

```bash
# 抓取当前 GitHub Trending 周榜
python scripts/fetch_projects.py --live

# 从指定的 Obsidian 归档笔记生成
python scripts/fetch_projects.py --date 2026-12-27

# 把 README 图片下载到本地 assets/images/
python scripts/fetch_projects.py --live --download-images

# 从 Obsidian 归档笔记回填全部历史快照
python scripts/fetch_projects.py --backfill
```

脚本仅使用 Python 标准库，支持 `GITHUB_TOKEN` 环境变量提高 API 限额。

### 全自动生成中文解读（可选）

新进项目默认标记 `needs_curation: true`，由人工补充中文结构化解读。若希望全自动，可在仓库 **Settings → Secrets and variables → Actions** 配置：

| Secret | 说明 |
|---|---|
| `LLM_API_KEY` | OpenAI 兼容端点的 API Key |
| `LLM_BASE_URL` | 可选，默认 `https://api.openai.com/v1` |
| `LLM_MODEL` | 可选，默认 `gpt-4o-mini` |

配置后工作流会为新项目自动生成结构化字段；不配置也不影响榜单与图片的每日更新。

## 目录结构

```text
.
├── index.html                      # 页面入口
├── assets/
│   ├── styles.css                  # 样式（深浅主题自适应）
│   ├── app.js                      # 搜索、筛选、对比、详情渲染
│   └── images/                     # 可选：本地化的 README 图片
├── data/
│   ├── projects.json               # 最新一期结构化项目数据
│   ├── index.json                  # 历史期次索引（日期、项目数、榜首）
│   └── snapshots/                  # 每期独立快照 YYYY-MM-DD.json
├── scripts/
│   └── fetch_projects.py           # 采集与合并脚本（标准库）
└── .github/workflows/update.yml    # 每日自动更新工作流
```

## 部署到 GitHub Pages

仓库 **Settings → Pages → Build and deployment → Source** 选择 `Deploy from a branch`，分支选 `main`、目录选 `(root)`，保存即可。根目录的 `.nojekyll` 用于关闭 Jekyll 处理。
