# PanHub v0.3.0 设计与问题修复说明

本文档记录 PanHub `v0.3.0` 针对实机反馈问题的根因分析、解决方案与架构设计。接口字段以实际契约（`/discover/meta`、`/discover`、`/poster-proxy`、`/auth/p115/qrcode*`）为准；文档中不包含任何个人地址、密码、Token 或 Cookie。

---

## 一、版本概览

v0.3.0 聚焦三类实机问题：

1. **115 扫码登录扫不了码**（功能缺陷）
2. **插件信息架构与排版杂乱**（配置页、概览页、侧边栏层级不清、满屏技术字段）
3. **缺少直接的豆瓣 / TMDB 影视榜单大厅**（无法按电影 / 剧集与地区 / 年代 / 评分 / 类型实时筛选，也无法从榜单直接搜网盘转存）

对应交付：

- 后端：纯 HTTP 115 扫码协议实现、豆瓣 / TMDB 多维发现服务、只读海报代理（含 SSRF 防护）、`discover_custom` 自动榜单订阅闭环、侧边栏导航精简。
- 前端：影视榜单大厅、搜网盘转存弹窗、订阅管理双子标签、配置页 5 分组 + 高级设置折叠、概览驾驶舱、高清白底二维码弹窗与统一深浅色样式。

---

## 二、三大实机问题根因与解决方案

### 问题 1：115 扫码登录扫不了码

**根因**

- 旧版扫码实现依赖可选 Python 包 `p115client`（及 Python `qrcode`）生成二维码图片；运行时容器未安装这些依赖时，返回的是占位内容或无效图片，前端无法展示可扫二维码。
- 前后端对会话字段（`session_id`、`qr_content`、`qr_image_base64`、`status`、`expires_at` 等）约定不完整，且旧状态名（`pending/failed`）与前端预期不一致。
- 115 扫码状态接口本身是长轮询语义；后端直接透传或超时抛错，容易产生 500 或误报错误态，导致前端轮询中断。
- 前端二维码展示未保证高对比度白底与 Quiet Zone，深色模式下容易黑底低对比，115 App 识别失败。

**解决方案**

- **后端零脆弱依赖**：改用 `httpx` 纯 HTTP 直连 115 官方扫码接口，`p115client` 仅保留可选兼容；Python `qrcode` 不存在时不再伪造图片，而是返回真实 `qr_content` 并将 `qr_image_base64` 置空，由前端本地渲染二维码。
- **统一契约字段与状态映射**：后端将内部状态映射为 `waiting / scanned / confirmed / expired / canceled / error`；长轮询单次调用使用 5 秒短超时，超时或空响应统一返回 `waiting`，保证前端 2 秒平滑轮询。
- **支持多终端选择**：新增 11 种 `client_type`（默认 `alipaymini`，非法值自动规范化回退），降低互踢风险。
- **前端高清白底二维码**：使用本地 `qrcode` npm 包将 `qr_content` 渲染为高对比度 PNG DataURL（纯白底 `#FFFFFF`、纯黑码 `#000000`、24px 以上 Quiet Zone，深色模式下强制白底卡片），仅在渲染异常时回退 `qr_image_base64`。

### 问题 2：功能与排版杂乱、看不懂

**根因**

- 配置页将数十个底层工程字段平铺在长页面中，普通用户无法快速定位核心配置。
- 概览页堆积技术字段与调试信息，缺少状态优先级。
- 侧边栏入口文案与定位不直观，三页视觉风格与头部结构不统一。

**解决方案**

- 配置页收束为 5 个直觉分组：**网盘账号 / STRM 与刷新 / 302 与 MediaWarp / 搜索与转存 / 榜单与通知**；并发、超时、重试退避、CIDR、缓存条数、签名密钥、Cron 高级表达式、防抖秒数等工程参数统一收进各分组底部可折叠「高级设置」。
- 概览页改为极简状态驾驶舱：4 枚统一高度指标卡（账号 / STRM 资产 / 订阅 / 302 与 MediaWarp）+ 一行快捷操作 + 最近任务概览。
- 统一视觉规范：基于 Vuetify 主题语义变量（`surface`、`on-surface`、`primary`、边框变量）实现深浅色自适应，卡片圆角 `12px`，统一 12 / 16 / 20px 步进间距，页面顶部保持单行简洁 Header。

### 问题 3：侧边栏缺少豆瓣 / TMDB 影视榜单大厅

**根因**

- 旧版 `main` 入口是 PanHub 网盘中枢/概览页，用户无法直接浏览豆瓣与 TMDB 榜单；已有榜单订阅仅支持按固定榜单 + 年份区间 + 最低评分抓取，缺乏实时多维筛选与海报墙。
- 浏览器直接加载豆瓣海报域会触发 403 防盗链，导致海报裂图。
- 未配置插件级 TMDB API Key 时直接报错，而非复用宿主配置。

**解决方案**

- 侧边栏 `main` 入口改为「影视榜单」，直接渲染榜单大厅；`search` 改为「网盘搜索」，`subscribe` 改为「订阅管理」（追更订阅 + 自动榜单两个子标签）；三个联邦入口名称（`./AppPage`、`./AppPageSearch`、`./AppPageSubscribe`）保持兼容。
- 新增 `GET /discover/meta`、`GET /discover`、`GET /poster-proxy` 与 `discover_custom` 自动榜单订阅支持，形成「筛选浏览 → 搜网盘转存 → 订阅追更 / 存为自动榜单」闭环。
- 海报统一走后端只读代理并附带日级缓存头，解决防盗链裂图并满足 SSRF 安全要求。
- TMDB 配置按「插件配置优先、宿主 `app.core.config.settings` 兜底」读取，宿主的 `TMDB_API_KEY / TMDB_API_DOMAIN / TMDB_IMAGE_DOMAIN / PROXY` 在安全 try/except 中复用；插件与宿主均未配置时返回 `configured: false` 与中文引导，不抛 500。

---

## 三、115 扫码协议架构

### 3.1 终端类型枚举

前后端统一使用以下 `client_type`（默认 `alipaymini`，非法值自动规范化回退）：

`alipaymini`（支付宝小程序，推荐、不互踢）、`wechatmini`（微信小程序）、`115android`、`115ios`、`115ipad`、`web`、`tv`、`os_windows`、`os_mac`、`os_linux`、`harmony`。

### 3.2 后端状态机（`providers/p115/auth.py`）

```text
P115QRLoginManager
  ├─ generate_qr(client_type) ──► GET https://qrcodeapi.115.com/api/1.0/web/1.0/token
  │     解析 uid / time / sign / qrcode（桌面 UA）
  │     qrcode 为空时回退 https://115.com/scan/dg-{uid}
  │     可选：若本机安装 Python qrcode 则生成 PNG base64，否则 qr_image_base64=""
  ├─ poll_status(session) ─────► GET https://qrcodeapi.115.com/get/status/
  │     参数 uid / time / sign，单次 5s 超时
  │     超时、data={}、status=0 ──► waiting
  │     status=1 ──► scanned；status=2 ──► 换 Cookie；-1 ──► expired；-2 ──► canceled
  ├─ exchange_cookie(client_type, uid) ──► POST https://passportapi.115.com/app/1.0/{client_type}/1.0/login/qrcode
  │     form: account={uid}&app={client_type}
  │     从 data.cookie 提取 UID / CID / SEID（含可选 KID）
  │     强制校验 UID / CID / SEID 非空后拼装 Cookie
  └─ cancel(session) ──► 本地标记 canceled
```

补充说明：

- 保持 `client.call` 旧版注入兼容与 `offline=True` 本地状态机模式，便于单元测试与离线环境。
- 会话保存 `uid / time / sign / qrcode / client_type / expires_at` 等元信息，TTL 约 300 秒；轮询接口不返回 Cookie 原文。

### 3.3 API 契约与落盘

| 端点 | 方法 | 说明 |
| --- | --- | --- |
| `/auth/p115/qrcode` | POST | 请求体 `account_id?` / `name?` / `client_type?`；响应 `session_id / provider=115 / account_id / name / client_type / uid / qr_content / qr_image_base64 / status=waiting / expires_at / expires_in / message` |
| `/auth/p115/qrcode/{session_id}` | GET | 响应 `session_id / provider / client_type / status / message`；`confirmed` 时追加 `account_id / account_name / user_id`（不泄漏 Cookie） |
| `/auth/p115/qrcode/{session_id}/cancel` | POST | 响应 `status=canceled` 与中文提示 |

确认成功（`status=2`）后，后端自动绑定已有账号或新建账号、落盘 Cookie、刷新账号元信息；手机端与前端均不接触完整 Cookie 原文。

### 3.4 前端扫码体验

- 选择登录终端 → 生成二维码（当前端已给出 `qr_content` 时用 `qrcode` 包本地渲染）→ 2 秒轮询状态。
- 状态徽章展示：等待扫码（含倒计时）/ 已扫码请在手机确认 / 登录成功 / 已过期（蒙层 + 重新生成）。
- 二维码区域**唯一允许硬编码配色**：固定纯白背景、纯黑码、足够白边，确保任意主题下可一秒扫描。
- 弹窗关闭或取消时清理定时器并调用取消接口。

---

## 四、豆瓣 / TMDB 多维发现与海报代理设计

### 4.1 发现元数据与查询契约

- `GET /discover/meta` 返回 `sources`（豆瓣 / TMDB）、`media_types`（电影 / 剧集）、`sorts`（近期热门 / 高分优先 / 最新上映）、`regions`（标准化地区枚举）、`years`（具体年份 + 年代区间 + 更早）、`ratings`（0 / 6.0 / 7.0 / 7.5 / 8.0 / 8.5 / 9.0）、`genres.movie` 与 `genres.tv` 独立中文类型列表，以及 `tmdb_configured` 与 `tmdb_source`（`plugin | host | none`）。
- `GET /discover` 支持 `source`、`media_type`、`region`、`year`、`year_min` / `year_max`（优先级高于 `year`）、`min_rating`、`genre`、`sort`、`page`、`page_size`（默认 20，最大 40）。
- 每条结果生成标准 `poster_proxy_url = /api/v1/plugin/PanHub/poster-proxy?url=...`；响应包含 `subscribed` 标记（按 `douban_id` / `tmdb_id` 或规范化标题匹配现有独立追更订阅）。

### 4.2 豆瓣数据源

- 主接口：`movie.douban.com/j/new_search_subjects`，映射标签（电影 / 电视剧）、类型、地区、年代（含 `2010s / 2000s / 1990s / earlier` 与自定义闭区间）、评分范围、排序与分页。
- 降级接口：主接口失败时切换 `m.douban.com/rexxar/api/v2/{movie|tv}/recommend`（`tags=全部` + `sort` + `score_range`）。
- 附带请求 UA / Referer 与内存 TTL 缓存（约 300 秒、最多 128 条），避免对上游造成高频请求。

### 4.3 TMDB 数据源

- 使用 `/discover/movie` 与 `/discover/tv`：地区映射 `with_origin_country`（`EU` 聚合为 `GB|FR|DE|IT|ES`）、中文类型映射到 Genre ID、电影使用 `primary_release_date` 区间、剧集使用 `first_air_date` 区间、最低分 `vote_average.gte`、按评分排序时自动补 `vote_count.gte=50`，并带 TTL 缓存。
- 配置读取顺序：插件 `charts.tmdb_api_key` / `tmdb_bearer_token` / 自定义基址优先；未配置时安全读取 MoviePilot 宿主设置；均缺失时返回 HTTP 200、`configured=false`、`items=[]` 与中文 `setup_hint`。

### 4.4 海报代理安全防护（`GET /poster-proxy`）

- **鉴权方式**：浏览器 `<img>` 无法附带 Bearer Token，该端点在 `get_api()` 中显式 `allow_anonymous: True`（`auth: none`），但仅允许只读 GET 图片，不暴露任何写操作或敏感信息。
- **协议与域名白名单**：仅允许 `https://`；严格域名白名单 `*.doubanio.com`、`image.tmdb.org`、`media.themoviedb.org`，以及宿主配置 `TMDB_IMAGE_DOMAIN` 时的精确域名；拒绝 IP 字面量。
- **SSRF 防护**：解析后的地址若属于内网 / 环回 / 链路本地 / 保留网段一律拒绝；不跟随重定向（`follow_redirects=False`），避免跳转绕过白名单。
- **响应约束**：仅接受 `Content-Type: image/*`；响应体上限 5MB；豆瓣域自动附带 `Referer: https://movie.douban.com/` 与桌面 UA。
- **缓存与返回**：成功时返回图片字节并附 `Cache-Control: public, max-age=86400`。

### 4.5 一键联动闭环

- **搜网盘**：卡片「搜网盘」原地弹出搜索转存弹窗，调用既有 `POST /search/query`，`keyword` 始终为纯片名（**绝不拼接年份**），`media_type` 透传用于预选电影 / 剧集目录；结果行内一键转存至 115。
- **订阅追更**：卡片可一键创建独立追更订阅，榜单结果同步回显已订阅角标。
- **存为自动榜单**：顶部按钮将当前 `source / media_type / filters{region, year, year_min, year_max, min_rating, genre, sort}` 保存为 `chart_id/chart_key = "discover_custom"` 的自动榜单订阅；`ChartSubscriptionService` 同步时直接复用 `DiscoverService` 结果并跳过本地二次过滤，在「订阅管理 → 自动榜单」中可展示、编辑、手动运行与删除。

---

## 五、前端信息架构重排要点

### 5.1 侧边栏三入口

| nav_key | 标题 | 图标 | 联邦入口 | 说明 |
| --- | --- | --- | --- | --- |
| `main` | 影视榜单 | `mdi-movie-filter-outline` | `./AppPage` | 影视榜单大厅（豆瓣 / TMDB × 电影 / 剧集） |
| `search` | 网盘搜索 | `mdi-cloud-search-outline` | `./AppPageSearch` | 跨源搜索与一键转存工作台 |
| `subscribe` | 订阅管理 | `mdi-bookmark-check-outline` | `./AppPageSubscribe` | 追更订阅 + 自动榜单双子标签 |

### 5.2 榜单大厅与搜索页

- 顶部单行工具栏：数据源切换、电影 / 剧集大 Tab、存为自动榜单、刷新；筛选条件切换带请求序号防并发竞态，并回到第 1 页。
- 多维筛选面板：类型、地区、年代、评分 4 行胶囊筛选 + 排序与重置，移动端可折叠。
- 响应式 2:3 海报墙：骨架屏、破图占位、评分徽章、已订阅角标、片名两行截断、年份 / 地区 / 集数副标题与「搜网盘 / 订阅」双动作按钮；TMDB 未配置时展示友好引导空态。
- 搜索页去除冗余外层卡片，聚合为单行页头 + 聚焦搜索栏 + 紧凑过滤条，转存历史收纳至右上角弹窗。

### 5.3 配置页与概览页

- 配置页 5 分组 + 高级设置折叠，保留全部既有配置字段与敏感字段 `***` 占位回传机制，保存时不被空值覆盖。
- 概览页 4 枚指标卡 + 快捷操作条 + 最近任务列表；Dashboard 卡片与概览页风格统一。
- 共享样式集中在 `frontend/src/styles/panhub.css`，全部使用 Vuetify 主题语义变量，禁止写死单一主题配色；二维码白底框为例外。

---

## 六、兼容性与安全约定

- 版本号同步：`package.v3.json`、`plugins.v3/panhub/pyproject.toml`、`PanHub.plugin_version` 与单元测试断言均保持 `0.3.0` 一致。
- 所有 GET API 与配置输出中的 Cookie、密钥、API Key、Token 保持脱敏（`***`）；`TMDB_API_KEY` 等宿主配置仅在插件后端读取使用，不回传前端。
- 仓库与文档中所有外部地址均为公开占位或官方公共域名，**不包含个人内网地址、个人路径、真实密码、Token 或 Cookie**。
- 前端产物提交在 `plugins.v3/panhub/dist/assets/`，通过 `cd frontend && npm run build` 重新生成。

---

## 七、验证摘要

- 后端单元与契约测试：`python3 -m pytest -q` 全量通过（包含新增的 115 扫码状态机 / Cookie 校验 / 豆瓣与 TMDB 参数映射与降级 / 宿主 Key 复用 / `discover_custom` 订阅同步 / 海报代理白名单与 SSRF 测试）。
- 插件版本与卫生测试：`python3 -m pytest tests/test_plugin_v3_and_hygiene.py -q` 通过。
- 前端构建：`cd frontend && npm run build` 成功产出 `remoteEntry.js` 及全部联邦模块。
- 实机只读探针（已脱敏）：115 扫码 token 接口可返回真实 `uid` 与二维码链接；豆瓣电影与剧集发现可返回带海报代理 URL 的真实条目。
