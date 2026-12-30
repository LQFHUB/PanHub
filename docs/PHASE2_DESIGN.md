# PanHub Phase 2 架构与契约设计

> 版本：0.2.0（Phase 2）
> 适用宿主：原生 MoviePilot v3.1.x（`package.v3.json` + `plugins.v3/panhub/`）
> 契约来源：Phase 2 调研与接口契约（B/D/E 节与 v2.1 补充修订）。

---

## 1. 架构与模块边界

```text
MoviePilot v3 宿主
   │ 配置 / 生命周期 / 定时任务 / FastAPI 路由 / post_message
   ▼
PanHub (__init__.py)
   ├── AssetStore (SQLite Schema v4)
   │      ├── Phase 1: assets / sync_runs / life_events / kv_store / ...
   │      └── Phase 2: transfer_history / subscriptions / subscription_hits
   │                   chart_subscriptions / chart_sync_logs
   ├── SearchService (search/aggregator.py)
   │      ├── PanSouSearchSource  ── POST {base}/api/search（kw 仅纯关键词）
   │      └── TelegramSearchSource ── GET https://t.me/s/<channel>?q=<kw>
   ├── TransferService (services/transfer.py)
   │      └── ProviderRegistry ──► P115Provider（share/snap + share/receive）
   ├── SubscriptionService (services/subscriptions.py)
   │      ├── 调用 SearchService 搜索（不拼年份）
   │      ├── 画质评分 / 集数洗版，写入 subscription_hits 去重
   │      └── 调用 TransferService.execute() 自动转存
   ├── ChartSubscriptionService (services/chart_subscriptions.py)
   │      ├── DoubanChartClient / TmdbChartClient（search/charts.py）
   │      ├── 闭区间过滤 → 自动创建/更新 subscriptions
   │      └── chart_sync_logs 同步日志
   └── 其它 Phase 1 服务（STRM / 直链网关 / 媒体刷新 / MediaWarp）
```

### 模块职责边界

| 模块 | 文件 | 职责 | 禁止事项 |
|:---|:---|:---|:---|
| 搜索域 | `search/` | 请求构建、HTTP 客户端、链接/提取码解析、标题/年份/季匹配、榜单抓取、聚合与缓存 | 不直接写 DB、不直接转存 |
| 115 驱动 | `providers/p115/` | `share/snap`、`share/receive`、`P115Provider.transfer()`、可选创建子目录 | 不实现删除/回收站、不移动已有文件 |
| 转存服务 | `services/transfer.py` | 账号/目录解析、去重、`transfer_history`、通知、成功后可选触发增量 STRM | 不写 115 协议细节 |
| 订阅服务 | `services/subscriptions.py` | 订阅 CRUD、命中入库与状态、画质洗版、统计与执行汇总 | 不直接调用 115 协议 |
| 榜单服务 | `services/chart_subscriptions.py` | 榜单 CRUD/预览/同步、自动建订阅、日志 | 不复制上游源码 |
| 插件入口 | `plugins.v3/panhub/__init__.py` | 服务装配、配置解析与脱敏合并、通知、28 个 REST API、定时任务、侧栏 | 不新增 `auth: none` 管理接口 |
| 前端 | `frontend/` + `plugins.v3/panhub/dist/assets/` | 三个侧栏整页组件与配置页，消费 REST API | 不自行携带 Token、不改后端契约 |

---

## 2. SQLite Schema v4

在 `core/asset_store.py` 中 `SCHEMA_VERSION = 4`，新增幂等 `_MIGRATION_4`（全部 `CREATE TABLE/INDEX IF NOT EXISTS`），v1/v2/v3 旧库按缺失版本自动升级，不重建库、不破坏性改表。

| 表 | 用途 | 关键约束 |
|:---|:---|:---|
| `transfer_history` | 转存历史（链接、提取码、账号、目标目录、状态、文件列表 JSON、订阅/命中关联、去重键） | 普通索引：创建时间、状态、账号、分享码、订阅 ID |
| `subscriptions` | 独立订阅（标题/原名/媒体类型/年份/季/TMDB/豆瓣 ID/来源/网盘类型/画质规则/状态/统计） | `dedupe_key` 部分唯一索引；`status` 与 `enabled` 联动 |
| `subscription_hits` | 订阅命中记录（链接、来源、大小、状态、关联转存） | `(subscription_id, dedupe_key)` 唯一；`ON DELETE CASCADE` |
| `chart_subscriptions` | 榜单订阅规则（source/chart_key/媒体类型/filters JSON/限额/自动订阅/同步状态） | `dedupe_key` 部分唯一索引 |
| `chart_sync_logs` | 榜单同步日志（状态、总数/新增/创建订阅/转存数、错误、明细 JSON、耗时） | `chart_id` 外键 `ON DELETE SET NULL` |

`dedupe_key` 稳定哈希规则：
- 订阅：`sha1(media_type|tmdb_id|douban_id|title.lower()|year|season)`
- 命中：`sha1(subscription_id|resource_type|share_code 或 去密码 URL)`
- 榜单：`sha1(source|chart_key|media_type|canonical_json(filters))`

---

## 3. 核心业务规则

### 3.1 搜索红线

1. **严禁拼接年份**：PanSou `POST /api/search` 的 `kw` 始终为纯片名/关键词；`year`、`season` 仅作为后置匹配过滤条件。
2. PanSou 自定义 `headers` / `token` / `extra_params` 由客户端合并，核心字段（`kw/refresh/res/src/cloud_types`）不可被扩展参数覆盖。
3. Telegram 频道名归一化后仅允许 `^[A-Za-z0-9_]{3,64}$`；提取 115 分享码与提取码来源顺序：URL 查询参数 → 正文标签 → 独占一行提取码（排除常见噪音）。
4. 搜索服务聚合结果统一去重、过滤（网盘类型/媒体类型/年份/季）并分页，单源失败不阻断其它源，返回源级诊断与错误。

### 3.2 115 转存与去重

1. 链接解析 → 选择账号（显式指定 / `default_account_id` / 首个启用且支持转存的账号）→ 解析目标目录（`target_dir_id` 优先，否则按媒体类型映射）。
2. `conflict_policy=skip`（默认）时，若存在同分享码、同账号、同目标路径的成功记录，写入 `status=skipped, duplicate=1` 历史并返回 `duplicate=true`。
3. 否则逐 `file_id` 调用 `share/receive`，写入成功/失败历史；失败保留可读错误并更新订阅命中为 `failed`。
4. 可选 `create_subdir` 按片名/季创建子目录；不删除、不移动已有文件。
5. `auto_strm_sync=true` 且转存成功时，仅触发对应账号的增量 STRM 同步（生成 `.strm`），不做硬链接/重命名/刮削；回调异常只记日志。

### 3.3 独立订阅与洗版

- 状态：`active`（`enabled=1`）、`paused` / `completed`（`enabled=0`）。
- 搜索关键词仅取 `title` 或显式 `keywords`，**绝不拼接年份**；`SearchRequest(year, season)` 用于后置匹配。
- 画质评分规则：分辨率 `4K/2160p > 1080p > 720p`；介质 `Remux/蓝光原盘 > WEB-DL > HDTV`；HDR/DV/高码率加权；可叠加 `prefer_4k` / `prefer_remux`。集数解析支持 `S01E01-E24`、`全24集`、`EP12` 等。
- 触发转存条件：首次命中，或 `quality_score` 更高，或（剧集）`episode_count` 更多；升级开关关闭时不再升级。
- 命中状态：`new` / `transferred` / `skipped_duplicate`（同链接重复）/ `skipped_lower_quality`（同等级或更低）/ `failed`。
- 同链接通过 `subscription_hits` 唯一键双去重；订阅执行更新 `run_count/hit_count/transferred_count/last_run_*`。

### 3.4 榜单订阅与过滤闭区间

- 来源：`douban`（默认 `search_subjects`，可选 `frodo` 且需 `douban_frodo_api_key`）与 `tmdb`（v3 API，可配置 `tmdb_api_base` 镜像与 `http_proxy`）。
- 统一过滤条件（规范化后参与 `dedupe_key`）：
  - `year_min` / `year_max`：**闭区间** `year_min <= year <= year_max`，任一侧可为 `None`；兼容别名 `min_year`。
  - `min_rating`：**浮点闭区间** `rating >= min_rating`；兼容别名 `min_vote`。
  - `allow_unrated`：默认 `false`，当 `min_rating > 0` 时过滤无评分条目；设为 `true` 放行。
  - `allow_missing_year`：默认 `false`，设置年份区间时过滤无年份条目；设为 `true` 放行（豆瓣尽力从标题/详情提取年份）。
  - `include_keywords` / `exclude_keywords` / `custom_url`（豆瓣自定义榜单，含 SSRF 域名白名单：仅 `douban.com` 子域或显式配置的 `douban_rsshub_base`）。
- 豆瓣预设：`movie-hot`、`movie-latest`、`movie-top`、`movie-top250`、`movie-weekly`、`movie-chinese`、`movie-western`、`movie-jpkr`、`movie-anime`、`tv-hot`、`tv-latest`、`tv-top`、`tv-anime`、`custom`（`movie-showing` 需 frodo 模式）。
- TMDB 预设：`trending`、`trending-movie`、`trending-tv`、`movie-popular`、`movie-top_rated`、`tv-popular`、`tv-top_rated`、`tv-on_the_air`、`tv_airing_today`、`discover-movie`、`discover-tv`。
- 同步：逐榜单写 `chart_sync_logs`（`running → success/partial/failed`），单条失败不中断其他榜单；自动创建/更新订阅时额外与订阅表及资产库（标题/年份匹配）去重，已入库资产可跳过。

### 3.5 配置解析与 `***` 脱敏防覆盖

- 新增配置段：`search`、`transfer`、`subscriptions`、`charts`、`notify`；默认值由 `PanHubConfig` 统一提供，前端 `createDefaultConfig()` 对齐。
- 脱敏键：既有 `accounts[].auth.cookie`、`gateway.sign_secret`、`media_refresh.api_key`；新增 `search.pansou_password`、`search.pansou_token`、`search.pansou_headers` 中键名小写包含 `authorization/cookie/token/secret/api-key/apikey/password/key` 的值、`charts.tmdb_api_key`、`charts.tmdb_bearer_token`、`charts.douban_frodo_api_key`、`notify.webhook_token`。
- `public_dict()` 对非空敏感值输出 `"***"` 并附 `*_masked: bool`。
- 配置保存合并：新值为 `None`、空串或含 `***` 时保留旧真实值；`pansou_headers` 按 header 名合并；请求缺失整个配置段时保留旧段，防止默认值清空。
- 通知出口 `_send_notification(title, text, mtype)`：优先宿主 `post_message`，缺失时按配置回退 `notify.webhook_url`（可带 Bearer Token），异常仅记日志不外抛。

---

## 4. REST API 清单

路由前缀：`/api/v1/plugin/PanHub`。除 `GET /direct-link/{token}` 为 `auth: "none"` 外，所有管理接口（含以下 28 个 Phase 2 接口）均为 `auth: "bear"`。统一响应：`{"code":0,"msg":"ok","data":{...}}`，失败 `{"code":非0,"msg":"...","data":...}`（HTTP 200）。

| # | 方法与路径 | 说明 | 主要错误码 |
|:---|:---|:---|:---|
| 1 | `GET /search/options` | 搜索源/网盘类型/上限选项 | 5001 |
| 2 | `POST /search/query` | 跨源搜索（年份仅后置过滤） | 400,4101,4102,4103,4104 |
| 3 | `POST /search/parse-link` | 解析分享链接 | 400,4201 |
| 4 | `POST /search/cache/clear` | 清空搜索缓存 | 5001 |
| 5 | `GET /transfer/options` | 转存账号与目标目录选项 | 5001 |
| 6 | `POST /transfer/preview` | 预览分享内容 | 400,4201,4202,4203 |
| 7 | `POST /transfer/execute` | 执行转存 | 400,4201..4207 |
| 8 | `GET /transfer/history` | 转存历史分页 | 400,5001 |
| 9 | `GET /transfer/history/{record_id}` | 转存历史详情 | 4404 |
| 10 | `POST /transfer/history/{record_id}/retry` | 重试转存 | 4404,4202,4203,4204,4206 |
| 11 | `DELETE /transfer/history/{record_id}` | 删除历史记录 | 4404 |
| 12 | `GET /subscriptions` | 订阅列表 | 400 |
| 13 | `POST /subscriptions` | 创建订阅 | 400,4301,4302 |
| 14 | `GET /subscriptions/{sub_id}` | 订阅详情与最近命中 | 4404 |
| 15 | `POST /subscriptions/{sub_id}` | 局部更新订阅 | 400,4301,4302,4404 |
| 16 | `DELETE /subscriptions/{sub_id}` | 删除订阅 | 4404 |
| 17 | `POST /subscriptions/{sub_id}/run` | 立即执行单个订阅 | 4404,4303 |
| 18 | `POST /subscriptions/run` | 批量执行订阅 | 400,4303 |
| 19 | `GET /subscriptions/{sub_id}/hits` | 订阅命中分页 | 4404 |
| 20 | `GET /charts/catalog` | 榜单目录 | 5001 |
| 21 | `POST /charts/preview` | 榜单预览（闭区间过滤） | 400,4501,4502,4503,4504 |
| 22 | `GET /charts/subscriptions` | 榜单订阅列表 | 5001 |
| 23 | `POST /charts/subscriptions` | 创建榜单订阅 | 400,4501,4502,4505 |
| 24 | `POST /charts/subscriptions/{chart_id}` | 局部更新榜单订阅 | 400,4404,4501,4502 |
| 25 | `DELETE /charts/subscriptions/{chart_id}` | 删除榜单订阅 | 4404 |
| 26 | `POST /charts/subscriptions/{chart_id}/run` | 立即抓取单个榜单 | 4404,4503,4504,4505 |
| 27 | `POST /charts/sync` | 批量同步榜单 | 400,4503,4504,4505 |
| 28 | `GET /charts/logs` | 同步日志分页 | 400 |

`GET /overview` 在保持 Phase 1 字段兼容的前提下新增 `phase2` 统计对象：`transfer_history_total`、`subscriptions_total`、`subscription_hits_total`、`chart_subscriptions_total`、`last_transfer_at`、`last_chart_sync_at`。

定时任务扩展：`get_service()` 在既有三项后按条件追加 `PanHub_SubscriptionRun`（`subscriptions.enabled`）与 `PanHub_ChartSync`（`charts.enabled`），`_scheduler_job_ids` 同步扩展并在 `stop_service()` 清理。

---

## 5. 侧边栏联邦加载链路

`get_sidebar_nav()` 在插件启用时精确返回三项：

| nav_key | 标题 | section / permission | order | 宿主路由 | 联邦组件 |
|:---|:---|:---|:---|:---|:---|
| `main` | PanHub 网盘中枢 | `system` / `manage` | 30 | `#/plugin-app/PanHub/main` | `./AppPage` |
| `search` | 网盘资源搜索 | `discovery` / `discovery` | 31 | `#/plugin-app/PanHub/search` | `./AppPageSearch` |
| `subscribe` | 网盘订阅 | `subscribe` / `subscribe` | 32 | `#/plugin-app/PanHub/subscribe` | `./AppPageSubscribe` |

加载链路：

```text
MoviePilot 宿主侧边栏
  └─ get_sidebar_nav() → nav_key
       └─ 宿主按规则解析联邦组件：
            main      → ./AppPage
            非 main   → ./AppPage{PascalCase(nav_key)}
                        search    → ./AppPageSearch
                        subscribe → ./AppPageSubscribe
       └─ 读取 Plugins/PanHub/dist/assets/remoteEntry.js（vite federation, format=esm）
       └─ 注入 props: api / pluginId="PanHub" / navKey
       └─ 前端 createPanHubClient(props.api) 调用 plugin/PanHub/<path>
```

`frontend/vite.config.js` 的 `exposes` 精确包含：`./Page`、`./Config`、`./Dashboard`、`./AppPage`、`./AppPageSearch`、`./AppPageSubscribe`。`AppPage` 提供概览/搜索/独立订阅/榜单订阅四大视图切换；`AppPageSearch` 默认直达搜索与转存；`AppPageSubscribe` 默认直达独立订阅与榜单订阅。配置页敏感字段以密码输入并通过 `POST /config` 回传，`"***"` 由后端保留原值。
