<template>
  <div class="panhub-subscriptions panhub-ui">
    <!-- 精简工具条 -->
    <div class="ph-card pa-3 mb-4">
      <div class="ph-sub-types mb-3" role="group" aria-label="订阅类型">
        <button
          v-for="type in visibleTypes"
          :key="type.value"
          type="button"
          class="ph-sub-type"
          :aria-pressed="selectedType === type.value"
          @click="selectType(type.value)"
        >
          <v-icon :icon="type.icon" size="16" aria-hidden="true" />
          {{ type.title }}
          <span class="ph-sub-type-count">{{ typeItems[type.value].length }}</span>
        </button>
      </div>
      <div class="d-flex flex-wrap align-center justify-space-between ga-3">
        <div class="d-flex flex-wrap align-center ga-2 flex-grow-1">
          <v-text-field
            v-model="filters.keyword"
            placeholder="搜索订阅标题或关键词"
            aria-label="搜索订阅标题或关键词"
            prepend-inner-icon="mdi-magnify"
            density="compact"
            variant="outlined"
            clearable
            hide-details="auto"
            style="min-width: 220px; max-width: 340px;"
            @keyup.enter="fetchSubscriptions(1)"
          />

          <div class="d-flex flex-wrap align-center ga-1">
            <button
              v-for="opt in statusFilterOptions"
              :key="opt.value"
              type="button"
              class="ph-chip"
              :class="{ 'ph-chip--active': filters.status === opt.value }"
              @click="onStatusFilterChange(opt.value)"
            >
              {{ opt.label }}
            </button>
          </div>
        </div>

        <div class="d-flex align-center ga-2">
          <v-btn
            size="small"
            variant="tonal"
            color="success"
            prepend-icon="mdi-play-circle-outline"
            :loading="runningAll"
            @click="handleRunAll"
          >
            全部追更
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
        </div>
      </div>
    </div>

    <!-- 列表状态 -->
    <div v-if="loading" class="py-12 text-center">
      <v-progress-circular indeterminate color="primary" size="38" />
      <div class="text-caption text-medium-emphasis mt-2">正在加载追更订阅...</div>
    </div>

    <div v-else-if="!pageItems.length" class="ph-card pa-8 text-center">
      <v-avatar color="primary" variant="tonal" size="52" class="mb-3">
        <v-icon icon="mdi-bookmark-multiple-outline" size="26" />
      </v-avatar>
      <div class="text-subtitle-1 font-weight-bold mb-1">暂无{{ mediaTypeLabel(selectedType) }}订阅</div>
      <div class="text-caption text-medium-emphasis mb-4">
        可直接在「网盘榜单」点击订阅，或在此手动创建追更规则。
      </div>
      <v-btn color="primary" variant="flat" size="small" prepend-icon="mdi-plus" @click="openEditor(null)">
        新建订阅
      </v-btn>
    </div>

    <!-- 订阅卡片列表 -->
    <v-row v-else dense>
      <v-col v-for="sub in pageItems" :key="sub.id" cols="12" lg="6">
        <article class="ph-card h-100 d-flex flex-column" :aria-label="sub.title">
          <div class="pa-3 flex-grow-1">
            <div class="d-flex ga-3">
              <!-- 海报缩略图 -->
              <div class="ph-sub-poster flex-shrink-0">
                <img
                  v-if="sub.poster && !brokenPosters[sub.id]"
                  :src="buildPosterProxyUrl(sub.poster, pluginId)"
                  :alt="sub.title"
                  loading="lazy"
                  class="ph-sub-poster-img"
                  @error="brokenPosters[sub.id] = true"
                />
                <v-icon v-else icon="mdi-movie-open-outline" color="medium-emphasis" size="24" />
              </div>

              <div class="flex-grow-1 ph-min-w-0">
                <div class="d-flex align-center justify-space-between ga-2 mb-1">
                  <h3 class="text-subtitle-2 font-weight-bold text-truncate" :title="sub.title">{{ sub.title }}</h3>
                  <v-switch
                    :model-value="resolveStatus(sub) === 'active'"
                    :aria-label="`启用${sub.title}追更`"
                    color="primary"
                    density="compact"
                    hide-details
                    inset
                    :loading="togglingId === sub.id"
                    @update:model-value="(val) => handleToggleEnable(sub, val)"
                  />
                </div>

                <!-- 精简标签区 -->
                <div class="d-flex flex-wrap ga-1 mb-2">
                  <v-chip size="x-small" variant="outlined">{{ mediaTypeLabel(sub.media_type) }}</v-chip>
                  <v-chip v-if="sub.media_type === 'tv' && sub.season" size="x-small" variant="tonal">第 {{ sub.season }} 季</v-chip>
                  <v-chip size="x-small" :color="statusColor(resolveStatus(sub))" variant="tonal">
                    {{ statusLabel(resolveStatus(sub)) }}
                  </v-chip>
                  <v-chip v-if="sub.year" size="x-small" variant="tonal">{{ sub.year }}</v-chip>
                  <v-chip
                    v-if="sub.quality_rules?.prefer_4k"
                    size="x-small"
                    color="amber-darken-2"
                    variant="tonal"
                  >
                    4K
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

                <div v-if="sub.media_type === 'tv'" class="ph-episode-summary mb-2">
                  <v-icon icon="mdi-playlist-check" size="16" aria-hidden="true" />
                  <strong>{{ episodeProgressLabel(sub) }}</strong>
                  <span v-if="!episodeTotal(sub)">总集数待获取</span>
                  <span v-if="episodeStart(sub) > 1">{{ episodeRangeLabel(sub) }}</span>
                </div>

                <!-- 统计摘要 -->
                <div class="d-flex flex-wrap ga-3 text-caption text-medium-emphasis">
                  <span class="ph-sub-path" :title="sub.target_path || undefined">目录：{{ sub.target_path || "默认目录" }}</span>
                  <span>命中 <strong>{{ sub.hit_count ?? 0 }}</strong></span>
                  <span>已转存 <strong class="text-success">{{ sub.transferred_count ?? 0 }}</strong></span>
                  <span v-if="sub.last_run_at">{{ formatTimestamp(sub.last_run_at) }}</span>
                </div>
                <div
                  v-if="sub.last_error"
                  class="text-caption text-error mt-1 cursor-pointer"
                  :class="{ 'text-truncate': !expandedErrors[sub.id] }"
                  :title="expandedErrors[sub.id] ? '点击收起' : '点击展开完整报错'"
                  @click="expandedErrors[sub.id] = !expandedErrors[sub.id]"
                >
                  {{ sub.last_error }}
                </div>
              </div>
            </div>
          </div>

          <v-divider />

          <div class="px-3 py-2 d-flex flex-wrap align-center ga-1">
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
              variant="text"
              prepend-icon="mdi-format-list-bulleted"
              @click="openHitsDialog(sub)"
            >
              命中记录
            </v-btn>
            <div class="d-flex ga-1 ml-auto">
              <v-btn class="ph-icon-action" icon="mdi-pencil-outline" variant="text"
                title="编辑订阅" aria-label="编辑订阅" @click="openEditor(sub)" />
              <v-btn class="ph-icon-action" icon="mdi-delete-outline" variant="text" color="error"
                title="删除订阅" aria-label="删除订阅" :loading="deletingId === sub.id"
                @click="requestDelete(sub)" />
            </div>
          </div>
        </article>
      </v-col>
    </v-row>

    <div v-if="!loading && totalPages > 1" class="d-flex justify-center mt-5">
      <v-pagination
        v-model="page"
        :length="totalPages"
        :total-visible="5"
        density="compact"
      />
    </div>

    <!-- ==================== 弹窗：新建 / 编辑订阅 ==================== -->
    <v-dialog v-model="editorDialog.open" max-width="640" scrollable :aria-labelledby="editorId('heading')">
      <v-card rounded="lg" class="panhub-ui ph-sub-editor">
        <v-card-title class="text-subtitle-1 font-weight-bold d-flex align-center justify-space-between px-4 py-2">
          <span :id="editorId('heading')">{{ editorDialog.original ? "编辑追更订阅" : "新建追更订阅" }}</span>
          <v-btn class="ph-icon-action" icon="mdi-close" variant="text" title="关闭编辑器"
            aria-label="关闭编辑器" @click="editorDialog.open = false" />
        </v-card-title>
        <v-divider />
        <v-card-text class="pa-4">
          <v-row dense class="ph-sub-editor-grid">
            <v-col cols="12" sm="6">
              <label :for="editorId('title')" class="ph-sub-field-label">订阅标题</label>
              <v-text-field
                :id="editorId('title')"
                v-model="editorDialog.form.title"
                placeholder="例如：流浪地球2"
                density="compact"
                variant="outlined"
                hide-details="auto"
              />
            </v-col>
            <v-col cols="6" sm="3">
              <label :for="editorId('year')" class="ph-sub-field-label">年份</label>
              <v-text-field
                :id="editorId('year')"
                v-model.number="editorDialog.form.year"
                type="number"
                density="compact"
                variant="outlined"
                clearable
                hide-details="auto"
              />
            </v-col>
            <v-col cols="6" sm="3">
              <label :for="editorId('media-type')" class="ph-sub-field-label">媒体类型</label>
              <v-text-field v-if="editorDialog.original" :id="editorId('media-type')"
                :model-value="mediaTypeLabel(editorDialog.form.media_type)" readonly
                density="compact" variant="outlined" hide-details="auto" />
              <v-select v-else :id="editorId('media-type')" v-model="editorDialog.form.media_type"
                :items="editorTypes" density="compact" variant="outlined" hide-details="auto" />
            </v-col>

            <v-col v-if="editorDialog.form.media_type === 'tv'" cols="12">
              <div class="ph-section-card">
                <v-row dense>
                  <v-col cols="4" sm="3">
                    <label :for="editorId('season')" class="ph-sub-field-label">季数</label>
                    <v-text-field :id="editorId('season')" v-model.number="editorDialog.form.season"
                      type="number" min="1" density="compact" variant="outlined" clearable hide-details="auto" />
                  </v-col>
                  <v-col cols="8" sm="4">
                    <div class="ph-sub-field-label">TMDB 总集数</div>
                    <div class="ph-sub-total" :class="{ 'text-medium-emphasis': !editorEpisodeTotal }">
                      {{ editorEpisodeTotal ? `共 ${editorEpisodeTotal} 集` : '保存后自动获取' }}
                    </div>
                  </v-col>
                  <v-col cols="12" sm="5">
                    <label :for="editorId('start-episode')" class="ph-sub-field-label">订阅开始集数</label>
                    <v-text-field
                      :id="editorId('start-episode')"
                      v-model.number="editorDialog.form.start_episode"
                      type="number"
                      min="1"
                      :max="editorEpisodeTotal || undefined"
                      step="1"
                      density="compact"
                      variant="outlined"
                      persistent-hint
                      :hint="editorEpisodeTotal ? `范围：1 ~ ${editorEpisodeTotal}；默认 1 表示全剧订阅` : '默认 1 表示全剧订阅'"
                      :error-messages="startEpisodeError"
                    />
                  </v-col>
                </v-row>
              </div>
            </v-col>

            <v-col cols="12">
              <label :for="editorId('path')" class="ph-sub-field-label">保存目录（可选）</label>
              <div class="ph-sub-directory">
                <v-text-field
                  :id="editorId('path')"
                  v-model="editorDialog.form.target_path"
                  placeholder="留空使用全局转存目录"
                  prepend-inner-icon="mdi-folder-outline"
                  density="compact"
                  variant="outlined"
                  hide-details="auto"
                  class="flex-grow-1"
                />
                <v-btn
                  size="small"
                  variant="tonal"
                  color="primary"
                  prepend-icon="mdi-folder-open-outline"
                  class="ph-sub-browse"
                  aria-label="浏览网盘目录"
                  :disabled="!selectedEditorAccount"
                  @click="dirPickerOpen = true"
                >
                  浏览
                </v-btn>
              </div>
            </v-col>
            <v-col cols="12">
              <div class="ph-switch-row">
                <div class="ph-switch-row__text">
                  <div :id="editorId('enabled')" class="ph-switch-row__title">启用订阅</div>
                  <div class="ph-switch-row__desc">
                    {{ editorDialog.original && resolveStatus(editorDialog.original) === 'completed'
                      ? '此订阅已完成，可以重新启用。' : '关闭后暂停自动追更，已转存文件不受影响。' }}
                  </div>
                </div>
                <div class="ph-switch-row__control">
                  <v-switch v-model="editorDialog.form.enabled" :aria-labelledby="editorId('enabled')"
                    color="primary" density="compact" hide-details inset />
                </div>
              </div>
              <div class="ph-switch-row">
                <div class="ph-switch-row__text">
                  <div :id="editorId('upgrade')" class="ph-switch-row__title">自动洗版升级</div>
                  <div :id="editorId('upgrade-hint')" class="ph-switch-row__desc">
                    <template v-if="editorDialog.form.media_type === 'movie'">默认不洗版，转存成功后自动结束订阅；</template>
                    开启洗版后，发现更高画质会额外转存。
                  </div>
                </div>
                <div class="ph-switch-row__control">
                  <v-switch v-model="editorDialog.form.upgrade_enabled" :aria-labelledby="editorId('upgrade')"
                    :aria-describedby="editorId('upgrade-hint')" color="primary" density="compact" hide-details inset />
                </div>
              </div>
              <p class="text-caption text-medium-emphasis mt-2 px-1">
                自动选片优先 Remux、HDR 和 4K；同一画质档位优先较大的文件。
              </p>
            </v-col>
          </v-row>
        </v-card-text>
        <v-divider />
        <v-card-actions class="px-4 py-2">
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

    <DirectoryPickerDialog
      v-model="dirPickerOpen"
      :api="api"
      :plugin-id="pluginId"
      mode="cloud"
      :account-id="selectedEditorAccount?.id || ''"
      :account-name="selectedEditorAccount?.name || ''"
      :provider="selectedEditorAccount?.provider || 'p115'"
      :initial-path="editorDialog.form.target_path || '/'"
      :initial-cid="editorTargetCid || '0'"
      title="选择订阅目标网盘目录"
      @select="onEditorDirSelected"
    />

    <!-- ==================== 弹窗：命中记录 ==================== -->
    <v-dialog v-model="hitsDialog.open" max-width="820" scrollable>
      <v-card rounded="lg" class="panhub-ui">
        <v-card-title class="text-subtitle-1 font-weight-bold d-flex align-center justify-space-between px-4 py-2">
          <span class="text-truncate">命中记录 · {{ hitsDialog.sub?.title }}</span>
          <div class="d-flex align-center ga-2">
            <v-select
              v-model="hitsDialog.status"
              :items="hitStatusOptions"
              density="compact"
              variant="outlined"
              hide-details="auto"
              clearable
              placeholder="全部状态"
              style="width: 150px;"
              @update:model-value="fetchHits(1)"
            />
            <v-btn class="ph-icon-action" icon="mdi-close" variant="text" title="关闭命中记录"
              aria-label="关闭命中记录" @click="hitsDialog.open = false" />
          </div>
        </v-card-title>
        <v-divider />
        <v-card-text class="pa-0" style="min-height: 240px; max-height: 58vh;">
          <v-progress-linear v-if="hitsDialog.loading" indeterminate color="primary" />
          <div v-if="!hitsDialog.items.length && !hitsDialog.loading" class="py-10 text-center text-caption text-medium-emphasis">
            暂无命中记录
          </div>
          <v-list v-else lines="two" density="compact" class="py-0">
            <template v-for="(hit, idx) in hitsDialog.items" :key="hit.id">
              <v-list-item class="ph-share-row px-4 py-2" :class="{ 'ph-share-row--invalid': isInvalid(hit) }">
                <v-list-item-title class="text-body-2 font-weight-medium d-flex flex-wrap align-center ga-2">
                  <span class="ph-share-url">{{ hit.title || hit.share_url }}</span>
                  <LinkCheckBadge :verdict="statusFor(hit)" />
                  <v-chip size="x-small" :color="hitStatusColor(hit.status)" variant="tonal">
                    {{ hitStatusLabel(hit.status) }}
                  </v-chip>
                </v-list-item-title>
                <v-list-item-subtitle class="text-caption mt-1">
                  <span>来源：{{ hit.source || "-" }}</span>
                  <span v-if="hit.size_text || hit.size_bytes" class="ml-3">
                    {{ hit.size_text || formatBytes(hit.size_bytes) }}
                  </span>
                  <span class="ml-3">{{ formatTimestamp(hit.first_seen_at || hit.created_at) }}</span>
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

    <ConfirmDialog
      v-model="confirmDelete.open"
      title="确认删除追更订阅"
      :message="`确定要删除追更订阅「${confirmDelete.sub?.title || ''}」吗？`"
      warning-text="删除后将停止该片的自动检索与转存，且不可恢复。"
      confirm-text="确认删除"
      color="error"
      icon="mdi-delete-alert-outline"
      :loading="Boolean(deletingId)"
      @confirm="confirmDeleteSub"
    />

    <v-snackbar v-model="snackbar.show" :color="snackbar.color" :timeout="snackbar.timeout" location="top">
      {{ snackbar.text }}
    </v-snackbar>
  </div>
</template>

<script setup>
import { computed, getCurrentInstance, onDeactivated, onMounted, onScopeDispose, reactive, ref, watch } from "vue";
import LinkCheckBadge from "../LinkCheckBadge.vue";
import { useLinkChecks } from "../../composables/useLinkChecks.js";
import {
  buildPosterProxyUrl,
  createPanHubClient,
  extractErrorMessage,
} from "../../api/http.js";
import { formatBytes, formatTimestamp } from "../../config/fields.js";
import { useSnackbar } from "../../composables/useSnackbar.js";
import DirectoryPickerDialog from "../dialogs/DirectoryPickerDialog.vue";
import ConfirmDialog from "../dialogs/ConfirmDialog.vue";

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
const selectedType = ref("movie");
const page = ref(1);
const pageSize = 20;
const requestPageSize = 500;
let listSeq = 0;
const accounts = ref([]);
const defaultAccountId = ref("");
const dirPickerOpen = ref(false);
const editorTargetCid = ref("0");
const brokenPosters = reactive({});
const expandedErrors = reactive({});
const confirmDelete = reactive({
  open: false,
  sub: null,
});

const filters = reactive({
  keyword: "",
  status: "all",
});

const statusFilterOptions = [
  { value: "all", label: "全部" },
  { value: "active", label: "追更中" },
  { value: "paused", label: "已暂停" },
  { value: "completed", label: "已完成" },
];

const subscriptionTypes = [
  { value: "movie", title: "电影", icon: "mdi-movie-outline" },
  { value: "tv", title: "电视剧", icon: "mdi-television" },
  { value: "mixed", title: "混合", icon: "mdi-playlist-play" },
];

const hitStatusOptions = [
  { title: "新命中", value: "new" },
  { title: "已转存", value: "transferred" },
  { title: "重复跳过", value: "skipped_duplicate" },
  { title: "画质不足", value: "skipped_lower_quality" },
  { title: "转存失败", value: "failed" },
];

const editorPrefix = `ph-sub-editor-${getCurrentInstance().uid}`;
const editorId = (field) => `${editorPrefix}-${field}`;

function createEmptySubForm(mediaType = "movie") {
  return {
    title: "", year: null, media_type: mediaType, season: null, start_episode: 1,
    target_path: "", enabled: true, upgrade_enabled: false,
  };
}

const editorDialog = reactive({
  open: false,
  original: null,
  saving: false,
  form: createEmptySubForm(),
});

const editorEpisodeTotal = computed(() => {
  // The stored TMDB total is for the original season, not an edited season number.
  const original = editorDialog.original;
  return original && Number(editorDialog.form.season || 1) === Number(original.season || 1)
    ? episodeTotal(original) : 0;
});
const startEpisodeError = computed(() => {
  if (editorDialog.form.media_type !== "tv") return "";
  const start = Number(editorDialog.form.start_episode);
  if (!Number.isInteger(start) || start < 1) return "请输入不小于 1 的整数";
  if (editorEpisodeTotal.value && start > editorEpisodeTotal.value) return `开始集数不得超过 ${editorEpisodeTotal.value}`;
  return "";
});

const editorTypes = subscriptionTypes.filter(({ value }) => value !== "mixed");

const hitsDialog = reactive({
  open: false,
  loading: false,
  sub: null,
  status: null,
  items: [],
  total: 0,
});

const selectedEditorAccount = computed(() => {
  const id = editorDialog.original?.account_id || defaultAccountId.value;
  return (id ? accounts.value.find((a) => a.id === id) : accounts.value[0]) || null;
});

function onEditorDirSelected(sel) {
  if (!sel) return;
  editorDialog.form.target_path = sel.path || "/";
  editorTargetCid.value = sel.cid || "0";
}

const typeItems = computed(() => {
  const groups = { movie: [], tv: [], mixed: [] };
  for (const sub of items.value) {
    if (filters.status !== "all" && resolveStatus(sub) !== filters.status) continue;
    const type = sub.media_type || "movie";
    (Object.hasOwn(groups, type) ? groups[type] : groups.mixed).push(sub);
  }
  return groups;
});
// 已有混合规则仍可管理，但新建默认只提供电影与电视剧。
const visibleTypes = computed(() => subscriptionTypes.filter(({ value }) =>
  value !== "mixed" || typeItems.value.mixed.length || selectedType.value === "mixed",
));
const selectedItems = computed(() => typeItems.value[selectedType.value]);
const totalPages = computed(() => Math.max(1, Math.ceil(selectedItems.value.length / pageSize)));
const pageItems = computed(() => selectedItems.value.slice((page.value - 1) * pageSize, page.value * pageSize));

function selectType(type) {
  if (type === selectedType.value) return;
  selectedType.value = type;
  page.value = 1;
}

function onStatusFilterChange(statusVal) {
  if (filters.status === statusVal) return;
  filters.status = statusVal;
  fetchSubscriptions(1);
}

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

function episodeTotal(sub) {
  return sub.total_episodes > 0 ? sub.total_episodes : 0;
}

function episodeStart(sub) {
  return sub.start_episode > 1 ? sub.start_episode : 1;
}

function episodeProgressLabel(sub) {
  const total = episodeTotal(sub);
  const targetCount = Math.max(0, total - episodeStart(sub) + 1);
  return `已收 ${sub.collected_episodes ?? 0}${total ? ` / ${targetCount}` : ""} 集`;
}

function episodeRangeLabel(sub) {
  const start = episodeStart(sub);
  const total = episodeTotal(sub);
  if (!total) return `从第 ${start} 集起`;
  const range = start < total ? `第 ${start}–${total} 集` : `从第 ${start} 集起`;
  return `${range} · 共 ${total} 集`;
}

function statusLabel(status) {
  const map = { active: "追更中", paused: "已暂停", completed: "已完成" };
  return map[status] || status;
}

function mediaTypeLabel(type) {
  return subscriptionTypes.find(({ value }) => value === (type || "movie"))?.title || "混合";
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
    skipped_lower_quality: "画质不足",
    failed: "失败",
  };
  return map[status] || status || "未知";
}

async function fetchAccounts() {
  try {
    const data = await getClient().get("transfer/options");
    accounts.value = Array.isArray(data.accounts) ? data.accounts : [];
    defaultAccountId.value = data.default_account_id || "";
  } catch {
    accounts.value = [];
    defaultAccountId.value = "";
  }
}

async function fetchSubscriptions(targetPage = page.value) {
  const seq = ++listSeq;
  page.value = targetPage;
  loading.value = true;
  try {
    const client = getClient();
    const params = { page_size: requestPageSize };
    if (filters.keyword?.trim()) params.keyword = filters.keyword.trim();
    if (filters.status !== "all") params.status = filters.status;
    // 现有 API 不能按媒体类型过滤；先读完匹配结果，再按类型计数、分页。
    const result = [];
    for (let requestPage = 1; ; requestPage++) {
      const data = await client.get("subscriptions", { ...params, page: requestPage });
      if (seq !== listSeq) return;
      const batch = Array.isArray(data.items) ? data.items : [];
      result.push(...batch);
      if (!batch.length || result.length >= (data.total ?? result.length)) break;
    }
    items.value = result;
    page.value = Math.min(page.value, totalPages.value);
  } catch (err) {
    if (seq === listSeq) showError(extractErrorMessage(err, "加载订阅列表失败"));
  } finally {
    if (seq === listSeq) loading.value = false;
  }
}

function openEditor(sub) {
  editorDialog.original = sub || null;
  editorDialog.form = sub ? {
    title: sub.title,
    year: sub.year ?? null,
    media_type: sub.media_type || "movie",
    season: sub.season ?? null,
    start_episode: episodeStart(sub),
    target_path: sub.target_path || "",
    enabled: resolveStatus(sub) === "active",
    upgrade_enabled: Boolean(sub.quality_rules?.upgrade_enabled),
  } : createEmptySubForm(selectedType.value === "tv" ? "tv" : "movie");
  editorTargetCid.value = "0";
  editorDialog.open = true;
}

async function saveEditor() {
  const title = String(editorDialog.form.title || "").trim();
  if (!title) {
    warning("请输入订阅标题");
    return;
  }
  if (startEpisodeError.value) {
    warning(startEpisodeError.value);
    return;
  }
  editorDialog.saving = true;
  try {
    const f = editorDialog.form;
    const original = editorDialog.original;
    const payload = { title, year: f.year ? Number(f.year) : null, target_path: f.target_path?.trim() || "" };
    if (f.media_type === "tv") {
      payload.season = f.season ? Number(f.season) : null;
      payload.start_episode = Number(f.start_episode);
    }

    if (original) {
      // The update endpoint merges both the subscription patch and nested quality rules.
      // Do not overwrite hidden fields or change a completed status when the switch was untouched.
      if (f.enabled !== (resolveStatus(original) === "active")) {
        payload.enabled = f.enabled;
        payload.status = f.enabled ? "active" : "paused";
      }
      if (f.upgrade_enabled !== Boolean(original.quality_rules?.upgrade_enabled)) {
        payload.quality_rules = { upgrade_enabled: f.upgrade_enabled };
      }
      await getClient().post(`subscriptions/${original.id}`, payload);
      success("订阅已更新");
    } else {
      await getClient().post("subscriptions", {
        ...payload,
        media_type: f.media_type,
        enabled: f.enabled,
        status: f.enabled ? "active" : "paused",
        quality_rules: { prefer_4k: true, prefer_remux: f.media_type === "movie", upgrade_enabled: f.upgrade_enabled },
      });
      selectType(f.media_type);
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
    success(active ? `已恢复「${sub.title}」` : `已暂停「${sub.title}」`);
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
      `「${sub.title}」追更完成：命中 ${run.matched ?? 0}，转存 ${run.transferred ?? 0}`,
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
      `批量追更完成：命中 ${res.total_matched ?? 0}，转存 ${res.total_transferred ?? 0}`,
    );
    await fetchSubscriptions();
  } catch (err) {
    showError(extractErrorMessage(err, "批量追更失败"));
  } finally {
    runningAll.value = false;
  }
}

function requestDelete(sub) {
  confirmDelete.sub = sub;
  confirmDelete.open = true;
}

async function confirmDeleteSub() {
  const sub = confirmDelete.sub;
  if (!sub) return;
  deletingId.value = sub.id;
  try {
    await getClient().del(`subscriptions/${sub.id}`);
    confirmDelete.open = false;
    confirmDelete.sub = null;
    success(`已删除「${sub.title}」`);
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

const { check, cancel, statusFor, isInvalid } = useLinkChecks(getClient);
let hitsSeq = 0;
function cancelHits() {
  hitsSeq += 1;
  hitsDialog.loading = false;
  cancel();
}
watch(() => hitsDialog.open, (open) => { if (!open) cancelHits(); }, { flush: "sync" });
onDeactivated(() => { hitsDialog.open = false; });
onScopeDispose(() => {
  listSeq += 1;
  cancelHits();
});

async function fetchHits(targetPage = 1) {
  if (!hitsDialog.sub?.id) return;
  const seq = ++hitsSeq;
  cancel();
  hitsDialog.loading = true;
  try {
    const params = { page: targetPage, page_size: 50 };
    if (hitsDialog.status) params.status = hitsDialog.status;
    const data = await getClient().get(`subscriptions/${hitsDialog.sub.id}/hits`, params);
    if (seq !== hitsSeq) return;
    hitsDialog.items = Array.isArray(data.items) ? data.items : [];
    hitsDialog.total = data.total ?? hitsDialog.items.length;
    void check(hitsDialog.items);
  } catch (err) {
    if (seq === hitsSeq) showError(extractErrorMessage(err, "获取命中记录失败"));
  } finally {
    if (seq === hitsSeq) hitsDialog.loading = false;
  }
}

onMounted(() => {
  fetchAccounts();
  fetchSubscriptions(1);
});
</script>

<style scoped>
.ph-episode-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 3px 8px;
  font-size: .8125rem;
  color: rgba(var(--v-theme-on-surface), .74);
}

.ph-episode-summary strong {
  color: rgb(var(--v-theme-on-surface));
  font-variant-numeric: tabular-nums;
}

.ph-sub-editor { --ph-sub-field-height: 44px; }
.ph-sub-editor-grid { row-gap: 8px; }
.ph-sub-field-label {
  display: block;
  margin-bottom: 6px;
  color: rgba(var(--v-theme-on-surface), .76);
  font-size: 13px;
  font-weight: 600;
}

.ph-sub-editor :deep(.v-field__input),
.ph-sub-total {
  min-height: var(--ph-sub-field-height);
}

.ph-sub-total {
  display: flex;
  align-items: center;
  padding: 6px 12px;
  border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  border-radius: var(--ph-radius-sm);
  background-color: rgba(var(--v-theme-on-surface), .035);
  font-size: .875rem;
}

.ph-sub-directory {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  gap: 8px;
}

.ph-sub-browse.v-btn { height: var(--ph-sub-field-height); }

.ph-sub-types {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.ph-sub-type {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  min-height: 34px;
  padding: 4px 9px;
  border-radius: 8px;
  border: 1px solid transparent;
  font-size: 0.8125rem;
  font-weight: 600;
  color: rgba(var(--v-theme-on-surface), 0.75);
}

.ph-sub-type:hover,
.ph-sub-type[aria-pressed="true"] {
  background: rgba(var(--v-theme-primary), 0.08);
  color: rgb(var(--v-theme-primary));
}

.ph-sub-type[aria-pressed="true"] {
  border-color: rgba(var(--v-theme-primary), 0.24);
}

.ph-sub-type-count {
  min-width: 20px;
  padding: 1px 5px;
  border-radius: 10px;
  font-size: 0.6875rem;
  font-variant-numeric: tabular-nums;
  background: rgba(var(--v-theme-on-surface), 0.07);
}

.ph-sub-path {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ph-sub-poster {
  width: 56px;
  height: 82px;
  border-radius: 8px;
  overflow: hidden;
  display: flex;
  align-items: center;
  justify-content: center;
  background-color: rgba(var(--v-theme-on-surface), 0.06);
}

.ph-sub-poster-img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.cursor-pointer {
  cursor: pointer;
}
</style>
