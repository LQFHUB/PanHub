<template>
  <v-card flat class="panhub-modal-shell panhub-ui ph-card">
    <!-- 统一固定高度顶栏（与 Config.vue 完全对齐） -->
    <div class="panhub-modal-header">
      <div class="d-flex align-center ga-3 ph-min-w-0">
        <v-avatar color="primary" variant="tonal" size="36">
          <v-icon icon="mdi-hub-outline" size="20" />
        </v-avatar>
        <div class="ph-min-w-0">
          <div class="d-flex align-center ga-2">
            <span class="ph-modal-title text-truncate">PanHub 状态概览</span>
            <v-chip
              size="x-small"
              density="compact"
              :color="pluginEnabled ? 'success' : 'warning'"
              variant="tonal"
            >
              {{ pluginEnabled ? "运行中" : "已停用" }}
            </v-chip>
          </div>
          <div class="ph-modal-subtitle text-truncate">
            实时状态 · 快捷任务 · 账号摘要 · 运行动态
          </div>
        </div>
      </div>

      <div class="d-flex align-center ga-2 flex-shrink-0">
        <v-btn
          variant="tonal"
          size="small"
          prepend-icon="mdi-cog-outline"
          @click="emit('switch')"
        >
          插件配置
        </v-btn>
        <v-btn
          icon="mdi-close"
          variant="text"
          size="small"
          density="compact"
          title="关闭"
          @click="emit('close')"
        />
      </div>
    </div>

    <!-- 唯一内容滚动区 -->
    <div class="panhub-modal-body">
      <!-- 4 枚等高紧凑核心指标卡 -->
      <v-row dense class="mb-3">
        <v-col cols="12" sm="6" md="3">
          <div class="ph-compact-metric">
            <div class="d-flex align-center justify-space-between">
              <span class="ph-compact-metric__label">网盘账号状态</span>
              <v-icon icon="mdi-account-check-outline" color="primary" size="18" />
            </div>
            <div class="ph-compact-metric__value">
              {{ validAccountCount }}
              <span class="ph-compact-metric__sub">/ {{ accountCount }}</span>
            </div>
            <div class="ph-compact-metric__foot text-truncate">
              {{
                accountCount > 0
                  ? validAccountCount === accountCount
                    ? "全部凭据有效"
                    : "存在待更新凭据"
                  : "尚未绑定账号"
              }}
            </div>
          </div>
        </v-col>

        <v-col cols="12" sm="6" md="3">
          <div class="ph-compact-metric">
            <div class="d-flex align-center justify-space-between">
              <span class="ph-compact-metric__label">STRM 媒体资产</span>
              <v-icon icon="mdi-file-video-outline" color="success" size="18" />
            </div>
            <div class="ph-compact-metric__value">{{ strmGenerated }}</div>
            <div class="ph-compact-metric__foot d-flex align-center justify-space-between ga-1">
              <span class="text-truncate">索引 {{ totalAssets }} · {{ formatBytes(assetStats.total_size) }}</span>
              <v-chip
                v-if="missingAssets > 0"
                size="x-small"
                density="compact"
                color="warning"
                variant="tonal"
              >
                异常 {{ missingAssets }}
              </v-chip>
            </div>
          </div>
        </v-col>

        <v-col cols="12" sm="6" md="3">
          <div class="ph-compact-metric">
            <div class="d-flex align-center justify-space-between">
              <span class="ph-compact-metric__label">追更 / 榜单订阅</span>
              <v-icon icon="mdi-bookmark-check-outline" color="info" size="18" />
            </div>
            <div class="ph-compact-metric__value">{{ subscriptionTotal + chartSubTotal }}</div>
            <div class="ph-compact-metric__foot text-truncate">
              追更 {{ activeSubscriptionCount }}/{{ subscriptionTotal }} · 榜单 {{ chartSubTotal }}
            </div>
          </div>
        </v-col>

        <v-col cols="12" sm="6" md="3">
          <div class="ph-compact-metric">
            <div class="d-flex align-center justify-space-between">
              <span class="ph-compact-metric__label">302 / MediaWarp</span>
              <v-icon icon="mdi-server-network" color="secondary" size="18" />
            </div>
            <div class="d-flex flex-wrap align-center ga-1 my-1">
              <v-chip
                size="x-small"
                density="compact"
                :color="gatewayStatus.enabled ? 'success' : 'default'"
                variant="tonal"
              >
                302 {{ gatewayStatus.enabled ? "在线" : "关闭" }}
              </v-chip>
              <v-chip
                size="x-small"
                density="compact"
                :color="mediaWarpBadge.color"
                variant="tonal"
                :title="mediaWarpTooltip"
              >
                MW {{ mediaWarpBadge.label }}
              </v-chip>
            </div>
            <div
              class="ph-compact-metric__foot text-truncate"
              :title="mediaWarpFooterTooltip"
            >
              {{ mediaWarpFooterText }}
            </div>
          </div>
        </v-col>
      </v-row>

      <!-- 精致快捷操作条 -->
      <div class="ph-section-card ph-quick-bar mb-3">
        <div class="d-flex flex-wrap align-center ga-2">
          <v-btn
            color="primary"
            variant="flat"
            size="small"
            prepend-icon="mdi-sync"
            :loading="actionLoading === 'sync-incremental'"
            :disabled="isSyncRunning"
            @click="onTriggerSync('incremental')"
          >
            同步 STRM
          </v-btn>
          <v-btn
            v-if="isSyncRunning"
            color="error"
            variant="tonal"
            size="small"
            prepend-icon="mdi-stop-circle-outline"
            :loading="actionLoading === 'sync-cancel'"
            @click="onCancelSync"
          >
            取消同步
          </v-btn>
          <v-btn
            color="success"
            variant="tonal"
            size="small"
            prepend-icon="mdi-calendar-check-outline"
            :loading="checkinLoading"
            :disabled="!accountCount"
            @click="onCheckinAll"
          >
            每日签到
          </v-btn>
          <v-btn
            color="info"
            variant="tonal"
            size="small"
            prepend-icon="mdi-radar"
            :loading="runningSubs"
            @click="onRunSubscriptions"
          >
            立即追更
          </v-btn>
        </div>

        <v-btn
          variant="outlined"
          color="primary"
          size="small"
          prepend-icon="mdi-movie-filter-outline"
          @click="onOpenDiscover"
        >
          前往影视榜单
        </v-btn>
      </div>

      <!-- 双栏平衡展示：最近运行动态 & 网盘账号摘要 -->
      <v-row dense>
        <v-col cols="12" md="7">
          <div class="ph-section-card h-100">
            <div class="ph-section-title">
              <div class="d-flex align-center ga-2">
                <v-icon icon="mdi-history" size="16" color="primary" />
                <span>最近运行动态</span>
              </div>
              <v-chip
                size="x-small"
                density="compact"
                :color="lifeEvents.running ? 'success' : 'default'"
                variant="tonal"
              >
                生活事件：{{ lifeEvents.running ? "监听中" : "未运行" }}
              </v-chip>
            </div>

            <div v-if="!recentActivity.length" class="ph-empty-state">
              <v-icon icon="mdi-timeline-clock-outline" size="28" class="mb-1 opacity-50" />
              <div>暂无近期同步或事件记录，点击上方「同步 STRM」即可开始。</div>
            </div>

            <v-list v-else density="compact" class="pa-0 bg-transparent">
              <v-list-item
                v-for="(item, idx) in recentActivity"
                :key="item.key"
                class="px-1 py-1"
                :class="{ 'border-t': idx > 0 }"
              >
                <template #prepend>
                  <v-icon :icon="item.icon" :color="item.color" size="17" class="mr-2" />
                </template>
                <v-list-item-title class="ph-list-title">
                  {{ item.title }}
                </v-list-item-title>
                <v-list-item-subtitle class="ph-list-sub">
                  {{ item.subtitle }}
                </v-list-item-subtitle>
                <template #append>
                  <div class="text-right ml-2">
                    <v-chip size="x-small" density="compact" :color="item.color" variant="tonal">
                      {{ item.badge }}
                    </v-chip>
                    <div class="ph-list-time mt-1">
                      {{ item.timeText }}
                    </div>
                  </div>
                </template>
              </v-list-item>
            </v-list>
          </div>
        </v-col>

        <v-col cols="12" md="5">
          <div class="ph-section-card h-100">
            <div class="ph-section-title">
              <div class="d-flex align-center ga-2">
                <v-icon icon="mdi-cloud-outline" size="16" color="primary" />
                <span>网盘账号摘要</span>
              </div>
              <v-btn
                variant="text"
                size="x-small"
                density="compact"
                color="primary"
                @click="emit('switch')"
              >
                管理账号
              </v-btn>
            </div>

            <div v-if="!accounts.length" class="ph-empty-state">
              <v-icon icon="mdi-cloud-off-outline" size="28" class="mb-1 opacity-50" />
              <div class="mb-2">暂未绑定网盘账号</div>
              <v-btn
                size="small"
                variant="tonal"
                color="primary"
                prepend-icon="mdi-qrcode-scan"
                @click="emit('switch')"
              >
                前往配置扫码登录
              </v-btn>
            </div>

            <v-list v-else density="compact" class="pa-0 bg-transparent">
              <v-list-item
                v-for="(acc, idx) in accounts.slice(0, 6)"
                :key="acc.id"
                class="px-1 py-1"
                :class="{ 'border-t': idx > 0 }"
              >
                <template #prepend>
                  <v-avatar
                    :color="acc.auth_status === 'valid' ? 'primary' : 'warning'"
                    variant="tonal"
                    size="28"
                    class="mr-2"
                  >
                    <v-icon icon="mdi-cloud-outline" size="15" />
                  </v-avatar>
                </template>
                <v-list-item-title class="ph-list-title d-flex align-center ga-1">
                  <span class="text-truncate">{{ acc.name || acc.info?.nickname || "115 账号" }}</span>
                  <v-chip
                    v-if="acc.info?.vip"
                    size="x-small"
                    density="compact"
                    color="amber-darken-2"
                    variant="tonal"
                  >
                    VIP
                  </v-chip>
                </v-list-item-title>
                <v-list-item-subtitle class="ph-list-sub">
                  <span v-if="acc.info?.space_total">
                    空间 {{ formatBytes(acc.info.space_used) }} / {{ formatBytes(acc.info.space_total) }}
                  </span>
                  <span v-else>
                    {{ acc.info?.nickname || "已绑定凭据" }}
                  </span>
                </v-list-item-subtitle>
                <template #append>
                  <v-chip
                    size="x-small"
                    density="compact"
                    :color="authStatusColor(acc.auth_status)"
                    variant="tonal"
                  >
                    {{ authStatusLabel(acc.auth_status) }}
                  </v-chip>
                </template>
              </v-list-item>
            </v-list>
          </div>
        </v-col>
      </v-row>
    </div>

    <!-- 统一固定高度底栏（与 Config.vue 高度完全对齐） -->
    <div class="panhub-modal-footer">
      <div class="d-flex align-center ga-2 ph-min-w-0">
        <v-chip
          size="small"
          density="compact"
          :color="isSyncRunning ? 'info' : 'success'"
          variant="tonal"
          :prepend-icon="isSyncRunning ? 'mdi-sync' : 'mdi-check-circle-outline'"
        >
          {{ isSyncRunning ? "STRM 同步进行中" : "服务状态正常" }}
        </v-chip>
      </div>

      <div class="d-flex align-center ga-2 flex-shrink-0">
        <v-btn
          variant="text"
          size="small"
          prepend-icon="mdi-refresh"
          :loading="loading"
          @click="refreshAll"
        >
          刷新数据
        </v-btn>
        <v-btn
          color="primary"
          variant="flat"
          size="small"
          prepend-icon="mdi-cog-outline"
          @click="emit('switch')"
        >
          前往配置
        </v-btn>
      </div>
    </div>

    <v-snackbar v-model="snackbar.show" :color="snackbar.color" :timeout="snackbar.timeout" location="top">
      {{ snackbar.text }}
    </v-snackbar>
  </v-card>
</template>

<script setup>
import { computed, onMounted, ref } from "vue";
import "../styles/panhub.css";
import { createPanHubClient, extractErrorMessage } from "../api/http.js";
import { formatBytes, formatDuration, formatTimestamp } from "../config/fields.js";
import { useAccounts } from "../composables/useAccounts.js";
import { useSync } from "../composables/useSync.js";
import { useSnackbar } from "../composables/useSnackbar.js";

const props = defineProps({
  api: { type: Object, required: true },
});

const emit = defineEmits(["close", "switch", "action", "layout"]);

const { snackbar, success, error: showError, info } = useSnackbar();
const { accounts, checkinLoading, fetchAccounts, triggerCheckin } = useAccounts(() => props.api);
const {
  loading,
  actionLoading,
  overview,
  assetStats,
  syncStatus,
  lifeEvents,
  gatewayStatus,
  mediaWarpStatus,
  fetchAll,
  triggerSync,
  cancelSync,
} = useSync(() => props.api);

const subscriptions = ref([]);
const chartSubs = ref([]);
const runningSubs = ref(false);

const pluginEnabled = computed(() => overview.value?.enabled !== false);
const accountCount = computed(
  () => overview.value?.accounts_total ?? overview.value?.account_count ?? accounts.value.length,
);
const validAccountCount = computed(() => {
  if (overview.value?.accounts_valid != null) return overview.value.accounts_valid;
  return accounts.value.filter((a) => a.auth_status === "valid").length;
});
const totalAssets = computed(
  () => assetStats.value?.total_files ?? overview.value?.assets?.total_files ?? 0,
);
const strmGenerated = computed(
  () => assetStats.value?.strm_generated ?? overview.value?.assets?.strm_generated ?? 0,
);
const missingAssets = computed(
  () => assetStats.value?.by_status?.missing ?? overview.value?.assets?.missing ?? 0,
);
const subscriptionTotal = computed(() => subscriptions.value.length);
const activeSubscriptionCount = computed(
  () => subscriptions.value.filter((s) => s.status === "active" || s.enabled).length,
);
const chartSubTotal = computed(() => chartSubs.value.length);

const currentSync = computed(() => syncStatus.value?.current || overview.value?.last_sync || null);
const isSyncRunning = computed(() => currentSync.value?.status === "running");

const mediaWarpBadge = computed(() => {
  const s = mediaWarpStatus.value;
  if (!s?.enabled) return { label: "未启用", color: "default" };
  if (s.state === "healthy" || s.state === "running" || s.reachable) {
    return { label: "正常", color: "success" };
  }
  if (s.state === "degraded" || s.state === "starting") {
    return { label: s.state, color: "warning" };
  }
  return { label: s.state || "已停止", color: "error" };
});

const mediaWarpLocalEndpoint = computed(() => {
  const s = mediaWarpStatus.value || {};
  const port = Number(s.listen_port);
  const validPort = !Number.isNaN(port) && port >= 1 && port <= 65535 ? Math.round(port) : 9099;
  return `127.0.0.1:${validPort}`;
});

const mediaWarpEmbyInfo = computed(() => {
  const s = mediaWarpStatus.value || {};
  const emby = s.emby || overview.value?.host_emby || {};
  const source = s.emby_source || emby.source || "none";
  const host = s.active_host || emby.active_host || "";
  const name = s.active_server_name || emby.active_server_name || "";
  if (source === "host") {
    return {
      sourceLabel: "宿主 Emby",
      detail: host || name || "已复用",
    };
  }
  if (source === "custom") {
    return {
      sourceLabel: "自定义 Emby",
      detail: host || "已配置",
    };
  }
  return {
    sourceLabel: "Emby 未配置",
    detail: "",
  };
});

const mediaWarpTooltip = computed(() => {
  const s = mediaWarpStatus.value || {};
  const emby = mediaWarpEmbyInfo.value;
  const embyPart = emby.detail ? `${emby.sourceLabel} (${emby.detail})` : emby.sourceLabel;
  return s.enabled
    ? `内置托管 ${mediaWarpLocalEndpoint.value} · ${embyPart}`
    : `未启用 · ${embyPart}`;
});

const mediaWarpFooterText = computed(() => {
  const s = mediaWarpStatus.value || {};
  if (s.enabled) {
    const emby = mediaWarpEmbyInfo.value;
    const embyPart = emby.detail ? `${emby.sourceLabel} ${emby.detail}` : emby.sourceLabel;
    return `${mediaWarpLocalEndpoint.value} · ${embyPart}`;
  }
  return `缓存 ${gatewayStatus.value.cache_size ?? gatewayStatus.value.cached_entries ?? 0} 条 · 命中率 ${formatHitRate(gatewayStatus.value.hit_rate)}`;
});

const mediaWarpFooterTooltip = computed(() => {
  const cachePart = `302 缓存 ${gatewayStatus.value.cache_size ?? gatewayStatus.value.cached_entries ?? 0} 条 · 命中率 ${formatHitRate(gatewayStatus.value.hit_rate)}`;
  return `${mediaWarpTooltip.value} | ${cachePart}`;
});

const recentActivity = computed(() => {
  const items = [];
  const syncList = [];
  if (currentSync.value) syncList.push(currentSync.value);
  if (Array.isArray(syncStatus.value?.recent)) {
    syncStatus.value.recent.forEach((s) => {
      if (!syncList.some((x) => x.run_id && x.run_id === s.run_id)) {
        syncList.push(s);
      }
    });
  }

  syncList.slice(0, 4).forEach((s, idx) => {
    const modeText = s.mode === "full" ? "全量 STRM 同步" : "增量 STRM 同步";
    const summary = `新增 ${s.created ?? 0} · 更新 ${s.updated ?? 0} · 跳过 ${s.skipped ?? 0}${
      (s.failed || 0) > 0 ? ` · 失败 ${s.failed}` : ""
    }`;
    items.push({
      key: `sync-${s.run_id || idx}`,
      icon: "mdi-folder-sync-outline",
      color: syncStatusColor(s.status),
      title: modeText,
      subtitle: s.error ? s.error : `${summary} · 耗时 ${formatDuration(s.started_at, s.finished_at)}`,
      badge: syncStatusLabel(s.status),
      timeText: formatTimestamp(s.finished_at || s.started_at),
    });
  });

  const events = Array.isArray(lifeEvents.value?.recent) ? lifeEvents.value.recent : [];
  events.slice(0, 3).forEach((ev, idx) => {
    items.push({
      key: `ev-${idx}-${ev.timestamp || ev.file_id || ""}`,
      icon: "mdi-lightning-bolt-outline",
      color: "info",
      title: `生活事件 · ${ev.event_type || "变更"}`,
      subtitle: ev.remote_path || ev.file_id || "检测到网盘文件变动",
      badge: "已捕获",
      timeText: formatTimestamp(ev.timestamp || ev.created_at),
    });
  });

  return items.slice(0, 6);
});

function syncStatusColor(status) {
  const map = { running: "info", succeeded: "success", failed: "error", canceled: "warning" };
  return map[status] || "default";
}

function syncStatusLabel(status) {
  const map = { running: "同步中", succeeded: "已完成", failed: "失败", canceled: "已取消" };
  return map[status] || status || "待机";
}

function authStatusColor(status) {
  const map = { valid: "success", expired: "warning", error: "error" };
  return map[status] || "default";
}

function authStatusLabel(status) {
  const map = { valid: "有效", expired: "已过期", error: "异常", unknown: "未校验" };
  return map[status] || "未校验";
}

function formatHitRate(rate) {
  if (rate == null || Number.isNaN(Number(rate))) return "0%";
  const num = Number(rate);
  return `${(num <= 1 ? num * 100 : num).toFixed(1)}%`;
}

async function fetchSubCounts() {
  const client = createPanHubClient(props.api);
  const [subRes, chartRes] = await Promise.allSettled([
    client.get("subscriptions"),
    client.get("charts/subscriptions"),
  ]);
  if (subRes.status === "fulfilled") {
    const list = subRes.value?.items || subRes.value?.subscriptions || subRes.value;
    subscriptions.value = Array.isArray(list) ? list : [];
  }
  if (chartRes.status === "fulfilled") {
    const list = chartRes.value?.items || chartRes.value?.subscriptions || chartRes.value;
    chartSubs.value = Array.isArray(list) ? list : [];
  }
}

async function refreshAll() {
  await Promise.allSettled([fetchAll(), fetchAccounts(), fetchSubCounts()]);
}

async function onTriggerSync(mode) {
  try {
    await triggerSync(mode);
    success("已触发 STRM 增量同步");
  } catch (err) {
    showError(extractErrorMessage(err, "触发同步失败"));
  }
}

async function onCancelSync() {
  try {
    await cancelSync();
    success("已发送取消同步请求");
  } catch (err) {
    showError(extractErrorMessage(err, "取消同步失败"));
  }
}

async function onCheckinAll() {
  try {
    const data = await triggerCheckin(null);
    const results = Array.isArray(data?.results) ? data.results : [];
    const okCount = results.filter((r) => r.success).length;
    if (results.length > 0) {
      success(`签到完成：成功 ${okCount}/${results.length}`);
    } else {
      info("签到请求已提交");
    }
  } catch (err) {
    showError(extractErrorMessage(err, "触发签到失败"));
  }
}

async function onRunSubscriptions() {
  runningSubs.value = true;
  try {
    const client = createPanHubClient(props.api);
    await client.post("subscriptions/run", { force: false });
    success("已触发一轮追更检查");
    await fetchSubCounts();
  } catch (err) {
    showError(extractErrorMessage(err, "触发追更失败"));
  } finally {
    runningSubs.value = false;
  }
}

function onOpenDiscover() {
  emit("action", { type: "navigate", nav_key: "main" });
  info("请从左侧导航栏「发现 → 影视榜单」进入豆瓣/TMDB 榜单大厅");
}

onMounted(() => {
  emit("layout", { maxWidth: "1080px" });
  refreshAll();
});
</script>

<style scoped>
.ph-modal-title {
  font-size: 18px;
  font-weight: 700;
  line-height: 1.3;
  color: rgb(var(--v-theme-on-surface));
}

.ph-modal-subtitle {
  font-size: 12.5px;
  line-height: 1.35;
  color: rgba(var(--v-theme-on-surface), 0.62);
}

.ph-compact-metric {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  height: 100%;
  min-height: 110px;
  padding: 16px 18px;
  border-radius: 12px;
  border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  background-color: rgb(var(--v-theme-surface));
  transition: border-color 0.16s ease;
}

.ph-compact-metric:hover {
  border-color: rgba(var(--v-theme-primary), 0.36);
}

.ph-compact-metric__label {
  font-size: 13px;
  font-weight: 500;
  color: rgba(var(--v-theme-on-surface), 0.68);
}

.ph-compact-metric__value {
  margin: 6px 0;
  font-size: 26px;
  font-weight: 700;
  line-height: 1.2;
  letter-spacing: -0.02em;
  color: rgb(var(--v-theme-on-surface));
}

.ph-compact-metric__sub {
  font-size: 14px;
  font-weight: 400;
  color: rgba(var(--v-theme-on-surface), 0.56);
}

.ph-compact-metric__foot {
  font-size: 12.5px;
  color: rgba(var(--v-theme-on-surface), 0.62);
  line-height: 1.35;
}

.ph-quick-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 12px 16px;
}

.ph-empty-state {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  padding: 32px 16px;
  font-size: 13.5px;
  color: rgba(var(--v-theme-on-surface), 0.62);
}

.ph-list-title {
  font-size: 14px;
  font-weight: 500;
  line-height: 1.4;
}

.ph-list-sub {
  font-size: 12.5px;
  line-height: 1.4;
}

.ph-list-time {
  font-size: 12px;
  color: rgba(var(--v-theme-on-surface), 0.58);
}
</style>
