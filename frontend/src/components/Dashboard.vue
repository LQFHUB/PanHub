<template>
  <div class="panhub-dashboard panhub-ui">
    <v-card :flat="cardFlat" :loading="loading" rounded="lg" class="h-100 d-flex flex-column ph-card">
      <div class="ph-dash-header">
        <div class="d-flex align-center ga-2 ph-min-w-0">
          <v-avatar color="primary" variant="tonal" size="34">
            <v-icon icon="mdi-hub-outline" size="18" />
          </v-avatar>
          <div class="ph-min-w-0">
            <div class="ph-dash-title text-truncate">{{ cardTitle }}</div>
            <div class="ph-dash-subtitle text-truncate">{{ cardSubtitle }}</div>
          </div>
        </div>
        <v-chip
          size="x-small"
          density="compact"
          :color="mediaWarpBadge.color"
          variant="tonal"
          class="flex-shrink-0"
        >
          MW {{ mediaWarpBadge.label }}
        </v-chip>
      </div>

      <v-card-text class="flex-grow-1 pt-4 pb-4 px-4">
        <div v-if="loading && !loaded" class="d-flex justify-center align-center py-6">
          <v-progress-circular indeterminate color="primary" size="24" width="2" />
        </div>

        <v-alert
          v-else-if="errorText"
          type="error"
          variant="tonal"
          density="compact"
          class="text-caption"
        >
          {{ errorText }}
        </v-alert>

        <template v-else>
          <div class="ph-dash-grid mb-2">
            <div class="ph-dash-cell">
              <div class="ph-dash-cell__label">网盘账号</div>
              <div class="ph-dash-cell__value text-primary">
                {{ onlineAccounts }}<span class="ph-dash-cell__sub">/{{ totalAccounts }}</span>
              </div>
            </div>
            <div class="ph-dash-cell">
              <div class="ph-dash-cell__label">STRM 资产</div>
              <div class="ph-dash-cell__value text-success">{{ strmTotal }}</div>
            </div>
            <div class="ph-dash-cell">
              <div class="ph-dash-cell__label">追更 / 榜单</div>
              <div class="ph-dash-cell__value text-info">{{ totalSubs }}</div>
            </div>
            <div class="ph-dash-cell">
              <div class="ph-dash-cell__label">302 网关</div>
              <div class="d-flex align-center flex-wrap ga-1 mt-1">
                <v-chip
                  size="x-small"
                  density="compact"
                  :color="gatewayEnabled ? 'success' : 'default'"
                  variant="tonal"
                >
                  {{ gatewayEnabled ? "在线" : "关闭" }}
                </v-chip>
                <v-chip
                  v-if="missingTotal > 0"
                  size="x-small"
                  density="compact"
                  color="warning"
                  variant="tonal"
                >
                  异常 {{ missingTotal }}
                </v-chip>
              </div>
            </div>
          </div>

          <div
            class="ph-dash-sync d-flex align-center justify-space-between ga-2"
            :title="lastSync?.error ? `失败原因：${lastSync.error}` : undefined"
          >
            <div class="d-flex align-center ga-2 ph-min-w-0">
              <v-icon :icon="syncBadge.icon" :color="syncBadge.color" size="16" />
              <div class="ph-min-w-0">
                <div class="ph-dash-sync__title text-truncate">
                  最近同步：{{ syncBadge.label }}
                </div>
                <div class="ph-dash-sync__time text-truncate">
                  {{ lastSyncTimeText }}
                </div>
              </div>
            </div>
            <v-chip size="x-small" density="compact" :color="syncBadge.color" variant="tonal">
              {{ syncModeLabel }}
            </v-chip>
          </div>
        </template>
      </v-card-text>

      <v-divider v-if="allowRefresh" />
      <div v-if="allowRefresh" class="ph-dash-footer">
        <span class="ph-dash-footer__time text-truncate">
          {{ updatedAt ? `更新于 ${formatTimestamp(updatedAt)}` : "等待刷新" }}
        </span>
        <v-btn
          icon="mdi-refresh"
          variant="text"
          size="x-small"
          density="compact"
          :loading="loading"
          title="刷新数据"
          @click="loadDashboard"
        />
      </div>
    </v-card>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import "../styles/panhub.css";
import { createPanHubClient, extractErrorMessage } from "../api/http.js";
import { formatTimestamp } from "../config/fields.js";

const props = defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: "PanHub" },
  config: { type: Object, default: () => ({ key: "overview", attrs: {} }) },
  allowRefresh: { type: Boolean, default: true },
  refreshInterval: { type: Number, default: 0 },
});

const loading = ref(false);
const loaded = ref(false);
const errorText = ref("");
const updatedAt = ref(0);
const overview = ref({});
const stats = ref({});
const mediawarp = ref({});
const gateway = ref({});
const subCount = ref(0);
const chartCount = ref(0);

let timer = null;

const attrs = computed(() => props.config?.attrs || {});
const cardTitle = computed(() => attrs.value.title || "PanHub 网盘中枢");
const cardSubtitle = computed(() => attrs.value.subtitle || "账号 · STRM · 订阅 · 302");
const cardFlat = computed(() => attrs.value.border === false);

const totalAccounts = computed(
  () => overview.value?.accounts_total ?? overview.value?.account_count ?? 0,
);
const onlineAccounts = computed(
  () => overview.value?.accounts_valid ?? totalAccounts.value,
);
const strmTotal = computed(
  () => stats.value?.strm_generated ?? overview.value?.assets?.strm_generated ?? 0,
);
const missingTotal = computed(
  () => stats.value?.by_status?.missing ?? overview.value?.assets?.missing ?? 0,
);
const totalSubs = computed(() => subCount.value + chartCount.value);
const gatewayEnabled = computed(
  () => Boolean(gateway.value?.enabled ?? overview.value?.gateway?.enabled),
);

const lastSync = computed(() => overview.value?.last_sync || null);

const syncBadge = computed(() => {
  const st = lastSync.value?.status;
  if (st === "running") return { label: "同步中", color: "info", icon: "mdi-sync" };
  if (st === "succeeded") return { label: "成功", color: "success", icon: "mdi-check-circle-outline" };
  if (st === "failed") return { label: "失败", color: "error", icon: "mdi-alert-circle-outline" };
  if (st === "canceled") return { label: "已取消", color: "warning", icon: "mdi-cancel" };
  return { label: "暂无记录", color: "default", icon: "mdi-clock-outline" };
});

const syncModeLabel = computed(() => {
  const mode = lastSync.value?.mode;
  if (mode === "full") return "全量";
  if (mode === "incremental") return "增量";
  return "待机";
});

const lastSyncTimeText = computed(() => {
  const ts = lastSync.value?.finished_at || lastSync.value?.started_at || stats.value?.last_sync_at;
  return formatTimestamp(ts);
});

const mediaWarpBadge = computed(() => {
  const mw = mediawarp.value?.state ? mediawarp.value : overview.value?.mediawarp || {};
  if (!mw.enabled) return { label: "未启用", color: "default" };
  if (mw.state === "healthy" || mw.state === "running" || mw.reachable) {
    return { label: "正常", color: "success" };
  }
  return { label: mw.state || "异常", color: "warning" };
});

async function loadDashboard() {
  loading.value = true;
  errorText.value = "";
  try {
    const client = createPanHubClient(props.api, props.pluginId);
    const [ovRes, mwRes, stRes, gwRes] = await Promise.allSettled([
      client.get("overview"),
      client.get("mediawarp/status"),
      client.get("assets/stats"),
      client.get("gateway/status"),
    ]);

    if (ovRes.status === "fulfilled" && ovRes.value) overview.value = ovRes.value;
    if (mwRes.status === "fulfilled" && mwRes.value) mediawarp.value = mwRes.value;
    if (stRes.status === "fulfilled" && stRes.value) stats.value = stRes.value;
    if (gwRes.status === "fulfilled" && gwRes.value) gateway.value = gwRes.value;

    // 优先从 overview 读取订阅汇总计数，仅缺失时降级请求
    const ov = overview.value || {};
    const hasOvSubCount = ov.subscriptions_total != null || ov.subscription_count != null;
    const hasOvChartCount = ov.charts_total != null || ov.chart_subscriptions_total != null;
    if (hasOvSubCount) {
      subCount.value = Number(ov.subscriptions_total ?? ov.subscription_count ?? 0);
    }
    if (hasOvChartCount) {
      chartCount.value = Number(ov.charts_total ?? ov.chart_subscriptions_total ?? 0);
    }
    if (!hasOvSubCount || !hasOvChartCount) {
      const [subRes, chartRes] = await Promise.allSettled([
        !hasOvSubCount ? client.get("subscriptions", { page: 1, page_size: 1 }) : Promise.resolve(null),
        !hasOvChartCount ? client.get("charts/subscriptions") : Promise.resolve(null),
      ]);
      if (!hasOvSubCount && subRes.status === "fulfilled" && subRes.value) {
        const val = subRes.value;
        subCount.value = val.total ?? (Array.isArray(val.items) ? val.items.length : 0);
      }
      if (!hasOvChartCount && chartRes.status === "fulfilled" && chartRes.value) {
        const val = chartRes.value;
        const list = val.items || val.subscriptions || val;
        chartCount.value = val.total ?? (Array.isArray(list) ? list.length : 0);
      }
    }

    if (ovRes.status === "rejected" && stRes.status === "rejected") {
      errorText.value = extractErrorMessage(ovRes.reason, "加载 PanHub 仪表板失败");
    } else {
      updatedAt.value = Math.floor(Date.now() / 1000);
    }
    loaded.value = true;
  } catch (err) {
    errorText.value = extractErrorMessage(err, "加载 PanHub 仪表板失败");
  } finally {
    loading.value = false;
  }
}

function setupPolling() {
  if (timer) {
    clearInterval(timer);
    timer = null;
  }
  const sec = Number(props.refreshInterval || 0);
  if (sec > 0) {
    timer = setInterval(() => {
      if (loading.value) return;
      loadDashboard();
    }, Math.max(sec, 10) * 1000);
  }
}

watch(() => props.refreshInterval, setupPolling);

onMounted(() => {
  loadDashboard();
  setupPolling();
});

onUnmounted(() => {
  if (timer) clearInterval(timer);
});
</script>

<style scoped>
.panhub-dashboard {
  height: 100%;
}

.ph-dash-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 13px 16px;
  border-bottom: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
}

.ph-dash-title {
  font-size: 15px;
  font-weight: 600;
  line-height: 1.35;
  color: rgb(var(--v-theme-on-surface));
}

.ph-dash-subtitle {
  font-size: 12.5px;
  line-height: 1.35;
  color: rgba(var(--v-theme-on-surface), 0.62);
}

.ph-dash-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.ph-dash-cell {
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  background: rgba(var(--v-theme-on-surface), 0.025);
}

.ph-dash-cell__label {
  font-size: 12.5px;
  color: rgba(var(--v-theme-on-surface), 0.64);
  line-height: 1.35;
}

.ph-dash-cell__value {
  margin-top: 4px;
  font-size: 22px;
  font-weight: 700;
  line-height: 1.25;
  letter-spacing: -0.02em;
}

.ph-dash-cell__sub {
  font-size: 13px;
  font-weight: 400;
  color: rgba(var(--v-theme-on-surface), 0.56);
}

.ph-dash-sync {
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  background: rgba(var(--v-theme-on-surface), 0.025);
}

.ph-dash-sync__title {
  font-size: 13px;
  font-weight: 500;
  line-height: 1.4;
}

.ph-dash-sync__time {
  font-size: 12px;
  color: rgba(var(--v-theme-on-surface), 0.6);
  line-height: 1.35;
}

.ph-dash-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 16px;
  min-height: 40px;
}

.ph-dash-footer__time {
  font-size: 12.5px;
  color: rgba(var(--v-theme-on-surface), 0.6);
}
</style>
