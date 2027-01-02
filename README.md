# PanHub（网盘影视中枢）

PanHub 是面向 **MoviePilot v3** 的开源多网盘一体化插件：Phase 1 内置 115 网盘驱动，提供多账号管理、扫码 / Cookie 登录、每日签到、STRM 全量与增量同步、302 直链网关、媒体库局部刷新与 MediaWarp 托管；Phase 2 新增 PanSou / Telegram 跨源资源搜索、115 转存与去重历史、独立订阅与画质洗版、豆瓣 / TMDB 榜单订阅（年份区间 + 最低评分）；v0.3.0 彻底修复 115 免依赖多终端扫码登录，新增侧边栏「影视榜单大厅」，并全面重构配置页、概览页与侧边栏信息架构；v0.4.x 修复 115 签到、目录选择器、宿主日志桥接与 Emby 复用；v0.5.0 完成全量实机端到端协议根治（115 路径解析 / 加密直链流式代理 / 签到数字 UID / 生活事件 `behavior/detail`、MediaWarp 0.1.12 真实 Schema 与 `-config`、PanSou 与宿主 Emby 私网放行、豆瓣/TMDB 多维筛选与连续分页）及 MoviePilot「探索」风格 5–7 列紧凑海报墙与全站 UX 重构；v0.6.0 修复 115 路径分隔符清洗与重名消歧，并落地 Phase 3 多网盘安全级联同步删除（默认关闭、Dry-Run 预览、受保护根目录、同步抑制、冷却防循环、滑动窗口熔断与完整审计日志）；v0.7.0 修复 302 直连播放：STRM 使用跨重启稳定签名标识、播放时按实际播放器 UA 通过 115 官方客户端加密接口换取短时 CDN 地址并纯 302 直连（不再静默切换到 NAS 流式中转），修复旧过期 STRM 增量同步跳过，并自动补齐内置 MediaWarp `HTTPStrm.FinalURL` 与已配置 STRM/硬链路径 `PrefixList`。

- 许可证：**GPL-3.0-or-later**（完整文本见 [`LICENSE`](LICENSE)，第三方致谢见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)）
- Phase 1 架构与接口契约：[`docs/PHASE1_DESIGN.md`](docs/PHASE1_DESIGN.md)
- Phase 2 架构与契约设计：[`docs/PHASE2_DESIGN.md`](docs/PHASE2_DESIGN.md)
- v0.3.0 设计与问题修复说明：[`docs/V03_DESIGN.md`](docs/V03_DESIGN.md)
- v0.4.0 设计与实现说明：[`docs/V04_DESIGN.md`](docs/V04_DESIGN.md)
- 插件版本：`0.9.2`
- 开源仓库：<https://github.com/LQFHUB/PanHub>

## 功能特性

- **多网盘统一抽象**：`CloudProvider` 契约 + `ProviderRegistry` 注册表，按 `provider_id` 扩展新网盘驱动；Phase 1 首发内置 `p115`。
- **多账号与凭据安全**：支持 Cookie 导入校验、115 扫码登录、账号启停与空间信息刷新；所有管理接口与配置输出中的 Cookie / 密钥 / API Key **严格脱敏**，不落前端、不回传原文。
- **每日自动签到**：115 签到服务自动去重并持久化当日结果，可通过控制台或定时任务触发。
- **STRM 全量与增量同步**：按目录映射扫描云端媒体文件，生成安全受控的本地 `.strm` 文件并维护 SQLite 资产库；仅清理本插件管理的孤立 STRM，**绝不删除网盘远端文件**。
- **生活事件实时联动**：后台监听网盘变更事件，去重后实时更新本地 STRM 与资产索引。
- **302 直链网关**：HMAC-SHA256 短时签名 token + 短期直链缓存，`GET /direct-link/{token}` 以 `auth: none` 对外提供 302 跳转；失败时返回受控错误响应。
- **媒体库局部刷新**：路径防抖合并后通知 Emby / Jellyfin / Plex / fnOS 或自定义 Webhook（可选前缀映射）。
- **MediaWarp 托管**：独立模板渲染脱敏 YAML 配置，支持状态探测、启停、重启、配置预览与写入；不内嵌、不再分发 MediaWarp 源码。
- **原生 MoviePilot v3 扩展点**：`get_api()`、`get_service()`、`get_sidebar_nav()`、`get_dashboard_meta()` / `get_dashboard()`、`get_command()`、`get_render_mode()` 全部接入宿主生态。

### Phase 2 新增能力

- **跨源搜索聚合**：支持 PanSou（`/api/search`，可配置自定义 Header/Token/扩展参数）与 Telegram 公开频道抓取；**年份/季仅作为后置匹配过滤，绝不拼接进搜索关键词**（PanSou 的 `kw` 始终为纯片名/关键词）；统一解析 115 分享码与提取码，合并去重并支持缓存。
- **115 分享预览与转存**：`share/snap` 预览 + `share/receive` 逐个 `file_id` 转存；支持按媒体类型选择目标目录、可选创建安全子目录、`skip/overwrite/allow` 冲突策略、转存历史与失败重试；可配置转存成功后触发对应账号的增量 STRM 同步（仅生成 `.strm`，不做硬链接/重命名/刮削）。
- **独立订阅与洗版**：支持关键词/媒体订阅 CRUD、立即执行与 Cron 自动追更；从标题/标签评估画质评分与集数，仅在首次命中、更高画质或更多集数时触发转存，其余记录为重复/低画质跳过；支持 `active / paused / completed` 状态。
- **豆瓣 / TMDB 榜单订阅**：内置豆瓣热门/高分/最新等榜单与 TMDB 趋势/热门/高分/发现等榜单；支持 **年份闭区间（`year_min` ~ `year_max`）**、**最低评分（`min_rating`）**、无评分/无年份放行策略与关键词包含/排除；同步自动创建订阅并记录同步日志。
- **侧边栏三入口**：`main`（PanHub 网盘中枢）、`search`（网盘资源搜索）、`subscribe`（网盘订阅），宿主分别按 `./AppPage`、`./AppPageSearch`、`./AppPageSubscribe` 联邦加载。
- **配置与密钥脱敏扩展**：`search.pansou_password`、`search.pansou_token`、`search.pansou_headers` 中的敏感请求头、`charts.douban_frodo_api_key`、`notify.webhook_token` 均以 `***` 回传并在保存时防覆盖；TMDB 凭据统一复用 MoviePilot 系统设置，旧版 `charts.tmdb_api_key` / `charts.tmdb_bearer_token` 仅保留兼容占位、不再作为生效配置。

### v0.3.0 新增能力

- **侧边栏三大核心入口**：`影视榜单大厅`（默认入口，豆瓣 / TMDB × 电影 / 剧集海报墙）、`网盘搜索`（跨源搜索与一键转存工作台）、`订阅管理`（追更订阅与自动榜单双子标签），三页共享统一视觉规范与简洁头部。
- **115 免依赖多终端扫码登录**：后端不依赖 `p115client` 或 Python `qrcode` 库，纯 HTTP 对接 115 官方扫码协议，支持支付宝 / 微信小程序、安卓 / iOS / iPad、网页、TV、Windows / macOS / Linux 与鸿蒙等 11 种登录终端；前端使用 `qrcode` 包本地渲染高清纯白底黑码二维码（深色模式同样保证白底与 Quiet Zone），轮询超时平滑保持等待态，确认后自动校验并落盘账号。
- **影视榜单多维实时筛选与海报代理**：电影 / 剧集严格分离，支持地区、年代（含年代区间与自定义 `year_min` / `year_max`）、最低评分、类型与排序实时筛选；海报统一走插件 `poster-proxy` 只读图片代理（严格域名白名单、SSRF 防护、不跟随重定向、`image/*` 类型与 5MB 上限、`Cache-Control` 日级缓存）；卡片支持一键搜网盘转存与一键保存为自动榜单订阅（`discover_custom`）。
- **TMDB 自动复用宿主配置**：自动复用 MoviePilot 系统设置中的 `TMDB_API_KEY`（及宿主可选镜像 `TMDB_API_DOMAIN` / `TMDB_IMAGE_DOMAIN` 与 `PROXY_HOST`）；宿主未配置时返回友好中文引导，不抛 500。
- **配置页 5 分组 + 高级设置折叠**：配置页收束为「网盘账号 / STRM 与刷新 / 302 与 MediaWarp / 搜索与转存 / 榜单与通知」5 个直觉分组，进阶工程参数统一折叠进各分组底部「高级设置」；概览页改为极简状态驾驶舱（指标卡 + 快捷操作 + 最近任务），消除满屏技术字段。

### v0.4.0 新增能力

- **115 签到协议修复**：签到改走 `proapi.115.com/android/2.0/user/points_sign` 真实协议，先 GET 查询当日状态、未签到再以「UID + 时间戳」SHA1 token 签名 POST 领取；当日已签到按幂等成功返回，Cookie 失效 / 风控 / 超时均给出明确中文原因，单账号签到执行超时调整为 60 秒避免请求挂起。
- **账号信息与空间 / 生活事件热同步**：账号刷新改用 `user/info` 获取昵称、VIP 与 UID，并通过 `files/index_info` 读取真实空间配额（失败回退用户信息内字段）；新增 / 扫码 / 导入 / 删除账号后热更新 `LifeEventWatcher.update_accounts`，保留既有同步游标与去重窗口，无需重启插件即可生效。
- **网盘与本地可视化目录选择器**：`CloudProvider` 新增 `list_dirs` 契约，`P115Provider` 纯 HTTP 列举文件夹并自动处理排序不兼容回退（`aps.115.com/natsort/files.php`）；新增 `GET /browse/cloud` 与 `GET /browse/local`（均为 `auth: bear`），支持面包屑、分页、仅返回目录、当前层筛选、动态 `quick_roots`；本地浏览严格拦截空字节、反斜杠、相对路径、盘符注入与 `..` 路径穿越，不暴露个人路径。前端 `DirectoryPickerDialog.vue` 已接入配置页、订阅管理、网盘搜索与快捷转存弹窗等全部目录输入场景。
- **固定宽高零跳动与紧凑精致 UI**：配置弹窗与插件主页面统一 `.panhub-modal-shell` 固定宽高壳层（桌面 `76vh` / 最小 `620px`，移动端 `85vh`），头部 / 标签 / 主体独立滚动区 / 底部固定，加载与错误态不再撑高抖动；`.panhub-ui` 作用域内统一 34px 紧凑输入框、8px 圆角与 13px 字号，严格限定命名空间，零宿主全局样式污染。
- **TMDB 配置直接复用 MoviePilot 宿主**：插件内不再要求单独填写 TMDB API Key / Bearer Token；自动读取 MoviePilot 系统设置中的 `TMDB_API_KEY`、`TMDB_API_DOMAIN`、`TMDB_IMAGE_DOMAIN` 与 `PROXY_HOST`（未配置时回退宿主 `PROXY`）。配置页仅展示只读状态（已就绪 / 未配置）并在未配置时提示前往 MoviePilot 系统设置，旧字段保留向后兼容但不参与生效。

## 架构概览

### MoviePilot v3 原生插件布局

```text
.
├── package.v3.json                  # 插件索引（键 = 插件类名 PanHub）
├── icons/panhub.png                 # 插件图标（128x128）
├── docs/PHASE1_DESIGN.md            # Phase 1 架构与接口契约
├── docs/PHASE2_DESIGN.md            # Phase 2 架构与契约设计
├── docs/V03_DESIGN.md               # v0.3.0 问题根因、扫码协议、榜单发现与安全设计
├── docs/V04_DESIGN.md               # v0.4.0 签到协议、目录选择器、固定壳层 UI 与 TMDB 宿主复用设计
├── frontend/                        # Vue 3 模块联邦前端源码（仅本地构建）
└── plugins.v3/panhub/
    ├── __init__.py                  # PanHub(_PluginBase)：生命周期、API、服务、导航、命令
    ├── pyproject.toml               # 插件工程与可选依赖声明
    ├── requirements.txt             # pydantic / httpx / PyYAML 等运行时依赖
    ├── core/                        # 配置/领域模型、CloudProvider 契约、注册表、SQLite 资产库（Schema v5）
    ├── search/                      # Phase 2：PanSou / Telegram 搜索、链接解析、匹配与榜单客户端
    ├── providers/p115/             # 115 驱动：限流客户端、认证/扫码、签到、分享预览与转存
    ├── gateway/                    # 302 直链网关、MediaWarp 托管与 YAML 渲染
    ├── services/                   # STRM 同步、生活事件、媒体刷新、转存/订阅/榜单服务
    └── dist/assets/                # 提交入库的前端模块联邦产物（remoteEntry.js 等）
```

- 插件入口稳定导入：`from app.sdk.plugin import _PluginBase`；离线与单元测试环境自动回退到最小兼容基类，保证可导入、可测试。
- 元数据以 `package.v3.json` 为权威：类名 `PanHub`、目录名 `panhub`、`plugin_version` 与索引 `version` 保持同步。
- 不声明已废弃的旧 v2 类属性（`plugin_config_prefix` / `auth_level` / `plugin_label`）。

### 数据流与服务协作

```text
MoviePilot v3 宿主
   │  配置 / 生命周期 / 定时任务 / 路由挂载
   ▼
PanHub (__init__.py)
   ├── AssetStore (SQLite: 资产、同步游标、签到状态、KV)
   ├── ProviderRegistry ──► P115Provider（可扩展其他 CloudProvider）
   ├── DirectLinkGateway（token 签发/验签、直链缓存）
   ├── StrmSyncService ◄── LifeEventWatcher / 定时任务 / API 触发
   ├── MediaRefreshService ◄── StrmSyncService 变更路径通知
   ├── MediaWarpManager（可选外部进程托管 + 配置渲染）
   ├── SearchService（PanSou / Telegram 聚合、链接解析、缓存）
   ├── TransferService（预览/转存/去重/历史）──► CloudProvider.transfer()
   ├── SubscriptionService（订阅 CRUD、命中入库、画质洗版）
   └── ChartSubscriptionService（豆瓣/TMDB 榜单抓取、自动建订阅、同步日志）
```

### 多网盘驱动扩展机制

1. 在 `plugins.v3/panhub/core/provider.py` 的 `CloudProvider` 契约下实现新驱动（能力声明、认证、目录/路径、直链、扫码、签到、增量事件等）。
2. 在插件初始化时向 `ProviderRegistry` 注册：`registry.register("<provider_id>", YourProvider, overwrite=True)`。
3. 在配置的 `accounts[].provider` 与 `strm_mappings[].provider` 中引用新的 `provider_id`；前端按 `provider` 字段驱动多账号/映射选择。
4. 新驱动能力缺失时，STRM 同步、生活事件与直链网关会按能力声明优雅降级，不影响其他驱动运行。

## 安装与配置

### 通过 MoviePilot 插件市场安装

1. 在 MoviePilot v3 的插件市场源中配置本仓库地址 `https://github.com/LQFHUB/PanHub/`（以 `/` 结尾），刷新市场后安装 `PanHub`。
2. 或在本地开发环境将仓库挂载为本地插件源，同步到宿主运行目录 `app/plugins/panhub/`（请勿直接修改宿主运行目录中的副本）。
3. 安装后在插件配置页完成：
   - `enabled`：插件总开关；
   - **账号**：新增账号后导入 115 Cookie（`UID` / `CID` / `SEID`），或使用「115 扫码登录」并选择登录终端（默认支付宝小程序，推荐且不互踢）扫码绑定；
   - **STRM 映射**：配置云端远端路径 → 本地 STRM 目录、媒体类型、扩展名过滤、URL 模式与冲突策略；网盘目录与服务器本地目录均可通过可视化目录选择器逐级浏览 / 面包屑跳转 / 当前层筛选选定（本地模式提供通用快捷挂载点）；
   - **同步与生活事件**：全量 / 增量 Cron、生活事件监听开关与关注事件；
   - **302 网关**：对外可达基址、签名密钥（留空由后端自动生成并持久化）、token 与直链缓存 TTL；
   - **媒体库刷新**：服务器类型、Webhook 地址、API Key 与防抖参数；
   - **MediaWarp**：是否启用、是否进程托管、二进制与配置目录、模板覆盖项；
   - **搜索（search）**：PanSou 地址（占位示例 `<PANSOU_BASE_URL>`，不写入个人地址）、登录用户名/密码/Token、自定义 Header 与扩展参数、频道/插件/网盘类型筛选、TG 公开频道名与抓取间隔、缓存 TTL 与结果上限；
   - **转存（transfer）**：默认账号、默认/电影/剧集目标目录、子目录创建、冲突策略、是否跳过已成功转存、是否在转存后触发增量 STRM 同步；
   - **独立订阅（subscriptions）**：Cron、单轮上限、默认来源与网盘类型、体积过滤、通知开关；
   - **榜单订阅（charts）**：TMDB 配置自动复用 MoviePilot 系统设置中的 `TMDB_API_KEY` / `TMDB_API_DOMAIN` / `PROXY_HOST`（**无需在 PanHub 插件内单独填写 TMDB API Key / Bearer Token**，配置页仅显示只读就绪状态；旧版插件字段仅保留兼容、不参与生效），可选自定义镜像基址（宿主未配置域名时兜底）、语言与地区、豆瓣取数模式（`search_subjects` / `frodo`）与可选 RSSHub 兜底、Cron、默认年份区间与最低评分；
   - **通知（notify）**：全局开关、宿主 `mtype` 与可选 Webhook 回退地址（含 Bearer Token）。

### 配置与密钥安全约定

- Cookie、网关签名密钥、媒体服务器 API Key 仅在插件后端保存与使用；配置页与所有 GET API 返回脱敏值（如 `UID=***; CID=***; SEID=***`）。
- 配置保存时，若前端未重新填写敏感字段（空字符串或 `***` 占位），后端会保留已有密钥，不会被空白覆盖；PanSou 密码/Token/敏感 Header、豆瓣 frodo API Key 与 Webhook Token 均适用。
- TMDB 凭据统一由 MoviePilot 系统设置托管（`TMDB_API_KEY` / `TMDB_API_DOMAIN` / `TMDB_IMAGE_DOMAIN` / `PROXY_HOST`），仅在插件后端读取使用，不回传前端；插件配置页只读展示是否已就绪，不再提供独立填写入口。
- 仓库内所有外部地址均为占位示例（如 `<PANSOU_BASE_URL>`），**零个人硬编码**：不包含个人内网 IP、个人路径、真实 Cookie/Token 或个人仓库凭据。
- 配置 JSON Schema 与完整 API 路由清单见 [`docs/PHASE1_DESIGN.md`](docs/PHASE1_DESIGN.md) 第 4 节。

## 302 直链网关与 MediaWarp 托管

### 302 直链网关

- 签名 token 格式：`base64url(payload).base64url(hmac_sha256(payload, sign_secret))`，载荷包含 `p`（驱动）、`a`（账号）、`f`（文件）、`exp`（过期时间）、`n`（随机 nonce）等字段。
- 对外路由：`GET /api/v1/plugin/PanHub/direct-link/{token}`（`auth: none`）。验签失败 / 过期返回 `403`，直链解析失败返回 `404`。
- 管理接口：`POST /direct-link/issue`（`auth: bear`）签发短时链接供调试预览；`GET /gateway/status` 查看缓存命中率与签发统计；`POST /gateway/cache/clear` 清空缓存。
- 宿主 FastAPI 环境返回 `302 RedirectResponse` 并附 `Cache-Control: no-store`；离线/无 FastAPI 环境自动回退为包含 `url` / `status_code: 302` 的 JSON 响应。
- `sign_secret` 永不出现在任何 API 响应中；未配置时由后端使用 `secrets.token_urlsafe` 自动生成并保存于插件私有数据中。

### MediaWarp 托管

- PanHub **不复制、不内嵌、不再分发 MediaWarp 源码**，仅以其公开配置结构生成独立 YAML 配置模板，并通过 HTTP / 子进程方式与其互操作。
- 支持接口：`GET /mediawarp/status`、`POST /mediawarp/start|stop|restart`、`GET /mediawarp/config/render`（脱敏预览）、`POST /mediawarp/config/apply`（校验并写入配置，可选重启）。
- `managed: false` 时仅维护启用状态与可达性探测；`managed: true` 时由托管器按配置的二进制路径拉起进程并进行健康探测与异常重启守护。
- 若启用外部 MediaWarp 服务，请自行获取并遵守其许可条款（详见 `THIRD_PARTY_NOTICES.md`）。

## 本地开发与构建指南

### 环境要求

- Python `>= 3.10`
- Node.js 与 npm（仅前端开发/构建需要）
- 运行时 Python 依赖见 `plugins.v3/panhub/requirements.txt`
- 可选依赖：`p115client`（未安装时 115 驱动自动降级为内置 HTTP 传输层）；`apscheduler`（未安装时 `get_service()` 返回 Cron 字典描述并优雅降级）

### 后端

```bash
# 语法编译检查
python3 -m compileall -q plugins.v3/panhub

# 可选：安装运行依赖
python3 -m pip install -r plugins.v3/panhub/requirements.txt
```

### 前端（Vue 3 模块联邦）

```bash
cd frontend
npm install
npm run build
```

构建输出固定指向 `plugins.v3/panhub/dist/assets/`，包含 `remoteEntry.js`、`__federation_expose_*.js/css` 等产物。前端源码与产物提交约定：

- 暴露组件：`./Page`、`./Config`、`./Dashboard`、`./AppPage`、`./AppPageSearch`、`./AppPageSubscribe`；
- 通过宿主注入的 `props.api` 调用插件相对路径 `plugin/PanHub/...`，不在浏览器中保存或传递 Token；
- 修改前端代码后必须重新构建并提交 `plugins.v3/panhub/dist/assets/`（索引 `release: false`，宿主不会代替插件构建）。

### 离线测试说明

- 全部单元测试与契约测试均可离线运行：不访问真实网盘网络、不依赖真实 Cookie / Token。
- 通过 `tests/conftest.py` 将 `plugins.v3/panhub` 注入 `sys.path`，并以最小 stub 替代宿主 `app.sdk.plugin` 等模块；`PanHub` 类也内置离线兼容基类，可直接实例化自检。
- 典型自检命令：

```bash
python3 -m compileall -q plugins.v3/panhub
PANHUB_DATA_DIR=/tmp/panhub-selftest python3 -c "
import sys
sys.path.insert(0, 'plugins.v3')
from panhub import PanHub
plugin = PanHub()
plugin.init_plugin({})
assert plugin.get_render_mode() == ('vue', 'dist/assets')
assert plugin.get_api() and plugin.get_sidebar_nav()
plugin.stop_service()
print('PanHub self-check OK')
"
```

- 测试环境可将插件数据目录重定向到临时目录（如 `PANHUB_DATA_DIR=/tmp/panhub-selftest`），避免污染工作区。

## 路线图

### Phase 1（当前 MVP）

- 多网盘核心抽象与 115 驱动（Cookie / 扫码、签到、直链、增量事件）
- SQLite 资产库、STRM 全量与增量同步
- 生活事件监听、媒体库局部刷新
- 302 直链网关、MediaWarp 托管与配置渲染
- MoviePilot v3 原生插件入口、完整管理 API 与 Vue 联邦前端

### Phase 2（0.2.0）

- 跨源搜索（PanSou / Telegram 公开频道）与 115 分享预览/转存
- 独立订阅、命中记录与画质/集数洗版
- 豆瓣 / TMDB 榜单订阅（年份闭区间、最低评分、自动建订阅与同步日志）
- 侧边栏三入口整页（`main` / `search` / `subscribe`）与 28 个 Phase 2 REST API
- 详细设计见 [`docs/PHASE2_DESIGN.md`](docs/PHASE2_DESIGN.md)

### v0.3.0 体验重构

- 彻底修复 115 扫码登录（纯 HTTP 协议 + 11 种终端选择 + 前端高清白底二维码）
- 新增侧边栏「豆瓣 & TMDB 影视榜单大厅」：电影 / 剧集分离、多维实时筛选、安全海报代理、搜网盘转存与自动榜单订阅
- 侧边栏三入口重构：影视榜单大厅 / 网盘搜索 / 订阅管理
- 配置页 5 分组 + 高级设置折叠、概览驾驶舱与统一深浅色视觉规范
- 详细设计见 [`docs/V03_DESIGN.md`](docs/V03_DESIGN.md)

### v0.9.2 MediaWarp 9099 卡转圈与右下角广告修复

- 默认关闭与 Emby 4.10.3.0 冲突的 `Web.Crx`（emby-crx）/`Web.ActorPlus`/`Web.FanartShow`，热更新时自动迁移旧配置中误开的 `true`，消除 `.misty-loading` 全屏遮罩导致的永久转圈；`Web.VideoTogether` 仍默认保持 `true` 不关闭共同观影。
- 在 `Web.Head` 注入隐藏样式，彻底屏蔽右下角 `#videoTogetherLoading`、`#videoTogetherLoadingwrap`、`#videoTogetherSamllIcon`、`#VideoTogetherWrapper`、`#videoTogetherFlyPannel` 等悬浮 loading 卡片/图标/推广面板。
- `Web.Head` 同时通过 `script-src-elem` 仅拦截同步外链 `2gether.video`，并改用带 8 秒超时与 `AbortController` 的异步 fetch 加载共同观影脚本，避免外网脚本挂起时阻塞首屏解析（实测外网脚本 12 秒无响应时登录与首页仍在 2 秒内完成）。

### v0.9.1 禁止转存 ISO 格式资源

- 选片与订阅追更：自动跳过标题/标签/文件名含 `.iso` 扩展名、独立词 `ISO`、`BDISO`、`DVDISO`、`UHD-ISO`、`蓝光ISO`、`原盘ISO`、`BDMV` 等明确 ISO 原盘特征的候选，不误杀 `BluRay Remux`、`UHD BluRay MKV` 及 `Prison`/`Episode`/`Poison` 等无关词；防滤空兜底同样严格排除 ISO 资源。
- 分享文件列表与转存兜底：115 分享快照中媒体文件全部为 `.iso` 时拒绝自动转存并记录 `[PanHub]` 跳过日志；混有 `.iso` 与正常视频文件时自动过滤 `.iso`，只转存正常视频文件；默认视频后缀白名单移除 `.iso`。

### v0.9.0 剧集追更闭环与订阅界面精简

- 后端：SQLite 迁移至 v6，TMDB 季总集数自动获取，115 实际集数核对并在齐集时自动标记 completed；同分享链接新增剧集精准增量转存，支持自定义 start_episode；不限制帧率，电影优先 Remux/HDR/4K 与大体积，防滤空兜底，默认不洗版且不洗版电影转存后自动 completed；侧边栏更名为「网盘榜单」「网盘订阅」并移除「网盘搜索」菜单（保留全部 `/search/*` API）。
- 前端：修复订阅管理右上角切换图标拥挤，展示剧集总集数/进度/完成态并支持开始集数编辑，精简订阅新建/编辑弹窗，统一更名为「网盘榜单」「网盘订阅」并去除对独立「网盘搜索」菜单的依赖。

### v0.8.10 MediaWarp 自动发现与自启重载

- MediaWarp 托管自动发现可用的 MediaWarp 二进制（无需手工填写路径），默认使用插件数据目录下独立的 `config_dir`，不覆盖旧的外置 MediaWarp `config.yaml`。
- 启动与保存配置前自动按当前 PanHub/Emby/STRM 配置渲染 `config.yaml`；配置变更时同步运行态，自动拉起未运行进程或重载已运行进程，并在失败时返回明确诊断信息。

### v0.8.9 订阅追更转存前实时验活过滤

- 订阅追更每次拿到候选资源并完成本地规则过滤与排序后，在尝试转存前复用 `link_checker` 批量实时验活：明确 `invalid` 的链接直接跳过不转存，并在 `[PanHub]` 日志记录过滤数量与原因；`valid` 与 `unknown` 均保留参与转存，避免网络抖动误杀。
- 实时过滤不新增任何持久化失效黑名单，同一失效链接下次运行仍按当次验活结果处理；`link_checker` 异常时安全降级保留全部候选，沿用转存失败自动顺延下一条候选的逻辑。

### v0.8.8 新增订阅后台立即搜索

- 通过 API / 前端或 MoviePilot 电影/电视剧订阅联动新增活跃网盘订阅后，立即在后台守护线程执行一次搜索与自动转存，不阻塞创建接口返回与宿主事件回调；命中转存成功后沿用 v0.8.6 的异步定向 STRM 生成。
- 按 `subscription_id` 增加轻量并发防重锁，后台立即搜索与整点定时追更、手动「立即追更」不会撞车重复转存；禁用/暂停订阅跳过触发，日志记录开始/结果/跳过并在内部消化所有异常。

### v0.8.7 精简 302 配置与订阅媒体类型区分

- 精简「302 与 MediaWarp」配置页，仅保留内置 302 反代开关、外置播放器与共同观影等核心选项，移除冗余的高级表单。
- 订阅管理区分电影与电视剧，新建订阅仅提供两种媒体类型；历史混合规则仍可继续查看与管理。
- 合并 v0.8.6 的目录事件递归扫描与转存即时 STRM 能力，保留 `auto_strm_sync` 开关。

### v0.8.6 目录事件递归扫描与转存即时 STRM
- 修复 115 `behavior/detail` 中目录事件 `file_type=0` 被误判为文件的问题。
- 新增/转存/移入/复制目录事件自动递归扫描映射范围内的视频并生成长效 v2 STRM、更新资产索引与媒体库刷新。
- 一键转存默认开启 `auto_strm_sync`，成功后异步定向扫描目标目录，不阻塞转存接口响应。

### v0.8.5 自动折叠失效链接与设置表单对齐

- 搜索结果先展示，再异步验活。已确认失效的链接自动收到底部，可以展开看失效原因，但不能转存；若全部失效，页面会明确提示，不再误报无结果。
- 搜索来源改为 PanSou / Telegram 单选，默认 PanSou，切换来源会按当前关键词重新检索；加宽媒体类型图标的点击区域并拉开间距。
- 对齐设置中默认转存账号与目录选择框，并排查其他 Tab 的并排控件。一键转存弹窗统一使用外置标签，并对齐目录浏览按钮与建子目录开关。
- 「榜单与通知」新增「自动同步电影／剧集订阅」开关，旧配置默认开启。

### v0.8.4 系统日志、Telegram 频道名称与简化设置

- MoviePilot「系统日志」可用 `[PanHub]` 查找插件初始化、STRM 同步、签到、搜索、转存和验活等日志；PanHub 状态概览的独立运行日志不变。
- Telegram 公开频道可设置可选中文名，搜索结果与日志优先显示该名称，未设置则显示频道标识。已有频道字符串仍可直接读取；结构化配置可用 `{ "channel": "xxx_channel", "name": "某某 115 资源频道" }`。
- 搜索与转存保留搜索源和转存目标；STRM 与刷新保留目录映射、同步计划、生活事件及媒体库连接；榜单与通知保留定时计划和消息分类。旧配置中的超时、限额等调优参数仍会读取并保存在后台。
- 编辑和删除按钮分别拥有独立的点击区域，适用于账号卡片、目录映射及 Telegram 频道设置。

### v0.8.3 影片详情与网盘链接验活

- 榜单海报精修 Emby 多库角标；详情新增电影感背景、评分与信息层级，并按需从 MoviePilot 补充片长、简介和演职员。详情查不到时仍显示榜单已有信息。
- 分享链接先显示，随后分批只读检测。115 使用公开 `share/snap`，夸克、阿里、百度、天翼按各自公开分享协议做基础检测。仅在有明确证据时标注「已失效」；提取码错误、超时、限流或上游无法判定显示「未验证」，不会禁用转存。
- `POST /api/v1/plugin/PanHub/search/check-links`（宿主鉴权）接受 `{ "links": [{ "url": "…", "password": "…", "cloud_type": "115" }] }`，每批 1–20 条，按传入顺序返回 `data.items` 的 `status` 与 `reason`。服务端只请求固定的网盘端点，不跟随重定向、不使用登录 Cookie；最多 5 路并发、单条 5 秒，明确结果缓存 7 分钟。

### v0.8.2 影视榜单海报视觉优化

- 桌面端仅在鼠标悬停或键盘聚焦海报按钮时显示左下「搜网盘」和右下「追更订阅」；触屏仍可直接点按，已订阅按钮保持金色。
- Emby 库名采用与评分协调的毛玻璃角标，多库纵向排列，长名称省略显示，可悬停查看完整库名。
- 在影视榜单中，从 MoviePilot 顶栏提交关键词会进入 PanHub 网盘搜索结果；返回其他页面后，顶栏恢复宿主原有搜索行为。

### v0.8.1 影视榜单与 PanSou 搜索修复

- 移除影视榜单内的重复搜索框，宿主顶栏搜索保持 MoviePilot 原有行为；从海报左下角、影片详情或侧边栏「网盘搜索」查找网盘资源。
- 海报右上展示评分，左上仅展示已匹配的 Emby 库名。右下角可创建或管理追更订阅，已订阅为金色；触屏直接显示快捷按钮，键盘聚焦时也可操作。
- PanSou 改用按网盘类型合并的响应，在应用数量上限前过滤网盘类型，避免大量非 115 资源挤掉选中的 115 资源。

### v0.8.0 影视榜单与网盘资源搜索

- 影视榜单采用 MoviePilot v3「探索」风格：豆瓣 / TMDB 标签页、移动端可折叠筛选和响应式 2:3 海报。
- 海报左上角显示由当前生效 Emby 服务返回的真实库名；空间不足时显示剩余数量，影片详情可查看全部库名。未配置 Emby 或无法匹配时不显示占位库名。
- 点击影片查看剧情、影片信息及追更订阅；从榜单顶部或影片详情发起 PanSou / Telegram 网盘搜索，进入可返回榜单的资源结果视图，继续预览或一键转存 115 资源。
- 搜索操作与订阅切换采用小图标，保留可访问名称及提示。
- 本地复验：先在 `frontend/` 运行 `npm ci` 与 `npm run build`，再启动 `npm run dev -- --host 127.0.0.1 --port 4180`；从仓库根目录运行 `python3 frontend/tests/discover_playwright.py`（需 Playwright 和 Chromium）。浏览器测试使用合成数据，不调用实际网盘服务。

### v0.7.0 302 直连播放修复

- **STRM 长期稳定签名标识**：`build_strm_url` / STRM 同步默认写入 v2 HMAC-SHA256 签名标识（不含短时 `exp`），跨重启、超过旧 `token_ttl_seconds=300` 期限仍可播放；签名校验、篡改拒绝、`sign_secret` 轮换撤销与账号禁用撤销全部保留。旧 v1 短时 token 仍兼容读取，`/direct-link/issue` 仍签发短时调试 token。
- **播放时按真实播放器 UA 取链**：`/direct-link/{token}` 解析时读取请求头 `User-Agent`（缺省回退网关配置 UA），按 UA 分别缓存，再调用 115 官方 Android 客户端加密下载接口（`https://proapi.115.com/android/2.0/ufile/download`，与 P115StrmHelper 同源）换取短时 CDN 地址；携带 115 登录 Cookie 的请求强制经过证书校验的 HTTPS，拒绝明文 HTTP 与重定向降级，响应返回非 HTTPS 播放地址也会明确报错。返回地址不携带登录 Cookie，客户端 302 跟随即可从 115 CDN 获得真实视频字节。
- **禁止静默中转**：默认接口只做 302 重定向；若上游返回仍需 Cookie/固定 UA 绑定的地址，明确返回 `5021` 错误，不再静默切换到服务端流式代理（仅显式 `format/mode=proxy` 调试模式保留）。
- **旧 STRM 自动修复**：同步写入前识别旧 v1、已过期、旧格式或验签失败的 PanHub 托管链接，即使 `conflict=newer` 或 `conflict=skip` 也不再跳过，自动重写为当前稳定标识；外部非 PanHub URL 不受影响。
- **MediaWarp 开箱可用**：默认 `HTTPStrm.FinalURL=true`，自动收集 `strm_mappings[].local_path` 与 `cascade_delete.hardlink_roots` 并合并既有/覆盖前缀写入 `HTTPStrm.PrefixList`；新配置默认保持 `Web.ExternalPlayerUrl=true` 与 `Web.VideoTogether=true`，并默认关闭与 Emby 4.10.3.0 冲突的 `Web.Crx`/`Web.ActorPlus`/`Web.FanartShow`（v0.9.2 起同时在 `Web.Head` 注入右下角悬浮广告隐藏样式与共同观影异步加载器），旧配置显式关闭（`Web` 字段或旧版 `custom` 字段为 false）仍受尊重。
- **正式库迁移方式**：升级到 v0.7.0 后，无需手工改库；对既有 STRM 目录执行一次全量同步（`force` 或不开启 `conflict=skip` 时自动重写）即可把旧 v1/过期 `direct-link` URL 升级为 v2 稳定标识，增量同步/生活事件命中同一文件时也会自动重写。建议先在测试目录验证，再在低峰期对正式电影/剧集映射执行；不要手工删除库文件，同步只改写 PanHub 托管的 `.strm`。

### v0.6.2 设置面板顶部 Tab 栏布局修复

- **彻底修复设置面板顶部 Tab 栏被压扁及紫色指示条被裁切**：移除 `<v-tabs>` 的 `density="compact"` 高度冲突，统一 `.panhub-modal-tabs`、`.v-tabs`、`.v-slide-group__container` 与 `.v-tab` 高度为 `46px`（`flex: 0 0 auto !important; z-index: 2`），确保激活态 `2.5px` 底部指示条完整可见、文字图标居中舒展，且与下方滚动内容区零重叠

### v0.6.1 设置面板滚动布局修复

- **彻底修复插件设置面板无法向下滚动**：修复 Vuetify 3 `.v-card`（`display: block`）及 `.v-dialog > .v-overlay__content > .v-card`（`overflow-y: auto; flex: 1 1 100%`）在宿主 `v-dialog` / 异步样式加载场景下覆盖 `.panhub-modal-shell` 导致的 flex 高度链条断裂、内容被截断与无法滚动问题
- **加固全站模态弹窗滚动链**：为 `.panhub-modal-shell` / `.panhub-modal-body` / `.v-window` 与 `DirectoryPickerDialog` 增加显式 flex 优先级、`min-height: 0`、`overscroll-behavior: contain` 与底部留白，支持切 Tab 自动回顶，并为配置/概览内嵌子弹窗补齐 `scrollable` 支持

### v0.6.0 路径分隔符修复与 Phase 3 安全级联同步删除

- **115 路径分隔符修复**：保留原始 `cloud_path` 用于资产追踪与 302 直链，逐段将云端合法名称中的 `/` 清洗为全角 `／`、`\` 清洗为 `_` 并移除控制字符；清洗后重名在同映射内追加 ` [{file_id[:8]}]` 消歧；`..` 穿越、绝对路径、空字节与符号链接逃逸仍然严格拦截
- **115 回收站删除协议**：`P115Provider.delete_files` 分批调用 `POST rb/delete`（`fid[...]` + `ignore_warn=1`），经限流客户端重试并正确映射风控/Cookie 失效/业务错误；`delete_to_recycle` 支持 Dry-Run 零网络校验
- **Phase 3 安全级联删除引擎**：默认 `enabled=False` / `dry_run=True` / `to_recycle=True`；Protected Roots 自动合并系统与托管根目录白名单；`StrmSyncService` 清理 `.strm` 前写入同步抑制令牌，确保同步绝不反删网盘；主动删除冷却防死循环；滑动窗口批量熔断与 `reset-breaker` 手动解除；四重级联清理（硬链 → 网盘源文件 → 同 stem 多段后缀副文件 → 严格判空目录）；Emby Webhook 解析与强制共享密钥鉴权；`StrmFsWatcher` 优先 watchdog、缺失时自动降级低开销轮询；SQLite Schema v5 `cascade_delete_logs` 审计日志与统计
- **插件集成**：新增 5 个级联删除 REST API（`/cascade-delete/status`、`/logs`、`/dry-run`、`/reset-breaker`、`/webhook/emby`），配置页支持 `cascade_delete` 与 `webhook_secret` 脱敏保留，并接入宿主 `EventType.WebhookMessage` 事件

### v0.5.0 全量实机协议根治与体验重构

- **115 协议与 STRM/转存全链路修复**：`find_by_path` 改用 `files/getid` + 逐级列举兜底，消除非根目录全量同步 0 文件假成功与按路径转存失败；签到 token 提取纯数字 UID；账号资料接入 `nav` / `user_info` 读取真实昵称与 VIP；增量与生活事件迁移至 `behavior/detail` 并实现数字事件类型映射与过滤；`share/snap` 读取 `shareinfo.share_title` 并为 `share/receive` 上游瞬态错误增加退避重试
- **302 直链网关与 MediaWarp 真实规范对齐**：`/direct-link/{token}` 补充 `allow_anonymous: True`；115 直链接入 RSA/XOR 加密下载协议支持 >200MB 大文件，并通过服务端流式代理透传 `Range` 与下载 Cookie/UA 解决 CDN 403；MediaWarp 重写为 `0.1.12` 真实 YAML Schema 与 `-config` 启动参数，新增秒退诊断、`/mediawarp/config/preview` 别名及应用配置自动持久化
- **内网服务放行与订阅分页**：PanSou 与宿主复用 Emby/Jellyfin 放行局域网私网地址（保留云元数据防护）；独立订阅列表支持服务端 `status` 状态筛选
- **影视榜单筛选根治与 MoviePilot「探索」风格改造**：修复豆瓣 `rexxar` 标签解析、卡片过滤与多页回溯拉取，修复 TMDB 任意 `page_size` 连续分页、电影地区兜底与 `vote_count.gte` 可信度过滤；前端重构为 5–7 列 2:3 紧凑海报墙（单页 30 条 + 触底无限滚动 + 悬停快捷操作）并彻底修复前端筛选状态竞态
- **配置易用性与全局交互打磨**：`public_base_url` 升级为「MoviePilot 访问地址」并增加快捷填入、格式校验、留空告警与实时 `.strm` 链接预览；全站危险删除接入二次确认、补齐局域网 HTTP 剪贴板兼容、概览页自动轮询与报错详情引导、榜单编辑目录选择器与表单约束对齐

### v0.4.1 日志与界面精修

- 修复 MoviePilot v3 插件日志连接失败问题：统一桥接宿主 `app.sdk.logging`，补齐插件初始化及核心业务脱敏日志
- 修复插件配置 / 概览弹窗宽度并重构大气精致 UI 比例：统一弹窗固定尺寸与表单控件黄金比例
- MediaWarp 升级为内置托管模式：移除外部服务器地址，默认自动复用 MoviePilot 已配置 Emby 服务

### v0.4.0 稳定性与交互精修

- 115 签到改用 `points_sign` 真实协议（状态查询 + token 签名 + 幂等防重 + 60 秒执行超时），账号信息与空间配额改由 `user/info` + `files/index_info` 获取
- 新增 / 导入 / 扫码 / 删除账号后热同步 `LifeEventWatcher` 监听账号列表，不丢失游标与去重窗口
- 新增网盘与本地可视化目录选择器（`GET /browse/cloud`、`GET /browse/local`，含路径安全校验与动态 `quick_roots`），全站目录输入统一接入 `DirectoryPickerDialog.vue`
- 配置页与概览页统一固定宽高零跳动模态壳层（`.panhub-modal-shell`）与 `.panhub-ui` 紧凑精致表单规范
- TMDB API Key 等凭据直接复用 MoviePilot 系统设置（`TMDB_API_KEY` / `TMDB_API_DOMAIN` / `PROXY_HOST`），无需在插件内重复填写
- 详细设计见 [`docs/V04_DESIGN.md`](docs/V04_DESIGN.md)

### 后续规划

- 多用户 / 权限隔离与更细粒度审计
- 运维指标导出与更完善的告警通知

## 许可与致谢

- 本项目基于 **GPL-3.0-or-later** 许可发布，完整条款见 [`LICENSE`](LICENSE)。任何再分发或衍生作品需保留相同许可并注明来源。
- 上游项目、协议参考与运行时依赖的许可说明见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)；MediaWarp 仅作外部互操作，不包含其源码。
- 欢迎通过公开 Issue / Pull Request 反馈问题与改进建议；提交代码前请确保无水印、无个人路径、无真实凭据与 Token。
