<template>
  <div class="panhub-charts">
    <!-- 顶部子导航与快捷操作 -->
    <div class="d-flex flex-wrap align-center justify-space-between ga-2 mb-4">
      <div class="d-flex flex-wrap align-center ga-2">
        <v-btn-toggle
          v-model="subTab"
          mandatory
          color="primary"
          variant="outlined"
          density="comfortable"
          rounded="lg"
        >
          <v-btn value="rules" prepend-icon="mdi-chart-line">榜单规则</v-btn>
          <v-btn value="logs" prepend-icon="mdi-text-box-check-outline">同步日志</v-btn>
        </v-btn-toggle>

        <v-btn-toggle
          v-if="subTab === 'rules'"
          v-model="sourceFilter"
          mandatory
          density="compact"
          variant="tonal"
          color="primary"
        >
          <v-btn value="all" size="small">全部</v-btn>
          <v-btn value="douban" size="small">豆瓣</v-btn>
          <v-btn value="tmdb" size="small">TMDB</v-btn>
        </v-btn-toggle>
      </div>

      <div class="d-flex flex-wrap align-center ga-2">
        <v-btn
          v-if="subTab === 'rules'"
          size="small"
          variant="tonal"
          color="success"
          prepend-icon="mdi-sync"
          :loading="syncingAll"
          @click="handleSyncAll"
        >
          全部立即拉取
        </v-btn>
        <v-btn
          v-if="subTab === 'rules'"
          size="small"
          variant="flat"
          color="primary"
          prepend-icon="mdi-plus"
          @click="openEditor(null)"
        >
          新建榜单规则
        </v-btn>
        <v-btn
          v-else
          size="small"
          variant="tonal"
          prepend-icon="mdi-refresh"
          :loading="logsLoading"
          @click="fetchLogs(1)"
        >
          刷新日志
        </v-btn>
      </div>
    </div>

    <!-- TMDB 未配置提示 -->
    <v-alert
      v-if="subTab === 'rules' && catalogLoaded && !catalog.tmdb_configured"
      type="info"
      variant="tonal"
      density="compact"
      class="mb-4 text-caption"
    >
      TMDB 凭据尚未配置，豆瓣公开榜单可直接使用；如需启用 TMDB 榜单，请在插件配置「订阅、榜单与通知」中填写 TMDB API Key 或 Bearer Token。
    </v-alert>

    <!-- ==================== 子视图 1：榜单规则列表 ==================== -->
    <div v-if="subTab === 'rules'">
      <div v-if="loading" class="py-10 text-center">
        <v-progress-circular indeterminate color="primary" />
        <div class="text-caption text-medium-emphasis mt-2">正在加载榜单订阅规则...</div>
      </div>

      <v-card
        v-else-if="!filteredCharts.length"
        variant="outlined"
        rounded="lg"
        class="pa-8 text-center"
      >
        <v-avatar color="primary" variant="tonal" size="56" class="mb-3">
          <v-icon icon="mdi-trophy-outline" size="28" />
        </v-avatar>
        <div class="text-subtitle-1 font-weight-bold mb-1">尚未配置榜单订阅规则</div>
        <div class="text-caption text-medium-emphasis mb-4">
          支持豆瓣热门/高分/TOP250/自定义榜单与 TMDB 热门/高分/发现榜单，可按年份区间与最低评分精准过滤并自动转入独立订阅。
        </div>
        <v-btn color="primary" variant="flat" size="small" prepend-icon="mdi-plus" @click="openEditor(null)">
          新建榜单规则
        </v-btn>
      </v-card>

      <v-row v-else dense>
        <v-col v-for="chart in filteredCharts" :key="chart.id" cols="12" md="6">
          <v-card variant="outlined" rounded="lg" class="h-100 d-flex flex-column">
            <v-card-item class="pb-2">
              <template #prepend>
                <v-avatar
                  :color="chart.source === 'douban' ? 'green-darken-1' : 'blue-darken-1'"
                  variant="tonal"
                  size="40"
                >
                  <v-icon :icon="chart.source === 'douban' ? 'mdi-leaf' : 'mdi-movie-star-outline'" size="22" />
                </v-avatar>
              </template>
              <v-card-title class="text-subtitle-2 font-weight-bold d-flex flex-wrap align-center ga-2">
                <span>{{ chart.name || chartDisplayName(chart.source, chart.chart_key) }}</span>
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
              </v-card-title>
              <v-card-subtitle class="text-caption">
                标识：{{ chart.chart_key }} · 上限 {{ chart.limit_count ?? 20 }} 条
              </v-card-subtitle>
              <template #append>
                <v-switch
                  :model-value="chart.enabled !== false"
                  color="primary"
                  density="compact"
                  hide-details
                  :loading="togglingId === chart.id"
                  @update:model-value="(val) => handleToggleEnable(chart, val)"
                />
              </template>
            </v-card-item>

            <v-card-text class="pt-1 pb-2 flex-grow-1">
              <!-- 核心筛选标签（年份区间 & 最低评分突出展示） -->
              <div class="d-flex flex-wrap ga-1 mb-2">
                <v-chip
                  size="x-small"
                  color="primary"
                  variant="tonal"
                  prepend-icon="mdi-calendar-range"
                >
                  年份：{{ formatYearRange(chart.filters) }}
                </v-chip>
                <v-chip
                  size="x-small"
                  color="amber-darken-2"
                  variant="tonal"
                  prepend-icon="mdi-star"
                >
                  评分：{{ formatMinRating(chart.filters) }}
                </v-chip>
                <v-chip
                  v-if="chart.auto_subscribe"
                  size="x-small"
                  color="success"
                  variant="tonal"
                >
                  自动建订阅
                </v-chip>
                <v-chip
                  v-if="chart.auto_transfer"
                  size="x-small"
                  color="info"
                  variant="tonal"
                >
                  自动转存
                </v-chip>
              </div>

              <div class="text-caption text-medium-emphasis">
                最近同步：{{ formatTimestamp(chart.last_sync_at) }}
                <v-chip
                  v-if="chart.last_sync_status"
                  size="x-small"
                  :color="syncStatusColor(chart.last_sync_status)"
                  variant="tonal"
                  class="ml-1"
                >
                  {{ syncStatusLabel(chart.last_sync_status) }}
                </v-chip>
              </div>
              <div v-if="chart.last_error" class="text-caption text-error mt-1">
                错误：{{ chart.last_error }}
              </div>
            </v-card-text>

            <v-divider />

            <v-card-actions class="px-3 py-2 flex-wrap ga-1">
              <v-btn
                size="x-small"
                variant="tonal"
                color="info"
                prepend-icon="mdi-eye-outline"
                @click="openPreviewFromRule(chart)"
              >
                预览命中
              </v-btn>
              <v-btn
                size="x-small"
                variant="tonal"
                color="primary"
                prepend-icon="mdi-download-outline"
                :loading="runningId === chart.id"
                @click="handleRunOne(chart)"
              >
                立即拉取
              </v-btn>
              <v-spacer />
              <v-btn
                size="x-small"
                icon="mdi-pencil-outline"
                variant="text"
                title="编辑规则"
                @click="openEditor(chart)"
              />
              <v-btn
                size="x-small"
                icon="mdi-delete-outline"
                variant="text"
                color="error"
                title="删除规则"
                :loading="deletingId === chart.id"
                @click="handleDelete(chart)"
              />
            </v-card-actions>
          </v-card>
        </v-col>
      </v-row>
    </div>

    <!-- ==================== 子视图 2：同步日志 ==================== -->
    <div v-else>
      <v-card variant="outlined" rounded="lg">
        <v-progress-linear v-if="logsLoading" indeterminate color="primary" />
        <div v-if="!logs.length && !logsLoading" class="pa-8 text-center text-caption text-medium-emphasis">
          暂无榜单同步日志
        </div>
        <v-list v-else lines="two" class="py-0">
          <template v-for="(log, idx) in logs" :key="log.id">
            <v-list-item class="py-2">
              <template #prepend>
                <v-avatar :color="syncStatusColor(log.status)" variant="tonal" size="34">
                  <v-icon icon="mdi-chart-timeline-variant" size="18" />
                </v-avatar>
              </template>
              <v-list-item-title class="text-subtitle-2 font-weight-bold d-flex flex-wrap align-center ga-2">
                <span>{{ log.source === "douban" ? "豆瓣" : "TMDB" }} · {{ log.chart_key }}</span>
                <v-chip size="x-small" :color="syncStatusColor(log.status)" variant="tonal">
                  {{ syncStatusLabel(log.status) }}
                </v-chip>
                <span v-if="log.duration_ms != null" class="text-caption text-medium-emphasis">
                  {{ log.duration_ms }} ms
                </span>
              </v-list-item-title>
              <v-list-item-subtitle class="text-caption mt-1">
                <span>抓取：{{ log.items_total ?? 0 }}</span>
                <span class="ml-3">新增：{{ log.items_new ?? 0 }}</span>
                <span class="ml-3">新建订阅：<strong>{{ log.subscriptions_created ?? 0 }}</strong></span>
                <span class="ml-3">已转存：{{ log.transferred_count ?? 0 }}</span>
                <span class="ml-3">时间：{{ formatTimestamp(log.started_at || log.created_at) }}</span>
                <div v-if="log.error_message" class="text-error mt-1">
                  {{ log.error_message }}
                </div>
              </v-list-item-subtitle>
            </v-list-item>
            <v-divider v-if="idx < logs.length - 1" />
          </template>
        </v-list>
        <div v-if="logsTotalPages > 1" class="d-flex justify-center py-3">
          <v-pagination
            v-model="logsPage"
            :length="logsTotalPages"
            :total-visible="7"
            density="compact"
            @update:model-value="fetchLogs"
          />
        </div>
      </v-card>
    </div>

    <!-- ==================== 弹窗：新建 / 编辑榜单规则 ==================== -->
    <v-dialog v-model="editorDialog.open" max-width="740" scrollable>
      <v-card rounded="lg">
        <v-card-title class="text-subtitle-1 font-weight-bold">
          {{ editorDialog.isEdit ? "编辑榜单订阅规则" : "新建榜单订阅规则" }}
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
                label="选择预设榜单"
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
                label="自定义豆瓣榜单 URL 或豆瓣 Tag（如 豆瓣高分 / 热门）"
                placeholder="例如：豆瓣高分 / 热门 或 https://movie.douban.com/..."
                hint="以 http:// 或 https:// 开头作为自定义榜单 URL；其他非空文本将作为豆瓣 Tag"
                persistent-hint
                density="compact"
                variant="outlined"
              />
            </v-col>

            <v-col cols="12" sm="5">
              <v-text-field
                v-model="editorDialog.form.name"
                label="规则名称（留空自动生成）"
                placeholder="例如：2023+ 高分电影榜"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="6" sm="4">
              <v-select
                v-model="editorDialog.form.media_type"
                :items="CHART_MEDIA_TYPE_OPTIONS"
                label="媒体类型过滤"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="6" sm="3">
              <v-text-field
                v-model.number="editorDialog.form.limit_count"
                label="单次最大导入数"
                type="number"
                min="1"
                max="100"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>

            <!-- 核心筛选区块：年份区间 & 最低评分 -->
            <v-col cols="12" class="my-2">
              <v-card variant="tonal" color="primary" rounded="lg" class="pa-3">
                <div class="text-subtitle-2 font-weight-bold mb-2 d-flex align-center ga-1">
                  <v-icon icon="mdi-filter-check-outline" size="18" />
                  <span>核心筛选条件（闭区间精准过滤）</span>
                </div>

                <v-row dense align="center">
                  <!-- 年份区间 -->
                  <v-col cols="6" sm="4">
                    <v-text-field
                      v-model.number="editorDialog.form.filters.year_min"
                      label="起始年份 (year_min)"
                      placeholder="留空不限，如 2020"
                      type="number"
                      min="1900"
                      max="2100"
                      density="compact"
                      variant="outlined"
                      bg-color="surface"
                      clearable
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="6" sm="4">
                    <v-text-field
                      v-model.number="editorDialog.form.filters.year_max"
                      label="结束年份 (year_max)"
                      placeholder="留空不限，如 2026"
                      type="number"
                      min="1900"
                      max="2100"
                      density="compact"
                      variant="outlined"
                      bg-color="surface"
                      clearable
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="4">
                    <v-checkbox
                      v-model="editorDialog.form.filters.allow_missing_year"
                      label="允许无年份条目"
                      density="compact"
                      hide-details
                      color="primary"
                    />
                  </v-col>

                  <!-- 最低评分 -->
                  <v-col cols="12" sm="5">
                    <div class="d-flex align-center ga-2">
                      <v-slider
                        v-model="editorDialog.form.filters.min_rating"
                        :min="0"
                        :max="10"
                        :step="0.1"
                        color="amber-darken-2"
                        thumb-label
                        hide-details
                        class="flex-grow-1"
                      />
                    </div>
                  </v-col>
                  <v-col cols="6" sm="3">
                    <v-text-field
                      v-model.number="editorDialog.form.filters.min_rating"
                      label="最低评分 (0~10)"
                      type="number"
                      min="0"
                      max="10"
                      step="0.1"
                      density="compact"
                      variant="outlined"
                      bg-color="surface"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="6" sm="4">
                    <v-checkbox
                      v-model="editorDialog.form.filters.allow_unrated"
                      label="允许无评分条目"
                      density="compact"
                      hide-details
                      color="primary"
                    />
                  </v-col>

                  <!-- 关键词包含 / 排除 -->
                  <v-col cols="12" sm="6">
                    <v-combobox
                      v-model="editorDialog.form.filters.include_keywords"
                      label="必须包含关键词（回车添加）"
                      multiple
                      chips
                      closable-chips
                      density="compact"
                      variant="outlined"
                      bg-color="surface"
                      hide-details="auto"
                    />
                  </v-col>
                  <v-col cols="12" sm="6">
                    <v-combobox
                      v-model="editorDialog.form.filters.exclude_keywords"
                      label="排除关键词（回车添加）"
                      multiple
                      chips
                      closable-chips
                      density="compact"
                      variant="outlined"
                      bg-color="surface"
                      hide-details="auto"
                    />
                  </v-col>
                </v-row>
              </v-card>
            </v-col>

            <!-- 自动化与目标目录 -->
            <v-col cols="12" sm="6">
              <v-select
                v-model="editorDialog.form.account_id"
                :items="accountItems"
                label="目标网盘账号（留空用默认）"
                density="compact"
                variant="outlined"
                clearable
                hide-details="auto"
              />
            </v-col>
            <v-col cols="12" sm="6">
              <v-text-field
                v-model="editorDialog.form.target_path"
                label="目标保存目录（留空用默认）"
                placeholder="/影视/电影"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>

            <v-col cols="12" class="d-flex flex-wrap ga-4 pt-1">
              <v-switch
                v-model="editorDialog.form.auto_subscribe"
                label="自动创建独立订阅"
                color="primary"
                density="compact"
                hide-details
              />
              <v-switch
                v-model="editorDialog.form.auto_transfer"
                label="自动转存命中资源"
                color="primary"
                density="compact"
                hide-details
              />
              <v-switch
                v-model="editorDialog.form.enabled"
                label="启用此规则"
                color="success"
                density="compact"
                hide-details
              />
            </v-col>
          </v-row>
        </v-card-text>
        <v-divider />
        <v-card-actions class="px-4 py-3">
          <v-btn
            variant="tonal"
            color="info"
            size="small"
            prepend-icon="mdi-eye-outline"
            @click="openPreviewFromDraft"
          >
            试跑预览命中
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

    <!-- ==================== 弹窗：榜单预览命中 ==================== -->
    <v-dialog v-model="previewDialog.open" max-width="880" scrollable>
      <v-card rounded="lg">
        <v-card-title class="text-subtitle-1 font-weight-bold d-flex align-center justify-space-between">
          <span>榜单试跑预览 · {{ previewDialog.title }}</span>
          <v-chip size="x-small" color="primary" variant="tonal">
            命中 {{ previewDialog.items.length }} 条（不落库）
          </v-chip>
        </v-card-title>
        <v-divider />
        <v-card-text class="pa-4">
          <div v-if="previewDialog.loading" class="py-10 text-center">
            <v-progress-circular indeterminate color="primary" />
            <div class="text-caption text-medium-emphasis mt-2">正在实时抓取并应用筛选条件...</div>
          </div>
          <v-alert v-else-if="previewDialog.error" type="error" variant="tonal" density="compact">
            {{ previewDialog.error }}
          </v-alert>
          <div v-else-if="!previewDialog.items.length" class="py-8 text-center text-caption text-medium-emphasis">
            当前筛选条件下暂无命中条目，请尝试放宽年份区间或降低最低评分。
          </div>
          <v-row v-else dense>
            <v-col
              v-for="(item, idx) in previewDialog.items"
              :key="item.tmdb_id || item.douban_id || `${item.title}-${idx}`"
              cols="12"
              sm="6"
              md="4"
            >
              <v-card variant="outlined" rounded="lg" class="h-100 d-flex flex-column">
                <div class="d-flex pa-2 ga-3">
                  <v-avatar rounded="md" size="72" color="surface-variant" class="flex-shrink-0">
                    <v-img
                      v-if="item.poster"
                      :src="proxyImageUrl(item.poster)"
                      cover
                    >
                      <template #error>
                        <div class="d-flex align-center justify-center fill-height">
                          <v-icon icon="mdi-image-broken-variant" color="medium-emphasis" />
                        </div>
                      </template>
                    </v-img>
                    <v-icon v-else icon="mdi-movie-outline" color="medium-emphasis" size="28" />
                  </v-avatar>
                  <div class="flex-grow-1 min-width-0">
                    <div class="text-subtitle-2 font-weight-bold text-truncate">
                      <span v-if="item.rank" class="text-primary mr-1">#{{ item.rank }}</span>
                      {{ item.title }}
                    </div>
                    <div v-if="item.original_title" class="text-caption text-medium-emphasis text-truncate">
                      {{ item.original_title }}
                    </div>
                    <div class="d-flex flex-wrap ga-1 mt-1">
                      <v-chip v-if="item.year" size="x-small" variant="tonal">{{ item.year }}</v-chip>
                      <v-chip
                        v-if="item.rating > 0"
                        size="x-small"
                        color="amber-darken-2"
                        variant="tonal"
                        prepend-icon="mdi-star"
                      >
                        {{ Number(item.rating).toFixed(1) }}
                      </v-chip>
                      <v-chip size="x-small" variant="outlined">
                        {{ mediaTypeLabel(item.media_type) }}
                      </v-chip>
                    </div>
                  </div>
                </div>
                <v-card-text v-if="item.overview" class="pt-0 pb-2 px-2 text-caption text-medium-emphasis overview-clamp">
                  {{ item.overview }}
                </v-card-text>
              </v-card>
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

    <v-snackbar v-model="snackbar.show" :color="snackbar.color" :timeout="snackbar.timeout" location="top">
      {{ snackbar.text }}
    </v-snackbar>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from "vue";
import { createPanHubClient, extractErrorMessage, proxyImageUrl } from "../../api/http.js";
import { CHART_MEDIA_TYPE_OPTIONS, formatTimestamp } from "../../config/fields.js";
import { useSnackbar } from "../../composables/useSnackbar.js";

const props = defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: "PanHub" },
});

const { snackbar, success, error: showError } = useSnackbar();

const subTab = ref("rules");
const sourceFilter = ref("all");
const loading = ref(false);
const syncingAll = ref(false);
const runningId = ref("");
const togglingId = ref("");
const deletingId = ref("");
const catalogLoaded = ref(false);

const charts = ref([]);
const accounts = ref([]);
const catalog = reactive({
  douban: [
    { chart_key: "movie-hot", name: "豆瓣热门电影", media_type: "movie" },
    { chart_key: "movie-latest", name: "豆瓣最新电影", media_type: "movie" },
    { chart_key: "movie-top", name: "豆瓣高分电影", media_type: "movie" },
    { chart_key: "movie-top250", name: "豆瓣电影 TOP250", media_type: "movie" },
    { chart_key: "tv-hot", name: "豆瓣热门剧集", media_type: "tv" },
    { chart_key: "tv-top", name: "豆瓣高分剧集", media_type: "tv" },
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
  ],
  tmdb_configured: false,
  douban_mode: "search_subjects",
});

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
    auto_transfer: true,
    account_id: "",
    target_path: "",
    enabled: true,
    filters: {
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
  return list.map((c) => ({
    title: `${c.name} (${c.chart_key})`,
    value: c.chart_key,
  }));
});

const accountItems = computed(() =>
  accounts.value.map((a) => ({
    title: `${a.name || a.id} (${a.provider || "p115"})`,
    value: a.id,
  })),
);

const logsTotalPages = computed(() => Math.max(1, Math.ceil((logsTotal.value || 0) / logsPageSize)));

function getClient() {
  return createPanHubClient(props.api, props.pluginId);
}

function mediaTypeLabel(type) {
  if (type === "movie") return "电影";
  if (type === "tv") return "剧集";
  return "全部";
}

function chartDisplayName(source, key) {
  const list = source === "tmdb" ? catalog.tmdb : catalog.douban;
  return list.find((c) => c.chart_key === key)?.name || key;
}

function formatYearRange(filters = {}) {
  const min = filters?.year_min ?? filters?.min_year;
  const max = filters?.year_max;
  if (min && max) return `${min} ~ ${max}`;
  if (min) return `${min} 及以后`;
  if (max) return `${max} 及以前`;
  return "不限年份";
}

function formatMinRating(filters = {}) {
  const r = filters?.min_rating ?? filters?.min_vote;
  if (r && Number(r) > 0) {
    return `≥ ${Number(r).toFixed(1)}${filters?.allow_unrated ? " (含无评分)" : ""}`;
  }
  return "不限评分";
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
    catalog.douban_mode = catRes.value.douban_mode || "search_subjects";
    catalogLoaded.value = true;
  }

  if (subRes.status === "fulfilled" && subRes.value) {
    charts.value = Array.isArray(subRes.value.items) ? subRes.value.items : [];
  } else if (subRes.status === "rejected") {
    showError(extractErrorMessage(subRes.reason, "加载榜单规则失败"));
  }

  if (optRes.status === "fulfilled" && optRes.value) {
    accounts.value = Array.isArray(optRes.value.accounts) ? optRes.value.accounts : [];
  }
  loading.value = false;
}

async function fetchCharts() {
  loading.value = true;
  try {
    const data = await getClient().get("charts/subscriptions");
    charts.value = Array.isArray(data.items) ? data.items : [];
  } catch (err) {
    showError(extractErrorMessage(err, "加载榜单规则失败"));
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
      filters: {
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
  editorDialog.open = true;
}

async function saveEditor() {
  editorDialog.saving = true;
  try {
    const f = editorDialog.form;
    const payload = {
      source: f.source,
      chart_key: f.chart_key,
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
      success("榜单规则已更新");
    } else {
      await getClient().post("charts/subscriptions", payload);
      success("榜单规则已创建");
    }
    editorDialog.open = false;
    await fetchCharts();
  } catch (err) {
    showError(extractErrorMessage(err, "保存榜单规则失败"));
  } finally {
    editorDialog.saving = false;
  }
}

async function runPreview(params, title) {
  previewDialog.title = title;
  previewDialog.items = [];
  previewDialog.error = "";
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
      chart_key: chart.chart_key,
      media_type: chart.media_type || "all",
      limit: chart.limit_count || 20,
      filters: chart.filters || {},
    },
    chart.name || chartDisplayName(chart.source, chart.chart_key),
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
    success(enabled ? "已启用榜单规则" : "已停用榜单规则");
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
    success(
      `拉取完成：抓取 ${log.items_total ?? 0} 条，新建订阅 ${log.subscriptions_created ?? 0} 条`,
    );
    await fetchCharts();
  } catch (err) {
    showError(extractErrorMessage(err, "拉取榜单失败"));
  } finally {
    runningId.value = "";
  }
}

async function handleSyncAll() {
  syncingAll.value = true;
  try {
    const res = await getClient().post("charts/sync", { force: false });
    const s = res.summary || {};
    success(
      `全部榜单同步完成：成功 ${s.success ?? 0}/${s.total ?? 0}，新建订阅 ${s.subscriptions_created ?? 0} 条`,
    );
    await fetchCharts();
  } catch (err) {
    showError(extractErrorMessage(err, "同步榜单失败"));
  } finally {
    syncingAll.value = false;
  }
}

async function handleDelete(chart) {
  deletingId.value = chart.id;
  try {
    await getClient().del(`charts/subscriptions/${chart.id}`);
    success("已删除榜单规则");
    await fetchCharts();
  } catch (err) {
    showError(extractErrorMessage(err, "删除榜单规则失败"));
  } finally {
    deletingId.value = "";
  }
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

watch(subTab, (val) => {
  if (val === "logs") {
    fetchLogs(1);
  }
});

onMounted(() => {
  loadInitialData();
});
</script>

<style scoped>
.min-width-0 {
  min-width: 0;
}
.overview-clamp {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
</style>
