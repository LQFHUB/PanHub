<template>
  <div class="panhub-dashboard">
    <v-card :flat="cardFlat" :loading="loading" class="h-100 d-flex flex-column">
      <v-card-item class="pb-2">
        <template #prepend>
          <v-avatar color="primary" variant="tonal" size="34">
            <v-icon icon="mdi-hub-outline" size="19" />
          </v-avatar>
        </template>
        <v-card-title class="text-subtitle-1 font-weight-bold">
          {{ cardTitle }}
        </v-card-title>
        <v-card-subtitle class="text-caption">
          {{ cardSubtitle }}
        </v-card-subtitle>
        <template #append>
          <v-chip
            size="x-small"
            :color="mediaWarpBadge.color"
            variant="tonal"
          >
            MW {{ mediaWarpBadge.label }}
          </v-chip>
        </template>
      </v-card-item>

      <v-card-text class="flex-grow-1 pt-1 pb-2">
        <div v-if="loading && !loaded" class="d-flex justify-center align-center py-6">
          <v-progress-circular indeterminate color="primary" size="26" />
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
          <div class="metric-grid mb-3">
            <div class="metric-box rounded border pa-2">
              <div class="text-caption text-medium-emphasis">在线账号</div>
              <div class="text-h6 font-weight-bold text-primary">{{ onlineAccounts }}</div>
            </div>
            <div class="metric-box rounded border pa-2">
              <div class="text-caption text-medium-emphasis">STRM 总数</div>
              <div class="text-h6 font-weight-bold text-success">{{ strmTotal }}</div>
            </div>
            <div class="metric-box rounded border pa-2">
              <div class="text-caption text-medium-emphasis">异常资产</div>
              <div
                class="text-h6 font-weight-bold"
                :class="missingTotal > 0 ? 'text-warning' : 'text-medium-emphasis'"
              >
                {{ missingTotal }}
              </div>
            </div>
          </div>

          <div class="sync-summary rounded border pa-2 d-flex align-center justify-space-between ga-2">
            <div class="d-flex align-center ga-2 text-truncate">
              <v-icon :icon="syncBadge.icon" :color="syncBadge.color" size="18" />
              <div class="text-truncate">
                <div class="text-caption font-weight-medium">
                  最近同步：{{ syncBadge.label }}
                </div>
                <div class="text-caption text-medium-emphasis text-truncate">
                  {{ lastSyncTimeText }}
                </div>
              </div>
            </div>
            <v-chip size="x-small" :color="syncBadge.color" variant="tonal">
              {{ syncModeLabel }}
            </v-chip>
          </div>
        </template>
      </v-card-text>

      <v-divider v-if="allowRefresh" />
      <v-card-actions v-if="allowRefresh" class="px-3 py-1">
        <span class="text-caption text-medium-emphasis">
          {{ updatedAt ? `更新于 ${formatTimestamp(updatedAt)}` : "等待刷新" }}
        </span>
        <v-spacer />
        <v-btn
          icon="mdi-refresh"
          variant="text"
          size="x-small"
          :loading="loading"
          title="刷新数据"
          @click="loadDashboard"
        />
      </v-card-actions>
    </v-card>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from "vue";
import { createPanHubClient, extractErrorMessage } from "../api/http.js";
import { formatTimestamp } from "../config/fields.js";

const props = defineProps({
  api: { type: Object, default: () => ({}) },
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

let timer = null;

const attrs = computed(() => props.config?.attrs || {});
const cardTitle = computed(() => attrs.value.title || "PanHub 网盘中枢");
const cardSubtitle = computed(() => attrs.value.subtitle || "账号 · STRM · MediaWarp");
const cardFlat = computed(() => attrs.value.border === false);

const onlineAccounts = computed(
  () => overview.value?.accounts_valid ?? overview.value?.accounts_total ?? 0,
);
const strmTotal = computed(
  () => stats.value?.strm_generated ?? overview.value?.assets?.strm_generated ?? 0,
);
const missingTotal = computed(
  () => stats.value?.by_status?.missing ?? overview.value?.assets?.missing ?? 0,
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
    const client = createPanHubClient(props.api);
    const key = props.config?.key || "overview";

    const reqs = [client.get("overview"), client.get("mediawarp/status")];
    if (key === "assets" || key === "overview") {
      reqs.push(client.get("assets/stats"));
    }

    const [ovRes, mwRes, stRes] = await Promise.allSettled(reqs);
    if (ovRes.status === "fulfilled" && ovRes.value) overview.value = ovRes.value;
    if (mwRes.status === "fulfilled" && mwRes.value) mediawarp.value = mwRes.value;
    if (stRes && stRes.status === "fulfilled" && stRes.value) stats.value = stRes.value;

    if (ovRes.status === "rejected" && (!stRes || stRes.status === "rejected")) {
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
    timer = setInterval(loadDashboard, Math.max(sec, 10) * 1000);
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
.metric-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}
.metric-box {
  background: rgba(var(--v-theme-surface-variant), 0.14);
}
.sync-summary {
  background: rgba(var(--v-theme-surface-variant), 0.12);
}
</style>
