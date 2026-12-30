# PanHub Phase 1 架构与接口契约

> 版本：0.1.0（Phase 1 MVP）
> 适用宿主：原生 MoviePilot v3.1.x（`package.v3.json` + `plugins.v3/panhub/` + `pyproject.toml`，插件入口基于 `app.sdk.plugin._PluginBase`）。
> 本文档是 Phase 1 的唯一架构契约来源，后续实现、测试、前端联调与 Review 均以此为准。

---

## 1. 上游协议审计结论与许可证选择

### 1.1 只读调研记录

| 项目 | 调研来源 | 许可证 | 结论 |
|:---|:---|:---|:---|
| MoviePilot 插件市场规范 | 本地只读仓库 `moviepilot`（`package.v3.json`、MoviePilot v3 插件接口规范与参考实现）；以及 GitHub `jxxghp/MoviePilot-Plugins`（depth=1 克隆） | GPL-3.0（标准 GPLv3，674 行） | 宿主插件接口、清单结构、Vue 模块联邦产物的权威依据 |
| PanBox（v1.8.0） | 本地只读仓库 `plugins.v3/panbox/` 与 `frontend/panbox/` | 仓库未附 LICENSE；其 README 明确说明源自 GPL-3.0 项目 | 与 GPL-3.0 同源的插件形态：采用独立数据库、`get_render_mode() -> ("vue", "dist/assets")`、Vite 联邦前端 |
| P115StrmHelper | GitHub 社区仓库（`MoviePilot-P115StrmHelper-EmbyCG` 等分支） | GPL-3.0（标准 GPLv3） | 115 网盘 STRM 生成/302 跳转的协议与配置语义参考；不复制代码 |
| MediaWarp | GitHub 社区仓库 `Wzq-MediaWarp`、`MoviePilot-Plugins-MediaWarp` | 修改版 AGPL-3.0（附加：归属作者、禁止商用、复用代码须开源并注明来源） | **仅作外部互操作协议参考**：PanHub 只托管/渲染其 YAML 配置并调用其服务，不复制其任何源码，避免引入 AGPL 及非商用条款 |
| `p115client` | PyPI / GitHub（MIT 协议） | MIT | 115 网盘驱动运行时依赖，可安全作为第三方库引用 |

> 备注：本机到 GitHub **网络可达**（`raw.githubusercontent.com` HTTP 200；GitHub API 首次请求 403、带 UA 后正常返回）。调研期间克隆的临时目录 `/tmp/panhub-ref-*` 已全部清理。调研中未拷贝任何上游源码，未发现真实个人 IP、域名、Cookie、Token 或账号名需要脱敏。

### 1.2 许可证选择依据（最严格兼容）

1. PanHub 的插件形态、独立数据存储思路、前端联邦构建约定参考自 GPL-3.0 的 PanBox（及其 GPL-3.0 上游），属于 GPL-3.0 衍生/同类作品；P115StrmHelper 也是 GPL-3.0。
2. MediaWarp 的「修改版 AGPL-3.0」带禁止商用及额外开源声明条款，不属于 OSI 认可的自由协议。为避免任何源码级污染，PanHub **不复制、不引入其代码**，仅通过配置文本与服务端 HTTP 契约与其互操作（接口互操作不构成衍生作品）。
3. `p115client` 为 MIT，允许被 GPL 项目引用。

**结论**：

- `PanHub` 项目本体采用 **`GPL-3.0-or-later`**（仓库根 `LICENSE` 放置标准 GPLv3 全文，各源码文件头声明 `GPL-3.0-or-later`）。
- 第三方依赖与上游致谢见 `THIRD_PARTY_NOTICES.md`。
- 若后续确需直接复用 MediaWarp 代码，必须先停止并重新评估许可兼容性；Phase 1 明确禁止。

---

## 2. MoviePilot 插件规范摘要

### 2.1 MoviePilot v3 仓库布局

| 宿主代际 | 插件索引 | 插件源码目录 | 前端产物 | 适用场景 |
|:---|:---|:---|:---|:---|
| MoviePilot v3 | 仓库根 `package.v3.json` | `plugins.v3/<plugin_id_lower>/` | 插件目录内 `dist/assets/remoteEntry.js`，索引条目 `release: false` | 原生 MoviePilot v3.1.x 宿主 |

- 索引文件名固定为 `package.v3.json`；索引键 = 插件类名（`PanHub`）；目录名 = 类名小写（`panhub`）；`__init__.py` 中 `plugin_version` 必须与索引 `version` 一致。
- 插件依赖声明位于 `plugins.v3/panhub/pyproject.toml`，插件入口继承自 `app.sdk.plugin._PluginBase`（离线/单测环境提供最小兼容基类）。
- 安装后宿主运行目录为 `app/plugins/<id_lower>/`，**只改 `plugins.v3/` 源码，不直接写运行目录**。
- 前端源码放 `frontend/<plugin>/`，仅本地构建，不进入宿主运行时。

### 2.2 索引条目字段（MoviePilot v3）

| 字段 | 类型 | 说明 |
|:---|:---|:---|
| `name` | string | 插件显示名 |
| `description` | string | 功能描述 |
| `labels` | string | 逗号分隔标签 |
| `version` | string | 与 `plugin_version` 一致 |
| `icon` | string | 图标 URL（本仓库指向 `https://raw.githubusercontent.com/LQFHUB/PanHub/main/icons/panhub.png`） |
| `author` | string | 作者署名（`LQFHUB`） |
| `level` | int | 站点认证等级，普通插件填 `1` |
| `release` | bool | 是否走 GitHub Release 分发；Vue 联邦前端 `dist/assets` 直接提交入库，故为 `false` |
| `system_version` | string | PEP 440 区间：`>=3.1.0` |
| `v3` | bool | 可选；为 `false` 时在 v3 索引中排除 |
| `history` | object | `{"v0.1.0": "初始版本..."}` 版本历史 |

### 2.3 插件类接口签名（`app.sdk.plugin._PluginBase` 子类）

必须实现：

```python
from app.sdk.plugin import _PluginBase

class PanHub(_PluginBase):
    plugin_name = "PanHub"
    plugin_desc = "..."
    plugin_icon = "https://raw.githubusercontent.com/LQFHUB/PanHub/main/icons/panhub.png"
    plugin_version = "0.2.0"
    plugin_author = "LQFHUB"
    plugin_order = 30

    def init_plugin(self, config: Optional[Dict[str, Any]] = None) -> None: ...
    def get_state(self) -> bool: ...
    def get_api(self) -> List[Dict[str, Any]]: ...
    def get_form(self) -> Tuple[Optional[List[dict]], Dict[str, Any]]: ...  # Vue 模式返回 (None, defaults)
    def get_page(self) -> Optional[List[dict]]: ...                       # Vue 模式返回 None
    def stop_service(self) -> None: ...
```

可扩展点：

- `@staticmethod def get_render_mode() -> Tuple[str, str]: return "vue", "dist/assets"`（Vue 联邦必需；源码 docstring 的 `dist/asserts` 为笔误，以返回值为准）。
- `get_service() -> List[Dict[str, Any]]`：返回 APScheduler 服务列表，元素 `{"id": str, "name": str, "trigger": CronTrigger, "func": callable, "kwargs": dict}`。
- `get_command() -> List[Dict[str, Any]]`：返回 `/panhub` 等交互命令。
- `get_sidebar_nav() -> List[Dict[str, Any]]`：侧栏整页导航，仅对启用的 Vue 插件聚合；元素 `{nav_key, title, icon, section, permission, order}`。
- `get_dashboard_meta() -> List[Dict[str, str]]` 与 `get_dashboard(key, **kwargs)`：仪表板卡片。
- `save_data` / `get_data` / `del_data` / `update_config`：配置与数据持久化。
- 事件监听通过 `from app.core.event import Event, eventmanager` + `@eventmanager.register(EventType.Xxx)` 注册，在 `stop_service()` 中反注册/清理。
- 涉及新增插件 API 时可在初始化时调用 `app.api.endpoints.plugin.register_plugin_api(plugin_id="PanHub")` 重新挂载。

`get_api()` 条目结构：

```python
{
    "path": "/accounts",
    "endpoint": self.api_list_accounts,
    "methods": ["GET"],
    "auth": "bear",              # "bear"（JWT）/ "apikey" / "none"（公开签名直链）
    "summary": "获取脱敏账号列表",
}
```

路由实际挂载前缀：`/api/v1/plugin/PanHub/<path>`；前端通过注入的 `api` 对象使用相对路径 `plugin/PanHub/<path>` 调用，**不要**在浏览器中传递 Token。

### 2.4 Vue3 模块联邦构建规范

- 依赖：`vue ^3.3.4`、`vuetify ^3.4.0`；开发依赖：`vite ^5.0.0`、`@vitejs/plugin-vue ^4.4.0`、`@originjs/vite-plugin-federation ^1.3.5`、`@vue/compiler-sfc`。
- `vite.config.js` 关键字段：
  - `base: "./"`；构建 `target: "esnext"`、`minify: "esbuild"`、`cssCodeSplit: true`、`emptyOutDir: true`、`assetsDir: ""`。
  - `build.outDir` 固定指向 `../../plugins.v3/panhub/dist/assets`。
  - `federation({ name: "PanHub", filename: "remoteEntry.js", format: "esm", exposes: { "./Page": "./src/components/Page.vue", "./Config": "./src/components/Config.vue", "./Dashboard": "./src/components/Dashboard.vue" }, shared: { vue: {requiredVersion:false, generate:false}, vuetify: {requiredVersion:false, generate:false, singleton:true}, "vuetify/styles": {requiredVersion:false, generate:false, singleton:true} } })`。
- 构建产物：`plugins.v3/panhub/dist/assets/remoteEntry.js` 及同目录 `__federation_expose_*.js/css`、`__federation_fn_import-*.js`、共享依赖 chunk。
- 宿主联邦调用约定（组件 props / emits）：

| 暴露组件 | props（必需/可选） | emits | 用途 |
|:---|:---|:---|:---|
| `./Config` | `api`（必需，对象）、`initialConfig`（Object）、`pluginId`（String）、`sourcePluginId`（String）、`showSwitch`（Boolean，默认 true） | `save(payload)`、`close()`、`switch()`、`layout({maxWidth})` | 插件配置页 |
| `./Page` | `api`（必需） | `close()`、`switch()`、`action(payload)` | 插件详情页 |
| `./Dashboard` | `api`、`config`（`{key, attrs}`）、`allowRefresh`（Boolean）、`refreshInterval`（Number） | — | 仪表板卡片 |

- 前端通过 `props.api.get(path, {params})` / `props.api.post(path, body)` 调用插件 API；`api` 已携带宿主 Bearer 认证。

---

## 3. PanHub Phase 1 文件目录树

```text
PanHub/
├── LICENSE                              # 标准 GPL-3.0 全文（许可声明 GPL-3.0-or-later）
├── THIRD_PARTY_NOTICES.md               # 上游致谢与许可说明
├── package.v3.json                      # MoviePilot v3 插件索引（PanHub 0.1.0）
├── docs/
│   └── PHASE1_DESIGN.md                 # 本文档
├── icons/
│   └── panhub.png                       # 插件图标（通过 LQFHUB/PanHub 仓库 raw 链接引用）
├── plugins.v3/
│   └── panhub/
│       ├── __init__.py                  # 插件入口：元数据、生命周期、API/服务/事件注册
│       ├── pyproject.toml               # 原生 MoviePilot v3 插件工程与可选依赖声明
│       ├── requirements.txt             # pydantic>=2, p115client, httpx 等运行时依赖
│       ├── core/
│       │   ├── __init__.py
│       │   ├── models.py                # Pydantic 配置/API 模型与领域 dataclass
│       │   ├── provider.py              # CloudProvider 抽象基类与能力枚举
│       │   ├── registry.py              # 驱动注册表（provider_id -> 实现类）与账号运行时缓存
│       │   └── asset_store.py           # SQLite 资产库（DDL、迁移、CRUD、统计、级联删除预留）
│       ├── providers/
│       │   ├── __init__.py
│       │   └── p115/
│       │       ├── __init__.py
│       │       ├── client.py            # p115client 封装（限流、重试、Cookie 持久化）
│       │       ├── auth.py              # Cookie 导入校验、扫码登录会话
│       │       ├── checkin.py           # 每日签到
│       │       └── provider.py          # P115Provider(CloudProvider) 实现
│       ├── services/
│       │   ├── __init__.py
│       │   ├── strm_sync.py             # STRM 全量/增量同步（扫描->比对->生成/清理）
│       │   ├── life_events.py           # 媒体库生活事件监听（入库存档/离线/删除联动）
│       │   └── media_refresh.py         # 媒体库局部刷新（Emby/Jellyfin 通知或 API）
│       ├── gateway/
│       │   ├── __init__.py
│       │   ├── direct_link.py           # 302 直链签发/校验/缓存清理
│       │   └── mediawarp.py             # MediaWarp 托管：状态探测、启停、YAML 配置渲染
│       ├── dist/
│       │   └── assets/                  # 前端构建产物（remoteEntry.js 等，提交入库）
│       └── tests/  (放在仓库根 tests/)
├── frontend/
│   ├── package.json
│   ├── vite.config.js
│   ├── index.html
│   └── src/
│       ├── main.js
│       ├── App.vue
│       ├── api/http.js                  # 封装 props.api 与错误提示
│       ├── config/fields.js             # 配置表单字段元数据
│       ├── composables/
│       │   ├── useAccounts.js
│       │   ├── useSync.js
│       │   └── useSnackbar.js
│       └── components/
│           ├── Config.vue
│           ├── Page.vue
│           ├── Dashboard.vue
│           └── dialogs/QrLoginDialog.vue
└── tests/
    ├── conftest.py
    ├── test_models.py
    ├── test_asset_store.py
    ├── test_provider_contract.py
    ├── test_p115_auth.py
    ├── test_p115_checkin.py
    ├── test_p115_provider.py
    ├── test_strm_sync.py
    ├── test_life_events.py
    ├── test_media_refresh.py
    ├── test_direct_link.py
    ├── test_mediawarp.py
    ├── test_api_routes.py
    └── test_config_schema.py
```

> 说明：`tests/` 位于仓库根，通过 `tests/conftest.py` 将 `plugins.v3/panhub` 注入 `sys.path`（并以最小 stub 替代宿主 `app.sdk.plugin` 等模块），全部测试离线可运行，不访问真实网络、不依赖真实 Cookie。

---

## 4. 核心接口契约

### 4.1 `CloudProvider` 抽象基类（`core/provider.py`）

```python
class CloudProvider(ABC):
    provider_id: ClassVar[str]  # 如 "p115"

    def capabilities(self) -> ProviderCapabilities: ...
    @abstractmethod
    def validate_auth(self, auth: AuthCredential) -> AuthSession: ...
    @abstractmethod
    def get_account_info(self, session: AuthSession) -> AccountInfo: ...
    @abstractmethod
    def list_dir(self, session: AuthSession, dir_id: str, *, cursor: Optional[str] = None, limit: int = 200) -> PageResult: ...
    @abstractmethod
    def stat(self, session: AuthSession, file_id: str) -> Optional[CloudFile]: ...
    @abstractmethod
    def find_by_path(self, session: AuthSession, remote_path: str) -> Optional[CloudFile]: ...
    @abstractmethod
    def get_direct_link(self, session: AuthSession, file: CloudFile, *, user_agent: Optional[str] = None) -> DirectLink: ...
    @abstractmethod
    def close(self) -> None: ...

    # ---- 必选扩展（能力声明支持时必须实现）----
    @abstractmethod
    def generate_qr(self) -> QRCodeSession: ...
    @abstractmethod
    def poll_qr(self, session_id: str) -> QRCodeSession: ...
    @abstractmethod
    def checkin(self, session: AuthSession) -> CheckinResult: ...
    @abstractmethod
    def list_changes(self, session: AuthSession, *, since: Optional[int] = None, cursor: Optional[str] = None) -> ChangePage: ...

    # ---- Phase 2/3 预留（默认抛 NotImplementedError，由 capabilities 标记）----
    def transfer(self, session: AuthSession, source: TransferRequest) -> TransferResult:
        raise NotImplementedError("transfer is reserved for Phase 2")

    def delete_to_recycle(self, session: AuthSession, file_ids: Sequence[str], *, dry_run: bool = False) -> DeleteResult:
        raise NotImplementedError("delete_to_recycle is reserved for Phase 3")
```

`ProviderCapabilities` 字段：`qr_login: bool`、`cookie_auth: bool`、`checkin: bool`、`direct_link: bool`、`list_dir: bool`、`incremental_changes: bool`、`transfer: bool = False`、`delete_to_recycle: bool = False`、`max_batch_size: int`、`link_ua_required: bool`。

### 4.2 核心数据模型（`core/models.py`）

领域 dataclass（`@dataclass(slots=True)`）：

```python
@dataclass(slots=True)
class AuthCredential:
    provider: str
    account_id: str
    cookie: Optional[str] = None
    extra: dict[str, Any] = field(default_factory=dict)

@dataclass(slots=True)
class AuthSession:
    provider: str
    account_id: str
    authenticated: bool
    expires_at: Optional[int] = None
    user_id: Optional[str] = None
    credential: Optional[AuthCredential] = None

@dataclass(slots=True)
class AccountInfo:
    account_id: str
    provider: str
    name: str
    nickname: Optional[str] = None
    vip: bool = False
    space_used: Optional[int] = None
    space_total: Optional[int] = None
    uid: Optional[str] = None

@dataclass(slots=True)
class QRCodeSession:
    session_id: str
    provider: str
    status: Literal["pending", "scanned", "confirmed", "expired", "canceled", "failed"]
    qr_content: str
    qr_image_base64: Optional[str] = None
    expires_at: int = 0
    credential: Optional[AuthCredential] = None
    message: Optional[str] = None

@dataclass(slots=True)
class CloudFile:
    provider: str
    file_id: str
    parent_id: Optional[str]
    name: str
    is_dir: bool
    size: Optional[int] = None
    sha1: Optional[str] = None
    pickcode: Optional[str] = None
    path: Optional[str] = None
    mtime: Optional[int] = None

@dataclass(slots=True)
class PageResult:
    items: list[CloudFile]
    next_cursor: Optional[str] = None

@dataclass(slots=True)
class DirectLink:
    url: str
    expires_at: Optional[int] = None
    user_agent: Optional[str] = None
    headers: dict[str, str] = field(default_factory=dict)

@dataclass(slots=True)
class CheckinResult:
    account_id: str
    success: bool
    reward: Optional[str] = None
    points_delta: Optional[int] = None
    message: str = ""
    checked_at: int = 0

@dataclass(slots=True)
class TransferRequest:
    source_url: str
    target_dir_id: Optional[str] = None
    target_path: Optional[str] = None
    file_ids: list[str] = field(default_factory=list)

@dataclass(slots=True)
class TransferResult:
    success: bool
    task_id: Optional[str] = None
    transferred: list[CloudFile] = field(default_factory=list)
    message: str = ""

@dataclass(slots=True)
class DeleteResult:
    success: bool
    deleted_ids: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)
```

配置/API 校验模型使用 Pydantic v2 `BaseModel`（`extra="ignore"`、`str_strip_whitespace=True`）：`AccountConfig`、`StrmMappingConfig`、`SyncConfig`、`GatewayConfig`、`MediaWarpConfig`、`MediaRefreshConfig`、`LifeEventConfig`、`PanHubConfig`（字段见 §4.4 Schema）。

### 4.3 `asset_store.py` SQLite DDL

数据库路径：宿主插件数据目录下 `panhub_assets.db`（由 `get_data_path()` 或插件模块目录解析，禁止硬编码个人路径）。连接参数：`PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000;`，每次迁移幂等执行。

```sql
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY,
    applied_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id            TEXT PRIMARY KEY,             -- UUID，配置与数据库共用
    provider      TEXT NOT NULL,
    name          TEXT NOT NULL,
    remote_uid    TEXT,
    enabled       INTEGER NOT NULL DEFAULT 1,
    auth_status   TEXT NOT NULL DEFAULT 'unknown', -- unknown|valid|expired|error
    last_check_at INTEGER,
    created_at    INTEGER NOT NULL,
    updated_at    INTEGER NOT NULL,
    UNIQUE(provider, remote_uid)
);

CREATE TABLE IF NOT EXISTS assets (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    provider              TEXT NOT NULL,
    account_id            TEXT NOT NULL,
    file_id               TEXT NOT NULL,
    parent_id             TEXT,
    name                  TEXT NOT NULL,
    is_dir                INTEGER NOT NULL DEFAULT 0,
    size                  INTEGER,
    sha1                  TEXT,
    pickcode              TEXT,
    remote_path           TEXT,
    local_strm_path       TEXT,
    mapping_id            TEXT,
    media_type            TEXT,             -- movie|tv|episode|other
    status                TEXT NOT NULL DEFAULT 'active', -- active|missing|pending_delete|deleted
    etag                  TEXT,
    mtime                 INTEGER,
    last_seen_at          INTEGER,
    strm_generated_at     INTEGER,
    created_at            INTEGER NOT NULL,
    updated_at            INTEGER NOT NULL,
    -- Phase 3 级联删除预留字段
    deleted_at            INTEGER,
    delete_source         TEXT,             -- life_event|manual|cleanup|upstream
    delete_cooldown_until INTEGER,
    cascade_state         TEXT NOT NULL DEFAULT 'none', -- none|pending|cascading|done|failed
    cascade_root_id       TEXT,
    extra_json            TEXT,
    UNIQUE(provider, account_id, file_id)
);

CREATE INDEX IF NOT EXISTS idx_assets_account_status ON assets(provider, account_id, status);
CREATE INDEX IF NOT EXISTS idx_assets_mapping          ON assets(mapping_id);
CREATE INDEX IF NOT EXISTS idx_assets_status           ON assets(status);
CREATE INDEX IF NOT EXISTS idx_assets_deleted_at       ON assets(deleted_at);
CREATE INDEX IF NOT EXISTS idx_assets_cascade          ON assets(cascade_state, delete_cooldown_until);
CREATE INDEX IF NOT EXISTS idx_assets_remote_path      ON assets(provider, account_id, remote_path);
CREATE INDEX IF NOT EXISTS idx_assets_parent           ON assets(provider, account_id, parent_id);

CREATE TABLE IF NOT EXISTS sync_runs (
    id            TEXT PRIMARY KEY,
    account_id    TEXT,
    mapping_id    TEXT,
    mode          TEXT NOT NULL,                 -- full|incremental
    status        TEXT NOT NULL,                 -- running|succeeded|failed|canceled
    total         INTEGER NOT NULL DEFAULT 0,
    created       INTEGER NOT NULL DEFAULT 0,
    updated       INTEGER NOT NULL DEFAULT 0,
    skipped       INTEGER NOT NULL DEFAULT 0,
    failed        INTEGER NOT NULL DEFAULT 0,
    created_at    INTEGER NOT NULL DEFAULT 0,
    updated_at    INTEGER NOT NULL DEFAULT 0,
    started_at    INTEGER,
    finished_at   INTEGER,
    error         TEXT,
    summary_json  TEXT
);

CREATE INDEX IF NOT EXISTS idx_sync_runs_started ON sync_runs(started_at);

CREATE TABLE IF NOT EXISTS life_events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type    TEXT NOT NULL,
    provider      TEXT,
    account_id    TEXT,
    file_id       TEXT,
    remote_path   TEXT,
    payload_json  TEXT,
    processed     INTEGER NOT NULL DEFAULT 0,
    created_at    INTEGER NOT NULL,
    processed_at  INTEGER
);

CREATE INDEX IF NOT EXISTS idx_life_events_processed ON life_events(processed, created_at);

CREATE TABLE IF NOT EXISTS media_refresh_tasks (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    trigger       TEXT NOT NULL,                 -- life_event|manual|sync
    target_type   TEXT NOT NULL,                 -- item|library|path
    target_ref    TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'pending', -- pending|running|done|failed
    attempts      INTEGER NOT NULL DEFAULT 0,
    last_error    TEXT,
    created_at    INTEGER NOT NULL,
    updated_at    INTEGER NOT NULL
);
```

`asset_store.py` 公开方法：`initialize()`、`upsert_asset(...)`、`get_asset(provider, account_id, file_id)`、`list_assets(...)`、`mark_missing(provider, account_id, seen_before)`、`schedule_delete(provider, account_id, file_id, source, cooldown_until)`、`mark_deleted(...)`、`update_cascade_state(...)`、`stats()`、`record_sync_run(...)`、`record_life_event(...)`。其中 Phase 1 只读写 `active/missing` 与统计，`pending_delete/deleted/cascade_*` 字段写入路径预留但默认不启用实际删除。

### 4.4 插件持久化配置 JSON Schema

存储方式：MoviePilot 插件配置（`config` 对象，`extra="ignore"`）；敏感值（Cookie、网关签名密钥、API Key）只在后端保存与使用，所有 GET API 返回脱敏值（`cookie` 显示为 `***` 或 `masked: true`）。`gateway.sign_secret` 为空时由后端使用 `secrets.token_urlsafe(48)` 自动生成并持久化。

```json
{
  "type": "object",
  "additionalProperties": false,
  "properties": {
    "enabled": { "type": "boolean", "default": true },
    "accounts": {
      "type": "array",
      "default": [],
      "items": {
        "type": "object",
        "required": ["id", "provider", "name"],
        "properties": {
          "id": { "type": "string", "format": "uuid" },
          "provider": { "type": "string", "enum": ["p115"] },
          "name": { "type": "string", "minLength": 1, "maxLength": 64 },
          "enabled": { "type": "boolean", "default": true },
          "auth": {
            "type": "object",
            "properties": {
              "type": { "type": "string", "enum": ["cookie"], "default": "cookie" },
              "cookie": { "type": "string", "description": "敏感，后端持久化，API 脱敏返回" },
              "user_agent": { "type": "string" }
            }
          },
          "checkin": {
            "type": "object",
            "properties": {
              "enabled": { "type": "boolean", "default": true },
              "cron": { "type": "string", "default": "10 8 * * *" }
            }
          }
        }
      }
    },
    "strm_mappings": {
      "type": "array",
      "default": [],
      "items": {
        "type": "object",
        "required": ["id", "account_id", "remote_path", "local_path"],
        "properties": {
          "id": { "type": "string", "format": "uuid" },
          "account_id": { "type": "string" },
          "provider": { "type": "string", "default": "p115" },
          "remote_path": { "type": "string", "pattern": "^/" },
          "local_path": { "type": "string", "pattern": "^/" },
          "media_type": { "type": "string", "enum": ["movie", "tv", "mixed"], "default": "mixed" },
          "recursive": { "type": "boolean", "default": true },
          "extensions": { "type": "array", "items": { "type": "string" }, "default": [".mkv", ".mp4", ".ts", ".iso"] },
          "exclude_patterns": { "type": "array", "items": { "type": "string" }, "default": [] },
          "url_mode": { "type": "string", "enum": ["gateway_302", "direct_302"], "default": "gateway_302" },
          "conflict": { "type": "string", "enum": ["overwrite", "skip", "newer"], "default": "overwrite" },
          "cleanup_orphan": { "type": "boolean", "default": false },
          "enabled": { "type": "boolean", "default": true }
        }
      }
    },
    "sync": {
      "type": "object",
      "properties": {
        "cron": { "type": "string", "default": "0 4 * * *" },
        "concurrency": { "type": "integer", "minimum": 1, "maximum": 16, "default": 4 },
        "timeout_seconds": { "type": "integer", "minimum": 30, "default": 600 },
        "full_scan_interval_hours": { "type": "integer", "minimum": 1, "default": 24 },
        "include_hidden": { "type": "boolean", "default": false },
        "retry": {
          "type": "object",
          "properties": {
            "max_attempts": { "type": "integer", "minimum": 1, "default": 3 },
            "backoff_seconds": { "type": "integer", "minimum": 0, "default": 5 }
          }
        }
      }
    },
    "life_events": {
      "type": "object",
      "properties": {
        "enabled": { "type": "boolean", "default": true },
        "watch_events": { "type": "array", "items": { "type": "string" }, "default": ["TransferComplete", "DownloadFileComplete", "MediaDeleted"] },
        "debounce_seconds": { "type": "integer", "minimum": 0, "default": 10 }
      }
    },
    "gateway": {
      "type": "object",
      "properties": {
        "enabled": { "type": "boolean", "default": true },
        "public_base_url": { "type": "string", "default": "" },
        "sign_secret": { "type": "string", "description": "敏感，自动生成；API 脱敏返回" },
        "token_ttl_seconds": { "type": "integer", "minimum": 30, "default": 300 },
        "link_cache_ttl_seconds": { "type": "integer", "minimum": 0, "default": 180 },
        "cache_max_entries": { "type": "integer", "minimum": 100, "default": 4096 },
        "user_agent": { "type": "string", "default": "" },
        "allowed_client_cidrs": { "type": "array", "items": { "type": "string" }, "default": [] }
      }
    },
    "mediawarp": {
      "type": "object",
      "properties": {
        "enabled": { "type": "boolean", "default": false },
        "managed": { "type": "boolean", "default": false },
        "base_url": { "type": "string", "default": "" },
        "config_dir": { "type": "string", "default": "" },
        "binary_path": { "type": "string", "default": "" },
        "template": { "type": "string", "enum": ["config.yaml"], "default": "config.yaml" },
        "overrides": { "type": "object", "additionalProperties": true, "default": {} }
      }
    },
    "media_refresh": {
      "type": "object",
      "properties": {
        "enabled": { "type": "boolean", "default": false },
        "mode": { "type": "string", "enum": ["partial", "full"], "default": "partial" },
        "server_type": { "type": "string", "enum": ["emby", "jellyfin", "plex", "fnos", "webhook"], "default": "webhook" },
        "webhook_url": { "type": "string", "default": "" },
        "api_key": { "type": "string", "description": "敏感，API 脱敏返回" },
        "libraries": { "type": "array", "items": { "type": "string" }, "default": [] },
        "roots": { "type": "array", "items": { "type": "string" }, "default": [] },
        "debounce_seconds": { "type": "integer", "minimum": 0, "default": 20 },
        "batch_size": { "type": "integer", "minimum": 1, "default": 50 }
      }
    }
  }
}
```

### 4.5 后端 API 路由清单

统一前缀：`/api/v1/plugin/PanHub`（前端使用相对路径 `plugin/PanHub/...`）。除标注 `auth: none` 外均为 `auth: "bear"`。响应统一包裹：

```json
{ "code": 0, "msg": "ok", "data": { } }
```

错误时 `code != 0`、`msg` 为中文错误说明，HTTP 状态码沿用 200/400/401/404/409/500 并在 `data` 中返回结构化错误码。

#### 4.5.1 概览与账号

| 方法 | 路径 | 说明 |
|:---|:---|:---|
| GET | `/overview` | 仪表板聚合状态（插件启用、账号数、最近同步、资产统计） |
| GET | `/accounts` | 账号列表（Cookie 脱敏） |
| POST | `/accounts/{account_id}/cookie` | 导入/更新 Cookie 并校验 |
| POST | `/accounts/{account_id}/refresh` | 刷新账号信息与空间配额 |
| DELETE | `/accounts/{account_id}` | 移除账号（不删除远程文件） |

`GET /accounts` 响应示例：

```json
{
  "code": 0, "msg": "ok",
  "data": {
    "accounts": [
      {
        "id": "8f3b0c3e-7a5d-4b6e-9a2f-0d6c1e9a7b11",
        "provider": "p115",
        "name": "主账号",
        "enabled": true,
        "auth": { "type": "cookie", "configured": true, "cookie_masked": "UID=***; CID=***; SEID=***" },
        "auth_status": "valid",
        "last_check_at": 1767225600,
        "info": { "nickname": "示例用户", "vip": true, "space_used": 123456, "space_total": 1099511627776 },
        "checkin": { "enabled": true, "cron": "10 8 * * *" }
      }
    ]
  }
}
```

`POST /accounts/{account_id}/cookie` 请求：

```json
{ "cookie": "UID=<PLACEHOLDER>; CID=<PLACEHOLDER>; SEID=<PLACEHOLDER>", "user_agent": "", "validate": true }
```

响应 `data`：`{ "account_id": "...", "valid": true, "info": { "nickname": "...", "vip": true, "space_used": 0, "space_total": 0 }, "message": "Cookie 校验成功" }`；校验失败返回 `valid: false` 与 `code: 4001`。

#### 4.5.2 115 扫码登录与签到

| 方法 | 路径 | 说明 |
|:---|:---|:---|
| POST | `/auth/p115/qrcode` | 生成扫码登录二维码（可带 `account_id` 绑定到已有账号） |
| GET | `/auth/p115/qrcode/{session_id}` | 轮询扫码状态 |
| POST | `/auth/p115/qrcode/{session_id}/cancel` | 取消扫码会话 |
| POST | `/checkin/p115` | 手动触发签到（可指定 `account_id`，缺省全部启用账号） |
| GET | `/checkin/history` | 最近签到结果（分页） |

`POST /auth/p115/qrcode` 请求：`{ "account_id": null, "name": "新账号" }`

响应：

```json
{
  "code": 0, "msg": "ok",
  "data": {
    "session_id": "qr_01J...",
    "provider": "p115",
    "status": "pending",
    "qr_content": "https://qrcode.example.invalid/...",
    "qr_image_base64": "data:image/png;base64,...",
    "expires_at": 1767225900
  }
}
```

`GET /auth/p115/qrcode/{session_id}` 响应：

```json
{
  "code": 0, "msg": "ok",
  "data": {
    "session_id": "qr_01J...",
    "provider": "p115",
    "status": "confirmed",
    "account_id": "8f3b0c3e-7a5d-4b6e-9a2f-0d6c1e9a7b11",
    "message": "登录成功"
  }
}
```

`status` 枚举：`pending | scanned | confirmed | expired | canceled | failed`；`confirmed` 时后端自动保存 Cookie 并写入 `accounts`，但响应绝不回传完整 Cookie。

`POST /checkin/p115` 请求：`{ "account_id": null }`；响应：

```json
{
  "code": 0, "msg": "ok",
  "data": {
    "results": [
      { "account_id": "8f3b...", "success": true, "reward": "空间 30MB", "points_delta": 30, "message": "签到成功", "checked_at": 1767225600 }
    ]
  }
}
```

#### 4.5.3 STRM 同步

| 方法 | 路径 | 说明 |
|:---|:---|:---|
| POST | `/sync/strm` | 触发全量或增量 STRM 同步 |
| GET | `/sync/status` | 当前/最近同步任务状态 |
| POST | `/sync/strm/cancel` | 取消正在执行的同步任务 |
| GET | `/strm/mappings` | 读取 STRM 映射（脱敏配置） |
| POST | `/strm/mappings/test` | 校验本地路径可写性与远端路径可达性 |

`POST /sync/strm` 请求：

```json
{
  "mode": "incremental",
  "account_ids": [],
  "mapping_ids": [],
  "dry_run": false,
  "force": false
}
```

响应：

```json
{
  "code": 0, "msg": "ok",
  "data": { "run_id": "sync_01J...", "mode": "incremental", "status": "running", "started_at": 1767225600 }
}
```

`GET /sync/status` 响应：

```json
{
  "code": 0, "msg": "ok",
  "data": {
    "current": {
      "run_id": "sync_01J...",
      "mode": "incremental",
      "status": "succeeded",
      "total": 120,
      "created": 12,
      "updated": 3,
      "skipped": 105,
      "failed": 0,
      "started_at": 1767225600,
      "finished_at": 1767225712,
      "error": null
    },
    "recent": []
  }
}
```

#### 4.5.4 生活事件与媒体库局部刷新

| 方法 | 路径 | 说明 |
|:---|:---|:---|
| GET | `/life-events/status` | 监听启停状态与最近事件 |
| POST | `/life-events/start` | 启动事件监听 |
| POST | `/life-events/stop` | 停止事件监听 |
| GET | `/media-refresh/status` | 局部刷新队列状态 |
| POST | `/media-refresh/run` | 手动触发局部/全量刷新 |
| POST | `/media-refresh/test` | 测试媒体服务器/Webhook 连通性 |

`POST /media-refresh/run` 请求：

```json
{ "mode": "partial", "targets": ["/media/115/影视/示例电影 (2025)"], "library_ids": [], "force": false }
```

响应：`{ "code": 0, "msg": "ok", "data": { "queued": 1, "task_ids": [12] } }`。

#### 4.5.5 资产统计

| 方法 | 路径 | 说明 |
|:---|:---|:---|
| GET | `/assets/stats` | 汇总统计（按 provider/account/status/media_type） |
| GET | `/assets` | 资产分页列表（支持过滤） |
| GET | `/assets/{asset_id}` | 单条资产详情 |

`GET /assets/stats` 响应：

```json
{
  "code": 0, "msg": "ok",
  "data": {
    "total_files": 1024,
    "total_dirs": 96,
    "total_size": 123456789012,
    "strm_generated": 1000,
    "by_status": { "active": 1000, "missing": 24, "pending_delete": 0, "deleted": 0 },
    "by_provider": { "p115": 1024 },
    "by_account": { "8f3b...": 1024 },
    "by_media_type": { "movie": 400, "tv": 624 },
    "last_sync_at": 1767225712
  }
}
```

`GET /assets` 查询参数：`provider`、`account_id`、`status`、`media_type`、`mapping_id`、`keyword`、`page`（默认 1）、`page_size`（默认 50，最大 200）。响应 `data`：`{ "items": [AssetRecord...], "total": 1024, "page": 1, "page_size": 50 }`。

#### 4.5.6 302 直链网关

| 方法 | 路径 | auth | 说明 |
|:---|:---|:---|:---|
| GET | `/direct-link/{token}` | none | 校验签名 token，解析缓存/实时直链并 302 重定向；失败返回 403/404 |
| POST | `/direct-link/issue` | bear | 为指定资产签发短时签名链接（调试/前端预览用） |
| GET | `/gateway/status` | bear | 网关开关、缓存命中率、最近签发数（脱敏） |
| POST | `/gateway/cache/clear` | bear | 清空直链缓存 |

`POST /direct-link/issue` 请求：`{ "account_id": "...", "file_id": "..." }`（或 `asset_id`）；响应：

```json
{
  "code": 0, "msg": "ok",
  "data": {
    "url": "http://<public_base_url>/api/v1/plugin/PanHub/direct-link/<token>",
    "token": "<signed-token>",
    "expires_at": 1767225900
  }
}
```

直链 token 格式与验签：`base64url(payload).base64url(hmac_sha256(payload, sign_secret))`；`payload = {"p": provider, "a": account_id, "f": file_id, "exp": unix_ts, "n": nonce}`。服务端先查 `link_cache_ttl_seconds` 缓存，未命中则调用 `provider.get_direct_link(...)`；响应头设置 `Location` 与 `Cache-Control: no-store`。`sign_secret` 永不出现在任何 API 响应中。

#### 4.5.7 MediaWarp 托管

| 方法 | 路径 | 说明 |
|:---|:---|:---|
| GET | `/mediawarp/status` | 托管开关、外部服务可达性、版本/运行状态 |
| POST | `/mediawarp/start` | 启用/启动托管（`managed: true` 时拉起，否则仅状态置为 enabled） |
| POST | `/mediawarp/stop` | 停用托管 |
| GET | `/mediawarp/config/render` | 渲染目标 `config.yaml` 文本（敏感字段脱敏，供预览） |
| POST | `/mediawarp/config/apply` | 校验并写入 MediaWarp 配置，可选重启 |

`GET /mediawarp/status` 响应：

```json
{
  "code": 0, "msg": "ok",
  "data": {
    "enabled": true,
    "managed": false,
    "base_url": "http://mediawarp:9099",
    "reachable": true,
    "state": "healthy",
    "config_hash": "sha256:...",
    "last_applied_at": 1767225600
  }
}
```

`POST /mediawarp/config/apply` 请求：`{ "overrides": { "proxy": { "enable": true }, "strm": { "enable": true } }, "write_file": true, "restart": false }`；响应：`{ "code": 0, "msg": "ok", "data": { "written": true, "config_hash": "sha256:...", "restarted": false } }`。

> MediaWarp 配置仅以本插件自有模板渲染输出（YAML 键：`server`、`proxy`、`strm`、`custom`、`filter`、`logger` 等），不内嵌或再分发 MediaWarp 源码。

---

## 5. 前端接口约定

- 组件路径与 `vite.config.js` 的 `exposes` 严格对应：`./Page`、`./Config`、`./Dashboard`。
- `Config.vue`：从 `props.initialConfig` 初始化本地 `reactive` 配置，保存时 `emit("save", config)` 并调用 `api.post("plugin/PanHub/config", {...})`（宿主标准插件配置保存也可由 `emit("save")` 交由宿主处理）。内置账号管理（Cookie 导入、二维码弹窗）、STRM 映射编辑、同步/网关/MediaWarp/媒体刷新开关。
- `Page.vue`：展示运行状态、同步进度、资产统计、生活事件启停与手动触发；通过 `api.get/post` 调用 §4.5 全部 bearer 路由，禁止在组件内持久化 Cookie/密钥。
- `Dashboard.vue`：依据 `props.config.key` 调用 `plugin/PanHub/overview` 或 `plugin/PanHub/assets/stats`，遵循 `refreshInterval` 轮询，支持 `allowRefresh`。
- 所有前端提示使用 Vuetify snackbar；CSS 仅依赖宿主共享的 `vuetify/styles`，不额外打包 Vue/Vuetify。

---

## 6. 测试与验收标准（Phase 1）

1. `python -m compileall -q plugins.v3/panhub` 通过；所有类/方法/函数含中文 docstring。
2. `pytest tests/ -q` 全绿，且**完全离线**：
   - Mock `p115client` 客户端，不产生真实网络请求；
   - 使用临时目录 SQLite 验证 DDL、唯一约束、索引与 `stats()`；
   - 契约测试验证 `P115Provider` 实现 `CloudProvider` 全部抽象方法并正确声明 Phase 2/3 预留方法抛 `NotImplementedError`；
   - 直链网关测试验签、过期、缓存命中与 `Cache-Control: no-store`；
   - MediaWarp 测试仅验证 YAML 渲染与状态探测（mock HTTP），不依赖真实二进制。
3. `package.v3.json` 中 `PanHub.version == plugin_version == "0.1.0"`，且无个人路径/域名/Token。
4. `plugins.v3/panhub/dist/assets/remoteEntry.js` 存在且引用资源齐全（前端构建后提交）。
5. 仓库根 `LICENSE` 为完整 GPLv3 标准文本，`THIRD_PARTY_NOTICES.md` 完整覆盖上游致谢。
