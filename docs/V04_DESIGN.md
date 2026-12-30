# PanHub v0.4.0 设计与实现说明

本文档记录 PanHub `v0.4.0` 的核心问题根因、协议设计与交互规范，覆盖 115 签到与账号信息、生活事件热同步、网盘 / 本地目录选择器、固定宽高模态壳层与 TMDB 宿主配置复用。接口字段以实际契约（`/checkin/p115`、`/accounts/{account_id}/refresh`、`/browse/cloud`、`/browse/local`、`/discover/meta`）为准；文档中不包含任何个人地址、密码、Token 或 Cookie。

---

## 一、版本概览

v0.4.0 聚焦四类稳定性与交互问题：

1. **115 签到请求挂起 / 超时失败**：旧签到接口与当前 115 协议不匹配，且缺少状态查询与幂等处理。
2. **账号信息与空间展示不完整**：昵称、VIP 与空间配额字段读取不准确；新增 / 扫码 / 删除账号后生活事件监听仍使用旧账号列表。
3. **目录配置只能手填路径**：STRM 映射、转存目标目录与订阅目录缺少可视化选择，手填路径易错且本地路径存在注入风险。
4. **配置 / 概览弹窗高度跳动、表单松散，TMDB 还需在插件内重复配置 Key**：加载与切换标签时布局抖动，控件尺寸偏大，且与宿主系统设置重复维护凭据。

对应交付：

- 后端：115 签到改用 `android/2.0/user/points_sign` 真实协议（状态查询 + token 签名 + 幂等防重 + 合理超时）；账号信息改由 `user/info` + `files/index_info` 读取；`LifeEventWatcher.update_accounts` 热同步；`CloudProvider.list_dirs` 契约与 `P115Provider.list_dirs` 实现；`GET /browse/cloud`、`GET /browse/local` 安全只读接口；TMDB 凭据直接复用 MoviePilot 宿主系统设置。
- 前端：统一 `.panhub-modal-shell` 固定宽高壳层与 `.panhub-ui` 紧凑精致表单体系；新增 `DirectoryPickerDialog.vue` 并接入全站目录输入；配置页 TMDB 改为只读宿主状态提示。

---

## 二、115 签到：超时根因分析与新协议设计

### 2.1 根因分析

- 旧实现请求的是历史 `webapi` 签到接口，而当前 115 客户端签到协议已迁移到 `proapi.115.com/android/2.0/user/points_sign`；旧接口会长时间无响应或直接失败，导致请求挂起并在插件侧表现为超时。
- 旧实现只做一次 POST，没有先查询「今日是否已签到」，用户重复点击或定时任务重跑时容易得到歧义错误。
- 缺少协议要求的 `token` 签名与 `token_time`，且未携带移动端 UA 与 `Referer: https://115.com/`，被上游识别为非客户端请求。
- 插件侧单账号签到执行超时设置偏短，遇到上游慢响应时被提前中断，错误信息也不够明确。

### 2.2 新协议设计（`providers/p115/checkin.py`）

```text
P115CheckinService.perform_checkin(account_id)
  ├─ 幂等检查：按 account_id + 本地日期(YYYY-MM-DD) 查询 checkin_state
  │     当日已成功 ──► 直接返回缓存结果（不重复请求上游）
  ├─ 账号 / 客户端可用性校验
  ├─ 步骤 1：GET https://proapi.115.com/android/2.0/user/points_sign
  │     解析 data.is_sign_today / continuous_day / total_points
  │     已签到（is_sign_today=1 或返回文案含「今日已签到」等）──► 幂等成功（points_delta=0）
  ├─ 步骤 2：未签到则生成签名 token
  │     token = sha1("{UID}-Points_Sign@#115-{timestamp}")
  │     UID 依次取会话 user_id → Cookie UID → 客户端 Cookie UID
  │     缺少 UID ──► 明确失败「Cookie 缺少 UID，无法生成签到签名」
  ├─ POST https://proapi.115.com/android/2.0/user/points_sign
  │     form: token=...&token_time=...
  │     请求头：移动端 Android 115Browser UA、Accept、Accept-Language、Referer
  └─ 结果解析与持久化、可选通知
```

### 2.3 幂等与错误处理

- **幂等键**：`account_id + 本地日期`。成功结果持久化到 SQLite `checkin_state` 表（无存储时回退进程内内存记录）；当日重复触发直接返回缓存成功结果，不消耗上游请求。
- **已签到文案识别**：`今日已签到`、`今日已签`、`已经签到`、`已签到` 等返回均归类为幂等成功，并在消息中补充连续签到天数与当前积分（可得时）。
- **错误分类**：`map_p115_error` 将上游响应映射为中文原因；Cookie 失效 / 需重新登录归为认证失败并提示重新登录；风控响应归为风控拦截；网络异常区分超时（`网络请求超时: ...`）与其他异常，不再吞掉真实原因。
- **超时配置**：插件执行单账号签到使用 60 秒超时保护（`_run_with_timeout(..., timeout=60.0)`），底层 `P115RateLimitedClient` 默认单请求超时 20 秒并支持按请求覆盖；超时后返回结构化失败结果且仍写入当日状态，避免任务线程无限等待。
- **结果结构**：`CheckinResult` 包含 `account_id / success / reward / points_delta / message / checked_at`；签到成功后按可获得字段补充「获得 N 枫叶 / 连续签到 N 天 / 当前积分 N」，并通过宿主消息通道发送格式化通知，通知异常不影响结果持久化。

### 2.4 接口契约

| 端点 | 方法 | 说明 |
| --- | --- | --- |
| `/checkin/p115` | POST | 请求体 `account_id?`；缺省对全部启用的、支持 `checkin` 能力的账号执行签到。响应 `results[] / total / success_count / message` |
| `/checkin/history` | GET | 查询最近签到历史（`limit` 最大 200），来源于 `checkin_state` 持久化记录 |

---

## 三、账号信息、空间展示与生活事件热同步

### 3.1 账号信息刷新（`providers/p115/provider.py`）

- **用户信息**：调用 `user/info`，兼容多种字段命名提取 `user_id / uid`、`name / nickname / user_name / uname` 与 `vip / is_vip / svip / vip_info`；提取失败时回退会话中的 `user_id / account_id`。
- **空间配额**：调用 `files/index_info`（参数 `count_space_nums=0`），兼容读取 `space_info.all_total / all_use`（对象或数值）与 `space_total / space_used` 等字段；当空间接口失败时忽略异常并保留 `user/info` 中已解析的空间字段，保证刷新不因单一端点失败而整体报错。
- **认证错误映射**：`user/info` 返回登录 / Cookie / 认证相关错误时转为 `ProviderAuthError`，API 层返回 `4001`，提示用户重新登录。

### 3.2 生活事件监听热同步（`services/life_events.py`）

- 旧行为只在插件启动初始化时解析一次监听账号；后续通过配置页新增、扫码绑定、Cookie 导入或删除账号后，`LifeEventWatcher` 仍监听旧列表，导致新账号事件不触发、已删账号持续轮询。
- 新增 `LifeEventWatcher.update_accounts(accounts)`（兼容别名 `refresh_accounts` / `set_accounts`）：在锁内仅重建 `_sources` 账号来源列表，**不清空既有事件游标与去重窗口**，因此热更新不会造成重复处理或漏处理。
- 插件层 `_refresh_life_watcher_accounts()` 在账号新增 / 导入 / 扫码确认 / 删除等变更路径后调用；若监听器尚未初始化则安全跳过，刷新异常只记录告警不影响主流程。

---

## 四、多网盘与本地目录选择器

### 4.1 `CloudProvider.list_dirs` 契约（`core/provider.py`）

在既有 `list_dir`（按目录 ID 分页列举文件）之外新增面向「目录选择」的文件夹列举契约：

```text
list_dirs(account, parent_id="0", path="/", limit=200, offset=0) -> dict
  ├─ current_id / current_path / parent_id
  ├─ breadcrumbs[{id, name, path}]
  ├─ dirs[{id, cid, name, path, parent_id}]
  └─ total / has_more / offset / limit
```

- 仅返回文件夹（`show_dir=1`），不返回普通文件；`limit` 在驱动与 API 两侧均收敛到 `1..500`；`offset` 负数归零。
- 驱动能力声明支持 `list_dir`，未实现 `list_dirs` 的驱动在 API 层返回「当前驱动不支持目录列举」，不影响其他能力。

### 4.2 `P115Provider.list_dirs` 实现

- 纯 HTTP（复用 `P115RateLimitedClient`，继承限流、重试与错误映射），调用 `files` 端点，参数 `aid=1 / cid / offset / limit / show_dir=1 / nf=1`。
- **排序不兼容自动回退**：上游返回错误码 `20130827` 或文案包含「排序不兼容 / 不支持」时，自动切到 `https://aps.115.com/natsort/files.php` 并附带 `record_open_time=1` 重试一次；仍失败则返回中文错误。
- **路径与面包屑**：按当前路径拼接子目录 `path`；优先采用上游返回的 `breadcrumbs`，缺失时按 `current_path` 逐段构造（根为 `{"id":"0","name":"根目录","path":"/"}`）。
- **错误透传**：风控响应转 `ProviderRiskControlError`，Cookie 失效转 `ProviderAuthError`，其余转 `ProviderError`，交由 API 映射为明确状态码。

### 4.3 API 契约

| 端点 | 方法 | 鉴权 | 说明 |
| --- | --- | --- | --- |
| `/browse/cloud` | GET | `auth: bear` | 浏览网盘目录（仅文件夹）；参数 `account_id? / provider? / parent_id=0 / path=/ / limit=200 / offset=0` |
| `/browse/local` | GET | `auth: bear` | 安全浏览服务器本地目录（仅文件夹）；参数 `path=/` |

**`GET /browse/cloud` 行为**

- 未传 `account_id` 时自动选择首个启用的、匹配 `provider` 且带 Cookie 的账号；未指定账号且无可用账号返回 `4404`；账号不存在返回 `4404`。
- `provider` 支持 `115` / `p115` 归一化；与账号实际类型不一致返回 `400`。
- 响应：`provider / account_id / account_name / current_id / current_path / parent_id / breadcrumbs / dirs / total / has_more / offset / limit`。
- 错误码：会话未认证 `4001`、风控 `429`、驱动错误 `5002`、未知异常 `5001`、分页参数非法 `400`。

**`GET /browse/local` 行为**

- 响应：`current_path / parent_path / breadcrumbs[{name, path}] / dirs[{name, path}] / quick_roots[{name, path}]`。
- **路径安全校验**（`_normalize_local_browse_path`）：仅接受绝对路径；拒绝非字符串、空字节 `\x00`、反斜杠 `\`、相对路径、首段盘符注入（如 `C:`）、`.` / `..` 路径穿越与 ASCII 控制字符；校验失败返回 `400 非法路径`。
- **目录校验**：不存在返回 `4404`，目标不是目录返回 `400`；目录本身无权限时返回安全空列表而不崩溃；子项 `is_dir` / 权限异常逐项跳过，只输出目录并按名称不区分大小写排序。
- **动态 `quick_roots`**：仅从通用容器挂载点候选（`/`、`/media`、`/data`、`/mnt`、`/downloads`、`/config`）中动态探测真实存在且可读的目录后返回，**不硬编码任何个人路径或用户目录**。

### 4.4 前端 `DirectoryPickerDialog.vue`

- 通用目录选择弹窗，支持 `mode: cloud | local`；props 包含 `modelValue / api / pluginId / mode / accountId / accountName / provider / initialPath / initialCid / title`，事件 `update:modelValue` 与 `select`（返回所选目录名称与路径）。
- 交互：顶栏标题 + 模式 / 账号徽章 + 关闭；导航工具条提供返回上级、可点击面包屑（自动滚动到末尾）、刷新、本地模式快捷挂载点与当前层关键词过滤；列表区独立滚动，含骨架屏、错误重试、过滤无结果空态与空目录提示；请求序号 `requestSeq` 防止快速切换目录时旧响应覆盖新状态。
- 全站接入：`Config.vue`（STRM 映射、转存目录等）、`SubscriptionsView.vue`、`SearchTransferView.vue` 与 `QuickSearchTransferDialog.vue` 的目录输入均由该弹窗承接，用户不再需要手填路径。

---

## 五、固定宽高模态壳层与紧凑精致表单规范

### 5.1 固定宽高模态壳层（`.panhub-modal-shell`）

问题根因：旧配置页 / 概览页随标签切换与异步加载内容高度变化，弹窗外框反复伸缩跳动；长列表导致页面级滚动，头部与操作区滚出视口。

方案（`frontend/src/styles/panhub.css`，`Config.vue` 与 `Page.vue` 共用）：

```text
.panhub-modal-shell    width:100%; height:min(76vh,680px); min-height:620px; max-height:76vh
                       移动端 <=768px：height:85vh; min-height:480px; max-height:85vh
├─ .panhub-modal-header  flex:0 0 auto; min-height:54px  （标题 / 操作区固定）
├─ .panhub-modal-tabs    flex:0 0 auto                    （标签栏固定）
├─ .panhub-modal-body    flex:1 1 0; min-height:0; overflow-y:auto; scrollbar-gutter:stable
└─ .panhub-modal-footer  flex:0 0 auto; min-height:52px  （底部操作区固定）
```

- 壳层固定尺寸 + `overflow:hidden`，只有主体区内部滚动；`scrollbar-gutter: stable` 预留滚动条槽位，加载骨架 / 空态 / 列表切换不引起横向或纵向跳动。
- 移动端单独收敛为 `85vh` 并降低最小高度，兼顾小屏可用性。

### 5.2 `.panhub-ui` 紧凑精致表单规范

- 所有覆盖规则严格限定在 `.panhub-ui` 命名空间下（并配合 `.panhub-modal-shell`），**不修改宿主全局 Vuetify 样式，零样式污染**。
- 表单基线：字号 `13px`、行高 `1.45`；输入框 / 下拉框 / 自动完成 / 文本域统一 `--v-input-control-height: 34px`，`.v-field` 最小高度 `34px`、圆角 `8px`、内边距收紧；文本域最小高度 `68px`。
- 标签与细节：浮动标签 `11px`、普通标签 `12.5px`；muted 边框默认 `0.24` 透明度，悬停 `0.42`，聚焦使用主题 `primary` 色；消息、开关、复选等同步收紧高度与间距。
- 颜色全部使用 Vuetify 主题语义变量与 `rgba(var(--v-border-color), ...)`，自动适配深浅色主题。

---

## 六、TMDB 凭据直接复用 MoviePilot 宿主配置

### 6.1 设计目标与根因

- 旧方案要求在 PanHub 插件 `charts` 中单独填写 TMDB API Key / Bearer Token，与 MoviePilot 系统设置重复维护，用户容易漏填或配置不一致。
- v0.4.0 明确：**TMDB 凭据以 MoviePilot 系统设置为唯一来源**，插件内不再要求也不会使用独立填写的 API Key；旧配置字段仅保留向后兼容占位。

### 6.2 读取与优先级（`search/discover.py`）

```text
resolve_tmdb_settings(config, host_settings)
  ├─ 宿主：TMDB_API_KEY / TMDB_API_DOMAIN / TMDB_IMAGE_DOMAIN / PROXY_HOST（回退 PROXY）
  ├─ configured = bool(宿主 TMDB_API_KEY)；source = "moviepilot" | "none"
  ├─ api_key = 宿主 TMDB_API_KEY（插件旧 tmdb_api_key / tmdb_bearer_token 不参与生效）
  ├─ api_base：宿主 TMDB_API_DOMAIN 归一化优先 → 插件 charts.tmdb_api_base → 官方默认基址
  ├─ proxy：宿主 PROXY_HOST → 插件 charts.http_proxy → search.http_proxy
  ├─ image_base：宿主 TMDB_IMAGE_DOMAIN 非官方域名时生成 https://{host}/t/p/w500，否则默认官方图床
  └─ language：charts.tmdb_language（默认 zh-CN）
```

- 宿主设置通过安全 `try/except` 从 `app.core.config.settings` 读取，缺失或异常时视为未配置，不抛 500。
- `get_discover_meta()` 与插件配置接口输出只读 `tmdb_host_status`：`{configured, source, message}`；`configured=false` 时返回中文引导「尚未在 MoviePilot 系统设置中配置 TMDB API Key，请前往 MoviePilot 系统设置填写 TMDB_API_KEY 后重试」，榜单接口返回 `configured=false`、`items=[]` 与友好 `setup_hint`。
- 榜单抓取客户端（`ChartSubscriptionService` 使用的 TMDB 客户端）同样使用宿主 Key、宿主自定义域名与宿主代理。

### 6.3 前端只读状态提示（`Config.vue`）

- 配置页 TMDB 区域改为只读状态条（`ph-readonly-notice`）：已就绪（success，绿点）/ 未配置（warning，黄点）/ 宿主托管（默认），附带 tooltip 说明与「已就绪 / 未配置 / 宿主托管」状态 Chip，不再渲染 API Key / Bearer Token 输入框。
- 保存配置时前端主动移除 `charts.tmdb_api_key` 与 `charts.tmdb_bearer_token` 字段；后端仍兼容历史配置读取，但 TMDB 生效值始终来自宿主。

---

## 七、兼容性与安全约定

- 版本号同步：`package.v3.json`、`plugins.v3/panhub/pyproject.toml`、`PanHub.plugin_version` 与单元测试断言均保持 `0.4.0` 一致。
- 目录浏览接口均为 `auth: bear` 只读 GET，不暴露写操作；本地浏览严格拦截空字节与路径穿越，`quick_roots` 仅输出通用挂载点，不返回个人路径。
- TMDB 宿主凭据仅在插件后端读取使用，不回传前端，也不写入插件配置响应（仅返回 `configured / source / message` 只读状态）。
- Cookie、Token、API Key 等敏感字段在 GET API 与配置输出中保持脱敏；仓库与文档不包含个人内网地址、个人路径、真实密码、Token 或 Cookie。
- 前端产物提交在 `plugins.v3/panhub/dist/assets/`，通过 `cd frontend && npm run build` 重新生成。

---

## 八、验证摘要

- 离线测试：`python3 -m pytest tests/test_v04_checkin_and_browse.py -q` 覆盖 115 签到首次成功 token 签名与请求头、已签到幂等、Cookie 失效明确原因、POST 认证失败与超时网络错误、账号昵称 / VIP / 空间配额、生活事件账号热同步、网盘目录分页 / 过滤 / 面包屑 / 排序回退 / 风控透传、本地目录安全校验与动态 `quick_roots`、TMDB 宿主配置复用与旧字段兼容。
- 插件版本与卫生测试：`python3 -m pytest tests/test_plugin_v3_and_hygiene.py -q` 断言 `plugin_version` 与索引版本均为 `0.4.0`。
- 全量测试：`python3 -m pytest -q` 全量通过。
- 前端构建：`cd frontend && npm run build` 成功产出 `remoteEntry.js` 及全部联邦模块。
