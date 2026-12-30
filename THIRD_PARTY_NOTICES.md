# Third-Party Notices

PanHub 基于开源社区生态构建，采用 **GPL-3.0-or-later** 许可（完整协议见仓库根 `LICENSE`）。
以下为本项目在设计、协议对接与运行依赖层面参考或引用的上游项目及许可说明。

> 说明：PanHub 在 Phase 1 中未复制任何上游项目源码。凡标注「协议/接口参考」的项目，仅参考其公开的插件接口、配置语义或外部互操作协议。

## 1. MoviePilot

- 项目：MoviePilot（MoviePilot v2 / v3 宿主）
- 用途：插件宿主平台、插件接口（`_PluginBase`、`get_api`、`get_service`、`get_render_mode` 等）与插件市场清单规范（`package.v2.json` / `package.v3.json`）
- 许可证：GPL-3.0
- 说明：PanHub 作为 MoviePilot 插件运行，插件入口与前端模块联邦约定遵循 MoviePilot 插件开发规范。

## 2. PanBox

- 项目：PanBox（网盘助手，MoviePilot 社区插件）
- 用途：插件形态、独立数据库资产存储思路、Vue3 模块联邦前端结构（`Page` / `Config` / `Dashboard` 暴露约定与 props/emits 约定）参考
- 许可证：GPL-3.0（上游仓库 README 声明源自 GPL-3.0 项目；本地调研副本未附独立 LICENSE 文件）
- 说明：PanHub 的插件布局、配置与前端组件契约参考了 PanBox 的公开实现形态；因同属 GPL-3.0 生态，PanHub 采用 GPL-3.0-or-later 以保持许可兼容。
- Phase 2 声明：搜索/转存/榜单能力仅参考其公开接口事实与 PanBox 协议形态，**未复制任何 PanBox 源码**；**CloudSaver 未被参考或复用，也未接入 PanHub**。

## 3. P115StrmHelper

- 项目：P115StrmHelper（115 网盘 STRM 助手，MoviePilot 社区插件）
- 用途：115 网盘 STRM 生成、302 跳转与配置语义的协议参考
- 许可证：GPL-3.0
- 说明：仅作架构与协议参考，未复制源码。

## 4. MediaWarp

- 项目：MediaWarp（Emby / Jellyfin / 飞牛影视 STRM 播放中间件，Go 实现及 MoviePilot 社区插件）
- 用途：作为外部可选服务进行互操作（状态探测、启停托管、YAML 配置模板渲染与配置下发）
- 许可证：修改版 GNU Affero General Public License v3（附加归属声明、禁止商用及衍生开源声明条款）
- 说明：MediaWarp 的附加条款不属于 OSI 认可的自由软件许可，**PanHub 不复制、不内嵌、不再分发 MediaWarp 的任何源码或修改版**，仅按其公开配置结构渲染独立模板并通过 HTTP 与之通信。若用户选择启用 MediaWarp 托管，应由用户自行获取并遵守 MediaWarp 的许可条款。

## 5. p115client

- 项目：p115client（115 网盘 Python SDK）
- 用途：PanHub 内置 115 网盘驱动（登录、目录遍历、直链获取、签到等）的运行时依赖
- 许可证：MIT
- 说明：MIT 与 GPL-3.0-or-later 兼容，按原许可保留其版权与许可声明。

## 6. 外部协议与服务对接（Phase 2）

以下服务仅在运行时通过公开 HTTP 协议对接，PanHub 不复制、不内嵌、不再分发其任何源码，通常不引入新的许可证义务：

- **PanSou**：对接其公开搜索 HTTP API（`/api/search`、可选 `/api/auth/login`、`/api/health`）与自定义 Header/Token 能力；仅按公开请求/响应字段调用，未复制源码。
- **Telegram 公开频道**：抓取 `t.me/s/<channel>` 公开网页并解析消息与 115 分享链接；仅作公开协议对接。
- **豆瓣公开榜单**：使用 `movie.douban.com/j/search_subjects` 公开榜单接口与可选 frodo 接口/自定义 RSSHub 兜底地址；仅作公开协议对接，不复制其解析实现。
- **TMDB v3 API**：使用 `api.themoviedb.org/3` 公开 REST API（支持自定义镜像基址）获取榜单数据；仅作公开协议对接。
- **CloudSaver**：**未参考、未复用、未接入**。

## 7. 运行时依赖

PanHub 的 Python 依赖（如 `pydantic`、`httpx`、`p115client` 等）与前端依赖（`vue`、`vuetify`、`vite`、`@originjs/vite-plugin-federation` 等）分别遵循其各自的开源许可证，由包管理器在安装时一并分发其许可文本。前端通过模块联邦与 MoviePilot 宿主共享 `vue`、`vuetify`、`vuetify/styles` 单例，不在产物中重复打包。

---

如认为本项目对某上游项目的引用或致谢存在遗漏，请通过公开 Issue 反馈，我们将在核实后更新本文件。
