# PanHub（网盘影视中枢）

PanHub 是面向 **MoviePilot v3** 的开源多网盘一体化插件：内置 115 网盘驱动，提供多账号管理、扫码 / Cookie 登录、每日签到、STRM 全量与增量同步、302 直链网关、媒体库局部刷新与 MediaWarp 托管能力，并通过 Vue 3 模块联邦提供配置页、详情页与仪表板卡片。

- 许可证：**GPL-3.0-or-later**（完整文本见 [`LICENSE`](LICENSE)，第三方致谢见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)）
- Phase 1 架构与接口契约：[`docs/PHASE1_DESIGN.md`](docs/PHASE1_DESIGN.md)
- 插件版本：`0.1.0`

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

## 架构概览

### MoviePilot v3 原生插件布局

```text
.
├── package.v3.json                  # 插件索引（键 = 插件类名 PanHub）
├── icons/panhub.png                 # 通用几何占位图标（128x128）
├── docs/PHASE1_DESIGN.md            # 架构与接口契约
├── frontend/                        # Vue 3 模块联邦前端源码（仅本地构建）
└── plugins.v3/panhub/
    ├── __init__.py                  # PanHub(_PluginBase)：生命周期、API、服务、导航、命令
    ├── pyproject.toml               # 插件工程与可选依赖声明
    ├── requirements.txt             # pydantic / httpx / PyYAML 等运行时依赖
    ├── core/                        # 配置/领域模型、CloudProvider 契约、注册表、SQLite 资产库
    ├── providers/p115/             # 115 驱动：限流客户端、认证/扫码、签到、Provider 实现
    ├── gateway/                    # 302 直链网关、MediaWarp 托管与 YAML 渲染
    ├── services/                   # STRM 同步、生活事件监听、媒体库局部刷新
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
   └── MediaWarpManager（可选外部进程托管 + 配置渲染）
```

### 多网盘驱动扩展机制

1. 在 `plugins.v3/panhub/core/provider.py` 的 `CloudProvider` 契约下实现新驱动（能力声明、认证、目录/路径、直链、扫码、签到、增量事件等）。
2. 在插件初始化时向 `ProviderRegistry` 注册：`registry.register("<provider_id>", YourProvider, overwrite=True)`。
3. 在配置的 `accounts[].provider` 与 `strm_mappings[].provider` 中引用新的 `provider_id`；前端按 `provider` 字段驱动多账号/映射选择。
4. 新驱动能力缺失时，STRM 同步、生活事件与直链网关会按能力声明优雅降级，不影响其他驱动运行。

## 安装与配置

### 通过 MoviePilot 插件市场安装

1. 在 MoviePilot v3 的插件市场源中配置本仓库地址（以 `/` 结尾），刷新市场后安装 `PanHub`。
2. 或在本地开发环境将仓库挂载为本地插件源，同步到宿主运行目录 `app/plugins/panhub/`（请勿直接修改宿主运行目录中的副本）。
3. 安装后在插件配置页完成：
   - `enabled`：插件总开关；
   - **账号**：新增账号后导入 115 Cookie（`UID` / `CID` / `SEID`）或使用「115 扫码登录」绑定；
   - **STRM 映射**：配置云端远端路径 → 本地 STRM 目录、媒体类型、扩展名过滤、URL 模式与冲突策略；
   - **同步与生活事件**：全量 / 增量 Cron、生活事件监听开关与关注事件；
   - **302 网关**：对外可达基址、签名密钥（留空由后端自动生成并持久化）、token 与直链缓存 TTL；
   - **媒体库刷新**：服务器类型、Webhook 地址、API Key 与防抖参数；
   - **MediaWarp**：是否启用、是否进程托管、二进制与配置目录、模板覆盖项。

### 配置与密钥安全约定

- Cookie、网关签名密钥、媒体服务器 API Key 仅在插件后端保存与使用；配置页与所有 GET API 返回脱敏值（如 `UID=***; CID=***; SEID=***`）。
- 配置保存时，若前端未重新填写敏感字段（空字符串或 `***` 占位），后端会保留已有密钥，不会被空白覆盖。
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

- 暴露组件：`./Page`、`./Config`、`./Dashboard`；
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

### Phase 2（规划）

- 跨网盘搜索与资源转存（搜索页入口已在侧边栏预留）
- 多驱动扩展（更多网盘提供商落地）
- 批量转存、路径整理与更多媒体服务器适配

### Phase 3（规划）

- 回收站与级联清理中心（Dry-Run 预览、冷却期二次确认；默认不启用远端删除）
- 多用户/权限隔离与更细粒度审计
- 运维指标导出与更完善的告警通知

## 许可与致谢

- 本项目基于 **GPL-3.0-or-later** 许可发布，完整条款见 [`LICENSE`](LICENSE)。任何再分发或衍生作品需保留相同许可并注明来源。
- 上游项目、协议参考与运行时依赖的许可说明见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)；MediaWarp 仅作外部互操作，不包含其源码。
- 欢迎通过公开 Issue / Pull Request 反馈问题与改进建议；提交代码前请确保无水印、无个人路径、无真实凭据与 Token。
