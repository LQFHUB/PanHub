<template>
  <div class="ph-page panhub-ui">
    <!-- 顶部极简工具栏 -->
    <div class="ph-page-header">
      <div class="d-flex flex-wrap align-center ga-3">
        <!-- 数据源切换 -->
        <v-btn-toggle
          v-model="filters.source"
          mandatory
          color="primary"
          variant="outlined"
          density="compact"
          rounded="lg"
          @update:model-value="onSourceChange"
        >
          <v-btn
            v-for="src in meta.sources"
            :key="src.value"
            :value="src.value"
            size="small"
            class="px-3 font-weight-medium"
          >
            {{ src.label }}
          </v-btn>
        </v-btn-toggle>

        <!-- 媒体类型大 Tab（电影 / 剧集严格分开） -->
        <v-btn-toggle
          v-model="filters.media_type"
          mandatory
          color="primary"
          variant="tonal"
          density="compact"
          rounded="lg"
          @update:model-value="onMediaTypeChange"
        >
          <v-btn
            v-for="mt in meta.media_types"
            :key="mt.value"
            :value="mt.value"
            size="small"
            :prepend-icon="mt.value === 'movie' ? 'mdi-filmstrip' : 'mdi-television-classic'"
            class="px-4 font-weight-bold"
          >
            {{ mt.label }}
          </v-btn>
        </v-btn-toggle>
      </div>

      <div class="d-flex align-center ga-2">
        <v-btn
          size="small"
          variant="tonal"
          color="primary"
          prepend-icon="mdi-bookmark-plus-outline"
          :disabled="configured === false"
          @click="openSaveChartDialog"
        >
          存为自动榜单
        </v-btn>
        <v-btn
          size="small"
          variant="outlined"
          icon="mdi-refresh"
          title="刷新榜单"
          :loading="loading && page === 1"
          @click="fetchDiscover(1, false)"
        />
      </div>
    </div>

    <!-- 多维筛选面板 -->
    <div class="ph-filter-panel mb-5">
      <!-- 移动端折叠摘要头 -->
      <div class="d-flex d-sm-none align-center justify-space-between mb-2">
        <div class="d-flex align-center ga-2 text-caption text-medium-emphasis ph-min-w-0">
          <v-icon icon="mdi-filter-variant" size="16" />
          <span class="text-truncate">{{ activeFilterSummary }}</span>
        </div>
        <v-btn
          size="x-small"
          variant="text"
          color="primary"
          :append-icon="mobileFilterExpanded ? 'mdi-chevron-up' : 'mdi-chevron-down'"
          @click="mobileFilterExpanded = !mobileFilterExpanded"
        >
          {{ mobileFilterExpanded ? "收起筛选" : "展开筛选" }}
        </v-btn>
      </div>

      <div :class="{ 'd-none d-sm-block': !mobileFilterExpanded }">
        <!-- 类型 -->
        <div class="ph-filter-row">
          <span class="ph-filter-label">类型</span>
          <div class="ph-filter-chips">
            <button
              v-for="opt in currentGenres"
              :key="opt.value"
              type="button"
              class="ph-chip"
              :class="{ 'ph-chip--active': filters.genre === opt.value }"
              @click="setFilter('genre', opt.value)"
            >
              {{ opt.label }}
            </button>
          </div>
        </div>

        <!-- 地区 -->
        <div class="ph-filter-row">
          <span class="ph-filter-label">地区</span>
          <div class="ph-filter-chips">
            <button
              v-for="opt in meta.regions"
              :key="opt.value"
              type="button"
              class="ph-chip"
              :class="{ 'ph-chip--active': filters.region === opt.value }"
              @click="setFilter('region', opt.value)"
            >
              {{ opt.label }}
            </button>
          </div>
        </div>

        <!-- 年代 -->
        <div class="ph-filter-row">
          <span class="ph-filter-label">年代</span>
          <div class="ph-filter-chips">
            <button
              v-for="opt in meta.years"
              :key="opt.value"
              type="button"
              class="ph-chip"
              :class="{ 'ph-chip--active': filters.year === opt.value }"
              @click="setFilter('year', opt.value)"
            >
              {{ opt.label }}
            </button>
          </div>
        </div>

        <!-- 评分 -->
        <div class="ph-filter-row">
          <span class="ph-filter-label">评分</span>
          <div class="ph-filter-chips">
            <button
              v-for="opt in meta.ratings"
              :key="opt.value"
              type="button"
              class="ph-chip"
              :class="{ 'ph-chip--active': Number(filters.min_rating) === Number(opt.value) }"
              @click="setFilter('min_rating', Number(opt.value))"
            >
              {{ opt.label }}
            </button>
          </div>
        </div>
      </div>

      <!-- 排序与重置底栏 -->
      <div class="ph-filter-footer d-flex flex-wrap align-center justify-space-between ga-2 pt-2 mt-2">
        <div class="d-flex flex-wrap align-center ga-2">
          <span class="ph-filter-label" style="line-height: 26px;">排序</span>
          <div class="d-flex flex-wrap align-center ga-1">
            <button
              v-for="opt in meta.sorts"
              :key="opt.value"
              type="button"
              class="ph-chip"
              :class="{ 'ph-chip--active': filters.sort === opt.value }"
              @click="setFilter('sort', opt.value)"
            >
              {{ opt.label }}
            </button>
          </div>
        </div>

        <div class="d-flex align-center ga-3">
          <span v-if="!loading && configured && items.length" class="text-caption text-medium-emphasis">
            已展示 {{ items.length }}<template v-if="total > items.length"> / {{ total }}</template> 部
          </span>
          <v-btn
            v-if="hasCustomFilters"
            size="x-small"
            variant="text"
            color="primary"
            prepend-icon="mdi-filter-remove-outline"
            @click="resetFilters"
          >
            重置筛选
          </v-btn>
        </div>
      </div>
    </div>

    <!-- TMDB 未配置友好空状态 -->
    <v-card v-if="configured === false" flat class="ph-card pa-8 text-center">
      <v-avatar color="info" variant="tonal" size="56" class="mb-3">
        <v-icon icon="mdi-key-variant" size="28" />
      </v-avatar>
      <div class="text-subtitle-1 font-weight-bold mb-1">尚未配置 TMDB API Key</div>
      <div class="text-body-2 text-medium-emphasis mx-auto mb-4" style="max-width: 520px;">
        {{
          setupHint ||
            "请在 MoviePilot 系统设置中配置 TMDB API Key（PanHub 自动复用）。"
        }}
      </div>
      <v-btn
        color="primary"
        variant="tonal"
        size="small"
        prepend-icon="mdi-swap-horizontal"
        @click="switchToDouban"
      >
        先逛逛豆瓣榜单
      </v-btn>
    </v-card>

    <!-- 首次加载骨架屏 -->
    <div v-else-if="loading && !items.length" class="ph-poster-grid">
      <div v-for="n in 12" :key="n" class="ph-poster-card">
        <div class="ph-poster-ratio ph-skeleton" />
        <div class="pa-3">
          <div class="ph-skeleton rounded mb-2" style="height: 16px; width: 82%;" />
          <div class="ph-skeleton rounded mb-3" style="height: 12px; width: 55%;" />
          <div class="d-flex ga-2">
            <div class="ph-skeleton rounded flex-grow-1" style="height: 28px;" />
            <div class="ph-skeleton rounded flex-grow-1" style="height: 28px;" />
          </div>
        </div>
      </div>
    </div>

    <!-- 错误提示 -->
    <v-card v-else-if="errorMsg && !items.length" flat class="ph-card pa-8 text-center">
      <v-icon icon="mdi-alert-circle-outline" size="42" color="error" class="mb-2" />
      <div class="text-subtitle-1 font-weight-bold mb-1">加载榜单失败</div>
      <div class="text-caption text-medium-emphasis mb-4">{{ errorMsg }}</div>
      <v-btn color="primary" variant="tonal" size="small" prepend-icon="mdi-refresh" @click="fetchDiscover(1, false)">
        重试
      </v-btn>
    </v-card>

    <!-- 空结果 -->
    <v-card v-else-if="!items.length" flat class="ph-card pa-8 text-center">
      <v-icon icon="mdi-movie-search-outline" size="44" color="medium-emphasis" class="mb-2" />
      <div class="text-subtitle-1 font-weight-bold mb-1">当前筛选条件下暂无影视条目</div>
      <div class="text-caption text-medium-emphasis mb-4">
        尝试放宽年代、地区或最低评分条件后再看看。
      </div>
      <v-btn v-if="hasCustomFilters" color="primary" variant="tonal" size="small" @click="resetFilters">
        重置筛选条件
      </v-btn>
    </v-card>

    <!-- 2:3 响应式海报墙 -->
    <template v-else>
      <div class="ph-poster-grid">
        <article
          v-for="item in items"
          :key="cardKey(item)"
          class="ph-poster-card"
        >
          <!-- 2:3 海报区 -->
          <div class="ph-poster-ratio">
            <img
              v-if="posterUrl(item) && !brokenMap[cardKey(item)]"
              :src="posterUrl(item)"
              :alt="item.title"
              loading="lazy"
              decoding="async"
              class="ph-poster-img"
              @error="brokenMap[cardKey(item)] = true"
            />
            <div v-else class="ph-poster-placeholder">
              <v-icon icon="mdi-movie-open-outline" size="30" />
              <span class="text-caption ph-line-clamp-2">{{ item.title }}</span>
            </div>

            <!-- 左上角已订阅徽章 -->
            <span v-if="item.subscribed" class="ph-sub-badge">
              <v-icon icon="mdi-check" size="12" />
              已订阅
            </span>

            <!-- 右上角评分徽章 -->
            <span
              v-if="Number(item.rating) > 0"
              class="ph-rating-badge"
              :class="{ 'ph-rating-badge--high': Number(item.rating) >= 8.0 }"
            >
              ★ {{ Number(item.rating).toFixed(1) }}
            </span>
          </div>

          <!-- 底部信息与双操作 -->
          <div class="pa-3 d-flex flex-column flex-grow-1">
            <div
              class="text-body-2 font-weight-bold ph-line-clamp-2 ph-card-title"
              :title="item.title"
            >
              {{ item.title }}
            </div>

            <div class="text-caption text-medium-emphasis ph-line-clamp-1 mt-1 mb-3">
              {{ formatSubMeta(item) }}
            </div>

            <div class="mt-auto d-flex align-center ga-2">
              <v-btn
                size="x-small"
                color="primary"
                variant="tonal"
                class="flex-grow-1 font-weight-medium"
                prepend-icon="mdi-cloud-search-outline"
                @click="openQuickSearch(item)"
              >
                搜网盘
              </v-btn>
              <v-btn
                size="x-small"
                :color="item.subscribed ? 'success' : 'default'"
                :variant="item.subscribed ? 'tonal' : 'outlined'"
                class="flex-grow-1 font-weight-medium"
                :prepend-icon="item.subscribed ? 'mdi-check' : 'mdi-bookmark-plus-outline'"
                :loading="subscribingKey === cardKey(item)"
                :disabled="item.subscribed"
                @click="handleSubscribe(item)"
              >
                {{ item.subscribed ? "已订阅" : "订阅" }}
              </v-btn>
            </div>
          </div>
        </article>
      </div>

      <!-- 底部加载更多 -->
      <div class="d-flex flex-column align-center justify-center mt-6 ga-2">
        <v-btn
          v-if="hasMore"
          variant="tonal"
          color="primary"
          rounded="pill"
          class="px-6"
          :loading="loadingMore"
          prepend-icon="mdi-chevron-down"
          @click="loadMore"
        >
          加载更多
        </v-btn>
        <span v-else class="text-caption text-medium-emphasis">
          已加载全部 {{ items.length }} 部结果
        </span>
      </div>
    </template>

    <!-- 快捷搜网盘转存弹窗 -->
    <QuickSearchTransferDialog
      v-model="quickDialog.open"
      :item="quickDialog.item"
      :api="api"
      :plugin-id="pluginId"
    />

    <!-- 存为自动榜单确认弹窗 -->
    <v-dialog v-model="saveChartDialog.open" max-width="540">
      <v-card rounded="lg" class="panhub-ui">
        <v-card-title class="text-subtitle-1 font-weight-bold d-flex align-center justify-space-between px-4 py-2">
          <div class="d-flex align-center ga-2">
            <v-icon icon="mdi-bookmark-plus-outline" color="primary" size="20" />
            <span>保存为定时自动榜单</span>
          </div>
          <v-btn icon="mdi-close" variant="text" size="small" density="compact" @click="saveChartDialog.open = false" />
        </v-card-title>
        <v-divider />
        <v-card-text class="pa-4">
          <v-text-field
            v-model="saveChartDialog.name"
            label="自动榜单名称"
            density="compact"
            variant="outlined"
            hide-details="auto"
            class="mb-3"
          />

          <div class="d-flex flex-wrap ga-1 mb-3">
            <v-chip size="x-small" color="primary" variant="tonal">
              {{ sourceLabel(filters.source) }}
            </v-chip>
            <v-chip size="x-small" variant="outlined">
              {{ filters.media_type === "movie" ? "电影" : "剧集" }}
            </v-chip>
            <v-chip v-if="filters.genre !== 'all'" size="x-small" variant="tonal">
              {{ filters.genre }}
            </v-chip>
            <v-chip v-if="filters.region !== 'all'" size="x-small" variant="tonal">
              {{ regionLabel(filters.region) }}
            </v-chip>
            <v-chip v-if="filters.year !== 'all'" size="x-small" variant="tonal">
              {{ yearLabel(filters.year) }}
            </v-chip>
            <v-chip v-if="Number(filters.min_rating) > 0" size="x-small" color="amber-darken-2" variant="tonal">
              ★ {{ Number(filters.min_rating).toFixed(1) }}+
            </v-chip>
          </div>

          <div class="ph-section-card pa-1">
            <div class="ph-switch-row">
              <div class="ph-switch-row__text">
                <div class="ph-switch-row__title">自动创建追更订阅</div>
              </div>
              <div class="ph-switch-row__control">
                <v-switch
                  v-model="saveChartDialog.auto_subscribe"
                  color="primary"
                  density="compact"
                  hide-details
                  inset
                />
              </div>
            </div>
            <div class="ph-switch-row">
              <div class="ph-switch-row__text">
                <div class="ph-switch-row__title">自动转存资源</div>
              </div>
              <div class="ph-switch-row__control">
                <v-switch
                  v-model="saveChartDialog.auto_transfer"
                  color="primary"
                  density="compact"
                  hide-details
                  inset
                />
              </div>
            </div>
          </div>
        </v-card-text>
        <v-divider />
        <v-card-actions class="px-4 py-2">
          <v-spacer />
          <v-btn variant="text" size="small" @click="saveChartDialog.open = false">取消</v-btn>
          <v-btn
            color="primary"
            variant="flat"
            size="small"
            :loading="saveChartDialog.saving"
            @click="confirmSaveChart"
          >
            确认保存
          </v-btn>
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
import {
  buildPosterProxyUrl,
  createPanHubClient,
  extractErrorMessage,
} from "../../api/http.js";
import { useSnackbar } from "../../composables/useSnackbar.js";
import QuickSearchTransferDialog from "../dialogs/QuickSearchTransferDialog.vue";

const props = defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: "PanHub" },
});

const { snackbar, success, warning, error: showError } = useSnackbar();

const DEFAULT_META = {
  sources: [
    { value: "douban", label: "豆瓣" },
    { value: "tmdb", label: "TMDB" },
  ],
  media_types: [
    { value: "movie", label: "电影" },
    { value: "tv", label: "剧集" },
  ],
  sorts: [
    { value: "hot", label: "近期热门" },
    { value: "rating", label: "高分优先" },
    { value: "latest", label: "最新上映" },
  ],
  regions: [
    { value: "all", label: "全部地区" },
    { value: "CN", label: "中国大陆" },
    { value: "HK", label: "中国香港" },
    { value: "TW", label: "中国台湾" },
    { value: "US", label: "美国" },
    { value: "JP", label: "日本" },
    { value: "KR", label: "韩国" },
    { value: "GB", label: "英国" },
    { value: "FR", label: "法国" },
    { value: "DE", label: "德国" },
    { value: "EU", label: "欧美" },
    { value: "OTHER", label: "其他" },
  ],
  years: [
    { value: "all", label: "全部年代" },
    { value: "2026", label: "2026" },
    { value: "2025", label: "2025" },
    { value: "2024", label: "2024" },
    { value: "2023", label: "2023" },
    { value: "2022", label: "2022" },
    { value: "2021", label: "2021" },
    { value: "2020", label: "2020" },
    { value: "2010s", label: "2010年代" },
    { value: "2000s", label: "2000年代" },
    { value: "1990s", label: "90年代" },
    { value: "earlier", label: "更早" },
  ],
  ratings: [
    { value: 0, label: "全部评分" },
    { value: 6.0, label: "6.0+" },
    { value: 7.0, label: "7.0+" },
    { value: 7.5, label: "7.5+" },
    { value: 8.0, label: "8.0+" },
    { value: 8.5, label: "8.5+" },
    { value: 9.0, label: "9.0+" },
  ],
  genres: {
    movie: [
      { value: "all", label: "全部类型" },
      { value: "剧情", label: "剧情" },
      { value: "喜剧", label: "喜剧" },
      { value: "动作", label: "动作" },
      { value: "科幻", label: "科幻" },
      { value: "悬疑", label: "悬疑" },
      { value: "惊悚", label: "惊悚" },
      { value: "犯罪", label: "犯罪" },
      { value: "爱情", label: "爱情" },
      { value: "动画", label: "动画" },
      { value: "纪录片", label: "纪录片" },
      { value: "奇幻", label: "奇幻" },
      { value: "冒险", label: "冒险" },
      { value: "战争", label: "战争" },
      { value: "家庭", label: "家庭" },
    ],
    tv: [
      { value: "all", label: "全部类型" },
      { value: "剧情", label: "剧情" },
      { value: "喜剧", label: "喜剧" },
      { value: "动作", label: "动作" },
      { value: "科幻", label: "科幻" },
      { value: "悬疑", label: "悬疑" },
      { value: "犯罪", label: "犯罪" },
      { value: "爱情", label: "爱情" },
      { value: "动画", label: "动画" },
      { value: "纪录片", label: "纪录片" },
      { value: "奇幻", label: "奇幻" },
      { value: "家庭", label: "家庭" },
      { value: "综艺", label: "综艺" },
      { value: "真人秀", label: "真人秀" },
    ],
  },
};

const meta = reactive({
  sources: [...DEFAULT_META.sources],
  media_types: [...DEFAULT_META.media_types],
  sorts: [...DEFAULT_META.sorts],
  regions: [...DEFAULT_META.regions],
  years: [...DEFAULT_META.years],
  ratings: [...DEFAULT_META.ratings],
  genres: {
    movie: [...DEFAULT_META.genres.movie],
    tv: [...DEFAULT_META.genres.tv],
  },
  tmdb_configured: true,
});

const filters = reactive({
  source: "douban",
  media_type: "movie",
  genre: "all",
  region: "all",
  year: "all",
  min_rating: 0,
  sort: "hot",
});

const mobileFilterExpanded = ref(false);
const loading = ref(false);
const loadingMore = ref(false);
const errorMsg = ref("");
const configured = ref(true);
const setupHint = ref("");
const items = ref([]);
const page = ref(1);
const pageSize = 24;
const total = ref(0);
const hasMore = ref(false);
const brokenMap = reactive({});
const subscribingKey = ref("");

const quickDialog = reactive({
  open: false,
  item: null,
});

const saveChartDialog = reactive({
  open: false,
  saving: false,
  name: "",
  auto_subscribe: true,
  auto_transfer: false,
});

let requestSeq = 0;

const currentGenres = computed(() => {
  const key = filters.media_type === "tv" ? "tv" : "movie";
  return meta.genres[key] || DEFAULT_META.genres[key];
});

const hasCustomFilters = computed(
  () =>
    filters.genre !== "all" ||
    filters.region !== "all" ||
    filters.year !== "all" ||
    Number(filters.min_rating) > 0 ||
    filters.sort !== "hot",
);

const activeFilterSummary = computed(() => {
  const parts = [];
  if (filters.genre !== "all") parts.push(filters.genre);
  if (filters.region !== "all") parts.push(regionLabel(filters.region));
  if (filters.year !== "all") parts.push(yearLabel(filters.year));
  if (Number(filters.min_rating) > 0) parts.push(`${Number(filters.min_rating).toFixed(1)}+分`);
  return parts.length ? parts.join(" · ") : "全部类型 · 全部地区 · 全部年代";
});

function getClient() {
  return createPanHubClient(props.api, props.pluginId);
}

function cardKey(item) {
  return `${item.source || filters.source}-${item.media_type || filters.media_type}-${item.id || item.douban_id || item.tmdb_id || item.title}`;
}

function posterUrl(item) {
  return buildPosterProxyUrl(item, props.pluginId);
}

function sourceLabel(val) {
  return meta.sources.find((s) => s.value === val)?.label || (val === "tmdb" ? "TMDB" : "豆瓣");
}

function regionLabel(val) {
  return meta.regions.find((r) => r.value === val)?.label || val;
}

function yearLabel(val) {
  return meta.years.find((y) => y.value === val)?.label || val;
}

function formatSubMeta(item) {
  const parts = [];
  if (item.year) parts.push(String(item.year));
  if (item.region_label) parts.push(item.region_label);
  else if (item.region && item.region !== "all") parts.push(regionLabel(item.region));
  if (item.episodes_info) parts.push(item.episodes_info);
  else if (Array.isArray(item.genres) && item.genres.length && parts.length < 2) {
    parts.push(item.genres.slice(0, 2).join(" / "));
  }
  return parts.join(" · ") || (item.media_type === "tv" ? "剧集" : "电影");
}

async function loadMeta() {
  try {
    const data = await getClient().getDiscoverMeta();
    if (Array.isArray(data.sources) && data.sources.length) meta.sources = data.sources;
    if (Array.isArray(data.media_types) && data.media_types.length) meta.media_types = data.media_types;
    if (Array.isArray(data.sorts) && data.sorts.length) meta.sorts = data.sorts;
    if (Array.isArray(data.regions) && data.regions.length) meta.regions = data.regions;
    if (Array.isArray(data.years) && data.years.length) meta.years = data.years;
    if (Array.isArray(data.ratings) && data.ratings.length) meta.ratings = data.ratings;
    if (data.genres && typeof data.genres === "object") {
      if (Array.isArray(data.genres.movie) && data.genres.movie.length) {
        meta.genres.movie = data.genres.movie;
      }
      if (Array.isArray(data.genres.tv) && data.genres.tv.length) {
        meta.genres.tv = data.genres.tv;
      }
    }
    if (typeof data.tmdb_configured === "boolean") {
      meta.tmdb_configured = data.tmdb_configured;
    }
  } catch {
    // 使用内置默认元数据，保证首屏可用
  }
}

async function fetchDiscover(targetPage = 1, append = false) {
  const seq = ++requestSeq;
  if (append) {
    loadingMore.value = true;
  } else {
    loading.value = true;
    errorMsg.value = "";
    items.value = [];
    Object.keys(brokenMap).forEach((k) => delete brokenMap[k]);
  }

  try {
    const params = {
      source: filters.source,
      media_type: filters.media_type,
      region: filters.region,
      year: filters.year,
      min_rating: Number(filters.min_rating || 0),
      genre: filters.genre,
      sort: filters.sort,
      page: targetPage,
      page_size: pageSize,
    };
    const data = await getClient().queryDiscover(params);
    if (seq !== requestSeq) return;

    configured.value = data.configured !== false;
    setupHint.value = data.setup_hint || "";
    const list = Array.isArray(data.items) ? data.items : [];
    if (append) {
      const seen = new Set(items.value.map(cardKey));
      for (const entry of list) {
        const k = cardKey(entry);
        if (!seen.has(k)) {
          seen.add(k);
          items.value.push(entry);
        }
      }
    } else {
      items.value = list;
    }
    page.value = data.page ?? targetPage;
    total.value = data.total ?? items.value.length;
    hasMore.value = Boolean(data.has_more);
  } catch (err) {
    if (seq !== requestSeq) return;
    const msg = extractErrorMessage(err, "加载影视榜单失败");
    errorMsg.value = msg;
    showError(msg);
  } finally {
    if (seq === requestSeq) {
      loading.value = false;
      loadingMore.value = false;
    }
  }
}

function setFilter(key, value) {
  if (filters[key] === value) return;
  filters[key] = value;
  fetchDiscover(1, false);
}

function onSourceChange() {
  fetchDiscover(1, false);
}

function onMediaTypeChange() {
  const validGenres = currentGenres.value.map((g) => g.value);
  if (!validGenres.includes(filters.genre)) {
    filters.genre = "all";
  }
  fetchDiscover(1, false);
}

function resetFilters() {
  filters.genre = "all";
  filters.region = "all";
  filters.year = "all";
  filters.min_rating = 0;
  filters.sort = "hot";
  fetchDiscover(1, false);
}

function switchToDouban() {
  filters.source = "douban";
  fetchDiscover(1, false);
}

function loadMore() {
  if (loadingMore.value || !hasMore.value) return;
  fetchDiscover(page.value + 1, true);
}

function openQuickSearch(item) {
  quickDialog.item = item;
  quickDialog.open = true;
}

async function handleSubscribe(item) {
  if (item.subscribed) return;
  const key = cardKey(item);
  subscribingKey.value = key;
  try {
    const payload = {
      title: String(item.title || "").trim(),
      original_title: String(item.original_title || "").trim(),
      media_type: item.media_type || filters.media_type || "movie",
      year: item.year ? Number(item.year) : null,
      poster: item.poster_url || "",
      douban_id: item.douban_id ? String(item.douban_id) : null,
      tmdb_id: item.tmdb_id ? Number(item.tmdb_id) : null,
      status: "active",
      enabled: true,
      auto_transfer: true,
    };
    await getClient().post("subscriptions", payload);
    item.subscribed = true;
    success(`已添加追更订阅「${item.title}」`);
  } catch (err) {
    showError(extractErrorMessage(err, "创建订阅失败"));
  } finally {
    subscribingKey.value = "";
  }
}

function buildDefaultChartName() {
  const parts = [sourceLabel(filters.source)];
  if (filters.year !== "all") parts.push(yearLabel(filters.year));
  if (filters.region !== "all") parts.push(regionLabel(filters.region));
  if (filters.genre !== "all") parts.push(filters.genre);
  if (Number(filters.min_rating) > 0) parts.push(`${Number(filters.min_rating).toFixed(1)}分+`);
  parts.push(filters.media_type === "tv" ? "剧集榜" : "电影榜");
  return parts.join(" ");
}

function openSaveChartDialog() {
  saveChartDialog.name = buildDefaultChartName();
  saveChartDialog.auto_subscribe = true;
  saveChartDialog.auto_transfer = false;
  saveChartDialog.open = true;
}

async function confirmSaveChart() {
  const name = String(saveChartDialog.name || "").trim();
  if (!name) {
    warning("请输入自动榜单名称");
    return;
  }
  saveChartDialog.saving = true;
  try {
    const payload = {
      name,
      source: filters.source,
      chart_id: "discover_custom",
      chart_key: "discover_custom",
      media_type: filters.media_type,
      enabled: true,
      auto_subscribe: Boolean(saveChartDialog.auto_subscribe),
      auto_transfer: Boolean(saveChartDialog.auto_transfer),
      filters: {
        region: filters.region,
        year: filters.year,
        min_rating: Number(filters.min_rating || 0),
        genre: filters.genre,
        sort: filters.sort,
      },
    };
    await getClient().post("charts/subscriptions", payload);
    saveChartDialog.open = false;
    success(`已保存为自动榜单「${name}」，可在订阅管理中查看`);
  } catch (err) {
    showError(extractErrorMessage(err, "保存自动榜单失败"));
  } finally {
    saveChartDialog.saving = false;
  }
}

onMounted(async () => {
  await loadMeta();
  await fetchDiscover(1, false);
});
</script>

<style scoped>
.ph-filter-footer {
  border-top: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
}

.ph-card-title {
  line-height: 1.35;
  min-height: 2.7em;
}
</style>
