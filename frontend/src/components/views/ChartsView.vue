<template>
  <div class="panhub-charts panhub-ui">
    <!-- 精简工具条 -->
    <div class="ph-card pa-3 mb-4">
      <div class="d-flex flex-wrap align-center justify-space-between ga-3">
        <div class="d-flex align-center ga-1">
          <button
            v-for="opt in sourceFilterOptions"
            :key="opt.value"
            type="button"
            class="ph-chip"
            :class="{ 'ph-chip--active': sourceFilter === opt.value }"
            @click="sourceFilter = opt.value"
          >
            {{ opt.label }}
          </button>
        </div>

        <div class="d-flex flex-wrap align-center ga-2">
          <v-btn
            size="small"
            variant="outlined"
            prepend-icon="mdi-text-box-outline"
            @click="openLogsDialog"
          >
            同步日志
          </v-btn>
          <v-btn
            size="small"
            variant="tonal"
            color="success"
            prepend-icon="mdi-sync"
            :loading="syncingAll"
            @click="handleSyncAll"
          >
            全部同步
          </v-btn>
          <v-btn
            size="small"
            variant="flat"
            color="primary"
            prepend-icon="mdi-plus"
            @click="openEditor(null)"
          >
            新建榜单
          </v-btn>
        </div>
      </div>
    </div>

    <!-- TMDB 未配置轻量提示 -->
    <v-alert
      v-if="catalogLoaded && !catalog.tmdb_configured"
      type="info"
      variant="tonal"
      density="compact"
      class="mb-4 text-caption"
    >
      TMDB 凭据未配置，豆瓣榜单可正常使用；如需同步 TMDB 自动榜单，请在 MoviePilot 系统设置中配置 TMDB API Key（PanHub 自动复用）。
    </v-alert>

    <!-- 列表状态 -->
    <div v-if="loading" class="py-12 text-center">
      <v-progress-circular indeterminate color="primary" size="38" />
      <div class="text-caption text-medium-emphasis mt-2">正在加载自动榜单...</div>
    </div>

    <div v-else-if="!filteredCharts.length" class="ph-card pa-10 text-center">
      <v-avatar color="primary" variant="tonal" size="52" class="mb-3">
        <v-icon icon="mdi-trophy-outline" size="26" />
      </v-avatar>
      <div class="text-subtitle-1 font-weight-bold mb-1">暂无自动榜单订阅</div>
      <div class="text-caption text-medium-emphasis mb-4">
        可在「网盘榜单」大厅筛选后一键「存为自动榜单」，或在此手动新建规则。
      </div>
      <v-btn color="primary" variant="flat" size="small" prepend-icon="mdi-plus" @click="openEditor(null)">
        新建自动榜单
      </v-btn>
    </div>

    <!-- 榜单规则卡片网格 -->
    <v-row v-else dense>
      <v-col v-for="chart in filteredCharts" :key="chart.id" cols="12" md="6">
        <div class="ph-card h-100 d-flex flex-column">
          <div class="pa-3 flex-grow-1">
            <div class="d-flex align-start justify-space-between ga-2 mb-2">
              <div class="d-flex align-center ga-3 ph-min-w-0">
                <v-avatar
                  :color="chart.source === 'douban' ? 'green-darken-1' : 'blue-darken-1'"
                  variant="tonal"
                  size="38"
                  class="flex-shrink-0"
                >
                  <v-icon :icon="chart.source === 'douban' ? 'mdi-leaf' : 'mdi-movie-star-outline'" size="20" />
                </v-avatar>
                <div class="ph-min-w-0">
                  <div class="text-subtitle-2 font-weight-bold text-truncate" :title="chart.name">
                    {{ chart.name || chartDisplayName(chart.source, chart.chart_key || chart.chart_id) }}
                  </div>
                  <div class="d-flex flex-wrap align-center ga-1 mt-1">
                    <v-chip
                      size="x-small"
                      :color="chart.source === 'douban' ? 'green-darken-1' : 'blue-darken-1'"
                      variant="flat"
                    >
                      {{ chart.source === "douban" ? "豆瓣" : "TMDB" }}
                    </v-chip>
                    <v-chip size="x-small" variant="outlined">
                      {{ mediaTypeLabel(chart.media_type) }}
                    </v-chip>
                    <v-chip
                      v-if="isDiscoverCustom(chart)"
                      size="x-small"
                      color="primary"
                      variant="tonal"
                    >
                      自定义筛选
                    </v-chip>
                  </div>
                </div>
              </div>

              <v-switch
                :model-value="chart.enabled !== false"
                color="primary"
                density="compact"
                hide-details
                inset
                :loading="togglingId === chart.id"
                @update:model-value="(val) => handleToggleEnable(chart, val)"
              />
            </div>

            <!-- 筛选条件标签 -->
            <div class="d-flex flex-wrap ga-1 mb-2">
              <v-chip
                v-if="chart.filters?.genre && chart.filters.genre !== 'all'"
                size="x-small"
                variant="tonal"
              >
                {{ chart.filters.genre }}
              </v-chip>
              <v-chip
                v-if="chart.filters?.region && chart.filters.region !== 'all'"
                size="x-small"
                variant="tonal"
              >
                地区: {{ chart.filters.region }}
              </v-chip>
              <v-chip
                v-if="hasYearFilter(chart.filters)"
                size="x-small"
                color="primary"
                variant="tonal"
              >
                {{ formatYearSummary(chart.filters) }}
              </v-chip>
              <v-chip
                v-if="Number(chart.filters?.min_rating ?? chart.filters?.min_vote ?? 0) > 0"
                size="x-small"
                color="amber-darken-2"
                variant="tonal"
              >
                ★ {{ Number(chart.filters?.min_rating ?? chart.filters?.min_vote).toFixed(1) }}+
              </v-chip>
              <v-chip v-if="chart.auto_subscribe" size="x-small" color="success" variant="tonal">
                自动建订阅
              </v-chip>
              <v-chip v-if="chart.auto_transfer" size="x-small" color="info" variant="tonal">
                自动转存
              </v-chip>
            </div>

            <div class="text-caption text-medium-emphasis d-flex flex-wrap align-center ga-2">
              <span>最近同步：{{ formatTimestamp(chart.last_sync_at) }}</span>
              <v-chip
                v-if="chart.last_sync_status"
                size="x-small"
                :color="syncStatusColor(chart.last_sync_status)"
                variant="tonal"
              >
                {{ syncStatusLabel(chart.last_sync_status) }}
              </v-chip>
            </div>
            <div
              v-if="chart.last_error"
              class="text-caption text-error mt-1 cursor-pointer"
              :class="{ 'text-truncate': !expandedErrors[chart.id] }"
              :title="expandedErrors[chart.id] ? '点击收起' : '点击展开完整报错'"
              @click="expandedErrors[chart.id] = !expandedErrors[chart.id]"
            >
              {{ chart.last_error }}
            </div>
          </div>

          <v-divider />

          <div class="px-3 py-2 d-flex flex-wrap align-center ga-1">
            <v-btn
              size="x-small"
              variant="tonal"
              color="primary"
              prepend-icon="mdi-sync"
              :loading="runningId === chart.id"
              @click="handleRunOne(chart)"
            >
              立即同步
            </v-btn>
            <v-btn
              size="x-small"
              variant="text"
              prepend-icon="mdi-eye-outline"
              @click="openPreviewFromRule(chart)"
            >
              预览
            </v-btn>
            <div class="d-flex ga-1 ml-auto">
              <v-btn class="ph-icon-action" icon="mdi-pencil-outline" variant="text"
                title="编辑规则" aria-label="编辑规则" @click="openEditor(chart)" />
              <v-btn class="ph-icon-action" icon="mdi-delete-outline" variant="text" color="error"
                title="删除规则" aria-label="删除规则" :loading="deletingId === chart.id"
                @click="requestDelete(chart)" />
            </div>
          </div>
        </div>
      </v-col>
    </v-row>

    <!-- ==================== 弹窗：同步日志 ==================== -->
    <v-dialog v-model="logsDialogOpen" max-width="880" scrollable>
      <v-card rounded="lg" class="panhub-ui">
        <v-card-title class="d-flex align-center justify-space-between px-4 py-2">
          <span class="text-subtitle-1 font-weight-bold">自动榜单同步日志</span>
          <div class="d-flex align-center ga-1">
            <v-btn class="ph-icon-action" icon="mdi-refresh" variant="text" title="刷新同步日志"
              aria-label="刷新同步日志" :loading="logsLoading" @click="fetchLogs(logsPage)" />
            <v-btn class="ph-icon-action" icon="mdi-close" variant="text" title="关闭同步日志"
              aria-label="关闭同步日志" @click="logsDialogOpen = false" />
          </div>
        </v-card-title>
        <v-divider />
        <v-card-text class="pa-0" style="min-height: 260px; max-height: 60vh;">
          <v-progress-linear v-if="logsLoading" indeterminate color="primary" />
          <div v-if="!logs.length && !logsLoading" class="pa-10 text-center text-caption text-medium-emphasis">
            暂无同步日志
          </div>
          <v-list v-else lines="two" class="py-0">
            <template v-for="(log, idx) in logs" :key="log.id">
              <v-list-item class="px-4 py-2">
                <template #prepend>
                  <v-avatar :color="syncStatusColor(log.status)" variant="tonal" size="32">
                    <v-icon icon="mdi-chart-timeline-variant" size="18" />
                  </v-avatar>
                </template>
                <v-list-item-title class="text-body-2 font-weight-bold d-flex flex-wrap align-center ga-2">
                  <span>{{ log.source === "douban" ? "豆瓣" : "TMDB" }} · {{ log.chart_key || log.chart_id }}</span>
                  <v-chip size="x-small" :color="syncStatusColor(log.status)" variant="tonal">
                    {{ syncStatusLabel(log.status) }}
                  </v-chip>
                  <span v-if="log.duration_ms != null" class="text-caption text-medium-emphasis">
                    {{ log.duration_ms }}ms
                  </span>
                </v-list-item-title>
                <v-list-item-subtitle class="text-caption mt-1">
                  <span>抓取 {{ log.items_total ?? 0 }}</span>
                  <span class="ml-3">新增 {{ log.items_new ?? 0 }}</span>
                  <span class="ml-3">新建订阅 <strong>{{ log.subscriptions_created ?? 0 }}</strong></span>
                  <span class="ml-3">{{ formatTimestamp(log.started_at || log.created_at) }}</span>
                  <div v-if="log.error_message" class="text-error mt-1">{{ log.error_message }}</div>
                </v-list-item-subtitle>
              </v-list-item>
              <v-divider v-if="idx < logs.length - 1" />
            </template>
          </v-list>
        </v-card-text>
        <v-divider />
        <v-card-actions class="px-4 py-2">
          <v-pagination
            v-if="logsTotalPages > 1"
            v-model="logsPage"
            :length="logsTotalPages"
            :total-visible="5"
            density="compact"
            @update:model-value="fetchLogs"
          />
          <v-spacer />
          <v-btn variant="text" size="small" @click="logsDialogOpen = false">关闭</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- ==================== 弹窗：新建 / 编辑榜单规则 ==================== -->
    <v-dialog v-model="editorDialog.open" max-width="760" scrollable>
      <v-card rounded="lg" class="panhub-ui">
        <v-card-title class="text-subtitle-1 font-weight-bold d-flex align-center justify-space-between px-4 py-2">
          <span>{{ editorDialog.isEdit ? "编辑自动榜单" : "新建自动榜单" }}</span>
          <v-btn class="ph-icon-action" icon="mdi-close" variant="text" title="关闭规则编辑器"
            aria-label="关闭规则编辑器" @click="editorDialog.open = false" />
        </v-card-title>
        <v-divider />
        <v-card-text class="pa-4">
          <v-row dense>
            <v-col cols="12" sm="4">
              <v-select
                v-model="editorDialog.form.source"
                :items="chartSourceOptions"
                label="榜单来源"
                density="compact"
                variant="outlined"
                hide-details="auto"
                @update:model-value="onSourceChange"
              />
            </v-col>
            <v-col cols="12" sm="8">
              <v-select
                v-model="editorDialog.form.chart_key"
                :items="availableChartKeyOptions"
                label="选择榜单类型"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>

            <v-col
              v-if="editorDialog.form.source === 'douban' && editorDialog.form.chart_key === 'custom'"
              cols="12"
            >
              <v-text-field
                v-model="editorDialog.form.filters.custom_input"
                label="自定义豆瓣榜单 URL 或 Tag"
                placeholder="例如：豆瓣高分 / 热门 或 https://movie.douban.com/..."
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>

            <v-col cols="12" sm="5">
              <v-text-field
                v-model="editorDialog.form.name"
                label="规则名称（留空自动生成）"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="6" sm="4">
              <v-select
                v-model="editorDialog.form.media_type"
                :items="CHART_MEDIA_TYPE_OPTIONS"
                label="媒体类型"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="6" sm="3">
              <v-text-field
                v-model.number="editorDialog.form.limit_count"
                label="单次上限"
                type="number"
                min="1"
                max="100"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>

            <!-- 核心筛选区块 -->
            <v-col cols="12" class="my-1">
              <div class="ph-section-card">
                <div class="ph-section-title">
                  <div class="d-flex align-center ga-1">
                    <v-icon icon="mdi-filter-check-outline" size="16" color="primary" />
                    <span>筛选条件</span>
                  </div>
                </div>
                <v-row dense align="center">
                  <!-- discover_custom 专属多维筛选编辑区 -->
                  <template v-if="editorDialog.form.chart_key === 'discover_custom'">
                    <v-col cols="6" sm="3">
                      <v-select
                        v-model="editorDialog.form.filters.genre"
                        :items="discoverGenreOptions"
                        label="类型"
                        density="compact"
                        variant="outlined"
                        hide-details="auto"
                      />
                    </v-col>
                    <v-col cols="6" sm="3">
                      <v-select
                        v-model="editorDialog.form.filters.region"
                        :items="discoverRegionOptions"
                        label="地区"
                        density="compact"
                        variant="outlined"
                        hide-details="auto"
                      />
                    </v-col>
                    <v-col cols="6" sm="3">
                      <v-select
                        v-model="editorDialog.form.filters.year"
                        :items="discoverYearOptions"
                        label="年代预设"
                        density="compact"
                        variant="outlined"
                        hide-details="auto"
                      />
                    </v-col>
                    <v-col cols="6" sm="3">
                      <v-select
                        v-model="editorDialog.form.filters.sort"
                        :items="discoverSortOptions"
                        label="排序方式"
                        density="compact"
                        variant="outlined"
                        hide-details="auto"
                      />
                    </v-col>
                  </template>

                  <v-col cols="6" sm="4">
                    <v-text-field
                      v-model.number="editorDialog.form.filters.year_min"
                      label="起始年份"
                      placeholder="如 2020"
                      type="number"
                      min="1900"
                      max="2100"
                      density="compact"
                      variant="outlined"
                      clearable
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="6" sm="4">
                    <v-text-field
                      v-model.number="editorDialog.form.filters.year_max"
                      label="结束年份"
                      placeholder="如 2026"
                      type="number"
                      min="1900"
                      max="2100"
                      density="compact"
                      variant="outlined"
                      clearable
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-text-field
                      v-model.number="editorDialog.form.filters.min_rating"
                      label="最低评分 (0~10)"
                      type="number"
                      min="0"
                      max="10"
                      step="0.1"
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-combobox
                      v-model="editorDialog.form.filters.include_keywords"
                      label="必须包含关键词"
                      multiple
                      chips
                      closable-chips
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-combobox
                      v-model="editorDialog.form.filters.exclude_keywords"
                      label="排除关键词"
                      multiple
                      chips
                      closable-chips
                      density="compact"
                      variant="outlined"
                      hide-details="auto"
                    />
                  </v-col>
                </v-row>
              </div>
            </v-col>

            <v-col cols="12" sm="5">
              <v-select
                v-model="editorDialog.form.account_id"
                :items="accountItems"
                label="目标账号（留空用默认）"
                density="compact"
                variant="outlined"
                clearable
                hide-details="auto"
                @update:model-value="editorTargetCid = '0'"
              />
            </v-col>
            <v-col cols="12" sm="7">
              <div class="d-flex align-center ga-2">
                <v-text-field
                  v-model="editorDialog.form.target_path"
                  label="目标目录（留空用默认）"
                  placeholder="/影视/电影"
                  prepend-inner-icon="mdi-folder-outline"
                  density="compact"
                  variant="outlined"
                  hide-details="auto"
                  class="flex-grow-1"
                  @update:model-value="editorTargetCid = '0'"
                />
                <v-btn
                  size="small"
                  variant="tonal"
                  color="primary"
                  prepend-icon="mdi-folder-open-outline"
                  class="flex-shrink-0"
                  :disabled="!accounts.length"
                  :title="accounts.length ? '浏览网盘目录' : '请先在插件配置中绑定网盘账号'"
                  @click="dirPickerOpen = true"
                >
                  浏览目录
                </v-btn>
              </div>
            </v-col>

            <v-col cols="12" class="pt-1">
              <div class="ph-section-card pa-1">
                <div class="ph-switch-row">
                  <div class="ph-switch-row__text">
                    <div class="ph-switch-row__title">自动建订阅</div>
                  </div>
                  <div class="ph-switch-row__control">
                    <v-switch
                      v-model="editorDialog.form.auto_subscribe"
                      color="primary"
                      density="compact"
                      hide-details
                      inset
                    />
                  </div>
                </div>
                <div class="ph-switch-row">
                  <div class="ph-switch-row__text">
                    <div class="ph-switch-row__title">自动转存</div>
                  </div>
                  <div class="ph-switch-row__control">
                    <v-switch
                      v-model="editorDialog.form.auto_transfer"
                      color="primary"
                      density="compact"
                      hide-details
                      inset
                    />
                  </div>
                </div>
                <div class="ph-switch-row">
                  <div class="ph-switch-row__text">
                    <div class="ph-switch-row__title">启用规则</div>
                  </div>
                  <div class="ph-switch-row__control">
                    <v-switch
                      v-model="editorDialog.form.enabled"
                      color="success"
                      density="compact"
                      hide-details
                      inset
                    />
                  </div>
                </div>
              </div>
            </v-col>
          </v-row>
        </v-card-text>
        <v-divider />
        <v-card-actions class="px-4 py-2">
          <v-btn
            variant="tonal"
            color="info"
            size="small"
            prepend-icon="mdi-eye-outline"
            @click="openPreviewFromDraft"
          >
            试跑预览
          </v-btn>
          <v-spacer />
          <v-btn variant="text" size="small" @click="editorDialog.open = false">取消</v-btn>
          <v-btn
            color="primary"
            variant="flat"
            size="small"
            :loading="editorDialog.saving"
            @click="saveEditor"
          >
            保存规则
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- ==================== 弹窗：榜单预览 ==================== -->
    <v-dialog v-model="previewDialog.open" max-width="920" scrollable>
      <v-card rounded="lg" class="panhub-ui">
        <v-card-title class="text-subtitle-1 font-weight-bold d-flex align-center justify-space-between px-4 py-2">
          <span>榜单预览 · {{ previewDialog.title }}</span>
          <v-chip size="x-small" color="primary" variant="tonal">
            命中 {{ previewDialog.items.length }} 条
          </v-chip>
        </v-card-title>
        <v-divider />
        <v-card-text class="pa-4" style="min-height: 240px; max-height: 60vh;">
          <div v-if="previewDialog.loading" class="py-10 text-center">
            <v-progress-circular indeterminate color="primary" />
            <div class="text-caption text-medium-emphasis mt-2">正在实时拉取预览...</div>
          </div>
          <v-alert v-else-if="previewDialog.error" type="error" variant="tonal" density="compact">
            {{ previewDialog.error }}
          </v-alert>
          <div v-else-if="!previewDialog.items.length" class="py-8 text-center text-caption text-medium-emphasis">
            当前筛选条件下暂无命中条目
          </div>
          <v-row v-else dense>
            <v-col
              v-for="(item, idx) in previewDialog.items"
              :key="item.tmdb_id || item.douban_id || `${item.title}-${idx}`"
              cols="12"
              sm="6"
              md="4"
            >
              <div class="ph-card pa-2 d-flex ga-3 h-100">
                <div class="ph-preview-poster flex-shrink-0">
                  <img
                    v-if="(item.poster || item.poster_proxy_url || item.poster_url) && !previewBrokenMap[previewItemKey(item, idx)]"
                    :src="buildPosterProxyUrl(item, pluginId)"
                    :alt="item.title"
                    loading="lazy"
                    class="ph-preview-poster-img"
                    @error="previewBrokenMap[previewItemKey(item, idx)] = true"
                  />
                  <v-icon v-else icon="mdi-movie-outline" color="medium-emphasis" size="24" />
                </div>
                <div class="ph-min-w-0 flex-grow-1">
                  <div class="text-body-2 font-weight-bold ph-line-clamp-2">
                    {{ item.title }}
                  </div>
                  <div class="d-flex flex-wrap ga-1 mt-1">
                    <v-chip v-if="item.year" size="x-small" variant="tonal">{{ item.year }}</v-chip>
                    <v-chip v-if="item.rating > 0" size="x-small" color="amber-darken-2" variant="tonal">
                      ★ {{ Number(item.rating).toFixed(1) }}
                    </v-chip>
                  </div>
                </div>
              </div>
            </v-col>
          </v-row>
        </v-card-text>
        <v-divider />
        <v-card-actions class="px-4 py-2">
          <v-spacer />
          <v-btn variant="text" size="small" @click="previewDialog.open = false">关闭</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <DirectoryPickerDialog
      v-model="dirPickerOpen"
      :api="api"
      :plugin-id="pluginId"
      mode="cloud"
      :account-id="editorDialog.form.account_id || defaultAccountId || ''"
      :account-name="selectedEditorAccount?.name || ''"
      :provider="selectedEditorAccount?.provider || 'p115'"
      :initial-path="editorDialog.form.target_path || '/'"
      :initial-cid="editorTargetCid || '0'"
      title="选择自动榜单目标网盘目录"
      @select="onEditorDirSelected"
    />

    <ConfirmDialog
      v-model="confirmDelete.open"
      title="确认删除自动榜单"
      :message="`确定要删除自动榜单「${confirmDelete.chart?.name || chartDisplayName(confirmDelete.chart?.source, confirmDelete.chart?.chart_key || confirmDelete.chart?.chart_id)}」吗？`"
      warning-text="删除后将不再按该规则定时拉取榜单，已有追更订阅不受影响。"
      confirm-text="确认删除"
      color="error"
      icon="mdi-delete-alert-outline"
      :loading="Boolean(deletingId)"
      @confirm="confirmDeleteChart"
    />

    <v-snackbar v-model="snackbar.show" :color="snackbar.color" :timeout="snackbar.timeout" location="top">
      {{ snackbar.text }}
    </v-snackbar>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from "vue";
import {
  buildPosterProxyUrl,
  createPanHubClient,
  extractErrorMessage,
} from "../../api/http.js";
import { CHART_MEDIA_TYPE_OPTIONS, formatTimestamp } from "../../config/fields.js";
import { useSnackbar } from "../../composables/useSnackbar.js";
import DirectoryPickerDialog from "../dialogs/DirectoryPickerDialog.vue";
import ConfirmDialog from "../dialogs/ConfirmDialog.vue";

const props = defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: "PanHub" },
});

const { snackbar, success, warning, error: showError } = useSnackbar();

const sourceFilter = ref("all");
const loading = ref(false);
const syncingAll = ref(false);
const runningId = ref("");
const togglingId = ref("");
const deletingId = ref("");
const catalogLoaded = ref(false);

const sourceFilterOptions = [
  { value: "all", label: "全部来源" },
  { value: "douban", label: "豆瓣" },
  { value: "tmdb", label: "TMDB" },
];

const charts = ref([]);
const accounts = ref([]);
const defaultAccountId = ref("");
const dirPickerOpen = ref(false);
const editorTargetCid = ref("0");
const expandedErrors = reactive({});
const previewBrokenMap = reactive({});
const confirmDelete = reactive({
  open: false,
  chart: null,
});

const discoverRegionOptions = [
  { title: "全部地区", value: "all" },
  { title: "中国大陆", value: "CN" },
  { title: "中国香港", value: "HK" },
  { title: "中国台湾", value: "TW" },
  { title: "美国", value: "US" },
  { title: "日本", value: "JP" },
  { title: "韩国", value: "KR" },
  { title: "英国", value: "GB" },
  { title: "法国", value: "FR" },
  { title: "德国", value: "DE" },
  { title: "欧美", value: "EU" },
  { title: "其他", value: "OTHER" },
];

const discoverYearOptions = [
  { title: "全部年代", value: "all" },
  { title: "2026", value: "2026" },
  { title: "2025", value: "2025" },
  { title: "2024", value: "2024" },
  { title: "2023", value: "2023" },
  { title: "2022", value: "2022" },
  { title: "2021", value: "2021" },
  { title: "2020", value: "2020" },
  { title: "2010年代", value: "2010s" },
  { title: "2000年代", value: "2000s" },
  { title: "90年代", value: "1990s" },
  { title: "更早", value: "earlier" },
];

const discoverSortOptions = [
  { title: "近期热门", value: "hot" },
  { title: "高分优先", value: "rating" },
  { title: "最新上映", value: "latest" },
];

const discoverGenreOptions = [
  { title: "全部类型", value: "all" },
  { title: "剧情", value: "剧情" },
  { title: "喜剧", value: "喜剧" },
  { title: "动作", value: "动作" },
  { title: "科幻", value: "科幻" },
  { title: "悬疑", value: "悬疑" },
  { title: "惊悚", value: "惊悚" },
  { title: "犯罪", value: "犯罪" },
  { title: "爱情", value: "爱情" },
  { title: "动画", value: "动画" },
  { title: "纪录片", value: "纪录片" },
  { title: "奇幻", value: "奇幻" },
  { title: "冒险", value: "冒险" },
  { title: "战争", value: "战争" },
  { title: "家庭", value: "家庭" },
  { title: "综艺", value: "综艺" },
  { title: "真人秀", value: "真人秀" },
];
const catalog = reactive({
  douban: [
    { chart_key: "movie-hot", name: "豆瓣热门电影", media_type: "movie" },
    { chart_key: "movie-latest", name: "豆瓣最新电影", media_type: "movie" },
    { chart_key: "movie-top", name: "豆瓣高分电影", media_type: "movie" },
    { chart_key: "movie-top250", name: "豆瓣电影 TOP250", media_type: "movie" },
    { chart_key: "tv-hot", name: "豆瓣热门剧集", media_type: "tv" },
    { chart_key: "tv-top", name: "豆瓣高分剧集", media_type: "tv" },
    { chart_key: "discover_custom", name: "网盘榜单自定义筛选", media_type: "all" },
    { chart_key: "custom", name: "豆瓣自定义榜单 / Tag", media_type: "all" },
  ],
  tmdb: [
    { chart_key: "trending", name: "TMDB 本周热门趋势", media_type: "all" },
    { chart_key: "movie-popular", name: "TMDB 热门电影", media_type: "movie" },
    { chart_key: "movie-top_rated", name: "TMDB 高分电影", media_type: "movie" },
    { chart_key: "tv-popular", name: "TMDB 热门剧集", media_type: "tv" },
    { chart_key: "tv-top_rated", name: "TMDB 高分剧集", media_type: "tv" },
    { chart_key: "discover-movie", name: "TMDB 发现电影", media_type: "movie" },
    { chart_key: "discover-tv", name: "TMDB 发现剧集", media_type: "tv" },
    { chart_key: "discover_custom", name: "网盘榜单自定义筛选", media_type: "all" },
  ],
  tmdb_configured: false,
});

const logsDialogOpen = ref(false);
const logsLoading = ref(false);
const logs = ref([]);
const logsTotal = ref(0);
const logsPage = ref(1);
const logsPageSize = 20;

const chartSourceOptions = [
  { title: "豆瓣 (Douban)", value: "douban" },
  { title: "TMDB", value: "tmdb" },
];

function createEmptyChartForm() {
  return {
    id: "",
    source: "douban",
    chart_key: "movie-hot",
    name: "",
    media_type: "all",
    limit_count: 20,
    auto_subscribe: true,
    auto_transfer: false,
    account_id: "",
    target_path: "",
    enabled: true,
    filters: {
      region: "all",
      year: "all",
      genre: "all",
      sort: "hot",
      year_min: null,
      year_max: null,
      min_rating: 0,
      allow_unrated: false,
      allow_missing_year: false,
      include_keywords: [],
      exclude_keywords: [],
      custom_input: "",
      custom_url: "",
      tag: "",
    },
  };
}

const editorDialog = reactive({
  open: false,
  isEdit: false,
  saving: false,
  form: createEmptyChartForm(),
});

const previewDialog = reactive({
  open: false,
  loading: false,
  error: "",
  title: "",
  items: [],
});

const filteredCharts = computed(() => {
  if (sourceFilter.value === "all") return charts.value;
  return charts.value.filter((c) => c.source === sourceFilter.value);
});

const availableChartKeyOptions = computed(() => {
  const list = editorDialog.form.source === "tmdb" ? catalog.tmdb : catalog.douban;
  const opts = list.map((c) => ({
    title: `${chartCatalogName(c)} (${c.chart_key})`,
    value: c.chart_key,
  }));
  if (!opts.some((o) => o.value === "discover_custom")) {
    opts.push({ title: "网盘榜单自定义筛选 (discover_custom)", value: "discover_custom" });
  }
  return opts;
});

const accountItems = computed(() =>
  accounts.value.map((a) => ({
    title: `${a.name || a.id} (${a.provider || "p115"})`,
    value: a.id,
  })),
);

const selectedEditorAccount = computed(() => {
  const id = editorDialog.form.account_id || defaultAccountId.value;
  return accounts.value.find((a) => a.id === id) || accounts.value[0] || null;
});

function onEditorDirSelected(sel) {
  if (!sel) return;
  editorDialog.form.target_path = sel.path || "/";
  editorTargetCid.value = sel.cid || "0";
}

function previewItemKey(item, idx) {
  return `${item.tmdb_id || item.douban_id || item.title || "item"}-${idx}`;
}

const logsTotalPages = computed(() => Math.max(1, Math.ceil((logsTotal.value || 0) / logsPageSize)));

function getClient() {
  return createPanHubClient(props.api, props.pluginId);
}

function isDiscoverCustom(chart) {
  return chart.chart_key === "discover_custom" || chart.chart_id === "discover_custom";
}

function mediaTypeLabel(type) {
  if (type === "movie") return "电影";
  if (type === "tv") return "剧集";
  return "全部";
}

function chartCatalogName(chart) {
  return chart?.chart_key === "discover_custom" ? "网盘榜单自定义筛选" : chart?.name;
}

function chartDisplayName(source, key) {
  if (key === "discover_custom") return "自定义筛选榜单";
  const list = source === "tmdb" ? catalog.tmdb : catalog.douban;
  return chartCatalogName(list.find((c) => c.chart_key === key)) || key;
}

function hasYearFilter(f = {}) {
  return Boolean(
    (f?.year && f.year !== "all") ||
      f?.year_min ||
      f?.min_year ||
      f?.year_max,
  );
}

function formatYearSummary(f = {}) {
  const min = f?.year_min ?? f?.min_year;
  const max = f?.year_max;
  if (min && max) return `${min}~${max}`;
  if (min) return `${min}+`;
  if (max) return `≤${max}`;
  if (f?.year && f.year !== "all") return String(f.year);
  return "不限年份";
}

function syncStatusColor(status) {
  const map = {
    success: "success",
    partial: "warning",
    failed: "error",
    running: "info",
    skipped: "default",
  };
  return map[status] || "default";
}

function syncStatusLabel(status) {
  const map = {
    success: "成功",
    partial: "部分成功",
    failed: "失败",
    running: "同步中",
    skipped: "已跳过",
  };
  return map[status] || status;
}

function normalizeFiltersPayload(raw) {
  const f = raw || {};
  const payload = {
    allow_unrated: Boolean(f.allow_unrated),
    allow_missing_year: Boolean(f.allow_missing_year),
    include_keywords: Array.isArray(f.include_keywords) ? f.include_keywords : [],
    exclude_keywords: Array.isArray(f.exclude_keywords) ? f.exclude_keywords : [],
  };
  if (f.region && f.region !== "all") payload.region = f.region;
  if (f.year && f.year !== "all") payload.year = f.year;
  if (f.genre && f.genre !== "all") payload.genre = f.genre;
  if (f.sort) payload.sort = f.sort;
  if (f.year_min !== null && f.year_min !== "" && !Number.isNaN(Number(f.year_min))) {
    payload.year_min = Number(f.year_min);
  }
  if (f.year_max !== null && f.year_max !== "" && !Number.isNaN(Number(f.year_max))) {
    payload.year_max = Number(f.year_max);
  }
  if (f.min_rating !== null && f.min_rating !== "" && Number(f.min_rating) > 0) {
    payload.min_rating = Number(f.min_rating);
  }
  const customInput = String(f.custom_input ?? f.custom_url ?? f.tag ?? "").trim();
  if (customInput) {
    if (/^https?:\/\//i.test(customInput)) {
      payload.custom_url = customInput;
      payload.tag = "";
    } else {
      payload.tag = customInput;
      payload.custom_url = "";
    }
  }
  return payload;
}

async function loadInitialData() {
  const client = getClient();
  loading.value = true;
  const [catRes, subRes, optRes] = await Promise.allSettled([
    client.get("charts/catalog"),
    client.get("charts/subscriptions"),
    client.get("transfer/options"),
  ]);

  if (catRes.status === "fulfilled" && catRes.value) {
    if (Array.isArray(catRes.value.douban) && catRes.value.douban.length) {
      catalog.douban = catRes.value.douban;
    }
    if (Array.isArray(catRes.value.tmdb) && catRes.value.tmdb.length) {
      catalog.tmdb = catRes.value.tmdb;
    }
    catalog.tmdb_configured = Boolean(catRes.value.tmdb_configured);
    catalogLoaded.value = true;
  }

  if (subRes.status === "fulfilled" && subRes.value) {
    charts.value = Array.isArray(subRes.value.items) ? subRes.value.items : [];
  } else if (subRes.status === "rejected") {
    showError(extractErrorMessage(subRes.reason, "加载自动榜单失败"));
  }

  if (optRes.status === "fulfilled" && optRes.value) {
    accounts.value = Array.isArray(optRes.value.accounts) ? optRes.value.accounts : [];
    defaultAccountId.value = optRes.value.default_account_id || "";
  }
  loading.value = false;
}

async function fetchCharts() {
  loading.value = true;
  try {
    const data = await getClient().get("charts/subscriptions");
    charts.value = Array.isArray(data.items) ? data.items : [];
  } catch (err) {
    showError(extractErrorMessage(err, "加载自动榜单失败"));
  } finally {
    loading.value = false;
  }
}

function onSourceChange(source) {
  const list = source === "tmdb" ? catalog.tmdb : catalog.douban;
  if (list.length) {
    editorDialog.form.chart_key = list[0].chart_key;
  }
}

function openEditor(chart) {
  if (!chart) {
    editorDialog.isEdit = false;
    editorDialog.form = createEmptyChartForm();
  } else {
    editorDialog.isEdit = true;
    const f = chart.filters || {};
    editorDialog.form = {
      ...createEmptyChartForm(),
      ...chart,
      chart_key: chart.chart_key || chart.chart_id || "movie-hot",
      filters: {
        region: f.region || "all",
        year: f.year || "all",
        genre: f.genre || "all",
        sort: f.sort || "hot",
        year_min: f.year_min ?? f.min_year ?? null,
        year_max: f.year_max ?? null,
        min_rating: Number(f.min_rating ?? f.min_vote ?? 0),
        allow_unrated: Boolean(f.allow_unrated),
        allow_missing_year: Boolean(f.allow_missing_year),
        include_keywords: Array.isArray(f.include_keywords) ? [...f.include_keywords] : [],
        exclude_keywords: Array.isArray(f.exclude_keywords) ? [...f.exclude_keywords] : [],
        custom_input: f.custom_url || f.tag || "",
        custom_url: f.custom_url || "",
        tag: f.tag || "",
      },
    };
  }
  editorTargetCid.value = "0";
  editorDialog.open = true;
}

async function saveEditor() {
  const f = editorDialog.form;
  if (f.source === "douban" && f.chart_key === "custom") {
    const customVal = String(f.filters?.custom_input || "").trim();
    if (!customVal) {
      warning("请填写自定义豆瓣榜单 URL 或 Tag");
      return;
    }
  }
  const ratingNum = Number(f.filters?.min_rating ?? 0);
  if (Number.isNaN(ratingNum) || ratingNum < 0 || ratingNum > 10) {
    warning("最低评分必须在 0 到 10 之间");
    return;
  }
  const yMin = f.filters?.year_min;
  const yMax = f.filters?.year_max;
  if (yMin && yMax && Number(yMin) > Number(yMax)) {
    warning("起始年份不能大于结束年份");
    return;
  }
  editorDialog.saving = true;
  try {
    const payload = {
      source: f.source,
      chart_key: f.chart_key,
      chart_id: f.chart_key,
      name: String(f.name || "").trim() || chartDisplayName(f.source, f.chart_key),
      media_type: f.media_type || "all",
      limit_count: Number(f.limit_count || 20),
      auto_subscribe: Boolean(f.auto_subscribe),
      auto_transfer: Boolean(f.auto_transfer),
      account_id: f.account_id || "",
      target_path: String(f.target_path || "").trim(),
      enabled: Boolean(f.enabled),
      filters: normalizeFiltersPayload(f.filters),
    };

    if (editorDialog.isEdit && f.id) {
      await getClient().post(`charts/subscriptions/${f.id}`, payload);
      success("自动榜单已更新");
    } else {
      await getClient().post("charts/subscriptions", payload);
      success("自动榜单已创建");
    }
    editorDialog.open = false;
    await fetchCharts();
  } catch (err) {
    showError(extractErrorMessage(err, "保存自动榜单失败"));
  } finally {
    editorDialog.saving = false;
  }
}

async function runPreview(params, title) {
  previewDialog.title = title;
  previewDialog.items = [];
  previewDialog.error = "";
  Object.keys(previewBrokenMap).forEach((k) => delete previewBrokenMap[k]);
  previewDialog.loading = true;
  previewDialog.open = true;
  try {
    const data = await getClient().post("charts/preview", params);
    previewDialog.items = Array.isArray(data.items) ? data.items : [];
  } catch (err) {
    previewDialog.error = extractErrorMessage(err, "预览榜单失败");
  } finally {
    previewDialog.loading = false;
  }
}

function openPreviewFromRule(chart) {
  runPreview(
    {
      source: chart.source,
      chart_key: chart.chart_key || chart.chart_id,
      media_type: chart.media_type || "all",
      limit: chart.limit_count || 20,
      filters: chart.filters || {},
    },
    chart.name || chartDisplayName(chart.source, chart.chart_key || chart.chart_id),
  );
}

function openPreviewFromDraft() {
  const f = editorDialog.form;
  runPreview(
    {
      source: f.source,
      chart_key: f.chart_key,
      media_type: f.media_type || "all",
      limit: Number(f.limit_count || 20),
      filters: normalizeFiltersPayload(f.filters),
    },
    f.name || chartDisplayName(f.source, f.chart_key),
  );
}

async function handleToggleEnable(chart, enabled) {
  togglingId.value = chart.id;
  try {
    await getClient().post(`charts/subscriptions/${chart.id}`, { enabled });
    success(enabled ? "已启用自动榜单" : "已停用自动榜单");
    await fetchCharts();
  } catch (err) {
    showError(extractErrorMessage(err, "更新状态失败"));
  } finally {
    togglingId.value = "";
  }
}

async function handleRunOne(chart) {
  runningId.value = chart.id;
  try {
    const res = await getClient().post(`charts/subscriptions/${chart.id}/run`, { force: true });
    const log = res.log || {};
    success(`同步完成：抓取 ${log.items_total ?? 0} 条，新建订阅 ${log.subscriptions_created ?? 0} 条`);
    await fetchCharts();
  } catch (err) {
    showError(extractErrorMessage(err, "同步榜单失败"));
  } finally {
    runningId.value = "";
  }
}

async function handleSyncAll() {
  syncingAll.value = true;
  try {
    const res = await getClient().post("charts/sync", { force: false });
    const s = res.summary || {};
    success(`同步完成：成功 ${s.success ?? 0}/${s.total ?? 0}，新建订阅 ${s.subscriptions_created ?? 0} 条`);
    await fetchCharts();
  } catch (err) {
    showError(extractErrorMessage(err, "同步榜单失败"));
  } finally {
    syncingAll.value = false;
  }
}

function requestDelete(chart) {
  confirmDelete.chart = chart;
  confirmDelete.open = true;
}

async function confirmDeleteChart() {
  const chart = confirmDelete.chart;
  if (!chart) return;
  deletingId.value = chart.id;
  try {
    await getClient().del(`charts/subscriptions/${chart.id}`);
    confirmDelete.open = false;
    confirmDelete.chart = null;
    success("已删除自动榜单");
    await fetchCharts();
  } catch (err) {
    showError(extractErrorMessage(err, "删除自动榜单失败"));
  } finally {
    deletingId.value = "";
  }
}

function openLogsDialog() {
  logsDialogOpen.value = true;
  fetchLogs(1);
}

async function fetchLogs(targetPage = logsPage.value) {
  logsPage.value = typeof targetPage === "number" ? targetPage : 1;
  logsLoading.value = true;
  try {
    const data = await getClient().get("charts/logs", {
      page: logsPage.value,
      page_size: logsPageSize,
    });
    logs.value = Array.isArray(data.items) ? data.items : [];
    logsTotal.value = data.total ?? logs.value.length;
  } catch (err) {
    showError(extractErrorMessage(err, "获取同步日志失败"));
  } finally {
    logsLoading.value = false;
  }
}

onMounted(() => {
  loadInitialData();
});
</script>

<style scoped>
.ph-preview-poster {
  width: 56px;
  height: 82px;
  border-radius: 7px;
  overflow: hidden;
  display: flex;
  align-items: center;
  justify-content: center;
  background-color: rgba(var(--v-theme-on-surface), 0.06);
}

.ph-preview-poster-img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.cursor-pointer {
  cursor: pointer;
}
</style>
