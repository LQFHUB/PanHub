<template>
  <div class="ph-page">
    <!-- 顶部单行简洁 Header -->
    <div class="ph-page-header">
      <div class="d-flex align-center ga-3 ph-min-w-0">
        <v-avatar color="primary" variant="tonal" size="38">
          <v-icon icon="mdi-hub-outline" size="21" />
        </v-avatar>
        <div class="ph-min-w-0">
          <div class="d-flex align-center ga-2 flex-wrap">
            <span class="ph-page-title">PanHub 状态概览</span>
            <v-chip
              size="x-small"
              :color="pluginEnabled ? 'success' : 'warning'"
              variant="tonal"
            >
              {{ pluginEnabled ? "运行中" : "已停用" }}
            </v-chip>
          </div>
        </div>
      </div>

      <div class="d-flex align-center ga-2">
        <v-btn
          variant="tonal"
          size="small"
          prepend-icon="mdi-refresh"
          :loading="loading"
          @click="refreshAll"
        >
          刷新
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
        <v-btn
          icon="mdi-close"
          variant="text"
          size="small"
          title="关闭"
          @click="emit('close')"
        />
      </div>
    </div>

    <!-- 4 枚统一高度核心指标卡 -->
    <v-row dense class="mb-4">
      <v-col cols="12" sm="6" md="3">
        <div class="ph-metric-card">
          <div class="d-flex align-center justify-space-between mb-2">
            <span class="text-caption font-weight-medium text-medium-emphasis">网盘账号状态</span>
            <v-icon icon="mdi-account-check-outline" color="primary" size="20" />
          </div>
          <div class="ph-metric-value">
            {{ validAccountCount }}
            <span class="text-body-2 font-weight-regular text-medium-emphasis">/ {{ accountCount }}</span>
          </div>
          <div class="text-caption text-medium-emphasis mt-2">
            {{ accountCount > 0 ? (validAccountCount === accountCount ? "全部凭据有效" : "存在待更新凭据") : "尚未绑定账号" }}
          </div>
        </div>
      </v-col>

      <v-col cols="12" sm="6" md="3">
        <div class="ph-metric-card">
          <div class="d-flex align-center justify-space-between mb-2">
            <span class="text-caption font-weight-medium text-medium-emphasis">STRM 媒体资产</span>
            <v-icon icon="mdi-file-video-outline" color="success" size="20" />
          </div>
          <div class="ph-metric-value">{{ strmGenerated }}</div>
          <div class="text-caption text-medium-emphasis mt-2 d-flex align-center justify-space-between ga-2">
            <span>索引 {{ totalAssets }} · {{ formatBytes(assetStats.total_size) }}</span>
            <v-chip
              v-if="missingAssets > 0"
              size="x-small"
              color="warning"
              variant="tonal"
            >
              异常 {{ missingAssets }}
            </v-chip>
          </div>
        </div>
      </v-col>

      <v-col cols="12" sm="6" md="3">
        <div class="ph-metric-card">
          <div class="d-flex align-center justify-space-between mb-2">
            <span class="text-caption font-weight-medium text-medium-emphasis">追更 / 榜单订阅</span>
            <v-icon icon="mdi-bookmark-check-outline" color="info" size="20" />
          </div>
          <div class="ph-metric-value">{{ subscriptionTotal + chartSubTotal }}</div>
          <div class="text-caption text-medium-emphasis mt-2">
            追更 {{ activeSubscriptionCount }}/{{ subscriptionTotal }} · 榜单 {{ chartSubTotal }}
          </div>
        </div>
      </v-col>

      <v-col cols="12" sm="6" md="3">
        <div class="ph-metric-card">
          <div class="d-flex align-center justify-space-between mb-2">
            <span class="text-caption font-weight-medium text-medium-emphasis">302 / MediaWarp</span>
            <v-icon icon="mdi-server-network" color="secondary" size="20" />
          </div>
          <div class="d-flex flex-wrap align-center ga-1 my-1">
            <v-chip
              size="small"
              :color="gatewayStatus.enabled ? 'success' : 'default'"
              variant="tonal"
            >
              302 {{ gatewayStatus.enabled ? "在线" : "关闭" }}
            </v-chip>
            <v-chip
              size="small"
              :color="mediaWarpBadge.color"
              variant="tonal"
            >
              MW {{ mediaWarpBadge.label }}
            </v-chip>
          </div>
          <div class="text-caption text-medium-emphasis mt-2">
            直链缓存 {{ gatewayStatus.cache_size ?? gatewayStatus.cached_entries ?? 0 }} 条 · 命中率 {{ formatHitRate(gatewayStatus.hit_rate) }}
          </div>
        </div>
      </v-col>
    </v-row>

    <!-- 一行清晰快捷操作条 -->
    <div class="ph-card pa-3 mb-4 d-flex flex-wrap align-center justify-space-between ga-2">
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

    <!-- 底部精简双栏：最近任务 & 账号概览 -->
    <v-row dense>
      <v-col cols="12" md="7">
        <div class="ph-card pa-4 h-100">
          <div class="d-flex align-center justify-space-between mb-3">
            <div class="text-subtitle-2 font-weight-bold d-flex align-center ga-2">
              <v-icon icon="mdi-history" size="18" color="primary" />
              <span>最近任务与事件</span>
            </div>
            <v-chip
              size="x-small"
              :color="lifeEvents.running ? 'success' : 'default'"
              variant="tonal"
            >
              生活事件：{{ lifeEvents.running ? "监听中" : "未运行" }}
            </v-chip>
          </div>

          <div v-if="!recentActivity.length" class="text-caption text-medium-emphasis py-6 text-center">
            暂无近期同步或事件记录，点击上方「同步 STRM」即可开始。
          </div>

          <v-list v-else density="compact" class="pa-0 bg-transparent">
            <v-list-item
              v-for="(item, idx) in recentActivity"
              :key="item.key"
              class="px-0"
              :class="{ 'border-t': idx > 0 }"
            >
              <template #prepend>
                <v-icon :icon="item.icon" :color="item.color" size="18" class="mr-3" />
              </template>
              <v-list-item-title class="text-body-2 font-weight-medium">
                {{ item.title }}
              </v-list-item-title>
              <v-list-item-subtitle class="text-caption">
                {{ item.subtitle }}
              </v-list-item-subtitle>
              <template #append>
                <div class="text-right">
                  <v-chip size="x-small" :color="item.color" variant="tonal">
                    {{ item.badge }}
                  </v-chip>
                  <div class="text-caption text-medium-emphasis mt-1">
                    {{ item.timeText }}
                  </div>
                </div>
              </template>
            </v-list-item>
          </v-list>
        </div>
      </v-col>

      <v-col cols="12" md="5">
        <div class="ph-card pa-4 h-100">
          <div class="d-flex align-center justify-space-between mb-3">
            <div class="text-subtitle-2 font-weight-bold d-flex align-center ga-2">
              <v-icon icon="mdi-cloud-outline" size="18" color="primary" />
              <span>网盘账号概览</span>
            </div>
            <v-btn
              variant="text"
              size="x-small"
              color="primary"
              @click="emit('switch')"
            >
              管理账号
            </v-btn>
          </div>

          <div v-if="!accounts.length" class="text-center py-6">
            <div class="text-caption text-medium-emphasis mb-2">
              暂未绑定网盘账号
            </div>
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
              class="px-0"
              :class="{ 'border-t': idx > 0 }"
            >
              <template #prepend>
                <v-avatar
                  :color="acc.auth_status === 'valid' ? 'primary' : 'warning'"
                  variant="tonal"
                  size="30"
                  class="mr-3"
                >
                  <v-icon icon="mdi-cloud-outline" size="16" />
                </v-avatar>
              </template>
              <v-list-item-title class="text-body-2 font-weight-medium d-flex align-center ga-1">
                <span class="text-truncate">{{ acc.name || acc.info?.nickname || "115 账号" }}</span>
                <v-chip v-if="acc.info?.vip" size="x-small" color="amber-darken-2" variant="tonal">
                  VIP
                </v-chip>
              </v-list-item-title>
              <v-list-item-subtitle class="text-caption">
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

    <v-snackbar v-model="snackbar.show" :color="snackbar.color" :timeout="snackbar.timeout" location="top">
      {{ snackbar.text }}
    </v-snackbar>
  </div>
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

const emit = defineEmits(["close", "switch", "action"]);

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
  refreshAll();
});
</script>
