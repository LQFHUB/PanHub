// SPDX-License-Identifier: GPL-3.0-or-later

export const PROVIDER_OPTIONS = [
  { title: "115 网盘", value: "p115", icon: "mdi-cloud-outline" },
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
    accounts: [],
    strm_mappings: [],
    sync: {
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
      managed: false,
      base_url: "",
      config_dir: "",
      binary_path: "",
      template: "config.yaml",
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
          external_player: false,
          video_together: false,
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
  };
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

  return {
    enabled: raw.enabled ?? base.enabled,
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
      overrides: {
        ...mwOverridesRaw,
        server: {
          ...base.mediawarp.overrides.server,
          ...(mwOverridesRaw.server || {}),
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
