// SPDX-License-Identifier: GPL-3.0-or-later

export const PROVIDER_OPTIONS = [
  { title: "115 网盘", value: "p115", icon: "mdi-cloud-outline" },
];

export const P115_CLIENT_TYPE_OPTIONS = [
  { title: "支付宝小程序（推荐，不互踢）", value: "alipaymini" },
  { title: "微信小程序（不互踢）", value: "wechatmini" },
  { title: "115 安卓端", value: "115android" },
  { title: "115 iOS 端", value: "115ios" },
  { title: "115 iPad 端", value: "115ipad" },
  { title: "网页端", value: "web" },
  { title: "TV 端", value: "tv" },
  { title: "Windows 客户端", value: "os_windows" },
  { title: "macOS 客户端", value: "os_mac" },
  { title: "Linux 客户端", value: "os_linux" },
  { title: "鸿蒙端", value: "harmony" },
];

export const MEDIA_TYPE_OPTIONS = [
  { title: "混合（电影/剧集）", value: "mixed" },
  { title: "电影", value: "movie" },
  { title: "剧集", value: "tv" },
];

export const URL_MODE_OPTIONS = [
  { title: "302 网关签名跳转（推荐）", value: "gateway_302" },
  { title: "直链 302 模式", value: "direct_302" },
];

export const CONFLICT_OPTIONS = [
  { title: "覆盖更新", value: "overwrite" },
  { title: "已存在则跳过", value: "skip" },
  { title: "仅在更新时覆盖", value: "newer" },
];

export const MEDIA_REFRESH_SERVER_OPTIONS = [
  { title: "Emby", value: "emby" },
  { title: "Jellyfin", value: "jellyfin" },
  { title: "Plex", value: "plex" },
  { title: "飞牛影视 (fnOS)", value: "fnos" },
  { title: "自定义 Webhook", value: "webhook" },
];

export const MEDIA_REFRESH_MODE_OPTIONS = [
  { title: "局部路径刷新（推荐）", value: "partial" },
  { title: "全量媒体库刷新", value: "full" },
];

export const LIFE_EVENT_OPTIONS = [
  { title: "整理完成 (TransferComplete)", value: "TransferComplete" },
  { title: "下载完成 (DownloadFileComplete)", value: "DownloadFileComplete" },
  { title: "媒体删除 (MediaDeleted)", value: "MediaDeleted" },
];

export const DEFAULT_MEDIA_EXTENSIONS = [".mkv", ".mp4", ".ts", ".iso", ".mov", ".avi", ".m2ts"];

export const DEFAULT_SIDECAR_EXTENSIONS = [
  ".nfo",
  ".srt",
  ".ass",
  ".ssa",
  ".sub",
  ".idx",
  ".vtt",
  ".sup",
  ".jpg",
  ".jpeg",
  ".png",
  ".webp",
];

export const CASCADE_DELETE_STATUS_OPTIONS = [
  { title: "全部状态", value: "" },
  { title: "演练计划", value: "planned", color: "info", icon: "mdi-flask-outline" },
  { title: "已成功", value: "succeeded", color: "success", icon: "mdi-check-circle-outline" },
  { title: "已跳过", value: "skipped", color: "default", icon: "mdi-skip-next-circle-outline" },
  { title: "已拦截", value: "blocked", color: "warning", icon: "mdi-shield-alert-outline" },
  { title: "已熔断", value: "circuit_open", color: "error", icon: "mdi-flash-alert-outline" },
  { title: "失败", value: "failed", color: "error", icon: "mdi-close-circle-outline" },
];

export const CASCADE_TRIGGER_SOURCE_OPTIONS = [
  { title: "全部来源", value: "" },
  { title: "Emby 事件", value: "emby_webhook", color: "primary", icon: "mdi-television-classic" },
  { title: "文件监听", value: "fs_watcher", color: "info", icon: "mdi-folder-eye-outline" },
  { title: "安全演练", value: "manual_dry_run", color: "secondary", icon: "mdi-flask-outline" },
];

export const CASCADE_DELETE_SOURCE_OPTIONS = CASCADE_TRIGGER_SOURCE_OPTIONS;

export function getCascadeStatusMeta(status) {
  const key = String(status || "").toLowerCase();
  const matched = CASCADE_DELETE_STATUS_OPTIONS.find((item) => item.value && item.value === key);
  if (matched) {
    return {
      label: matched.title,
      color: matched.color || "default",
      icon: matched.icon || "mdi-information-outline",
    };
  }
  return {
    label: status || "未知",
    color: "default",
    icon: "mdi-help-circle-outline",
  };
}

export function getCascadeSourceMeta(source) {
  const key = String(source || "").toLowerCase();
  if (key === "emby_webhook" || key === "emby" || key === "webhook") {
    return { label: "Emby 事件", color: "primary", icon: "mdi-television-classic" };
  }
  if (
    key === "fs_watcher" ||
    key === "watchdog" ||
    key === "polling" ||
    key === "fs" ||
    key === "watcher"
  ) {
    return { label: "文件监听", color: "info", icon: "mdi-folder-eye-outline" };
  }
  if (key === "manual_dry_run" || key === "dry_run" || key === "manual") {
    return { label: "安全演练", color: "secondary", icon: "mdi-flask-outline" };
  }
  return { label: source || "未知来源", color: "default", icon: "mdi-source-branch" };
}

export const SEARCH_SOURCE_OPTIONS = [
  { title: "PanSou 聚合搜索", value: "pansou" },
  { title: "Telegram 公开频道", value: "tg_channel" },
];

export const CLOUD_TYPE_OPTIONS = [
  { title: "115 网盘", value: "115" },
  { title: "夸克网盘", value: "quark" },
  { title: "阿里云盘", value: "aliyun" },
  { title: "天翼云盘", value: "tianyi" },
  { title: "123 云盘", value: "123" },
  { title: "UC 网盘", value: "uc" },
  { title: "迅雷云盘", value: "xunlei" },
  { title: "百度网盘", value: "baidu" },
  { title: "磁力链接", value: "magnet" },
  { title: "电驴链接", value: "ed2k" },
];

export const TRANSFER_CONFLICT_OPTIONS = [
  { title: "已存在则跳过 (skip)", value: "skip" },
  { title: "覆盖更新 (overwrite)", value: "overwrite" },
  { title: "允许重复转存 (allow)", value: "allow" },
];

export const SUBSCRIPTION_STATUS_OPTIONS = [
  { title: "追更中", value: "active", color: "success" },
  { title: "已暂停", value: "paused", color: "warning" },
  { title: "已完成", value: "completed", color: "info" },
];

export const QUALITY_LEVEL_OPTIONS = [
  { title: "不限画质", value: "" },
  { title: "至少 720p", value: "720p" },
  { title: "至少 1080p", value: "1080p" },
  { title: "至少 4K / 2160p", value: "4k" },
];

export const DOUBAN_MODE_OPTIONS = [
  { title: "公开榜单接口 (search_subjects，推荐)", value: "search_subjects" },
  { title: "Frodo 客户端接口 (需 API Key)", value: "frodo" },
];

export const CHART_MEDIA_TYPE_OPTIONS = [
  { title: "全部类型", value: "all" },
  { title: "仅电影", value: "movie" },
  { title: "仅剧集", value: "tv" },
];

export const NOTIFY_MTYPE_OPTIONS = [
  { title: "插件消息 (Plugin)", value: "Plugin" },
  { title: "订阅消息 (Subscribe)", value: "Subscribe" },
  { title: "站点/系统消息 (SiteMessage)", value: "SiteMessage" },
];

/**
 * 生成 RFC 4122 v4 风格 UUID
 */
export function generateUuid() {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

export function createDefaultAccount(overrides = {}) {
  return {
    id: generateUuid(),
    provider: "p115",
    name: "115 主账号",
    enabled: true,
    auth: {
      type: "cookie",
      cookie: "",
      user_agent: "",
    },
    checkin: {
      enabled: true,
      cron: "10 8 * * *",
    },
    ...overrides,
  };
}

export function createDefaultMapping(accountId = "", overrides = {}) {
  return {
    id: generateUuid(),
    account_id: accountId,
    provider: "p115",
    remote_path: "/影视",
    local_path: "/media/strm/115",
    media_type: "mixed",
    recursive: true,
    extensions: [".mkv", ".mp4", ".ts", ".iso"],
    exclude_patterns: [],
    url_mode: "gateway_302",
    conflict: "overwrite",
    cleanup_orphan: false,
    enabled: true,
    ...overrides,
  };
}

export function createDefaultConfig() {
  return {
    enabled: true,
    auto_sync_host_subscribe: true,
    accounts: [],
    strm_mappings: [],
    sync: {
      full_enabled: true,
      incremental_enabled: true,
      cron: "0 4 * * *",
      incremental_cron: "*/30 * * * *",
      concurrency: 4,
      timeout_seconds: 600,
      full_scan_interval_hours: 24,
      include_hidden: false,
      retry: {
        max_attempts: 3,
        backoff_seconds: 5,
      },
    },
    life_events: {
      enabled: true,
      watch_events: ["TransferComplete", "DownloadFileComplete", "MediaDeleted"],
      debounce_seconds: 10,
    },
    gateway: {
      enabled: true,
      public_base_url: "",
      sign_secret: "",
      sign_enabled: true,
      token_ttl_seconds: 300,
      link_cache_ttl_seconds: 180,
      cache_max_entries: 4096,
      user_agent: "",
      allowed_client_cidrs: [],
    },
    mediawarp: {
      enabled: false,
      managed: true,
      base_url: "",
      config_dir: "",
      binary_path: "",
      template: "config.yaml",
      emby_server_name: "",
      use_custom_emby: false,
      emby_host: "",
      emby_api_key: "",
      listen_port: 9099,
      overrides: {
        server: {
          port: 9099,
        },
        proxy: {
          enable: true,
          emby_host: "",
        },
        strm: {
          enable: true,
        },
        custom: {
          external_player: true,
          video_together: true,
        },
        Web: {
          ExternalPlayerUrl: true,
          VideoTogether: true,
        },
      },
    },
    media_refresh: {
      enabled: false,
      mode: "partial",
      server_type: "emby",
      webhook_url: "",
      api_key: "",
      libraries: [],
      roots: [],
      path_prefix_map: "",
      debounce_seconds: 20,
      batch_size: 50,
    },
    search: {
      pansou_enabled: false,
      pansou_url: "",
      pansou_auth_enabled: false,
      pansou_username: "",
      pansou_password: "",
      pansou_token: "",
      pansou_headers: {},
      pansou_extra_params: {},
      pansou_channels: [],
      pansou_plugins: [],
      pansou_cloud_types: ["115"],
      pansou_filter_include: [],
      pansou_filter_exclude: [],
      pansou_refresh: true,
      pansou_result_limit: 50,
      pansou_timeout_seconds: 30,
      tg_enabled: true,
      tg_channels: [],
      tg_max_messages: 40,
      tg_request_interval: 1.0,
      tg_timeout_seconds: 15,
      cache_ttl_seconds: 900,
      max_results: 100,
      http_proxy: "",
    },
    transfer: {
      enabled: true,
      default_account_id: "",
      default_target_path: "/",
      movie_target_path: "",
      tv_target_path: "",
      create_subdir: false,
      conflict_policy: "skip",
      skip_existing: true,
      auto_strm_sync: false,
      max_concurrent: 2,
      timeout_seconds: 120,
      notify: true,
    },
    subscriptions: {
      enabled: true,
      cron: "0 * * * *",
      max_per_run: 20,
      auto_transfer: true,
      cloud_types: ["115"],
      sources: ["pansou", "tg_channel"],
      min_size_mb: 0,
      max_size_mb: 0,
      keep_days: 90,
      notify: true,
    },
    charts: {
      enabled: false,
      cron: "0 8 * * *",
      tmdb_api_base: "https://api.themoviedb.org/3",
      tmdb_language: "zh-CN",
      tmdb_region: "CN",
      douban_mode: "search_subjects",
      douban_frodo_api_key: "",
      douban_rsshub_base: "",
      http_proxy: "",
      auto_subscribe: true,
      auto_transfer: true,
      run_after_sync: false,
      min_rating: 0.0,
      year_min: null,
      year_max: null,
      limit: 20,
      media_type: "all",
      notify: true,
    },
    notify: {
      enabled: true,
      mtype: "Plugin",
      webhook_url: "",
      webhook_token: "",
    },
    cascade_delete: {
      enabled: false,
      dry_run: true,
      to_recycle: true,
      emby_enabled: true,
      watchdog_enabled: true,
      hardlink_roots: [],
      protected_roots: [],
      emby_path_prefix_map: "",
      webhook_secret: "",
      cooldown_seconds: 60,
      circuit_window_seconds: 300,
      max_batch_delete: 10,
      delete_sidecars: true,
      sidecar_extensions: [...DEFAULT_SIDECAR_EXTENSIONS],
      delete_empty_dirs: true,
      clean_orphan_metadata: false,
      poll_interval_seconds: 15,
      notify: true,
    },
  };
}

export function normalizeTelegramChannels(value) {
  const entries = Array.isArray(value) ? value : [value];
  return entries.flatMap((entry) => {
    const channel = typeof entry === "string" ? entry.trim()
      : String(entry?.channel || "").trim() || String(entry?.username || "").trim();
    const name = String(entry?.name || "").trim() || String(entry?.label || "").trim();
    return channel ? [{ channel, name }] : [];
  });
}

export function hostSubscribeConfigScope(raw) {
  return ["subscription", "discover"].find((key) =>
    raw?.[key] && typeof raw[key] === "object" && !Array.isArray(raw[key]),
  );
}

/**
 * 将后端下发的 initialConfig 与默认结构深度合并，确保所有嵌套字段安全可绑定
 */
export function normalizeConfig(raw) {
  const base = createDefaultConfig();
  if (!raw || typeof raw !== "object") {
    return base;
  }

  const mwRaw = raw.mediawarp || {};
  const mwOverridesRaw = mwRaw.overrides || {};
  const rawListenPort =
    mwRaw.listen_port !== undefined && mwRaw.listen_port !== null && mwRaw.listen_port !== ""
      ? Number(mwRaw.listen_port)
      : mwOverridesRaw.server?.port !== undefined &&
          mwOverridesRaw.server?.port !== null &&
          mwOverridesRaw.server?.port !== ""
        ? Number(mwOverridesRaw.server.port)
        : base.mediawarp.listen_port;
  const resolvedListenPort =
    !Number.isNaN(rawListenPort) && rawListenPort >= 1 && rawListenPort <= 65535
      ? Math.round(rawListenPort)
      : base.mediawarp.listen_port;
  const chartsRaw = raw.charts && typeof raw.charts === "object" ? { ...raw.charts } : {};
  const resolvedMinRating =
    chartsRaw.min_rating !== undefined && chartsRaw.min_rating !== null && chartsRaw.min_rating !== ""
      ? Number(chartsRaw.min_rating)
      : chartsRaw.min_vote !== undefined && chartsRaw.min_vote !== null && chartsRaw.min_vote !== ""
        ? Number(chartsRaw.min_vote)
        : base.charts.min_rating;
  const resolvedYearMin =
    chartsRaw.year_min !== undefined && chartsRaw.year_min !== null && chartsRaw.year_min !== ""
      ? Number(chartsRaw.year_min)
      : chartsRaw.min_year !== undefined && chartsRaw.min_year !== null && Number(chartsRaw.min_year) > 0
        ? Number(chartsRaw.min_year)
        : null;
  const resolvedYearMax =
    chartsRaw.year_max !== undefined && chartsRaw.year_max !== null && chartsRaw.year_max !== ""
      ? Number(chartsRaw.year_max)
      : null;
  delete chartsRaw.min_vote;
  delete chartsRaw.min_year;

  const legacyCustomRaw =
    mwOverridesRaw.custom && typeof mwOverridesRaw.custom === "object" ? mwOverridesRaw.custom : {};
  const legacyBool = (value) => {
    if (value && typeof value === "object") return Boolean(value.enable ?? value.Enable);
    return Boolean(value);
  };
  const resolvedWebExternal =
    mwOverridesRaw.Web && mwOverridesRaw.Web.ExternalPlayerUrl !== undefined
      ? Boolean(mwOverridesRaw.Web.ExternalPlayerUrl)
      : legacyCustomRaw.external_player !== undefined
        ? legacyBool(legacyCustomRaw.external_player)
        : base.mediawarp.overrides.Web.ExternalPlayerUrl;
  const resolvedWebTogether =
    mwOverridesRaw.Web && mwOverridesRaw.Web.VideoTogether !== undefined
      ? Boolean(mwOverridesRaw.Web.VideoTogether)
      : legacyCustomRaw.video_together !== undefined
        ? legacyBool(legacyCustomRaw.video_together)
        : base.mediawarp.overrides.Web.VideoTogether;
  const cdRaw =
    raw.cascade_delete && typeof raw.cascade_delete === "object" ? raw.cascade_delete : {};
  const clampInt = (val, fallback, min, max = null) => {
    if (val === undefined || val === null || val === "") return fallback;
    const num = Number(val);
    if (Number.isNaN(num)) return fallback;
    const rounded = Math.round(num);
    if (rounded < min) return min;
    if (max !== null && rounded > max) return max;
    return rounded;
  };
  const normalizeStringList = (list) =>
    Array.isArray(list)
      ? list.map((item) => String(item || "").trim()).filter(Boolean)
      : [];

  const hostSubscribeScope = hostSubscribeConfigScope(raw);
  const autoSync = (hostSubscribeScope ? raw[hostSubscribeScope] : raw).auto_sync_host_subscribe;
  return {
    enabled: raw.enabled ?? base.enabled,
    auto_sync_host_subscribe: typeof autoSync === "boolean" ? autoSync : base.auto_sync_host_subscribe,
    accounts: Array.isArray(raw.accounts)
      ? raw.accounts.map((acc) => ({
          ...createDefaultAccount(),
          ...acc,
          auth: {
            type: "cookie",
            cookie: "",
            user_agent: "",
            ...(acc.auth || {}),
          },
          checkin: {
            enabled: true,
            cron: "10 8 * * *",
            ...(acc.checkin || {}),
          },
        }))
      : [],
    strm_mappings: Array.isArray(raw.strm_mappings)
      ? raw.strm_mappings.map((m) => ({
          ...createDefaultMapping(m.account_id || ""),
          ...m,
          extensions: Array.isArray(m.extensions)
            ? [...m.extensions]
            : [".mkv", ".mp4", ".ts", ".iso"],
          exclude_patterns: Array.isArray(m.exclude_patterns)
            ? [...m.exclude_patterns]
            : [],
        }))
      : [],
    sync: {
      ...base.sync,
      ...(raw.sync || {}),
      retry: {
        ...base.sync.retry,
        ...(raw.sync?.retry || {}),
      },
    },
    life_events: {
      ...base.life_events,
      ...(raw.life_events || {}),
      watch_events: Array.isArray(raw.life_events?.watch_events)
        ? [...raw.life_events.watch_events]
        : [...base.life_events.watch_events],
    },
    gateway: {
      ...base.gateway,
      ...(raw.gateway || {}),
      allowed_client_cidrs: Array.isArray(raw.gateway?.allowed_client_cidrs)
        ? [...raw.gateway.allowed_client_cidrs]
        : [],
    },
    mediawarp: {
      ...base.mediawarp,
      ...mwRaw,
      managed: mwRaw.managed ?? true,
      base_url: typeof mwRaw.base_url === "string" ? mwRaw.base_url : "",
      emby_server_name:
        typeof mwRaw.emby_server_name === "string" ? mwRaw.emby_server_name : "",
      use_custom_emby: Boolean(mwRaw.use_custom_emby),
      emby_host: typeof mwRaw.emby_host === "string" ? mwRaw.emby_host : "",
      emby_api_key: typeof mwRaw.emby_api_key === "string" ? mwRaw.emby_api_key : "",
      listen_port: resolvedListenPort,
      overrides: {
        ...mwOverridesRaw,
        server: {
          ...base.mediawarp.overrides.server,
          ...(mwOverridesRaw.server || {}),
          port: resolvedListenPort,
        },
        proxy: {
          ...base.mediawarp.overrides.proxy,
          ...(mwOverridesRaw.proxy || {}),
        },
        strm: {
          ...base.mediawarp.overrides.strm,
          ...(mwOverridesRaw.strm || {}),
        },
        custom: {
          ...base.mediawarp.overrides.custom,
          ...(mwOverridesRaw.custom || {}),
        },
        Web: {
          ...base.mediawarp.overrides.Web,
          ...(mwOverridesRaw.Web || {}),
          ExternalPlayerUrl: resolvedWebExternal,
          VideoTogether: resolvedWebTogether,
        },
      },
    },
    media_refresh: {
      ...base.media_refresh,
      ...(raw.media_refresh || {}),
      libraries: Array.isArray(raw.media_refresh?.libraries)
        ? [...raw.media_refresh.libraries]
        : [],
      roots: Array.isArray(raw.media_refresh?.roots)
        ? [...raw.media_refresh.roots]
        : [],
    },
    search: {
      ...base.search,
      ...(raw.search || {}),
      pansou_headers:
        raw.search?.pansou_headers && typeof raw.search.pansou_headers === "object"
          ? { ...raw.search.pansou_headers }
          : {},
      pansou_extra_params:
        raw.search?.pansou_extra_params && typeof raw.search.pansou_extra_params === "object"
          ? { ...raw.search.pansou_extra_params }
          : {},
      pansou_channels: Array.isArray(raw.search?.pansou_channels)
        ? [...raw.search.pansou_channels]
        : [],
      pansou_plugins: Array.isArray(raw.search?.pansou_plugins)
        ? [...raw.search.pansou_plugins]
        : [],
      pansou_cloud_types: Array.isArray(raw.search?.pansou_cloud_types)
        ? [...raw.search.pansou_cloud_types]
        : [...base.search.pansou_cloud_types],
      pansou_filter_include: Array.isArray(raw.search?.pansou_filter_include)
        ? [...raw.search.pansou_filter_include]
        : [],
      pansou_filter_exclude: Array.isArray(raw.search?.pansou_filter_exclude)
        ? [...raw.search.pansou_filter_exclude]
        : [],
      tg_channels: normalizeTelegramChannels(raw.search?.tg_channels),
    },
    transfer: {
      ...base.transfer,
      ...(raw.transfer || {}),
    },
    subscriptions: {
      ...base.subscriptions,
      ...(raw.subscriptions || {}),
      cloud_types: Array.isArray(raw.subscriptions?.cloud_types)
        ? [...raw.subscriptions.cloud_types]
        : [...base.subscriptions.cloud_types],
      sources: Array.isArray(raw.subscriptions?.sources)
        ? [...raw.subscriptions.sources]
        : [...base.subscriptions.sources],
    },
    charts: {
      ...base.charts,
      ...chartsRaw,
      min_rating: Number.isNaN(resolvedMinRating) ? base.charts.min_rating : resolvedMinRating,
      year_min:
        resolvedYearMin !== null && !Number.isNaN(resolvedYearMin) && resolvedYearMin > 0
          ? resolvedYearMin
          : null,
      year_max:
        resolvedYearMax !== null && !Number.isNaN(resolvedYearMax) && resolvedYearMax > 0
          ? resolvedYearMax
          : null,
    },
    notify: {
      ...base.notify,
      ...(raw.notify || {}),
    },
    cascade_delete: {
      ...base.cascade_delete,
      ...cdRaw,
      enabled: Boolean(cdRaw.enabled ?? base.cascade_delete.enabled),
      dry_run: Boolean(cdRaw.dry_run ?? base.cascade_delete.dry_run),
      to_recycle: Boolean(cdRaw.to_recycle ?? base.cascade_delete.to_recycle),
      emby_enabled: Boolean(cdRaw.emby_enabled ?? base.cascade_delete.emby_enabled),
      watchdog_enabled: Boolean(cdRaw.watchdog_enabled ?? base.cascade_delete.watchdog_enabled),
      hardlink_roots: normalizeStringList(cdRaw.hardlink_roots),
      protected_roots: normalizeStringList(cdRaw.protected_roots),
      emby_path_prefix_map:
        typeof cdRaw.emby_path_prefix_map === "string" ? cdRaw.emby_path_prefix_map : "",
      webhook_secret: typeof cdRaw.webhook_secret === "string" ? cdRaw.webhook_secret : "",
      cooldown_seconds: clampInt(cdRaw.cooldown_seconds, base.cascade_delete.cooldown_seconds, 0, 3600),
      circuit_window_seconds: clampInt(
        cdRaw.circuit_window_seconds,
        base.cascade_delete.circuit_window_seconds,
        10,
        86400,
      ),
      max_batch_delete: clampInt(cdRaw.max_batch_delete, base.cascade_delete.max_batch_delete, 1, 1000),
      delete_sidecars: Boolean(cdRaw.delete_sidecars ?? base.cascade_delete.delete_sidecars),
      sidecar_extensions: Array.isArray(cdRaw.sidecar_extensions)
        ? normalizeStringList(cdRaw.sidecar_extensions)
        : [...DEFAULT_SIDECAR_EXTENSIONS],
      delete_empty_dirs: Boolean(cdRaw.delete_empty_dirs ?? base.cascade_delete.delete_empty_dirs),
      clean_orphan_metadata: Boolean(
        cdRaw.clean_orphan_metadata ?? base.cascade_delete.clean_orphan_metadata,
      ),
      poll_interval_seconds: clampInt(
        cdRaw.poll_interval_seconds,
        base.cascade_delete.poll_interval_seconds,
        3,
        600,
      ),
      notify: Boolean(cdRaw.notify ?? base.cascade_delete.notify),
    },
  };
}

/**
 * 格式化字节容量
 */
export function formatBytes(bytes) {
  if (bytes == null || Number.isNaN(Number(bytes))) return "-";
  const num = Number(bytes);
  if (num <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB", "PB"];
  const idx = Math.min(Math.floor(Math.log(num) / Math.log(1024)), units.length - 1);
  return `${(num / Math.pow(1024, idx)).toFixed(idx >= 3 ? 2 : 1)} ${units[idx]}`;
}

/**
 * 格式化 Unix 秒级时间戳
 */
export function formatTimestamp(ts) {
  if (!ts) return "暂无记录";
  const ms = ts > 1e12 ? ts : ts * 1000;
  const d = new Date(ms);
  if (Number.isNaN(d.getTime())) return String(ts);
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}

/**
 * 格式化持续时长（秒）
 */
export function formatDuration(startedAt, finishedAt) {
  if (!startedAt) return "-";
  const end = finishedAt || Math.floor(Date.now() / 1000);
  const diff = Math.max(0, Math.round(end - startedAt));
  if (diff < 60) return `${diff} 秒`;
  const mins = Math.floor(diff / 60);
  const secs = diff % 60;
  if (mins < 60) return `${mins} 分 ${secs} 秒`;
  const hrs = Math.floor(mins / 60);
  return `${hrs} 小时 ${mins % 60} 分`;
}
