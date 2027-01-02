<template>
  <section class="ph-page panhub-ui ph-discover" aria-label="网盘榜单">
    <div ref="tabs" class="ph-discover-tabs">
      <v-tabs v-model="filters.source" color="primary" density="compact" aria-label="榜单来源"
        @update:model-value="changeCategory">
        <v-tab v-for="src in meta.sources" :key="src.value" :value="src.value">{{ src.label }}</v-tab>
      </v-tabs>
      <div class="d-flex ga-1">
        <v-btn icon="mdi-bookmark-plus-outline" size="small" variant="text" color="primary"
          title="存为自动榜单" aria-label="存为自动榜单" :disabled="configured === false" @click="openSaveChart" />
        <v-btn icon="mdi-refresh" size="small" variant="text" title="刷新榜单" aria-label="刷新榜单"
          :loading="loading" @click="fetchDiscover()" />
      </div>
    </div>

    <div class="ph-discover-filters" aria-label="榜单筛选">
      <div class="ph-filter-head">
        <div class="ph-discover-filter-row" role="group" aria-label="媒体类型">
          <span>类型</span>
          <div>
            <button v-for="opt in meta.media_types" :key="opt.value" type="button" class="ph-chip"
              :class="{ 'ph-chip--active': filters.media_type === opt.value }"
              :aria-pressed="filters.media_type === opt.value" @click="setFilter('media_type', opt.value)">
              {{ opt.label }}
            </button>
          </div>
        </div>
        <v-btn class="ph-filter-toggle" size="small" rounded="pill" variant="tonal" prepend-icon="mdi-tune-variant"
          :aria-expanded="filtersExpanded" aria-controls="panhub-discover-filters" @click="filtersExpanded = !filtersExpanded">
          筛选<span v-if="customFilterCount"> · {{ customFilterCount }}</span>
        </v-btn>
      </div>
      <div id="panhub-discover-filters" class="ph-filter-extra" :class="{ 'ph-filter-extra--expanded': filtersExpanded }">
        <div v-for="row in filterRows" :key="row.key" class="ph-discover-filter-row" role="group" :aria-label="row.label">
          <span>{{ row.label }}</span>
          <div>
            <button v-for="opt in row.options" :key="opt.value" type="button" class="ph-chip"
              :class="{ 'ph-chip--active': filters[row.key] === opt.value }"
              :aria-pressed="filters[row.key] === opt.value" @click="setFilter(row.key, opt.value)">
              {{ opt.label }}
            </button>
          </div>
        </div>
        <v-btn v-if="customFilterCount" size="x-small" variant="text" color="primary"
          prepend-icon="mdi-filter-remove-outline" @click="resetFilters">重置筛选</v-btn>
      </div>
    </div>

    <v-card v-if="configured === false" flat class="ph-card pa-6 text-center">
      <h2 class="text-subtitle-1 font-weight-bold mb-1">尚未配置 TMDB API Key</h2>
      <p class="text-body-2 text-medium-emphasis mb-3">{{ setupHint || '请在 MoviePilot 系统设置中配置 TMDB API Key（PanHub 自动复用）。' }}</p>
      <v-btn color="primary" variant="tonal" size="small" @click="switchToDouban">先逛逛豆瓣榜单</v-btn>
    </v-card>
    <div v-else-if="loading" class="ph-discover-grid" aria-busy="true" aria-label="正在加载榜单">
      <div v-for="n in pageSize" :key="n" class="ph-discover-skeleton ph-skeleton" />
    </div>
    <v-card v-else-if="errorMsg || !items.length" flat class="ph-card pa-6 text-center">
      <h2 class="text-subtitle-1 font-weight-bold mb-1">{{ errorMsg ? '加载榜单失败' : '当前筛选条件下暂无影视条目' }}</h2>
      <p class="text-caption text-medium-emphasis mb-3">{{ errorMsg || '尝试放宽年代、地区或最低评分条件后再看看。' }}</p>
      <v-btn v-if="errorMsg" color="primary" variant="tonal" size="small" @click="fetchDiscover()">重试</v-btn>
      <v-btn v-else-if="customFilterCount" color="primary" variant="tonal" size="small" @click="resetFilters">重置筛选</v-btn>
    </v-card>
    <template v-else>
      <div class="ph-discover-grid">
        <DiscoverPoster v-for="item in items" :key="cardKey(item)" :item="item" :poster="posterUrl(item)"
          :busy="subscribingKey === cardKey(item)" @select="openDetails(item, $event)"
          @search="openResourceSearch(item.title, item.media_type)" @subscription="openSubscription(item, $event)" />
      </div>
      <div ref="sentinel" class="d-flex flex-column align-center justify-center text-center mt-4 ga-2" aria-live="polite">
        <v-alert v-if="loadMoreError" type="warning" variant="tonal" density="compact">
          {{ loadMoreError }} <v-btn size="x-small" variant="text" @click="loadMore(true)">重试加载</v-btn>
        </v-alert>
        <v-progress-circular v-else-if="loadingMore" indeterminate color="primary" size="20" aria-label="正在加载更多" />
        <v-btn v-else-if="hasMore" variant="tonal" rounded="pill" size="small" @click="loadMore(true)">加载更多</v-btn>
        <span v-else class="text-caption text-medium-emphasis">已加载全部 {{ items.length }} 部结果</span>
      </div>
    </template>

    <DiscoverDetail v-if="detailItem" v-model="detailOpen" :item="detailItem" :poster="posterUrl(detailItem)" :api="api" :plugin-id="pluginId"
      :source-label="sourceLabel(detailItem.source)" :subscribing="subscribingKey === cardKey(detailItem)"
      @closed="restoreDetailsFocus" @search="openResourceSearch(detailItem.title, detailItem.media_type)"
      @subscribe="openSubscription(detailItem)" />

    <ConfirmDialog v-model="cancelSubscription.open" title="取消追更订阅" confirm-text="取消追更"
      cancel-text="保留订阅" :message="`确定取消「${cancelSubscription.item?.title}」的追更订阅？已转存资源不会删除。`"
      :loading="Boolean(subscribingKey)" @confirm="removeSubscription" @after-leave="restoreSubscriptionFocus" />

    <v-dialog v-model="saveChart.open" max-width="540" aria-label="保存为定时自动榜单">
      <v-card rounded="lg">
        <v-card-title>保存为定时自动榜单</v-card-title>
        <v-card-text>
          <v-text-field v-model="saveChart.name" label="自动榜单名称" density="compact" variant="outlined"
            hide-details="auto" />
          <div class="d-flex flex-wrap ga-1 mt-3">
            <v-chip size="small" color="primary" variant="tonal">{{ sourceLabel(filters.source) }}</v-chip>
            <v-chip v-for="label in selectionLabels" :key="label" size="small" variant="tonal">{{ label }}</v-chip>
          </div>
          <v-switch v-model="saveChart.auto_subscribe" label="自动创建追更订阅" color="primary" density="compact" hide-details inset />
          <v-switch v-model="saveChart.auto_transfer" label="自动转存资源" color="primary" density="compact" hide-details inset />
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" @click="saveChart.open = false">取消</v-btn>
          <v-btn color="primary" variant="flat" :loading="saveChart.saving" @click="confirmSaveChart">确认保存</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
    <v-snackbar v-model="snackbar.show" :color="snackbar.color" :timeout="snackbar.timeout" location="top">
      {{ snackbar.text }}
    </v-snackbar>
  </section>
</template>

<script setup>
import { computed, onMounted, onUnmounted, reactive, ref, watch } from "vue";
import { buildPosterProxyUrl, createPanHubClient, extractErrorMessage } from "../../api/http.js";
import { useSnackbar } from "../../composables/useSnackbar.js";
import ConfirmDialog from "../dialogs/ConfirmDialog.vue";
import DiscoverDetail from "./DiscoverDetail.vue";
import DiscoverPoster from "./DiscoverPoster.vue";

const props = defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: "PanHub" },
  active: { type: Boolean, default: true },
});
const emit = defineEmits(["search"]);
const { snackbar, success, warning, error: showError } = useSnackbar();
const options = (pairs) => pairs.map(([value, label]) => ({ value, label }));
const genres = (names) => options([["all", "全部"], ...names.split(" ").map((name) => [name, name])]);
const currentYear = new Date().getFullYear();
const meta = reactive({
  sources: options([["douban", "豆瓣"], ["tmdb", "TMDB"]]),
  media_types: options([["movie", "电影"], ["tv", "剧集"]]),
  sorts: options([["hot", "近期热门"], ["rating", "高分优先"], ["latest", "最新上映"]]),
  regions: options([["all", "全部"], ["CN", "中国大陆"], ["HK", "中国香港"], ["TW", "中国台湾"], ["US", "美国"], ["JP", "日本"], ["KR", "韩国"], ["GB", "英国"], ["FR", "法国"], ["DE", "德国"], ["EU", "欧美"], ["OTHER", "其他"]]),
  years: options([["all", "全部"], ...Array.from({ length: 7 }, (_, i) => Array(2).fill(String(currentYear - i))), ["2010s", "2010年代"], ["2000s", "2000年代"], ["1990s", "90年代"], ["earlier", "更早"]]),
  ratings: options([[0, "全部"], ...[6, 7, 7.5, 8, 8.5, 9].map((n) => [n, `${n.toFixed(1)}+`])]),
  genres: {
    movie: genres("剧情 喜剧 动作 科幻 悬疑 惊悚 犯罪 爱情 动画 纪录片 奇幻 冒险 战争 家庭"),
    tv: genres("剧情 喜剧 动作 科幻 悬疑 犯罪 爱情 动画 纪录片 奇幻 家庭 综艺 真人秀"),
  },
});
const defaults = { genre: "all", region: "all", year: "all", min_rating: 0, sort: "hot" };
const filters = reactive({ source: "douban", media_type: "movie", ...defaults });
const filterRows = computed(() => [
  { key: "sort", label: "排序", options: meta.sorts },
  { key: "genre", label: "题材", options: meta.genres[filters.media_type] || [] },
  { key: "region", label: "地区", options: meta.regions },
  { key: "year", label: "年份", options: meta.years },
  { key: "min_rating", label: "评分", options: meta.ratings },
]);
const changedRows = computed(() => filterRows.value.filter(({ key }) => filters[key] !== defaults[key]));
const customFilterCount = computed(() => changedRows.value.length);
const selectionLabels = computed(() => [
  filters.media_type === "tv" ? "剧集" : "电影",
  ...changedRows.value.map(({ key, options }) => options.find((opt) => opt.value === filters[key])?.label ?? filters[key]),
]);
const filtersExpanded = ref(false);
const tabs = ref(null);
const loading = ref(true);
const loadingMore = ref(false);
const errorMsg = ref("");
const loadMoreError = ref("");
const autoLoadBlocked = ref(false);
const configured = ref(true);
const setupHint = ref("");
const items = ref([]);
const page = ref(1);
const pageSize = 30;
const hasMore = ref(false);
const subscribingKey = ref("");
const sentinel = ref(null);
const detailItem = ref(null);
const detailOpen = ref(false);
const cancelSubscription = reactive({ open: false, item: null });
const saveChart = reactive({ open: false, saving: false, name: "", auto_subscribe: true, auto_transfer: false });
let requestSeq = 0;
let debounceTimer;
let detailTrigger;
let subscriptionTrigger;
let pendingDetailSearch;

const getClient = () => createPanHubClient(props.api, props.pluginId);
const posterUrl = (item) => buildPosterProxyUrl(item, props.pluginId);
const cardKey = (item) => JSON.stringify([item.source, item.media_type, item.id || item.douban_id || item.tmdb_id || item.title]);
const sourceLabel = (value) => meta.sources.find((opt) => opt.value === (value || filters.source))?.label || value;

function sanitizeFilters() {
  let changed = false;
  for (const { key, options } of filterRows.value) {
    if (!options.some((opt) => opt.value === filters[key])) {
      filters[key] = options[0]?.value ?? defaults[key];
      changed = true;
    }
  }
  return changed;
}

async function loadMeta() {
  try {
    const data = await getClient().getDiscoverMeta();
    for (const key of ["sources", "media_types", "sorts", "regions", "years", "ratings"]) {
      if (Array.isArray(data[key]) && data[key].length) meta[key] = data[key];
    }
    for (const type of ["movie", "tv"]) {
      if (Array.isArray(data.genres?.[type]) && data.genres[type].length) meta.genres[type] = data.genres[type];
    }
    if (sanitizeFilters()) scheduleFetch();
  } catch {
    // 榜单接口仍可使用内置筛选项。
  }
}

async function fetchDiscover(targetPage = 1) {
  clearTimeout(debounceTimer);
  const seq = ++requestSeq;
  const append = targetPage > 1;
  loadMoreError.value = "";
  if (append) loadingMore.value = true;
  else {
    loading.value = true;
    loadingMore.value = false;
    errorMsg.value = "";
    autoLoadBlocked.value = false;
    configured.value = true;
    items.value = [];
    page.value = 1;
    hasMore.value = false;
  }
  try {
    const data = await getClient().queryDiscover({ ...filters, page: targetPage, page_size: pageSize });
    if (seq !== requestSeq) return;
    configured.value = data.configured !== false;
    setupHint.value = data.setup_hint || "";
    const seen = new Set(items.value.map(cardKey));
    const rows = Array.isArray(data.items) ? data.items : [];
    let added = 0;
    for (const row of rows) {
      const key = cardKey(row);
      if (seen.has(key)) continue;
      seen.add(key);
      items.value.push(row);
      added++;
    }
    page.value = data.page ?? targetPage;
    hasMore.value = Boolean(data.has_more);
    autoLoadBlocked.value = append && !added;
  } catch (err) {
    if (seq !== requestSeq) return;
    const message = extractErrorMessage(err, "加载网盘榜单失败");
    if (append) loadMoreError.value = message;
    else errorMsg.value = message;
  } finally {
    if (seq === requestSeq) {
      loading.value = false;
      loadingMore.value = false;
    }
  }
}

function scheduleFetch() {
  // 立即失效旧请求，避免切换筛选后的防抖间隙渲染旧结果。
  ++requestSeq;
  loading.value = true;
  clearTimeout(debounceTimer);
  debounceTimer = setTimeout(() => fetchDiscover(), 150);
}

function changeCategory() {
  sanitizeFilters();
  fetchDiscover();
}

function setFilter(key, value) {
  if (filters[key] === value) return;
  filters[key] = value;
  if (key === "media_type") changeCategory();
  else scheduleFetch();
}

function resetFilters() {
  Object.assign(filters, defaults);
  fetchDiscover();
}
function switchToDouban() {
  filters.source = "douban";
  changeCategory();
}
function loadMore(manual = false) {
  if (loading.value || loadingMore.value || !hasMore.value || !props.active) return;
  if (manual || (!autoLoadBlocked.value && !loadMoreError.value)) fetchDiscover(page.value + 1);
}

watch([sentinel, () => props.active], ([element, active], _, onCleanup) => {
  if (!element || !active || typeof IntersectionObserver === "undefined") return;
  const observer = new IntersectionObserver(([entry]) => {
    if (entry?.isIntersecting) loadMore();
  }, { rootMargin: "320px 0px" });
  observer.observe(element);
  onCleanup(() => observer.disconnect());
}, { flush: "post" });

function openDetails(item, event) {
  detailTrigger = event?.currentTarget;
  detailItem.value = item;
  detailOpen.value = true;
}
function restoreDetailsFocus() {
  if (pendingDetailSearch) {
    // 等弹窗解除滚动锁后再切换视图，返回时才能恢复原海报位置。
    detailTrigger?.focus({ preventScroll: true });
    emit("search", pendingDetailSearch);
    pendingDetailSearch = null;
  } else if (props.active && !detailOpen.value) {
    detailTrigger?.focus({ preventScroll: true });
  }
}
function openResourceSearch(text, mediaType = "") {
  const query = String(text || "").trim();
  if (!query) return;
  const request = { keyword: query, mediaType };
  if (detailOpen.value) {
    pendingDetailSearch = request;
    detailOpen.value = false;
  } else {
    emit("search", request);
  }
}
function focusCharts() {
  tabs.value?.querySelector('[role="tab"][aria-selected="true"]')?.focus({ preventScroll: true });
}
defineExpose({ focusCharts });

function openSubscription(item, event) {
  if (subscribingKey.value) return;
  if (!item.subscribed) return subscribe(item);
  if (!item.subscription_id) return warning("请在侧边栏「网盘订阅」中管理该影片的订阅");
  subscriptionTrigger = event?.currentTarget;
  Object.assign(cancelSubscription, { open: true, item });
}

function restoreSubscriptionFocus() {
  if (props.active) subscriptionTrigger?.focus({ preventScroll: true });
  subscriptionTrigger = null;
}

function updateSubscription(item, subscribed, subscriptionId = null) {
  const state = { subscribed, subscription_id: subscriptionId };
  Object.assign(item, state);
  const target = items.value.find((entry) => cardKey(entry) === cardKey(item));
  if (target && target !== item) Object.assign(target, state);
}

async function removeSubscription() {
  const item = cancelSubscription.item;
  if (!item?.subscription_id || subscribingKey.value) return;
  subscribingKey.value = cardKey(item);
  try {
    await getClient().del(`subscriptions/${encodeURIComponent(item.subscription_id)}`);
    updateSubscription(item, false);
    cancelSubscription.open = false;
    success(`已取消追更订阅「${item.title}」`);
  } catch (err) {
    showError(extractErrorMessage(err, "取消订阅失败"));
  } finally {
    subscribingKey.value = "";
  }
}

async function subscribe(item) {
  if (item.subscribed || subscribingKey.value) return;
  const key = cardKey(item);
  subscribingKey.value = key;
  try {
    const data = await getClient().post("subscriptions", {
      title: String(item.title || "").trim(), original_title: String(item.original_title || "").trim(),
      media_type: item.media_type || filters.media_type, year: item.year ? Number(item.year) : null,
      poster: item.poster_url || "", douban_id: item.douban_id ? String(item.douban_id) : null,
      tmdb_id: item.tmdb_id ? Number(item.tmdb_id) : null, status: "active", enabled: true, auto_transfer: true,
    });
    updateSubscription(item, true, data.subscription?.id ?? null);
    success(`已添加追更订阅「${item.title}」`);
  } catch (err) {
    showError(extractErrorMessage(err, "创建订阅失败"));
  } finally {
    subscribingKey.value = "";
  }
}

function openSaveChart() {
  Object.assign(saveChart, {
    open: true, name: [sourceLabel(filters.source), ...selectionLabels.value].join(" "),
    auto_subscribe: true, auto_transfer: false,
  });
}
async function confirmSaveChart() {
  const name = saveChart.name.trim();
  if (!name) return warning("请输入自动榜单名称");
  saveChart.saving = true;
  try {
    const { source, media_type, ...chartFilters } = filters;
    await getClient().post("charts/subscriptions", {
      name, source, media_type, chart_id: "discover_custom", chart_key: "discover_custom", enabled: true,
      auto_subscribe: saveChart.auto_subscribe, auto_transfer: saveChart.auto_transfer, filters: chartFilters,
    });
    saveChart.open = false;
    success(`已保存为自动榜单「${name}」，可在网盘订阅中查看`);
  } catch (err) {
    showError(extractErrorMessage(err, "保存自动榜单失败"));
  } finally {
    saveChart.saving = false;
  }
}

onMounted(() => { loadMeta(); fetchDiscover(); });
onUnmounted(() => { ++requestSeq; clearTimeout(debounceTimer); });
</script>

<style scoped>
.ph-discover-tabs { display: flex; align-items: center; justify-content: space-between; border-bottom: 1px solid rgba(var(--v-border-color), var(--v-border-opacity)); }
.ph-discover-tabs :deep(.v-tabs) { min-width: 0; }
.ph-discover-filters { margin-block: 12px 16px; }
.ph-filter-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.ph-filter-extra { display: grid; gap: 4px; justify-items: start; margin-top: 4px; }
.ph-filter-toggle { display: none; }
.ph-discover-filter-row { display: grid; grid-template-columns: 2.5rem minmax(0, 1fr); align-items: start; gap: 8px; width: 100%; }
.ph-discover-filter-row > span { font-size: .84rem; font-weight: 600; line-height: 32px; opacity: .78; }
.ph-discover-filter-row > div { display: flex; flex-wrap: wrap; gap: 4px 6px; }
.ph-discover-filter-row .ph-chip { padding-inline: 11px; }
.ph-discover-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 144px), 1fr)); gap: 16px; }
.ph-discover-skeleton { aspect-ratio: 2 / 3; border-radius: var(--ph-radius-card); }
@media (max-width: 599px) {
  .ph-discover-grid { grid-template-columns: repeat(auto-fill, minmax(min(100%, 104px), 1fr)); gap: 8px; }
  .ph-filter-toggle { display: inline-grid; }
  .ph-filter-extra:not(.ph-filter-extra--expanded) { display: none; }
  .ph-discover-filter-row { grid-template-columns: 2rem minmax(0, 1fr); gap: 4px; }
}
</style>
