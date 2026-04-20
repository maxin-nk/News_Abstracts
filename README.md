# 新闻摘要系统（news_abstract）

本地运行的 Web 应用：粘贴新闻链接后自动抓取正文，调用阿里云通义千问（Qwen）生成摘要与分类，数据保存在 SQLite。支持站点分析批量入库、列表管理、朗读摘要等功能。

---

## 功能概览

| 模块 | 说明 |
|------|------|
| **单条添加** | 支持多行 URL，批量抓取并异步生成摘要 |
| **站点分析** | 粘贴站内任意链接，解析主站后优先订阅源（RSS/Atom），否则解析首页链接；抓取条数可在界面设置（**1–50**，默认 5） |
| **摘要与分类** | Qwen 生成摘要、质量分、分类；支持手动修改分类 |
| **朗读摘要** | 浏览器 **Web Speech API** 朗读摘要（无服务端 TTS） |
| **数据持久化** | SQLite 数据库固定保存在**项目根目录** `news.db`，避免因工作目录不同产生「空库」 |
| **管理界面** | 筛选、搜索、收藏、标签、统计图表、导出文本等 |

---

## 技术栈

| 层级 | 技术 |
|------|------|
| Web 框架 | Python **Flask** 3.x |
| 数据存储 | **SQLite**（`sqlite3` 标准库） |
| 网页抓取 | **requests** + **BeautifulSoup4** |
| 大模型 | 阿里云 **DashScope / Qwen**（HTTP API，`qwen_client.py`） |
| 站点发现 | 自研 `site_discovery.py`（RSS：`xml.etree.ElementTree`；HTML 链接启发式） |
| 前端 | Jinja2 模板 + 原生 JS；**Chart.js**（CDN）统计图 |
| 配置 | **python-dotenv** 读取 `.env` |

---

## 目录结构

```
news_abstract/
├── app.py              # Flask 应用入口、路由、摘要后台线程
├── models.py           # SQLite 表结构、NewsModel / NewsSourceModel
├── scraper.py          # 单篇新闻页抓取（标题、正文、发布时间）
├── site_discovery.py   # 主站发现、RSS 解析、列表页链接提取
├── qwen_client.py      # Qwen API 调用、关键词粗分类、阅读时长估算
├── requirements.txt    # Python 依赖
├── .env                # 本地密钥（勿提交仓库）：QWEN_API_KEY 等
├── news.db             # SQLite 数据库（运行后生成）
├── templates/
│   └── index.html      # 单页前端
└── static/
    └── style.css       # 样式
```

---

## 环境要求

- Python 3.10+（建议与当前开发环境一致）
- 可访问互联网的机器（抓取网页、调用 Qwen API）
- 浏览器：朗读功能依赖 **Web Speech API**，Chrome / Edge 等对中文朗读支持较好

---

## 安装与运行

```bash
cd news_abstract
python -m venv .venv
# Windows:
.venv\Scripts\activate
# Linux / macOS:
# source .venv/bin/activate

pip install -r requirements.txt
python app.py
```

默认监听：`http://0.0.0.0:5000`，浏览器访问 `http://127.0.0.1:5000` 即可。

应用启动时会执行 `init_db()`，自动创建/迁移数据表。

---

## 配置说明（前端 + `.env`）

### 推荐：界面「模型配置」

在 Web 顶栏点击 **「模型配置」**，可填写并保存到本地 SQLite 表 `app_settings`：

- **API 地址**、**模型名称**、**max_tokens**、**temperature**
- **API Key**（不回显；留空表示不修改已有密钥；可勾选清除已存密钥）

保存后下次摘要请求立即使用新配置（`QwenClient` 每次调用从数据库读取）。

### 可选：环境变量（首次启动或未在界面配置时）

在项目根目录创建 `.env`（示例）：

```env
QWEN_API_KEY=your_key_here
# QWEN_API_URL=...
# QWEN_MODEL=qwen-turbo
# QWEN_MAX_TOKENS=500
# QWEN_TEMPERATURE=0.7
# SECRET_KEY=随机字符串
```

**优先级**：数据库中已保存的非空项优先于环境变量；均未配置 API Key 时无法生成摘要。

相关 API：`GET/POST /api/llm-config`（GET 响应不含明文密钥）。

---

## 架构与数据流

1. **添加新闻**  
   `POST /api/news` → `scraper.scrape_news(url)` → `NewsModel.create`（状态 `processing`）→ 后台线程 `process_news` → `QwenClient.generate_summary` → 更新摘要、分类、质量分、阅读时长，状态 `completed` 或 `failed`。

2. **站点分析**  
   `POST /api/analyze-site`（JSON 含 `url`，可选 `max_count` 1–50，默认 5）→ `discover_latest_urls` → 对每条调用与单条相同的入队逻辑（`enqueue_one_article`）。

3. **数据库路径**  
   `models.py` 使用 `os.path.abspath(__file__)` 定位项目根目录下的 `news.db`，请勿依赖「当前工作目录」下的相对路径，以免多份空库混淆。

4. **朗读**  
   仅在浏览器端通过 `speechSynthesis` 朗读摘要文本，不经过服务器，也不使用额外 Python 库。

---

## HTTP API 一览

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/` | Web 首页 |
| GET | `/api/news` | 列表；支持 `category`、`favorite`、`start_date`、`end_date`、`keyword` 等查询参数（与实现一致） |
| POST | `/api/news` | 添加新闻；JSON：`url` 或 `urls`（字符串可含多行） |
| POST | `/api/analyze-site` | 站点分析；JSON：`{ "url": "https://...", "max_count": 5 }`（`max_count` 可选，1–50） |
| GET | `/api/news/<id>` | 单条详情（含正文） |
| DELETE | `/api/news/<id>` | 删除 |
| POST | `/api/news/<id>/refresh` | 重新生成摘要 |
| POST | `/api/news/<id>/favorite` | 切换收藏 |
| POST | `/api/news/<id>/tags` | 更新标签 |
| POST | `/api/news/<id>/category` | 手动分类 |
| POST | `/api/news/batch-delete` | 批量删除；JSON：`{ "ids": [...] }` |
| GET | `/api/stats` | 统计数据（总量、分类分布、近日趋势等） |
| GET | `/api/categories` | 已有分类列表 |
| GET | `/api/category-presets` | 预设分类（与 Qwen 提示一致） |
| GET / POST | `/api/llm-config` | 读取 / 保存大模型 API 配置（GET 不含明文 Key） |
| GET/POST | `/api/sources` | 新闻源配置（扩展用） |
| DELETE/POST | `/api/sources/<id>` 等 | 新闻源删除、启用切换 |

具体请求体与响应字段以 `app.py` 源码为准。

---

## 数据库表（概要）

- **`news`**：标题、URL（唯一）、正文、摘要、发布时间、创建时间、状态、收藏、标签、分类、阅读时长、质量分等。  
- **`news_sources`**：名称、URL、类型、是否启用等（供扩展，与「站点分析」入队逻辑可独立演进）。

---

## 已知限制

- 抓取依赖静态 HTML，**强依赖 JavaScript 渲染或需登录**的页面可能无法取得正文。  
- 站点分析对栏目结构差异大，**不保证**所有媒体站都能稳定发现足够条数；可改用首页 URL、调大条数或单条添加。  
- 部分站点有反爬策略，可能出现超时或空白内容。  
- Qwen 调用受配额与网络影响，失败时条目状态为 `failed`，可手动「重新生成摘要」。  
- 朗读音色与语言由**用户本机浏览器**决定，各浏览器表现可能不同。

---

## 依赖列表（`requirements.txt`）

```
flask==3.0.0
requests==2.31.0
beautifulsoup4==4.12.2
python-dotenv==1.0.0
```

---

## 文档修订说明

本文档随仓库维护；若接口或行为变更，请以 `app.py`、`models.py` 及前端 `templates/index.html` 中的实现为准。
