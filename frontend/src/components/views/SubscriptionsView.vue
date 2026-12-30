<template>
  <div class="panhub-subscriptions">
    <!-- 顶部工具栏 -->
    <v-card variant="outlined" rounded="lg" class="mb-4">
      <v-card-text class="pa-3">
        <v-row dense align="center">
          <v-col cols="12" md="4">
            <v-text-field
              v-model="filters.keyword"
              label="搜索订阅标题 / 关键词"
              prepend-inner-icon="mdi-magnify"
              density="compact"
              variant="outlined"
              clearable
              hide-details
              @keyup.enter="fetchSubscriptions(1)"
            />
          </v-col>
          <v-col cols="12" sm="6" md="4">
            <v-btn-toggle
              v-model="filters.status"
              mandatory
              density="compact"
              color="primary"
              variant="outlined"
              class="w-100"
            >
              <v-btn value="all" size="small" class="flex-grow-1">全部</v-btn>
              <v-btn value="active" size="small" class="flex-grow-1">追更中</v-btn>
              <v-btn value="paused" size="small" class="flex-grow-1">已暂停</v-btn>
              <v-btn value="completed" size="small" class="flex-grow-1">已完成</v-btn>
            </v-btn-toggle>
          </v-col>
          <v-col cols="12" sm="6" md="4" class="d-flex flex-wrap justify-md-end ga-2">
            <v-btn
              size="small"
              variant="tonal"
              color="success"
              prepend-icon="mdi-play-circle-outline"
              :loading="runningAll"
              @click="handleRunAll"
            >
              全部立即追更
            </v-btn>
            <v-btn
              size="small"
              variant="flat"
              color="primary"
              prepend-icon="mdi-plus"
              @click="openEditor(null)"
            >
              新建订阅
            </v-btn>
          </v-col>
        </v-row>
      </v-card-text>
    </v-card>

    <!-- 列表状态 -->
    <div v-if="loading" class="py-10 text-center">
      <v-progress-circular indeterminate color="primary" />
      <div class="text-caption text-medium-emphasis mt-2">正在加载订阅列表...</div>
    </div>

    <v-card
      v-else-if="!filteredItems.length"
      variant="outlined"
      rounded="lg"
      class="pa-8 text-center"
    >
      <v-avatar color="primary" variant="tonal" size="56" class="mb-3">
        <v-icon icon="mdi-bookmark-multiple-outline" size="28" />
      </v-avatar>
      <div class="text-subtitle-1 font-weight-bold mb-1">暂无匹配的独立订阅</div>
      <div class="text-caption text-medium-emphasis mb-4">
        点击右上角「新建订阅」创建关键词或影视追更规则，支持画质筛选与自动洗版升级。
      </div>
      <v-btn color="primary" variant="flat" size="small" prepend-icon="mdi-plus" @click="openEditor(null)">
        立即新建订阅
      </v-btn>
    </v-card>

    <!-- 订阅卡片列表 -->
    <v-row v-else dense>
      <v-col v-for="sub in filteredItems" :key="sub.id" cols="12" lg="6">
        <v-card variant="outlined" rounded="lg" class="h-100 d-flex flex-column">
          <v-card-text class="pa-3 flex-grow-1">
            <div class="d-flex ga-3">
              <!-- 海报缩略图 -->
              <v-avatar rounded="lg" size="68" color="surface-variant" class="flex-shrink-0">
                <v-img
                  v-if="sub.poster"
                  :src="proxyImageUrl(sub.poster)"
                  cover
                >
                  <template #error>
                    <div class="d-flex align-center justify-center fill-height">
                      <v-icon icon="mdi-movie-open-outline" color="medium-emphasis" />
                    </div>
                  </template>
                </v-img>
                <v-icon v-else icon="mdi-movie-open-outline" color="medium-emphasis" size="28" />
              </v-avatar>

              <div class="flex-grow-1 min-width-0">
                <div class="d-flex flex-wrap align-center justify-space-between ga-1 mb-1">
                  <div class="d-flex align-center ga-2 min-width-0">
                    <span class="text-subtitle-2 font-weight-bold text-truncate">
                      {{ sub.title }}
                    </span>
                    <v-chip size="x-small" :color="statusColor(resolveStatus(sub))" variant="tonal">
                      {{ statusLabel(resolveStatus(sub)) }}
                    </v-chip>
                  </div>
                  <v-switch
                    :model-value="resolveStatus(sub) === 'active'"
                    color="primary"
                    density="compact"
                    hide-details
                    :loading="togglingId === sub.id"
                    @update:model-value="(val) => handleToggleEnable(sub, val)"
                  />
                </div>

                <div v-if="sub.original_title" class="text-caption text-medium-emphasis text-truncate mb-1">
                  {{ sub.original_title }}
                </div>

                <!-- 标签区 -->
                <div class="d-flex flex-wrap ga-1 mb-2">
                  <v-chip size="x-small" variant="outlined">
                    {{ mediaTypeLabel(sub.media_type) }}
                  </v-chip>
                  <v-chip v-if="sub.year" size="x-small" variant="tonal">{{ sub.year }}</v-chip>
                  <v-chip v-if="sub.season" size="x-small" variant="tonal">
                    第 {{ sub.season }} 季
                  </v-chip>
                  <v-chip v-if="sub.tmdb_id" size="x-small" color="info" variant="tonal">
                    TMDB:{{ sub.tmdb_id }}
                  </v-chip>
                  <v-chip v-if="sub.douban_id" size="x-small" color="success" variant="tonal">
                    豆瓣:{{ sub.douban_id }}
                  </v-chip>
                  <v-chip
                    v-if="sub.quality_rules?.prefer_4k"
                    size="x-small"
                    color="amber-darken-2"
                    variant="tonal"
                  >
                    优先 4K
                  </v-chip>
                  <v-chip
                    v-if="sub.quality_rules?.prefer_remux"
                    size="x-small"
                    color="deep-purple"
                    variant="tonal"
                  >
                    优先 Remux
                  </v-chip>
                  <v-chip
                    v-if="sub.quality_rules?.upgrade_enabled"
                    size="x-small"
                    color="teal"
                    variant="tonal"
                  >
                    自动洗版
                  </v-chip>
                </div>

                <!-- 统计信息 -->
                <div class="d-flex flex-wrap ga-3 text-caption text-medium-emphasis">
                  <span>目录：{{ sub.target_path || "默认目录" }}</span>
                  <span>执行：{{ sub.run_count ?? 0 }} 次</span>
                  <span>命中：<strong>{{ sub.hit_count ?? 0 }}</strong></span>
                  <span>已转存：<strong class="text-success">{{ sub.transferred_count ?? 0 }}</strong></span>
                </div>
                <div class="text-caption text-medium-emphasis mt-1">
                  最近追更：{{ formatTimestamp(sub.last_run_at) }}
                  <span v-if="sub.last_error" class="text-error ml-2">{{ sub.last_error }}</span>
                </div>
              </div>
            </div>
          </v-card-text>

          <v-divider />

          <v-card-actions class="px-3 py-2 flex-wrap ga-1">
            <v-btn
              size="x-small"
              variant="tonal"
              color="primary"
              prepend-icon="mdi-play"
              :loading="runningId === sub.id"
              @click="handleRunOne(sub)"
            >
              立即追更
            </v-btn>
            <v-btn
              size="x-small"
              variant="tonal"
              color="info"
              prepend-icon="mdi-format-list-bulleted"
              @click="openHitsDialog(sub)"
            >
              命中历史
            </v-btn>
            <v-spacer />
            <v-btn
              size="x-small"
              icon="mdi-pencil-outline"
              variant="text"
              title="编辑订阅"
              @click="openEditor(sub)"
            />
            <v-btn
              size="x-small"
              icon="mdi-delete-outline"
              variant="text"
              color="error"
              title="删除订阅"
              :loading="deletingId === sub.id"
              @click="handleDelete(sub)"
            />
          </v-card-actions>
        </v-card>
      </v-col>
    </v-row>

    <div v-if="totalPages > 1" class="d-flex justify-center mt-4">
      <v-pagination
        v-model="page"
        :length="totalPages"
        :total-visible="7"
        density="comfortable"
        @update:model-value="fetchSubscriptions"
      />
    </div>

    <!-- ==================== 弹窗：新建 / 编辑订阅 ==================== -->
    <v-dialog v-model="editorDialog.open" max-width="720" scrollable>
      <v-card rounded="lg">
        <v-card-title class="text-subtitle-1 font-weight-bold">
          {{ editorDialog.isEdit ? "编辑独立订阅" : "新建独立订阅" }}
        </v-card-title>
        <v-divider />
        <v-card-text class="pa-4">
          <v-row dense>
            <v-col cols="12" sm="6">
              <v-text-field
                v-model="editorDialog.form.title"
                label="订阅标题（必填，纯片名）"
                placeholder="例如：流浪地球2"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="12" sm="6">
              <v-text-field
                v-model="editorDialog.form.original_title"
                label="原始标题（可选，用于英文/别名匹配）"
                placeholder="例如：The Wandering Earth II"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>

            <v-col cols="6" sm="3">
              <v-select
                v-model="editorDialog.form.media_type"
                :items="MEDIA_TYPE_OPTIONS"
                label="媒体类型"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="6" sm="3">
              <v-select
                v-model="editorDialog.form.status"
                :items="SUBSCRIPTION_STATUS_OPTIONS"
                label="订阅状态"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="6" sm="3">
              <v-text-field
                v-model.number="editorDialog.form.year"
                label="年份（后置过滤）"
                type="number"
                density="compact"
                variant="outlined"
                clearable
                hide-details="auto"
              />
            </v-col>
            <v-col cols="6" sm="3">
              <v-text-field
                v-model.number="editorDialog.form.season"
                label="季数（剧集）"
                type="number"
                min="1"
                density="compact"
                variant="outlined"
                clearable
                hide-details="auto"
              />
            </v-col>

            <v-col cols="6" sm="4">
              <v-text-field
                v-model.number="editorDialog.form.tmdb_id"
                label="TMDB ID（可选）"
                type="number"
                density="compact"
                variant="outlined"
                clearable
                hide-details="auto"
              />
            </v-col>
            <v-col cols="6" sm="4">
              <v-text-field
                v-model="editorDialog.form.douban_id"
                label="豆瓣 ID（可选）"
                density="compact"
                variant="outlined"
                clearable
                hide-details="auto"
              />
            </v-col>
            <v-col cols="12" sm="4">
              <v-text-field
                v-model="editorDialog.form.cron"
                label="独立 Cron（留空跟随全局）"
                placeholder="0 * * * *"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>

            <v-col cols="12" sm="6">
              <v-combobox
                v-model="editorDialog.form.keywords"
                label="自定义搜索关键词（回车添加，留空用标题）"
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
                v-model="editorDialog.form.exclude_keywords"
                label="排除关键词（回车添加，如 枪版、TC）"
                multiple
                chips
                closable-chips
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>

            <v-col cols="12" sm="6">
              <v-select
                v-model="editorDialog.form.sources"
                :items="SEARCH_SOURCE_OPTIONS"
                label="搜索源"
                multiple
                chips
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="12" sm="6">
              <v-select
                v-model="editorDialog.form.cloud_types"
                :items="CLOUD_TYPE_OPTIONS"
                label="网盘类型"
                multiple
                chips
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>

            <v-col cols="12" sm="5">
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
            <v-col cols="12" sm="5">
              <v-text-field
                v-model="editorDialog.form.target_path"
                label="目标保存目录"
                placeholder="/影视/电影"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="12" sm="2" class="d-flex align-center">
              <v-switch
                v-model="editorDialog.form.auto_transfer"
                label="自动转存"
                color="primary"
                density="compact"
                hide-details
              />
            </v-col>

            <!-- 画质与洗版规则 -->
            <v-col cols="12" class="mt-2">
              <v-card variant="tonal" color="primary" rounded="lg" class="pa-3">
                <div class="text-caption font-weight-bold mb-2 d-flex align-center ga-1">
                  <v-icon icon="mdi-quality-high" size="16" />
                  <span>画质偏好与自动洗版规则</span>
                </div>
                <v-row dense align="center">
                  <v-col cols="12" sm="4">
                    <v-select
                      v-model="editorDialog.form.quality_rules.min_quality"
                      :items="QUALITY_LEVEL_OPTIONS"
                      label="最低画质要求"
                      density="compact"
                      variant="outlined"
                      bg-color="surface"
                      hide-details
                    />
                  </v-col>
                  <v-col cols="6" sm="4">
                    <v-text-field
                      v-model.number="editorDialog.form.min_size_mb"
                      label="最小体积 (MB, 0不限)"
                      type="number"
                      min="0"
                      density="compact"
                      variant="outlined"
                      bg-color="surface"
                      hide-details
                    />
                  </v-col>
                  <v-col cols="6" sm="4">
                    <v-text-field
                      v-model.number="editorDialog.form.max_size_mb"
                      label="最大体积 (MB, 0不限)"
                      type="number"
                      min="0"
                      density="compact"
                      variant="outlined"
                      bg-color="surface"
                      hide-details
                    />
                  </v-col>
                  <v-col cols="12" class="d-flex flex-wrap ga-4 pt-2">
                    <v-checkbox
                      v-model="editorDialog.form.quality_rules.prefer_4k"
                      label="优先 4K / 2160p"
                      density="compact"
                      hide-details
                      color="primary"
                    />
                    <v-checkbox
                      v-model="editorDialog.form.quality_rules.prefer_remux"
                      label="优先 Remux / 蓝光原盘"
                      density="compact"
                      hide-details
                      color="primary"
                    />
                    <v-checkbox
                      v-model="editorDialog.form.quality_rules.upgrade_enabled"
                      label="开启自动洗版升级（发现更高画质或更多集数时自动转存）"
                      density="compact"
                      hide-details
                      color="primary"
                    />
                  </v-col>
                </v-row>
              </v-card>
            </v-col>
          </v-row>
        </v-card-text>
        <v-divider />
        <v-card-actions class="px-4 py-3">
          <v-spacer />
          <v-btn variant="text" size="small" @click="editorDialog.open = false">取消</v-btn>
          <v-btn
            color="primary"
            variant="flat"
            size="small"
            :loading="editorDialog.saving"
            @click="saveEditor"
          >
            保存订阅
          </v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>

    <!-- ==================== 弹窗：命中历史 ==================== -->
    <v-dialog v-model="hitsDialog.open" max-width="760" scrollable>
      <v-card rounded="lg">
        <v-card-title class="text-subtitle-1 font-weight-bold d-flex align-center justify-space-between">
          <span>命中历史 · {{ hitsDialog.sub?.title }}</span>
          <v-select
            v-model="hitsDialog.status"
            :items="hitStatusOptions"
            density="compact"
            variant="outlined"
            hide-details
            clearable
            placeholder="全部状态"
            style="max-width: 180px;"
            @update:model-value="fetchHits(1)"
          />
        </v-card-title>
        <v-divider />
        <v-card-text class="pa-3">
          <v-progress-linear v-if="hitsDialog.loading" indeterminate color="primary" class="mb-2" />
          <div v-if="!hitsDialog.items.length && !hitsDialog.loading" class="py-8 text-center text-caption text-medium-emphasis">
            暂无命中记录
          </div>
          <v-list v-else lines="two" density="compact">
            <template v-for="(hit, idx) in hitsDialog.items" :key="hit.id">
              <v-list-item>
                <v-list-item-title class="text-body-2 font-weight-medium d-flex flex-wrap align-center ga-2">
                  <span>{{ hit.title || hit.share_url }}</span>
                  <v-chip size="x-small" :color="hitStatusColor(hit.status)" variant="tonal">
                    {{ hitStatusLabel(hit.status) }}
                  </v-chip>
                </v-list-item-title>
                <v-list-item-subtitle class="text-caption mt-1">
                  来源：{{ hit.source || "-" }}
                  <span v-if="hit.size_text || hit.size_bytes" class="ml-2">
                    体积：{{ hit.size_text || formatBytes(hit.size_bytes) }}
                  </span>
                  <span v-if="hit.matched_keyword" class="ml-2">
                    匹配词：{{ hit.matched_keyword }}
                  </span>
                  <span class="ml-2">时间：{{ formatTimestamp(hit.first_seen_at || hit.created_at) }}</span>
                </v-list-item-subtitle>
              </v-list-item>
              <v-divider v-if="idx < hitsDialog.items.length - 1" />
            </template>
          </v-list>
        </v-card-text>
        <v-divider />
        <v-card-actions class="px-4 py-2">
          <span class="text-caption text-medium-emphasis">共 {{ hitsDialog.total }} 条命中</span>
          <v-spacer />
          <v-btn variant="text" size="small" @click="hitsDialog.open = false">关闭</v-btn>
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
import { createPanHubClient, extractErrorMessage, proxyImageUrl } from "../../api/http.js";
import {
  CLOUD_TYPE_OPTIONS,
  MEDIA_TYPE_OPTIONS,
  QUALITY_LEVEL_OPTIONS,
  SEARCH_SOURCE_OPTIONS,
  SUBSCRIPTION_STATUS_OPTIONS,
  formatBytes,
  formatTimestamp,
} from "../../config/fields.js";
import { useSnackbar } from "../../composables/useSnackbar.js";

const props = defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: "PanHub" },
});

const { snackbar, success, error: showError, warning } = useSnackbar();

const loading = ref(false);
const runningAll = ref(false);
const runningId = ref("");
const togglingId = ref("");
const deletingId = ref("");

const items = ref([]);
const total = ref(0);
const page = ref(1);
const pageSize = 20;
const accounts = ref([]);

const filters = reactive({
  keyword: "",
  status: "all",
});

const hitStatusOptions = [
  { title: "新命中", value: "new" },
  { title: "已转存", value: "transferred" },
  { title: "重复跳过", value: "skipped_duplicate" },
  { title: "画质不足跳过", value: "skipped_lower_quality" },
  { title: "转存失败", value: "failed" },
];

function createEmptySubForm() {
  return {
    id: "",
    title: "",
    original_title: "",
    media_type: "movie",
    status: "active",
    year: null,
    season: null,
    tmdb_id: null,
    douban_id: "",
    keywords: [],
    exclude_keywords: [],
    sources: ["pansou", "tg_channel"],
    cloud_types: ["115"],
    account_id: "",
    target_path: "",
    auto_transfer: true,
    cron: "",
    min_size_mb: 0,
    max_size_mb: 0,
    quality_rules: {
      prefer_4k: true,
      prefer_remux: false,
      min_quality: "",
      upgrade_enabled: true,
    },
  };
}

const editorDialog = reactive({
  open: false,
  isEdit: false,
  saving: false,
  form: createEmptySubForm(),
});

const hitsDialog = reactive({
  open: false,
  loading: false,
  sub: null,
  status: null,
  items: [],
  total: 0,
});

const accountItems = computed(() =>
  accounts.value.map((a) => ({
    title: `${a.name || a.id} (${a.provider || "p115"})`,
    value: a.id,
  })),
);

const filteredItems = computed(() => {
  if (filters.status === "all") return items.value;
  return items.value.filter((sub) => resolveStatus(sub) === filters.status);
});

const totalPages = computed(() => Math.max(1, Math.ceil((total.value || 0) / pageSize)));

function getClient() {
  return createPanHubClient(props.api, props.pluginId);
}

function resolveStatus(sub) {
  if (sub.status) return sub.status;
  return sub.enabled === false ? "paused" : "active";
}

function statusColor(status) {
  const map = { active: "success", paused: "warning", completed: "info" };
  return map[status] || "default";
}

function statusLabel(status) {
  const map = { active: "追更中", paused: "已暂停", completed: "已完成" };
  return map[status] || status;
}

function mediaTypeLabel(type) {
  if (type === "movie") return "电影";
  if (type === "tv") return "剧集";
  return "混合";
}

function hitStatusColor(status) {
  const map = {
    transferred: "success",
    new: "info",
    skipped_duplicate: "default",
    skipped_lower_quality: "warning",
    failed: "error",
  };
  return map[status] || "default";
}

function hitStatusLabel(status) {
  const map = {
    transferred: "已转存",
    new: "新命中",
    skipped_duplicate: "重复跳过",
    skipped_lower_quality: "画质不足跳过",
    failed: "失败",
  };
  return map[status] || status || "未知";
}

async function fetchAccounts() {
  try {
    const data = await getClient().get("transfer/options");
    accounts.value = Array.isArray(data.accounts) ? data.accounts : [];
  } catch {
    accounts.value = [];
  }
}

async function fetchSubscriptions(targetPage = page.value) {
  page.value = typeof targetPage === "number" ? targetPage : 1;
  loading.value = true;
  try {
    const params = { page: page.value, page_size: pageSize };
    if (filters.keyword?.trim()) params.keyword = filters.keyword.trim();
    const data = await getClient().get("subscriptions", params);
    items.value = Array.isArray(data.items) ? data.items : [];
    total.value = data.total ?? items.value.length;
  } catch (err) {
    showError(extractErrorMessage(err, "加载订阅列表失败"));
  } finally {
    loading.value = false;
  }
}

function openEditor(sub) {
  if (!sub) {
    editorDialog.isEdit = false;
    editorDialog.form = createEmptySubForm();
  } else {
    editorDialog.isEdit = true;
    editorDialog.form = {
      ...createEmptySubForm(),
      ...sub,
      status: resolveStatus(sub),
      keywords: Array.isArray(sub.keywords) ? [...sub.keywords] : [],
      exclude_keywords: Array.isArray(sub.exclude_keywords) ? [...sub.exclude_keywords] : [],
      sources: Array.isArray(sub.sources) && sub.sources.length ? [...sub.sources] : ["pansou", "tg_channel"],
      cloud_types: Array.isArray(sub.cloud_types) && sub.cloud_types.length ? [...sub.cloud_types] : ["115"],
      quality_rules: {
        prefer_4k: false,
        prefer_remux: false,
        min_quality: "",
        upgrade_enabled: true,
        ...(sub.quality_rules || {}),
      },
    };
  }
  editorDialog.open = true;
}

async function saveEditor() {
  const title = String(editorDialog.form.title || "").trim();
  if (!title) {
    warning("请输入订阅标题");
    return;
  }
  editorDialog.saving = true;
  try {
    const f = editorDialog.form;
    const payload = {
      title,
      original_title: String(f.original_title || "").trim(),
      media_type: f.media_type || "movie",
      status: f.status || "active",
      enabled: f.status === "active",
      year: f.year ? Number(f.year) : null,
      season: f.season ? Number(f.season) : null,
      tmdb_id: f.tmdb_id ? Number(f.tmdb_id) : null,
      douban_id: f.douban_id ? String(f.douban_id).trim() : null,
      keywords: f.keywords || [],
      exclude_keywords: f.exclude_keywords || [],
      sources: f.sources?.length ? f.sources : ["pansou", "tg_channel"],
      cloud_types: f.cloud_types?.length ? f.cloud_types : ["115"],
      account_id: f.account_id || "",
      target_path: f.target_path?.trim() || "",
      auto_transfer: Boolean(f.auto_transfer),
      cron: String(f.cron || "").trim(),
      min_size_mb: Number(f.min_size_mb || 0),
      max_size_mb: Number(f.max_size_mb || 0),
      quality_rules: { ...f.quality_rules },
    };

    if (editorDialog.isEdit && f.id) {
      await getClient().post(`subscriptions/${f.id}`, payload);
      success("订阅已更新");
    } else {
      await getClient().post("subscriptions", payload);
      success("订阅已创建");
    }
    editorDialog.open = false;
    await fetchSubscriptions();
  } catch (err) {
    showError(extractErrorMessage(err, "保存订阅失败"));
  } finally {
    editorDialog.saving = false;
  }
}

async function handleToggleEnable(sub, active) {
  togglingId.value = sub.id;
  try {
    const nextStatus = active ? "active" : "paused";
    await getClient().post(`subscriptions/${sub.id}`, {
      status: nextStatus,
      enabled: active,
    });
    success(active ? `已恢复订阅「${sub.title}」` : `已暂停订阅「${sub.title}」`);
    await fetchSubscriptions();
  } catch (err) {
    showError(extractErrorMessage(err, "更新订阅状态失败"));
  } finally {
    togglingId.value = "";
  }
}

async function handleRunOne(sub) {
  runningId.value = sub.id;
  try {
    const res = await getClient().post(`subscriptions/${sub.id}/run`, { force: true });
    const run = res.run || res;
    success(
      `「${sub.title}」追更完成：搜索 ${run.searched ?? 0}，命中 ${run.matched ?? 0}，转存 ${run.transferred ?? 0}`,
    );
    await fetchSubscriptions();
  } catch (err) {
    showError(extractErrorMessage(err, "执行追更失败"));
  } finally {
    runningId.value = "";
  }
}

async function handleRunAll() {
  runningAll.value = true;
  try {
    const res = await getClient().post("subscriptions/run", { force: false });
    success(
      `批量追更完成：共搜索 ${res.total_searched ?? 0}，命中 ${res.total_matched ?? 0}，转存 ${res.total_transferred ?? 0}`,
    );
    await fetchSubscriptions();
  } catch (err) {
    showError(extractErrorMessage(err, "批量追更失败"));
  } finally {
    runningAll.value = false;
  }
}

async function handleDelete(sub) {
  deletingId.value = sub.id;
  try {
    await getClient().del(`subscriptions/${sub.id}`);
    success(`已删除订阅「${sub.title}」`);
    await fetchSubscriptions();
  } catch (err) {
    showError(extractErrorMessage(err, "删除订阅失败"));
  } finally {
    deletingId.value = "";
  }
}

async function openHitsDialog(sub) {
  hitsDialog.sub = sub;
  hitsDialog.status = null;
  hitsDialog.items = [];
  hitsDialog.total = 0;
  hitsDialog.open = true;
  await fetchHits(1);
}

async function fetchHits(targetPage = 1) {
  if (!hitsDialog.sub?.id) return;
  hitsDialog.loading = true;
  try {
    const params = { page: targetPage, page_size: 50 };
    if (hitsDialog.status) params.status = hitsDialog.status;
    const data = await getClient().get(`subscriptions/${hitsDialog.sub.id}/hits`, params);
    hitsDialog.items = Array.isArray(data.items) ? data.items : [];
    hitsDialog.total = data.total ?? hitsDialog.items.length;
  } catch (err) {
    showError(extractErrorMessage(err, "获取命中历史失败"));
  } finally {
    hitsDialog.loading = false;
  }
}

onMounted(() => {
  fetchAccounts();
  fetchSubscriptions(1);
});
</script>

<style scoped>
.min-width-0 {
  min-width: 0;
}
</style>
