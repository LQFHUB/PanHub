// SPDX-License-Identifier: GPL-3.0-or-later
import { ref } from "vue";
import { createPanHubClient, extractErrorMessage } from "../api/http.js";

export function useSync(getApi, getPluginId) {
  const loading = ref(false);
  const actionLoading = ref("");
  const fetchError = ref("");

  const overview = ref({});
  const assetStats = ref({});
  const syncStatus = ref({ current: null, recent: [] });
  const lifeEvents = ref({ running: false, enabled: false, recent: [] });
  const gatewayStatus = ref({ enabled: false, cache_size: 0, hit_rate: 0 });
  const mediaWarpStatus = ref({
    enabled: false,
    managed: true,
    reachable: false,
    state: "stopped",
    pid: null,
    listen_port: 9099,
    base_url: "",
    health_url: "",
    emby_source: "none",
    active_server_name: "",
    active_host: "",
    has_api_key: false,
    emby_available: false,
    emby: null,
    config_hash: "",
    last_applied_at: null,
  });
  const mediaRefreshStatus = ref({ enabled: false, pending: 0, running: 0, recent: [] });

  const client = () => {
    const api = typeof getApi === "function" ? getApi() : getApi;
    const pluginId = typeof getPluginId === "function" ? getPluginId() : getPluginId;
    return createPanHubClient(api, pluginId || "PanHub");
  };

  async function fetchAll() {
    loading.value = true;
    fetchError.value = "";
    try {
      const api = client();
      const results = await Promise.allSettled([
        api.get("overview"),
        api.get("assets/stats"),
        api.get("sync/status"),
        api.get("life-events/status"),
        api.get("gateway/status"),
        api.get("mediawarp/status"),
        api.get("media-refresh/status"),
      ]);
      const [ov, stats, sync, life, gw, mw, mr] = results;

      if (ov.status === "fulfilled" && ov.value) overview.value = ov.value;
      if (stats.status === "fulfilled" && stats.value) assetStats.value = stats.value;
      if (sync.status === "fulfilled" && sync.value) {
        syncStatus.value = {
          current: sync.value.current ?? null,
          recent: Array.isArray(sync.value.recent) ? sync.value.recent : [],
        };
      }
      if (life.status === "fulfilled" && life.value) {
        lifeEvents.value = {
          running: Boolean(life.value.running ?? life.value.active ?? false),
          enabled: Boolean(life.value.enabled ?? false),
          recent: Array.isArray(life.value.recent) ? life.value.recent : [],
          ...life.value,
        };
      }
      if (gw.status === "fulfilled" && gw.value) {
        gatewayStatus.value = { ...gatewayStatus.value, ...gw.value };
      }
      if (mw.status === "fulfilled" && mw.value) {
        mediaWarpStatus.value = { ...mediaWarpStatus.value, ...mw.value };
      }
      if (mr.status === "fulfilled" && mr.value) {
        mediaRefreshStatus.value = { ...mediaRefreshStatus.value, ...mr.value };
      }

      const rejected = results.filter((r) => r.status === "rejected");
      if (rejected.length === results.length) {
        fetchError.value = extractErrorMessage(rejected[0].reason, "无法连接 PanHub 后端服务，请检查插件运行状态");
      } else if (ov.status === "rejected" || sync.status === "rejected") {
        const primaryErr = ov.status === "rejected" ? ov.reason : sync.reason;
        fetchError.value = `部分状态接口加载失败：${extractErrorMessage(primaryErr, "请稍后重试")}`;
      }
    } catch (err) {
      fetchError.value = extractErrorMessage(err, "加载 PanHub 状态数据失败");
    } finally {
      loading.value = false;
    }
  }

  async function triggerSync(mode = "incremental", extra = {}) {
    actionLoading.value = `sync-${mode}`;
    try {
      const data = await client().post("sync/strm", {
        mode,
        account_ids: [],
        mapping_ids: [],
        dry_run: false,
        force: mode === "full",
        ...extra,
      });
      await fetchAll();
      return data;
    } finally {
      actionLoading.value = "";
    }
  }

  async function cancelSync() {
    actionLoading.value = "sync-cancel";
    try {
      const data = await client().post("sync/strm/cancel", {});
      await fetchAll();
      return data;
    } finally {
      actionLoading.value = "";
    }
  }

  async function toggleLifeEvents(start) {
    actionLoading.value = start ? "life-start" : "life-stop";
    try {
      const data = await client().post(start ? "life-events/start" : "life-events/stop", {});
      await fetchAll();
      return data;
    } finally {
      actionLoading.value = "";
    }
  }

  async function clearGatewayCache() {
    actionLoading.value = "gw-clear";
    try {
      const data = await client().post("gateway/cache/clear", {});
      await fetchAll();
      return data;
    } finally {
      actionLoading.value = "";
    }
  }

  async function controlMediaWarp(action) {
    actionLoading.value = `mw-${action}`;
    try {
      const api = client();
      if (action === "restart") {
        await api.post("mediawarp/stop", {}).catch(() => {});
        const data = await api.post("mediawarp/start", {});
        await fetchAll();
        return data;
      }
      const data = await api.post(`mediawarp/${action}`, {});
      await fetchAll();
      return data;
    } finally {
      actionLoading.value = "";
    }
  }

  async function renderMediaWarpConfig() {
    actionLoading.value = "mw-render";
    try {
      return await client().get("mediawarp/config/render");
    } finally {
      actionLoading.value = "";
    }
  }

  async function triggerMediaRefresh(mode = "partial") {
    actionLoading.value = "mr-run";
    try {
      const data = await client().post("media-refresh/run", {
        mode,
        targets: [],
        library_ids: [],
        force: false,
      });
      await fetchAll();
      return data;
    } finally {
      actionLoading.value = "";
    }
  }

  return {
    loading,
    actionLoading,
    fetchError,
    overview,
    assetStats,
    syncStatus,
    lifeEvents,
    gatewayStatus,
    mediaWarpStatus,
    mediaRefreshStatus,
    fetchAll,
    triggerSync,
    cancelSync,
    toggleLifeEvents,
    clearGatewayCache,
    controlMediaWarp,
    renderMediaWarpConfig,
    triggerMediaRefresh,
    extractErrorMessage,
  };
}
