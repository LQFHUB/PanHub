<template>
  <div class="panhub-page">
    <v-card flat class="border rounded-lg">
      <!-- 顶部栏 -->
      <v-card-item class="py-3 px-4">
        <template #prepend>
          <v-avatar color="primary" variant="tonal" size="40">
            <v-icon icon="mdi-hub-outline" size="22" />
          </v-avatar>
        </template>
        <v-card-title class="text-h6 font-weight-bold d-flex align-center ga-2">
          <span>PanHub 网盘中枢</span>
          <v-chip
            size="x-small"
            :color="pluginEnabled ? 'success' : 'warning'"
            variant="tonal"
          >
            {{ pluginEnabled ? "运行中" : "已停用" }}
          </v-chip>
        </v-card-title>
        <v-card-subtitle class="text-caption">
          多网盘资产索引 · STRM 同步 · 302 直链网关 · MediaWarp 运维
        </v-card-subtitle>
        <template #append>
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
              title="关闭"
              @click="emit('close')"
            />
          </div>
        </template>
      </v-card-item>

      <v-divider />

      <!-- 导航 Tabs（含 Phase 2 / Phase 3 扩展预留） -->
      <v-tabs v-model="activeModule" color="primary" density="comfortable" class="px-3">
        <v-tab value="overview" prepend-icon="mdi-view-dashboard-outline">
          状态概览与运维
        </v-tab>
        <v-tab value="search" prepend-icon="mdi-cloud-search-outline">
          网盘搜索与转存
          <v-chip size="x-small" variant="tonal" color="info" class="ml-2">Phase 2</v-chip>
        </v-tab>
        <v-tab value="cleanup" prepend-icon="mdi-broom">
          级联清理中心
          <v-chip size="x-small" variant="tonal" color="secondary" class="ml-2">Phase 3</v-chip>
        </v-tab>
      </v-tabs>

      <v-divider />

      <v-card-text class="pa-4">
        <v-window v-model="activeModule">
          <!-- 模块 1：Phase 1 核心状态概览与运维 -->
          <v-window-item value="overview">
            <!-- 顶部统计卡片 -->
            <v-row dense class="mb-4">
              <v-col cols="12" sm="6" md="3">
                <v-card variant="outlined" rounded="lg" class="pa-3 h-100">
                  <div class="d-flex align-center justify-space-between">
                    <span class="text-caption text-medium-emphasis">已连接网盘账号</span>
                    <v-icon icon="mdi-account-multiple-check-outline" color="primary" size="20" />
                  </div>
                  <div class="text-h5 font-weight-bold mt-1">{{ accountCount }}</div>
                  <div class="text-caption text-medium-emphasis mt-1">
                    有效凭据：{{ validAccountCount }} 个
                  </div>
                </v-card>
              </v-col>

              <v-col cols="12" sm="6" md="3">
                <v-card variant="outlined" rounded="lg" class="pa-3 h-100">
                  <div class="d-flex align-center justify-space-between">
                    <span class="text-caption text-medium-emphasis">已索引资产总数</span>
                    <v-icon icon="mdi-database-outline" color="info" size="20" />
                  </div>
                  <div class="text-h5 font-weight-bold mt-1">{{ totalAssets }}</div>
                  <div class="text-caption text-medium-emphasis mt-1">
                    总容量：{{ formatBytes(assetStats.total_size) }}
                  </div>
                </v-card>
              </v-col>

              <v-col cols="12" sm="6" md="3">
                <v-card variant="outlined" rounded="lg" class="pa-3 h-100">
                  <div class="d-flex align-center justify-space-between">
                    <span class="text-caption text-medium-emphasis">已生成 STRM 总数</span>
                    <v-icon icon="mdi-file-video-outline" color="success" size="20" />
                  </div>
                  <div class="text-h5 font-weight-bold mt-1">{{ strmGenerated }}</div>
                  <div class="text-caption text-medium-emphasis mt-1">
                    最近同步：{{ formatTimestamp(assetStats.last_sync_at || currentSync?.finished_at) }}
                  </div>
                </v-card>
              </v-col>

              <v-col cols="12" sm="6" md="3">
                <v-card variant="outlined" rounded="lg" class="pa-3 h-100">
                  <div class="d-flex align-center justify-space-between">
                    <span class="text-caption text-medium-emphasis">异常 / 缺失资产</span>
                    <v-icon
                      icon="mdi-alert-circle-outline"
                      :color="missingAssets > 0 ? 'warning' : 'success'"
                      size="20"
                    />
                  </div>
                  <div class="text-h5 font-weight-bold mt-1">{{ missingAssets }}</div>
                  <div class="d-flex flex-wrap ga-1 mt-1">
                    <v-chip
                      size="x-small"
                      :color="gatewayStatus.enabled ? 'success' : 'default'"
                      variant="tonal"
                    >
                      网关 {{ gatewayStatus.enabled ? "在线" : "关闭" }}
                    </v-chip>
                    <v-chip
                      size="x-small"
                      :color="mediaWarpBadge.color"
                      variant="tonal"
                    >
                      MW {{ mediaWarpBadge.label }}
                    </v-chip>
                  </div>
                </v-card>
              </v-col>
            </v-row>

            <!-- 同步任务控制区 -->
            <v-card variant="outlined" rounded="lg" class="mb-4">
              <v-card-item class="py-2 px-4">
                <template #prepend>
                  <v-icon icon="mdi-sync" color="primary" />
                </template>
                <v-card-title class="text-subtitle-2 font-weight-bold">
                  STRM 同步与生活事件控制
                </v-card-title>
                <template #append>
                  <div class="d-flex flex-wrap ga-2">
                    <v-btn
                      size="small"
                      color="primary"
                      variant="flat"
                      prepend-icon="mdi-sync"
                      :loading="actionLoading === 'sync-incremental'"
                      :disabled="isSyncRunning"
                      @click="onTriggerSync('incremental')"
                    >
                      增量同步
                    </v-btn>
                    <v-btn
                      size="small"
                      color="primary"
                      variant="tonal"
                      prepend-icon="mdi-database-sync-outline"
                      :loading="actionLoading === 'sync-full'"
                      :disabled="isSyncRunning"
                      @click="onTriggerSync('full')"
                    >
                      全量同步
                    </v-btn>
                    <v-btn
                      v-if="isSyncRunning"
                      size="small"
                      color="error"
                      variant="tonal"
                      prepend-icon="mdi-stop-circle-outline"
                      :loading="actionLoading === 'sync-cancel'"
                      @click="onCancelSync"
                    >
                      取消任务
                    </v-btn>
                    <v-btn
                      size="small"
                      :color="lifeEvents.running ? 'warning' : 'success'"
                      variant="tonal"
                      :prepend-icon="lifeEvents.running ? 'mdi-pause-circle-outline' : 'mdi-play-circle-outline'"
                      :loading="actionLoading === 'life-start' || actionLoading === 'life-stop'"
                      @click="onToggleLifeEvents"
                    >
                      {{ lifeEvents.running ? "停止事件监听" : "启动事件监听" }}
                    </v-btn>
                  </div>
                </template>
              </v-card-item>

              <v-divider />

              <v-card-text class="pt-3">
                <v-row dense>
                  <v-col cols="12" md="7">
                    <div class="d-flex align-center ga-2 mb-2">
                      <span class="text-caption font-weight-bold text-medium-emphasis">最近一次同步结果</span>
                      <v-chip
                        v-if="currentSync"
                        size="x-small"
                        :color="syncStatusColor(currentSync.status)"
                        variant="tonal"
                      >
                        {{ syncStatusLabel(currentSync.status) }}
                      </v-chip>
                      <v-chip v-if="currentSync?.mode" size="x-small" variant="outlined">
                        {{ currentSync.mode === "full" ? "全量模式" : "增量模式" }}
                      </v-chip>
                    </div>

                    <div v-if="currentSync" class="d-flex flex-wrap ga-4 text-body-2">
                      <div><span class="text-medium-emphasis">扫描总计：</span><strong>{{ currentSync.total ?? 0 }}</strong></div>
                      <div><span class="text-medium-emphasis">新增：</span><strong class="text-success">{{ currentSync.created ?? 0 }}</strong></div>
                      <div><span class="text-medium-emphasis">更新：</span><strong class="text-info">{{ currentSync.updated ?? 0 }}</strong></div>
                      <div><span class="text-medium-emphasis">跳过：</span><strong>{{ currentSync.skipped ?? 0 }}</strong></div>
                      <div><span class="text-medium-emphasis">失败：</span><strong :class="(currentSync.failed || 0) > 0 ? 'text-error' : ''">{{ currentSync.failed ?? 0 }}</strong></div>
                      <div>
                        <span class="text-medium-emphasis">耗时：</span>
                        <strong>{{ formatDuration(currentSync.started_at, currentSync.finished_at) }}</strong>
                      </div>
                    </div>
                    <div v-else class="text-caption text-medium-emphasis">
                      暂无同步执行记录，点击上方「增量同步」或「全量同步」立即开始。
                    </div>

                    <v-alert
                      v-if="currentSync?.error"
                      type="error"
                      variant="tonal"
                      density="compact"
                      class="mt-2 text-caption"
                    >
                      {{ currentSync.error }}
                    </v-alert>
                  </v-col>

                  <v-col cols="12" md="5">
                    <div class="d-flex align-center justify-space-between mb-2">
                      <span class="text-caption font-weight-bold text-medium-emphasis">生活事件监听状态</span>
                      <v-chip
                        size="x-small"
                        :color="lifeEvents.running ? 'success' : 'default'"
                        variant="tonal"
                      >
                        {{ lifeEvents.running ? "监听中" : "未运行" }}
                      </v-chip>
                    </div>
                    <div class="text-caption text-medium-emphasis">
                      最近捕获事件：{{ lifeEvents.recent?.length || 0 }} 条
                    </div>
                    <div
                      v-if="lifeEvents.recent?.length"
                      class="mt-1 text-caption text-truncate"
                    >
                      最新：{{ lifeEvents.recent[0].event_type }} · {{ lifeEvents.recent[0].remote_path || lifeEvents.recent[0].file_id || "-" }}
                    </div>
                  </v-col>
                </v-row>
              </v-card-text>
            </v-card>

            <!-- 302 网关与 MediaWarp 运维卡片 -->
            <v-row dense>
              <v-col cols="12" md="6">
                <v-card variant="outlined" rounded="lg" class="h-100">
                  <v-card-item class="py-2 px-4">
                    <template #prepend>
                      <v-icon icon="mdi-link-variant" color="primary" />
                    </template>
                    <v-card-title class="text-subtitle-2 font-weight-bold">
                      302 直链网关与媒体库刷新
                    </v-card-title>
                    <template #append>
                      <v-chip
                        size="x-small"
                        :color="gatewayStatus.enabled ? 'success' : 'default'"
                        variant="tonal"
                      >
                        {{ gatewayStatus.enabled ? "已启用" : "已停用" }}
                      </v-chip>
                    </template>
                  </v-card-item>
                  <v-divider />
                  <v-card-text class="pt-3 text-body-2">
                    <div class="d-flex justify-space-between mb-2">
                      <span class="text-medium-emphasis">直链缓存条数</span>
                      <strong>{{ gatewayStatus.cache_size ?? gatewayStatus.cached_entries ?? 0 }}</strong>
                    </div>
                    <div class="d-flex justify-space-between mb-2">
                      <span class="text-medium-emphasis">缓存命中率</span>
                      <strong>{{ formatHitRate(gatewayStatus.hit_rate) }}</strong>
                    </div>
                    <div class="d-flex justify-space-between mb-2">
                      <span class="text-medium-emphasis">媒体库刷新队列</span>
                      <strong>
                        待处理 {{ mediaRefreshStatus.pending ?? 0 }} / 执行中 {{ mediaRefreshStatus.running ?? 0 }}
                      </strong>
                    </div>
                  </v-card-text>
                  <v-divider />
                  <v-card-actions class="px-4 py-2 flex-wrap ga-2">
                    <v-btn
                      size="small"
                      variant="tonal"
                      color="warning"
                      prepend-icon="mdi-delete-sweep-outline"
                      :loading="actionLoading === 'gw-clear'"
                      @click="onClearGatewayCache"
                    >
                      清空直链缓存
                    </v-btn>
                    <v-btn
                      size="small"
                      variant="tonal"
                      color="primary"
                      prepend-icon="mdi-television-classic"
                      :loading="actionLoading === 'mr-run'"
                      @click="onTriggerMediaRefresh"
                    >
                      手动局部刷新
                    </v-btn>
                  </v-card-actions>
                </v-card>
              </v-col>

              <v-col cols="12" md="6">
                <v-card variant="outlined" rounded="lg" class="h-100">
                  <v-card-item class="py-2 px-4">
                    <template #prepend>
                      <v-icon icon="mdi-server-network" color="primary" />
                    </template>
                    <v-card-title class="text-subtitle-2 font-weight-bold">
                      MediaWarp 托管运维
                    </v-card-title>
                    <template #append>
                      <v-chip
                        size="x-small"
                        :color="mediaWarpBadge.color"
                        variant="tonal"
                      >
                        {{ mediaWarpBadge.label }}
                      </v-chip>
                    </template>
                  </v-card-item>
                  <v-divider />
                  <v-card-text class="pt-3 text-body-2">
                    <div class="d-flex justify-space-between mb-2">
                      <span class="text-medium-emphasis">托管模式 / 进程 PID</span>
                      <strong>
                        {{ mediaWarpStatus.managed ? "进程托管" : "外部连接" }}
                        <span v-if="mediaWarpStatus.pid"> · PID {{ mediaWarpStatus.pid }}</span>
                      </strong>
                    </div>
                    <div class="d-flex justify-space-between mb-2">
                      <span class="text-medium-emphasis">服务地址 / 可达性</span>
                      <strong class="text-truncate ml-2" style="max-width: 240px;">
                        {{ mediaWarpStatus.base_url || "未配置" }}
                        ({{ mediaWarpStatus.reachable ? "可达" : "不可达" }})
                      </strong>
                    </div>
                    <div class="d-flex justify-space-between">
                      <span class="text-medium-emphasis">配置哈希 / 应用时间</span>
                      <span class="text-caption">
                        {{ mediaWarpStatus.config_hash ? String(mediaWarpStatus.config_hash).slice(0, 14) : "-" }}
                        · {{ formatTimestamp(mediaWarpStatus.last_applied_at) }}
                      </span>
                    </div>
                  </v-card-text>
                  <v-divider />
                  <v-card-actions class="px-4 py-2 flex-wrap ga-2">
                    <v-btn
                      size="small"
                      variant="tonal"
                      color="success"
                      prepend-icon="mdi-play"
                      :loading="actionLoading === 'mw-start'"
                      @click="onControlMediaWarp('start')"
                    >
                      启动
                    </v-btn>
                    <v-btn
                      size="small"
                      variant="tonal"
                      color="error"
                      prepend-icon="mdi-stop"
                      :loading="actionLoading === 'mw-stop'"
                      @click="onControlMediaWarp('stop')"
                    >
                      停止
                    </v-btn>
                    <v-btn
                      size="small"
                      variant="tonal"
                      color="warning"
                      prepend-icon="mdi-restart"
                      :loading="actionLoading === 'mw-restart'"
                      @click="onControlMediaWarp('restart')"
                    >
                      重启
                    </v-btn>
                    <v-spacer />
                    <v-btn
                      size="small"
                      variant="text"
                      color="primary"
                      prepend-icon="mdi-file-code-outline"
                      :loading="actionLoading === 'mw-render'"
                      @click="onPreviewMediaWarpConfig"
                    >
                      预览渲染配置
                    </v-btn>
                  </v-card-actions>
                </v-card>
              </v-col>
            </v-row>
          </v-window-item>

          <!-- 模块 2：Phase 2 预留骨架 -->
          <v-window-item value="search">
            <v-card variant="outlined" rounded="lg" class="pa-6 text-center">
              <v-avatar color="info" variant="tonal" size="56" class="mb-3">
                <v-icon icon="mdi-cloud-search-outline" size="30" />
              </v-avatar>
              <div class="text-h6 font-weight-bold mb-1">网盘搜索与一键转存（Phase 2 规划）</div>
              <div class="text-body-2 text-medium-emphasis mx-auto mb-4" style="max-width: 560px;">
                基于 <code>CloudProvider.transfer()</code> 统一驱动契约，后续将支持跨 115 / 夸克 / 天翼等网盘的资源检索、分享链接解析、秒传转存与入库后自动触发 STRM 增量同步。
              </div>
              <div class="d-flex justify-center flex-wrap ga-2">
                <v-chip variant="tonal" color="primary" size="small">多网盘驱动插件化</v-chip>
                <v-chip variant="tonal" color="info" size="small">分享链接解析与转存</v-chip>
                <v-chip variant="tonal" color="success" size="small">转存联动 STRM 刷新</v-chip>
              </div>
            </v-card>
          </v-window-item>

          <!-- 模块 3：Phase 3 预留骨架 -->
          <v-window-item value="cleanup">
            <v-card variant="outlined" rounded="lg" class="pa-6 text-center">
              <v-avatar color="secondary" variant="tonal" size="56" class="mb-3">
                <v-icon icon="mdi-broom" size="30" />
              </v-avatar>
              <div class="text-h6 font-weight-bold mb-1">级联清理中心（Phase 3 规划）</div>
              <div class="text-body-2 text-medium-emphasis mx-auto mb-4" style="max-width: 560px;">
                已于资产库 <code>assets</code> 表预留软删除冷却期与级联状态字段，后续将提供 Dry-Run 预览、冷却期二次确认与回收站安全联动清理。Phase 1 绝不删除任何网盘远端文件。
              </div>
              <div class="d-flex justify-center flex-wrap ga-2">
                <v-chip variant="tonal" color="warning" size="small">Dry-Run 预览审计</v-chip>
                <v-chip variant="tonal" color="secondary" size="small">删除冷却期保护</v-chip>
                <v-chip variant="tonal" color="error" size="small">仅回收站安全删除</v-chip>
              </div>
            </v-card>
          </v-window-item>
        </v-window>
      </v-card-text>
    </v-card>

    <!-- MediaWarp 渲染配置预览弹窗 -->
    <v-dialog v-model="configPreview.open" max-width="720">
      <v-card rounded="lg">
        <v-card-title class="text-subtitle-1 font-weight-bold d-flex align-center justify-space-between">
          <span>MediaWarp 渲染配置预览 (config.yaml)</span>
          <v-btn
            size="x-small"
            variant="tonal"
            color="primary"
            prepend-icon="mdi-content-copy"
            @click="copyRenderedConfig"
          >
            复制 YAML
          </v-btn>
        </v-card-title>
        <v-divider />
        <v-card-text class="pa-4">
          <pre class="yaml-preview pa-3 rounded border">{{ configPreview.content || "# 暂无渲染输出" }}</pre>
        </v-card-text>
        <v-divider />
        <v-card-actions class="px-4 py-2">
          <span class="text-caption text-medium-emphasis">敏感字段已脱敏展示</span>
          <v-spacer />
          <v-btn variant="text" size="small" @click="configPreview.open = false">关闭</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <v-snackbar v-model="snackbar.show" :color="snackbar.color" :timeout="snackbar.timeout" location="top">
      {{ snackbar.text }}
    </v-snackbar>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from "vue";
import { extractErrorMessage } from "../api/http.js";
import { formatBytes, formatDuration, formatTimestamp } from "../config/fields.js";
import { useAccounts } from "../composables/useAccounts.js";
import { useSync } from "../composables/useSync.js";
import { useSnackbar } from "../composables/useSnackbar.js";

const props = defineProps({
  api: { type: Object, required: true },
});

const emit = defineEmits(["close", "switch", "action"]);

const activeModule = ref("overview");
const configPreview = reactive({ open: false, content: "" });
const { snackbar, success, error: showError } = useSnackbar();

const { accounts, fetchAccounts } = useAccounts(() => props.api);
const {
  loading,
  actionLoading,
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
} = useSync(() => props.api);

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
const currentSync = computed(() => syncStatus.value?.current || overview.value?.last_sync || null);
const isSyncRunning = computed(() => currentSync.value?.status === "running");

const mediaWarpBadge = computed(() => {
  const s = mediaWarpStatus.value;
  if (!s?.enabled) return { label: "未启用", color: "default" };
  if (s.state === "healthy" || s.state === "running" || s.reachable) {
    return { label: "运行正常", color: "success" };
  }
  if (s.state === "degraded" || s.state === "starting") {
    return { label: s.state, color: "warning" };
  }
  return { label: s.state || "已停止", color: "error" };
});

function syncStatusColor(status) {
  const map = { running: "info", succeeded: "success", failed: "error", canceled: "warning" };
  return map[status] || "default";
}

function syncStatusLabel(status) {
  const map = { running: "同步中", succeeded: "已完成", failed: "失败", canceled: "已取消" };
  return map[status] || status || "未知";
}

function formatHitRate(rate) {
  if (rate == null || Number.isNaN(Number(rate))) return "0%";
  const num = Number(rate);
  return `${(num <= 1 ? num * 100 : num).toFixed(1)}%`;
}

async function refreshAll() {
  await Promise.allSettled([fetchAll(), fetchAccounts()]);
}

async function onTriggerSync(mode) {
  try {
    await triggerSync(mode);
    success(mode === "full" ? "已触发全量 STRM 同步" : "已触发增量 STRM 同步");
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

async function onToggleLifeEvents() {
  const nextStart = !lifeEvents.value.running;
  try {
    await toggleLifeEvents(nextStart);
    success(nextStart ? "生活事件监听已启动" : "生活事件监听已停止");
  } catch (err) {
    showError(extractErrorMessage(err, "切换生活事件监听失败"));
  }
}

async function onClearGatewayCache() {
  try {
    await clearGatewayCache();
    success("302 直链缓存已清空");
  } catch (err) {
    showError(extractErrorMessage(err, "清空缓存失败"));
  }
}

async function onTriggerMediaRefresh() {
  try {
    const res = await triggerMediaRefresh("partial");
    success(`已提交媒体库局部刷新任务（队列 ${res?.queued ?? 0} 项）`);
  } catch (err) {
    showError(extractErrorMessage(err, "触发媒体库刷新失败"));
  }
}

async function onControlMediaWarp(action) {
  const labels = { start: "启动", stop: "停止", restart: "重启" };
  try {
    await controlMediaWarp(action);
    success(`MediaWarp ${labels[action] || action}指令已执行`);
  } catch (err) {
    showError(extractErrorMessage(err, `MediaWarp ${labels[action] || action}失败`));
  }
}

async function onPreviewMediaWarpConfig() {
  try {
    const res = await renderMediaWarpConfig();
    configPreview.content =
      typeof res === "string" ? res : res?.yaml || res?.content || JSON.stringify(res, null, 2);
    configPreview.open = true;
  } catch (err) {
    showError(extractErrorMessage(err, "获取 MediaWarp 渲染配置失败"));
  }
}

async function copyRenderedConfig() {
  if (!configPreview.content || !navigator?.clipboard) return;
  try {
    await navigator.clipboard.writeText(configPreview.content);
    success("已复制 YAML 配置到剪贴板");
  } catch {
    showError("复制失败，请手动选择复制");
  }
}

onMounted(() => {
  refreshAll();
});
</script>

<style scoped>
.yaml-preview {
  max-height: 420px;
  overflow: auto;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-all;
  background: rgba(var(--v-theme-surface-variant), 0.18);
}
</style>
