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
      <!-- 级联删除批量熔断顶部告警条 -->
      <v-alert
        v-if="cascadeDeleteStatus.circuit_open"
        type="error"
        variant="tonal"
        density="compact"
        rounded="lg"
        border="start"
        class="mb-3"
      >
        <div class="d-flex flex-wrap align-center justify-space-between ga-2">
          <div class="ph-min-w-0">
            <div class="d-flex flex-wrap align-center ga-2 font-weight-bold text-body-2">
              <span>级联删除已触发批量熔断暂停</span>
              <v-chip size="x-small" color="error" variant="flat">
                {{ cascadeDeleteStatus.window_count ?? 0 }} / {{ cascadeDeleteStatus.max_batch_delete ?? 10 }}
              </v-chip>
            </div>
            <div class="text-caption mt-1">
              {{ cascadeDeleteStatus.circuit_reason || "短时间内触发过多删除，系统已自动熔断保护。" }}
              <span v-if="cascadeDeleteStatus.circuit_opened_at" class="ml-2 opacity-80">
                （{{ formatTimestamp(cascadeDeleteStatus.circuit_opened_at) }}）
              </span>
            </div>
          </div>
          <div class="d-flex align-center ga-1 flex-shrink-0">
            <v-btn
              size="x-small"
              variant="tonal"
              color="error"
              prepend-icon="mdi-delete-clock-outline"
              @click="openCascadeAuditDialog"
            >
              查看审计
            </v-btn>
            <v-btn
              size="x-small"
              color="error"
              variant="flat"
              prepend-icon="mdi-shield-refresh-outline"
              :loading="resettingCascadeBreaker"
              @click="requestResetCascadeBreaker"
            >
              一键解除熔断
            </v-btn>
          </div>
        </div>
      </v-alert>

      <!-- 接口异常顶部告警与重试 -->
      <v-alert
        v-if="fetchError"
        type="warning"
        variant="tonal"
        density="compact"
        class="mb-3 text-caption"
      >
        <div class="d-flex flex-wrap align-center justify-space-between ga-2">
          <span>{{ fetchError }}</span>
          <v-btn
            size="x-small"
            color="primary"
            variant="flat"
            prepend-icon="mdi-refresh"
            :loading="loading"
            @click="refreshAll"
          >
            重试
          </v-btn>
        </div>
      </v-alert>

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
            :disabled="isSyncRunning || anyQuickActionBusy"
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
            :disabled="Boolean(actionLoading) && actionLoading !== 'sync-cancel'"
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
            :disabled="!accountCount || anyQuickActionBusy"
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
            :disabled="anyQuickActionBusy"
            @click="onRunSubscriptions"
          >
            立即追更
          </v-btn>
          <v-btn
            variant="outlined"
            size="small"
            prepend-icon="mdi-text-box-search-outline"
            @click="openLogDialog"
          >
            运行日志
          </v-btn>
          <v-btn
            :color="cascadeDeleteStatus.circuit_open ? 'error' : undefined"
            :variant="cascadeDeleteStatus.circuit_open ? 'tonal' : 'outlined'"
            size="small"
            prepend-icon="mdi-delete-clock-outline"
            @click="openCascadeAuditDialog"
          >
            删除审计
          </v-btn>
        </div>

        <div class="d-flex flex-wrap align-center ga-2">
          <v-chip
            size="small"
            variant="tonal"
            :color="cascadeModeBadge.color"
            :prepend-icon="cascadeModeBadge.icon"
            class="cursor-pointer"
            :title="cascadeStatusTooltip"
            @click="openCascadeAuditDialog"
          >
            级联删除：{{ cascadeModeBadge.label }}
            <span v-if="cascadeSummarySuffix" class="ml-1 opacity-80">· {{ cascadeSummarySuffix }}</span>
          </v-chip>
          <v-chip
            size="small"
            variant="tonal"
            color="primary"
            prepend-icon="mdi-compass-outline"
            title="请在 MoviePilot 左侧导航栏「发现 → 网盘榜单」打开榜单大厅"
          >
            侧边栏「发现 → 网盘榜单」
          </v-chip>
        </div>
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
                :class="{ 'border-t': idx > 0, 'cursor-pointer': Boolean(item.errorDetail) }"
                @click="item.errorDetail ? openErrorDetail(item) : null"
              >
                <template #prepend>
                  <v-icon :icon="item.icon" :color="item.color" size="17" class="mr-2" />
                </template>
                <v-list-item-title class="ph-list-title d-flex align-center ga-1">
                  <span class="text-truncate">{{ item.title }}</span>
                  <v-chip
                    v-if="item.errorDetail"
                    size="x-small"
                    density="compact"
                    color="error"
                    variant="text"
                    class="px-1 flex-shrink-0"
                  >
                    查看详情
                  </v-chip>
                </v-list-item-title>
                <v-list-item-subtitle class="ph-list-sub" :title="item.errorDetail || item.subtitle">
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
              <div v-if="accounts.length > 6" class="text-center pt-2">
                <v-btn
                  variant="text"
                  size="x-small"
                  color="primary"
                  @click="emit('switch')"
                >
                  还有 {{ accounts.length - 6 }} 个账号，点击管理账号查看全部
                </v-btn>
              </div>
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

    <!-- 同步/任务报错详情与排查指引弹窗 -->
    <v-dialog v-model="errorDetailDialog.open" max-width="600" scrollable>
      <v-card rounded="lg" class="panhub-ui">
        <v-card-title class="d-flex align-center justify-space-between px-4 py-3 text-subtitle-1 font-weight-bold">
          <div class="d-flex align-center ga-2">
            <v-icon icon="mdi-alert-circle-outline" color="error" size="20" />
            <span>{{ errorDetailDialog.title || "异常详情" }}</span>
          </div>
          <v-btn icon="mdi-close" variant="text" size="small" density="compact" @click="errorDetailDialog.open = false" />
        </v-card-title>
        <v-divider />
        <v-card-text class="pa-4">
          <div class="text-caption text-medium-emphasis mb-2">
            发生时间：{{ errorDetailDialog.timeText || "-" }}
          </div>
          <div class="ph-error-pre mb-3">{{ errorDetailDialog.message }}</div>
          <v-alert
            v-if="errorDetailDialog.hints.length"
            type="info"
            variant="tonal"
            density="compact"
            class="text-caption"
          >
            <div class="font-weight-bold mb-1">排查建议：</div>
            <ul class="pl-4 mb-0">
              <li v-for="(hint, idx) in errorDetailDialog.hints" :key="idx">{{ hint }}</li>
            </ul>
          </v-alert>
        </v-card-text>
        <v-divider />
        <v-card-actions class="px-4 py-2">
          <v-btn
            variant="tonal"
            size="small"
            prepend-icon="mdi-content-copy"
            @click="copyErrorDetail"
          >
            复制报错
          </v-btn>
          <v-spacer />
          <v-btn
            color="primary"
            variant="tonal"
            size="small"
            prepend-icon="mdi-cog-outline"
            @click="errorDetailDialog.open = false; emit('switch')"
          >
            前往配置
          </v-btn>
          <v-btn variant="text" size="small" @click="errorDetailDialog.open = false">关闭</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- 详细运行日志弹窗 -->
    <v-dialog v-model="logDialog.open" max-width="820" scrollable>
      <v-card rounded="lg" class="panhub-ui">
        <v-card-title class="d-flex flex-wrap align-center justify-space-between ga-2 px-4 py-2">
          <div class="d-flex align-center ga-2">
            <v-icon icon="mdi-text-box-search-outline" color="primary" size="20" />
            <span class="text-subtitle-1 font-weight-bold">PanHub 运行日志</span>
            <v-chip size="x-small" color="primary" variant="tonal">
              {{ filteredLogs.length }} 条
            </v-chip>
          </div>
          <div class="d-flex align-center ga-1">
            <v-btn
              size="small"
              variant="text"
              prepend-icon="mdi-content-copy"
              :disabled="!filteredLogs.length"
              @click="copyAllLogs"
            >
              复制
            </v-btn>
            <v-btn
              size="small"
              icon="mdi-refresh"
              variant="text"
              :loading="logDialog.loading"
              @click="fetchDetailedLogs"
            />
            <v-btn
              size="small"
              icon="mdi-close"
              variant="text"
              @click="logDialog.open = false"
            />
          </div>
        </v-card-title>
        <v-divider />
        <div class="px-4 py-2 d-flex flex-wrap align-center justify-space-between ga-2">
          <div class="d-flex align-center ga-1">
            <button
              v-for="lv in logLevelOptions"
              :key="lv.value"
              type="button"
              class="ph-chip"
              :class="{ 'ph-chip--active': logDialog.level === lv.value }"
              @click="logDialog.level = lv.value"
            >
              {{ lv.label }}
            </button>
          </div>
          <span class="text-caption text-medium-emphasis">
            聚合 STRM 同步、生活事件、自动榜单与转存记录
          </span>
        </div>
        <v-divider />
        <v-card-text class="pa-0" style="min-height: 260px; max-height: 58vh;">
          <v-progress-linear v-if="logDialog.loading" indeterminate color="primary" />
          <div v-if="!filteredLogs.length && !logDialog.loading" class="py-10 text-center text-caption text-medium-emphasis">
            当前筛选级别下暂无运行日志
          </div>
          <v-list v-else density="compact" class="py-0">
            <template v-for="(entry, idx) in filteredLogs" :key="entry.key">
              <v-list-item class="px-4 py-2">
                <template #prepend>
                  <v-chip
                    size="x-small"
                    density="compact"
                    :color="logLevelColor(entry.level)"
                    variant="tonal"
                    class="mr-2"
                  >
                    {{ logLevelLabel(entry.level) }}
                  </v-chip>
                </template>
                <v-list-item-title class="text-body-2 font-weight-medium">
                  [{{ entry.module }}] {{ entry.title }}
                </v-list-item-title>
                <v-list-item-subtitle class="text-caption mt-1" style="white-space: pre-wrap; word-break: break-word;">
                  {{ entry.detail }}
                </v-list-item-subtitle>
                <template #append>
                  <span class="text-caption text-medium-emphasis ml-2 flex-shrink-0">
                    {{ formatTimestamp(entry.ts) }}
                  </span>
                </template>
              </v-list-item>
              <v-divider v-if="idx < filteredLogs.length - 1" />
            </template>
          </v-list>
        </v-card-text>
        <v-divider />
        <v-card-actions class="px-4 py-2">
          <v-spacer />
          <v-btn variant="text" size="small" @click="logDialog.open = false">关闭</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- 级联删除审计弹窗 -->
    <v-dialog v-model="cascadeAuditDialog.open" max-width="920" scrollable>
      <v-card rounded="lg" class="panhub-ui">
        <v-card-title class="d-flex flex-wrap align-center justify-space-between ga-2 px-4 py-2">
          <div class="d-flex align-center ga-2">
            <v-icon icon="mdi-delete-clock-outline" color="primary" size="20" />
            <span class="text-subtitle-1 font-weight-bold">级联删除审计记录</span>
            <v-chip size="x-small" color="primary" variant="tonal">
              共 {{ cascadeAuditDialog.total }} 条
            </v-chip>
            <v-chip
              size="x-small"
              :color="cascadeModeBadge.color"
              variant="tonal"
            >
              {{ cascadeModeBadge.label }}
            </v-chip>
          </div>
          <div class="d-flex align-center ga-1">
            <v-btn
              v-if="cascadeDeleteStatus.circuit_open"
              size="x-small"
              color="error"
              variant="flat"
              prepend-icon="mdi-shield-refresh-outline"
              :loading="resettingCascadeBreaker"
              @click="requestResetCascadeBreaker"
            >
              解除熔断
            </v-btn>
            <v-btn
              size="small"
              icon="mdi-refresh"
              variant="text"
              title="刷新审计日志"
              :loading="cascadeAuditDialog.loading"
              @click="fetchCascadeAuditLogs"
            />
            <v-btn
              size="small"
              icon="mdi-close"
              variant="text"
              @click="cascadeAuditDialog.open = false"
            />
          </div>
        </v-card-title>
        <v-divider />

        <!-- 筛选条：状态 + 触发来源 -->
        <div class="px-4 py-2 d-flex flex-wrap align-center justify-space-between ga-2">
          <div class="d-flex flex-wrap align-center ga-2 flex-grow-1">
            <v-select
              v-model="cascadeAuditDialog.status"
              :items="CASCADE_DELETE_STATUS_OPTIONS"
              label="执行状态"
              density="compact"
              variant="outlined"
              hide-details
              style="max-width: 170px; min-width: 135px;"
              @update:model-value="onAuditFilterChange"
            />
            <v-select
              v-model="cascadeAuditDialog.triggerSource"
              :items="CASCADE_TRIGGER_SOURCE_OPTIONS"
              label="触发来源"
              density="compact"
              variant="outlined"
              hide-details
              style="max-width: 170px; min-width: 135px;"
              @update:model-value="onAuditFilterChange"
            />
          </div>
          <div class="text-caption text-medium-emphasis">
            监听目录 {{ cascadeDeleteStatus.watched_dirs_count ?? 0 }} 个 ·
            点击条目可展开路径明细
          </div>
        </div>
        <v-divider />

        <v-card-text class="pa-0" style="min-height: 280px; max-height: 58vh;">
          <v-progress-linear v-if="cascadeAuditDialog.loading" indeterminate color="primary" />
          <div v-if="cascadeLogsError && !cascadeAuditDialog.loading" class="pa-4">
            <v-alert
              type="error"
              variant="tonal"
              density="compact"
              rounded="lg"
              class="text-caption"
            >
              <div class="d-flex flex-wrap align-center justify-space-between ga-2">
                <span>{{ cascadeLogsError }}</span>
                <v-btn
                  size="x-small"
                  color="error"
                  variant="flat"
                  prepend-icon="mdi-refresh"
                  :loading="cascadeAuditDialog.loading"
                  @click="fetchCascadeAuditLogs"
                >
                  重试
                </v-btn>
              </div>
            </v-alert>
          </div>
          <div
            v-else-if="!cascadeAuditDialog.items.length && !cascadeAuditDialog.loading"
            class="py-10 text-center text-caption text-medium-emphasis"
          >
            <v-icon icon="mdi-delete-empty-outline" size="32" class="mb-2 opacity-50" />
            <div>当前筛选条件下暂无级联删除审计记录</div>
          </div>

          <div v-else class="ph-audit-list">
            <div
              v-for="(item, idx) in cascadeAuditDialog.items"
              :key="item.id ?? `audit-${idx}`"
              class="ph-audit-item"
              :class="{ 'border-t': idx > 0 }"
            >
              <div
                class="ph-audit-item__row"
                role="button"
                tabindex="0"
                @click="toggleAuditExpand(item.id ?? idx)"
                @keydown.enter.prevent="toggleAuditExpand(item.id ?? idx)"
              >
                <div class="ph-min-w-0 flex-grow-1">
                  <div class="d-flex flex-wrap align-center ga-1 mb-1">
                    <v-chip
                      size="x-small"
                      density="compact"
                      :color="getCascadeStatusMeta(item.status).color"
                      variant="flat"
                    >
                      {{ getCascadeStatusMeta(item.status).label }}
                    </v-chip>
                    <v-chip
                      size="x-small"
                      density="compact"
                      :color="getCascadeSourceMeta(item.trigger_source).color"
                      variant="tonal"
                      :prepend-icon="getCascadeSourceMeta(item.trigger_source).icon"
                    >
                      {{ getCascadeSourceMeta(item.trigger_source).label }}
                    </v-chip>
                    <v-chip
                      size="x-small"
                      density="compact"
                      :color="item.dry_run ? 'info' : item.to_recycle ? 'success' : 'warning'"
                      variant="outlined"
                    >
                      {{ item.dry_run ? "演练 Dry-Run" : item.to_recycle ? "实删 · 回收站" : "实删 · 永久" }}
                    </v-chip>
                    <span class="text-caption text-medium-emphasis ml-auto">
                      {{ formatTimestamp(item.created_at) }}
                    </span>
                  </div>

                  <div class="ph-audit-path" :title="item.trigger_path">
                    {{ item.trigger_path || "-" }}
                  </div>

                  <div class="d-flex flex-wrap align-center ga-2 mt-1 text-caption text-medium-emphasis">
                    <span>硬链 {{ countDetailItems(item.deleted_hardlinks) }}</span>
                    <span>·</span>
                    <span>副文件 {{ countDetailItems(item.deleted_sidecars) }}</span>
                    <span>·</span>
                    <span>空目录 {{ countDetailItems(item.deleted_dirs) }}</span>
                    <span>·</span>
                    <span :class="item.cloud_deleted ? 'text-success font-weight-medium' : ''">
                      网盘源文件：{{ item.cloud_deleted ? (item.dry_run ? "计划删除" : "已删除") : "未删除" }}
                    </span>
                  </div>

                  <div v-if="item.message" class="text-caption mt-1 opacity-80">
                    {{ item.message }}
                  </div>
                </div>

                <v-icon
                  :icon="isAuditExpanded(item.id ?? idx) ? 'mdi-chevron-up' : 'mdi-chevron-down'"
                  size="18"
                  class="text-medium-emphasis ml-2 flex-shrink-0"
                />
              </div>

              <!-- 展开明细 -->
              <div v-if="isAuditExpanded(item.id ?? idx)" class="ph-audit-detail">
                <div v-if="item.cloud_path || item.cloud_file_id" class="mb-2">
                  <div class="ph-audit-detail__label">网盘源文件信息</div>
                  <div class="ph-mono-code">
                    {{ item.cloud_path || "-" }}
                    <span v-if="item.provider || item.cloud_file_id" class="text-medium-emphasis ml-2">
                      ({{ item.provider || "cloud" }}{{ item.cloud_file_id ? ` / ID: ${item.cloud_file_id}` : "" }})
                    </span>
                  </div>
                </div>
                <div v-if="toDetailList(item.deleted_hardlinks).length" class="mb-2">
                  <div class="ph-audit-detail__label">硬链接清理列表</div>
                  <ul class="ph-audit-detail__list">
                    <li v-for="(p, pIdx) in toDetailList(item.deleted_hardlinks)" :key="`ahl-${pIdx}`">{{ p }}</li>
                  </ul>
                </div>
                <div v-if="toDetailList(item.deleted_sidecars).length" class="mb-2">
                  <div class="ph-audit-detail__label">副文件清理列表</div>
                  <ul class="ph-audit-detail__list">
                    <li v-for="(p, pIdx) in toDetailList(item.deleted_sidecars)" :key="`asc-${pIdx}`">{{ p }}</li>
                  </ul>
                </div>
                <div v-if="toDetailList(item.deleted_dirs).length" class="mb-2">
                  <div class="ph-audit-detail__label">空目录清理列表</div>
                  <ul class="ph-audit-detail__list">
                    <li v-for="(p, pIdx) in toDetailList(item.deleted_dirs)" :key="`adir-${pIdx}`">{{ p }}</li>
                  </ul>
                </div>
                <div
                  v-if="!item.cloud_path && !item.cloud_file_id && !toDetailList(item.deleted_hardlinks).length && !toDetailList(item.deleted_sidecars).length && !toDetailList(item.deleted_dirs).length"
                  class="text-caption text-medium-emphasis"
                >
                  无额外路径明细记录
                </div>
              </div>
            </div>
          </div>
        </v-card-text>
        <v-divider />
        <v-card-actions class="px-4 py-2 d-flex align-center justify-space-between">
          <div class="d-flex align-center ga-2 text-caption text-medium-emphasis">
            <span>第 {{ cascadeAuditDialog.page }} / {{ cascadeAuditTotalPages }} 页</span>
            <v-btn
              size="x-small"
              variant="tonal"
              :disabled="cascadeAuditDialog.page <= 1 || cascadeAuditDialog.loading"
              @click="changeAuditPage(cascadeAuditDialog.page - 1)"
            >
              上一页
            </v-btn>
            <v-btn
              size="x-small"
              variant="tonal"
              :disabled="cascadeAuditDialog.page >= cascadeAuditTotalPages || cascadeAuditDialog.loading"
              @click="changeAuditPage(cascadeAuditDialog.page + 1)"
            >
              下一页
            </v-btn>
          </div>
          <v-btn variant="text" size="small" @click="cascadeAuditDialog.open = false">关闭</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- 解除熔断二次确认弹窗 -->
    <ConfirmDialog
      v-model="resetBreakerConfirmOpen"
      title="确认解除级联删除熔断？"
      message="解除熔断后，级联删除将恢复响应 Emby 与本地文件删除事件。"
      warning-text="请先通过「删除审计」确认触发熔断的异常删除已排查完毕，避免恢复后继续批量误删。"
      confirm-text="确认解除熔断"
      cancel-text="暂不解除"
      color="error"
      alert-type="warning"
      icon="mdi-shield-refresh-outline"
      :loading="resettingCascadeBreaker"
      @confirm="confirmResetCascadeBreaker"
    />

    <v-snackbar v-model="snackbar.show" :color="snackbar.color" :timeout="snackbar.timeout" location="top">
      {{ snackbar.text }}
    </v-snackbar>
  </v-card>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref, watch } from "vue";
import "../styles/panhub.css";
import { createPanHubClient, extractErrorMessage } from "../api/http.js";
import {
  CASCADE_DELETE_STATUS_OPTIONS,
  CASCADE_TRIGGER_SOURCE_OPTIONS,
  formatBytes,
  formatDuration,
  formatTimestamp,
  getCascadeSourceMeta,
  getCascadeStatusMeta,
} from "../config/fields.js";
import { useAccounts } from "../composables/useAccounts.js";
import { useSync } from "../composables/useSync.js";
import { useSnackbar } from "../composables/useSnackbar.js";
import { copyToClipboard } from "../utils/clipboard.js";
import ConfirmDialog from "./dialogs/ConfirmDialog.vue";

const props = defineProps({
  api: { type: Object, required: true },
  pluginId: { type: String, default: "PanHub" },
});

const emit = defineEmits(["close", "switch", "action", "layout"]);

const { snackbar, success, error: showError, info } = useSnackbar();
const { accounts, checkinLoading, fetchAccounts, triggerCheckin } = useAccounts(
  () => props.api,
  () => props.pluginId,
);
const {
  loading,
  actionLoading,
  fetchError,
  overview,
  assetStats,
  syncStatus,
  lifeEvents,
  gatewayStatus,
  mediaWarpStatus,
  fetchAll,
  triggerSync,
  cancelSync,
} = useSync(
  () => props.api,
  () => props.pluginId,
);

const subscriptions = ref([]);
const chartSubs = ref([]);
const runningSubs = ref(false);
let syncPollTimer = null;

const errorDetailDialog = reactive({
  open: false,
  title: "",
  message: "",
  timeText: "",
  hints: [],
});

const logDialog = reactive({
  open: false,
  loading: false,
  level: "all",
  entries: [],
});

const resetBreakerConfirmOpen = ref(false);
const resettingCascadeBreaker = ref(false);
const cascadeStatusOverride = ref(null);
const cascadeLogsError = ref("");

const cascadeAuditDialog = reactive({
  open: false,
  loading: false,
  status: "",
  triggerSource: "",
  page: 1,
  pageSize: 15,
  total: 0,
  items: [],
  expandedKeys: {},
});

const logLevelOptions = [
  { value: "all", label: "全部" },
  { value: "info", label: "信息" },
  { value: "warning", label: "警告" },
  { value: "error", label: "错误" },
];

const anyQuickActionBusy = computed(
  () => Boolean(actionLoading.value) || checkinLoading.value || runningSubs.value,
);

const filteredLogs = computed(() => {
  if (logDialog.level === "all") return logDialog.entries;
  return logDialog.entries.filter((e) => e.level === logDialog.level);
});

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

const cascadeDeleteStatus = computed(() => {
  const fromOverview =
    overview.value?.cascade_delete && typeof overview.value.cascade_delete === "object"
      ? overview.value.cascade_delete
      : {};
  const fromOverride =
    cascadeStatusOverride.value && typeof cascadeStatusOverride.value === "object"
      ? cascadeStatusOverride.value
      : {};
  return {
    enabled: false,
    dry_run: true,
    to_recycle: true,
    watcher_running: false,
    watcher_backend: "",
    watched_dirs_count: 0,
    circuit_open: false,
    circuit_reason: "",
    circuit_opened_at: null,
    window_count: 0,
    max_batch_delete: 10,
    stats: { total: 0, planned: 0, succeeded: 0, skipped: 0, blocked: 0, circuit_open: 0, failed: 0 },
    ...fromOverview,
    ...fromOverride,
    stats: {
      total: 0,
      planned: 0,
      succeeded: 0,
      skipped: 0,
      blocked: 0,
      circuit_open: 0,
      failed: 0,
      ...(fromOverview.stats || {}),
      ...(fromOverride.stats || {}),
    },
  };
});

const cascadeModeBadge = computed(() => {
  const st = cascadeDeleteStatus.value;
  if (st.circuit_open) {
    return { label: "已熔断", color: "error", icon: "mdi-flash-alert-outline" };
  }
  if (!st.enabled) {
    return { label: "未启用", color: "default", icon: "mdi-shield-off-outline" };
  }
  if (st.dry_run) {
    return { label: "演练 Dry-Run", color: "info", icon: "mdi-flask-outline" };
  }
  return {
    label: st.to_recycle ? "运行中" : "运行中(永久删)",
    color: st.to_recycle ? "success" : "warning",
    icon: st.to_recycle ? "mdi-delete-sweep-outline" : "mdi-delete-alert-outline",
  };
});

const cascadeSummarySuffix = computed(() => {
  const st = cascadeDeleteStatus.value;
  const parts = [];
  if (st.enabled || (st.watched_dirs_count ?? 0) > 0) {
    parts.push(`监听 ${st.watched_dirs_count ?? 0} 目录`);
  }
  const total = st.stats?.total ?? 0;
  if (total > 0) {
    parts.push(`审计 ${total} 条`);
  }
  return parts.join(" · ");
});

const cascadeStatusTooltip = computed(() => {
  const st = cascadeDeleteStatus.value;
  const engine = st.watcher_backend ? `监听引擎：${st.watcher_backend}` : "未启动文件监听";
  return `级联删除：${cascadeModeBadge.value.label} · ${engine} · 监听目录 ${st.watched_dirs_count ?? 0} 个 · 累计审计 ${st.stats?.total ?? 0} 条（点击查看删除审计）`;
});

const cascadeAuditTotalPages = computed(() => {
  const total = Number(cascadeAuditDialog.total || 0);
  const size = Number(cascadeAuditDialog.pageSize || 15);
  return Math.max(1, Math.ceil(total / size));
});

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
      errorDetail: s.error ? String(s.error) : "",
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

function buildTroubleshootingHints(errText) {
  const text = String(errText || "").toLowerCase();
  const hints = [];
  if (text.includes("cookie") || text.includes("401") || text.includes("unauthorized") || text.includes("登录") || text.includes("过期")) {
    hints.push("网盘凭据可能已失效，请前往「插件配置 → 网盘账号」重新扫码登录或导入 Cookie。");
  }
  if (text.includes("path") || text.includes("dir") || text.includes("目录") || text.includes("permission") || text.includes("not found")) {
    hints.push("请检查 STRM 目录映射中的网盘路径与本地目录是否存在且具备读写权限，可在配置页点击「测试映射」。");
  }
  if (text.includes("timeout") || text.includes("超时") || text.includes("connection") || text.includes("network")) {
    hints.push("请求上游网络超时，请检查网络连接、代理设置或适当调大单次同步超时时间。");
  }
  if (!hints.length) {
    hints.push("可点击「前往配置」核对账号状态与目录映射，或打开「运行日志」查看完整上下文。");
  }
  return hints;
}

function openErrorDetail(item) {
  errorDetailDialog.title = `${item.title} · 异常详情`;
  errorDetailDialog.message = item.errorDetail || item.subtitle || "未知错误";
  errorDetailDialog.timeText = item.timeText || "-";
  errorDetailDialog.hints = buildTroubleshootingHints(errorDetailDialog.message);
  errorDetailDialog.open = true;
}

async function copyErrorDetail() {
  const ok = await copyToClipboard(errorDetailDialog.message);
  if (ok) success("已复制报错详情");
  else showError("复制失败，请手动选中复制");
}

function logLevelColor(lv) {
  if (lv === "error") return "error";
  if (lv === "warning") return "warning";
  return "info";
}

function logLevelLabel(lv) {
  if (lv === "error") return "错误";
  if (lv === "warning") return "警告";
  return "信息";
}

async function fetchDetailedLogs() {
  logDialog.loading = true;
  try {
    const client = createPanHubClient(props.api, props.pluginId);
    const [chartLogRes, transferRes] = await Promise.allSettled([
      client.get("charts/logs", { page: 1, page_size: 20 }),
      client.get("transfer/history", { page: 1, page_size: 20 }),
    ]);

    const merged = [];
    const syncList = [];
    if (currentSync.value) syncList.push(currentSync.value);
    if (Array.isArray(syncStatus.value?.recent)) {
      syncStatus.value.recent.forEach((s) => {
        if (!syncList.some((x) => x.run_id && x.run_id === s.run_id)) syncList.push(s);
      });
    }
    syncList.forEach((s, idx) => {
      const lv = s.status === "failed" ? "error" : s.status === "canceled" ? "warning" : "info";
      merged.push({
        key: `sync-${s.run_id || idx}`,
        level: lv,
        module: "STRM同步",
        title: `${s.mode === "full" ? "全量" : "增量"}同步 · ${syncStatusLabel(s.status)}`,
        detail: s.error
          ? String(s.error)
          : `新增 ${s.created ?? 0} · 更新 ${s.updated ?? 0} · 跳过 ${s.skipped ?? 0} · 失败 ${s.failed ?? 0} · 耗时 ${formatDuration(s.started_at, s.finished_at)}`,
        ts: s.finished_at || s.started_at || 0,
      });
    });

    const events = Array.isArray(lifeEvents.value?.recent) ? lifeEvents.value.recent : [];
    events.forEach((ev, idx) => {
      merged.push({
        key: `life-${idx}-${ev.timestamp || ""}`,
        level: "info",
        module: "生活事件",
        title: ev.event_type || "文件变动",
        detail: ev.remote_path || ev.file_id || "检测到网盘文件变更",
        ts: ev.timestamp || ev.created_at || 0,
      });
    });

    if (chartLogRes.status === "fulfilled" && Array.isArray(chartLogRes.value?.items)) {
      chartLogRes.value.items.forEach((lg) => {
        const lv = lg.status === "failed" ? "error" : lg.status === "partial" ? "warning" : "info";
        merged.push({
          key: `chart-${lg.id}`,
          level: lv,
          module: "自动榜单",
          title: `${lg.source === "douban" ? "豆瓣" : "TMDB"} · ${lg.chart_key || lg.chart_id}`,
          detail: lg.error_message
            ? String(lg.error_message)
            : `抓取 ${lg.items_total ?? 0} · 新增 ${lg.items_new ?? 0} · 新建订阅 ${lg.subscriptions_created ?? 0}`,
          ts: lg.started_at || lg.created_at || 0,
        });
      });
    }

    if (transferRes.status === "fulfilled" && Array.isArray(transferRes.value?.items)) {
      transferRes.value.items.forEach((tr) => {
        const lv = tr.status === "failed" ? "error" : tr.status === "skipped" ? "warning" : "info";
        merged.push({
          key: `tr-${tr.id}`,
          level: lv,
          module: "网盘转存",
          title: tr.title || tr.share_code || "转存任务",
          detail: tr.error_message
            ? String(tr.error_message)
            : `状态：${tr.status || "-"} · 目录：${tr.target_path || "/"}`,
          ts: tr.created_at || 0,
        });
      });
    }

    merged.sort((a, b) => Number(b.ts || 0) - Number(a.ts || 0));
    logDialog.entries = merged;
  } finally {
    logDialog.loading = false;
  }
}

function openLogDialog() {
  logDialog.open = true;
  fetchDetailedLogs();
}

async function copyAllLogs() {
  const lines = filteredLogs.value.map(
    (e) => `[${formatTimestamp(e.ts)}] [${logLevelLabel(e.level)}] [${e.module}] ${e.title} - ${e.detail}`,
  );
  const ok = await copyToClipboard(lines.join("\n"));
  if (ok) success(`已复制 ${lines.length} 条日志`);
  else showError("复制失败，请手动复制");
}

function stopSyncPolling() {
  if (syncPollTimer) {
    clearInterval(syncPollTimer);
    syncPollTimer = null;
  }
}

function ensureSyncPolling() {
  if (isSyncRunning.value) {
    if (!syncPollTimer) {
      syncPollTimer = setInterval(() => {
        if (!loading.value) {
          fetchAll();
        }
      }, 4000);
    }
  } else {
    stopSyncPolling();
  }
}

watch(isSyncRunning, ensureSyncPolling);

async function fetchSubCounts() {
  const client = createPanHubClient(props.api, props.pluginId);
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
  cascadeStatusOverride.value = null;
  await Promise.allSettled([fetchAll(), fetchAccounts(), fetchSubCounts()]);
}

function requestResetCascadeBreaker() {
  resetBreakerConfirmOpen.value = true;
}

async function confirmResetCascadeBreaker() {
  resettingCascadeBreaker.value = true;
  try {
    const client = createPanHubClient(props.api, props.pluginId);
    const data = await client.resetCascadeBreaker();
    if (data && typeof data === "object") {
      cascadeStatusOverride.value = data;
    }
    resetBreakerConfirmOpen.value = false;
    success("已解除级联删除批量熔断暂停");
    await fetchAll();
    cascadeStatusOverride.value = null;
    if (cascadeAuditDialog.open) {
      fetchCascadeAuditLogs();
    }
  } catch (err) {
    showError(extractErrorMessage(err, "解除熔断失败"));
  } finally {
    resettingCascadeBreaker.value = false;
  }
}

function toDetailList(val) {
  if (Array.isArray(val)) return val.map((item) => String(item || "").trim()).filter(Boolean);
  if (typeof val === "string" && val.trim()) {
    try {
      const parsed = JSON.parse(val);
      if (Array.isArray(parsed)) return parsed.map((item) => String(item || "").trim()).filter(Boolean);
    } catch {
      return [val.trim()];
    }
  }
  return [];
}

function countDetailItems(val) {
  if (Array.isArray(val)) return val.length;
  if (typeof val === "number" && !Number.isNaN(val)) return val;
  return toDetailList(val).length;
}

function toggleAuditExpand(key) {
  const k = String(key);
  cascadeAuditDialog.expandedKeys[k] = !cascadeAuditDialog.expandedKeys[k];
}

function isAuditExpanded(key) {
  return Boolean(cascadeAuditDialog.expandedKeys[String(key)]);
}

async function fetchCascadeAuditLogs() {
  cascadeAuditDialog.loading = true;
  cascadeLogsError.value = "";
  try {
    const client = createPanHubClient(props.api, props.pluginId);
    const data = await client.getCascadeDeleteLogs({
      status: cascadeAuditDialog.status || undefined,
      trigger_source: cascadeAuditDialog.triggerSource || undefined,
      page: cascadeAuditDialog.page,
      page_size: cascadeAuditDialog.pageSize,
    });
    cascadeAuditDialog.items = Array.isArray(data?.items) ? data.items : [];
    cascadeAuditDialog.total = Number(data?.total ?? cascadeAuditDialog.items.length);
    cascadeAuditDialog.page = Number(data?.page ?? cascadeAuditDialog.page);
    cascadeAuditDialog.expandedKeys = {};
  } catch (err) {
    const msg = extractErrorMessage(err, "加载级联删除审计记录失败");
    cascadeLogsError.value = msg;
    showError(msg);
  } finally {
    cascadeAuditDialog.loading = false;
  }
}

function openCascadeAuditDialog() {
  cascadeAuditDialog.open = true;
  cascadeAuditDialog.page = 1;
  fetchCascadeAuditLogs();
}

function onAuditFilterChange() {
  cascadeAuditDialog.page = 1;
  fetchCascadeAuditLogs();
}

function changeAuditPage(nextPage) {
  const clamped = Math.min(cascadeAuditTotalPages.value, Math.max(1, nextPage));
  if (clamped === cascadeAuditDialog.page) return;
  cascadeAuditDialog.page = clamped;
  fetchCascadeAuditLogs();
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
    const client = createPanHubClient(props.api, props.pluginId);
    await client.post("subscriptions/run", { force: false });
    success("已触发一轮追更检查");
    await fetchSubCounts();
  } catch (err) {
    showError(extractErrorMessage(err, "触发追更失败"));
  } finally {
    runningSubs.value = false;
  }
}

onMounted(() => {
  emit("layout", { maxWidth: "1080px" });
  refreshAll();
});

onUnmounted(() => {
  stopSyncPolling();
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

.cursor-pointer {
  cursor: pointer;
}

.ph-error-pre {
  padding: 10px 12px;
  border-radius: 8px;
  background-color: rgba(var(--v-theme-error), 0.08);
  border: 1px solid rgba(var(--v-theme-error), 0.24);
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12.5px;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 220px;
  overflow-y: auto;
}

.ph-audit-list {
  display: flex;
  flex-direction: column;
}

.ph-audit-item__row {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  padding: 10px 16px;
  cursor: pointer;
  transition: background-color 0.14s ease;
}

.ph-audit-item__row:hover {
  background-color: rgba(var(--v-theme-on-surface), 0.03);
}

.ph-audit-path {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12.5px;
  font-weight: 500;
  line-height: 1.45;
  word-break: break-all;
  color: rgb(var(--v-theme-on-surface));
}

.ph-audit-detail {
  padding: 10px 16px 12px;
  background-color: rgba(var(--v-theme-on-surface), 0.025);
  border-top: 1px dashed rgba(var(--v-border-color), calc(var(--v-border-opacity) * 0.8));
}

.ph-audit-detail__label {
  font-size: 12px;
  font-weight: 600;
  color: rgba(var(--v-theme-on-surface), 0.68);
  margin-bottom: 4px;
}

.ph-audit-detail__list {
  margin: 0;
  padding-left: 16px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12px;
  line-height: 1.5;
  word-break: break-all;
}

.ph-mono-code {
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12px;
  word-break: break-all;
}
</style>
