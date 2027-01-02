<template>
  <v-dialog
    :model-value="modelValue"
    max-width="900"
    scrollable
    @update:model-value="emit('update:modelValue', $event)"
  >
    <v-card rounded="lg" class="panhub-ui ph-quick-dialog">
      <!-- 顶部片名与关闭 -->
      <v-card-title class="d-flex align-center justify-space-between px-4 py-2">
        <div class="d-flex align-center ga-3 ph-min-w-0">
          <div class="ph-quick-thumb flex-shrink-0">
            <img
              v-if="posterSrc && !posterBroken"
              :src="posterSrc"
              :alt="item?.title || ''"
              class="ph-quick-thumb-img"
              @error="posterBroken = true"
            />
            <v-icon v-else icon="mdi-movie-open-outline" size="22" color="medium-emphasis" />
          </div>
          <div class="ph-min-w-0">
            <div class="text-subtitle-1 font-weight-bold text-truncate">
              搜网盘 · {{ item?.title || "影视资源" }}
            </div>
            <div class="d-flex flex-wrap align-center ga-2 text-caption text-medium-emphasis">
              <span>{{ mediaTypeText }}</span>
              <span v-if="item?.year">· {{ item.year }}</span>
              <span v-if="item?.region_label">· {{ item.region_label }}</span>
              <span v-if="item?.rating > 0" class="text-amber-darken-2 font-weight-medium">
                ★ {{ Number(item.rating).toFixed(1) }}
              </span>
            </div>
          </div>
        </div>
        <v-btn
          icon="mdi-close"
          variant="text"
          size="small"
          @click="emit('update:modelValue', false)"
        />
      </v-card-title>

      <v-divider />

      <!-- 搜索词与转存目标条 -->
      <div class="px-4 py-2 ph-quick-toolbar">
        <v-alert
          v-if="optionsLoaded && !transferOptions.accounts.length"
          type="warning"
          variant="tonal"
          density="compact"
          class="mb-2 text-caption"
        >
          当前尚未绑定网盘账号，暂无法执行一键转存或浏览目录，可先在「插件配置 → 网盘账号」完成 115 扫码登录。
        </v-alert>

        <v-row dense align="center">
          <v-col cols="12" sm="4">
            <v-text-field
              v-model="keyword"
              label="搜索关键词（纯片名）"
              prepend-inner-icon="mdi-magnify"
              density="compact"
              variant="outlined"
              hide-details="auto"
              clearable
              @keyup.enter="runSearch(false)"
            />
          </v-col>
          <v-col cols="12" sm="3">
            <v-select
              v-model="selectedAccountId"
              :items="accountItems"
              label="转存账号"
              placeholder="默认账号"
              density="compact"
              variant="outlined"
              hide-details="auto"
              clearable
              @update:model-value="onAccountChange"
            />
          </v-col>
          <v-col cols="12" sm="5">
            <div class="d-flex align-center ga-1">
              <v-text-field
                v-model="targetPath"
                label="目标目录"
                prepend-inner-icon="mdi-folder-outline"
                density="compact"
                variant="outlined"
                hide-details="auto"
                class="flex-grow-1"
                @update:model-value="targetCid = '0'"
              />
              <v-btn
                size="small"
                variant="tonal"
                color="primary"
                prepend-icon="mdi-folder-open-outline"
                class="flex-shrink-0"
                :disabled="!transferOptions.accounts.length"
                @click="openDirPicker"
              >
                浏览目录
              </v-btn>
            </div>
          </v-col>
        </v-row>

        <div class="d-flex flex-wrap align-center justify-space-between ga-2 mt-2">
          <div class="d-flex flex-wrap align-center ga-1">
            <button
              v-for="opt in cloudQuickOptions"
              :key="opt.value"
              type="button"
              class="ph-chip"
              :class="{ 'ph-chip--active': selectedCloud === opt.value }"
              @click="onCloudSelect(opt.value)"
            >
              {{ opt.label }}
            </button>
          </div>

          <div class="d-flex align-center ga-2">
            <span v-if="hasSearched && !searching" class="text-caption text-medium-emphasis">
              命中 {{ total }} 条 · {{ tookMs }}ms
            </span>
            <v-btn
              size="small"
              color="primary"
              variant="tonal"
              prepend-icon="mdi-magnify"
              :loading="searching"
              :disabled="!String(keyword || '').trim()"
              @click="runSearch(true)"
            >
              重新检索
            </v-btn>
          </div>
        </div>
      </div>

      <v-divider />

      <!-- 结果主体 -->
      <v-card-text class="pa-5" style="min-height: 340px; max-height: 62vh;">
        <v-alert
          v-if="hasSearched && !searching && searchErrors.length"
          type="warning"
          variant="tonal"
          density="compact"
          class="mb-3 text-caption"
        >
          <div v-for="(errItem, idx) in searchErrors" :key="idx">
            <strong>{{ errItem.source || "搜索源" }}：</strong>
            {{ errItem.message || errItem.error || String(errItem) }}
          </div>
        </v-alert>
        <div v-if="searching" class="py-12 text-center">
          <v-progress-circular indeterminate color="primary" size="38" />
          <div class="text-body-2 text-medium-emphasis mt-3">
            正在检索 PanSou 与 Telegram 频道资源...
          </div>
        </div>

        <v-alert
          v-else-if="searchError"
          type="error"
          variant="tonal"
          density="compact"
          class="mb-0 text-caption"
        >
          {{ searchError }}
        </v-alert>

        <div v-else-if="!results.length" class="py-12 text-center">
          <v-icon icon="mdi-cloud-search-outline" size="44" color="medium-emphasis" class="mb-2" />
          <div class="text-subtitle-2 font-weight-bold">暂未搜到匹配网盘资源</div>
          <div class="text-caption text-medium-emphasis mt-1">
            可尝试精简片名、切换「全部网盘」或点击「重新检索」跳过缓存。
          </div>
        </div>

        <div v-else class="d-flex flex-column ga-2">
          <div
            v-for="res in results"
            :key="itemKey(res)"
            class="ph-card ph-share-row pa-3 d-flex flex-column flex-sm-row align-sm-center justify-space-between ga-3"
            :class="{ 'ph-share-row--invalid': isInvalid(res) }"
          >
            <div class="ph-min-w-0 flex-grow-1">
              <div class="d-flex flex-wrap align-center ga-1 mb-1">
                <v-chip size="x-small" color="info" variant="flat">
                  {{ cloudTypeLabel(res.cloud_type || res.resource_type) }}
                </v-chip>
                <v-chip size="x-small" color="primary" variant="tonal">
                  {{ res.channel_name || res.channel || res.source_label || res.source || "网盘源" }}
                </v-chip>
                <LinkCheckBadge :verdict="statusFor(res)" />
                <v-chip
                  v-if="res.size_text || res.size_bytes"
                  size="x-small"
                  variant="tonal"
                  color="secondary"
                >
                  {{ res.size_text || formatBytes(res.size_bytes) }}
                </v-chip>
                <v-chip
                  v-for="tag in (res.tags || []).slice(0, 4)"
                  :key="tag"
                  size="x-small"
                  color="teal"
                  variant="tonal"
                >
                  {{ tag }}
                </v-chip>
              </div>

              <div class="text-body-2 font-weight-bold ph-line-clamp-2" :title="res.title">
                {{ res.title || "未命名资源" }}
              </div>

              <div class="d-flex flex-wrap align-center ga-2 mt-1 text-caption text-medium-emphasis">
                <span class="ph-share-url" :title="res.share_url || res.url">
                  {{ res.share_url || res.url }}
                </span>
                <v-chip
                  v-if="res.password"
                  size="x-small"
                  color="amber-darken-2"
                  variant="tonal"
                  class="cursor-pointer"
                  @click="copyText(res.password, '提取码')"
                >
                  码: {{ res.password }}
                </v-chip>
              </div>
            </div>

            <div class="d-flex align-center ga-2 flex-shrink-0">
              <v-btn
                size="small"
                icon="mdi-content-copy"
                variant="text"
                title="复制链接"
                :disabled="isInvalid(res)"
                @click="copyText(res.share_url || res.url, '分享链接')"
              />
              <v-btn
                v-if="isP115Resource(res)"
                size="small"
                :color="transferredMap[itemKey(res)] ? 'success' : 'primary'"
                :variant="transferredMap[itemKey(res)] ? 'tonal' : 'flat'"
                :prepend-icon="transferredMap[itemKey(res)] ? 'mdi-check' : 'mdi-cloud-download-outline'"
                :loading="transferringKey === itemKey(res)"
                :disabled="isInvalid(res) || Boolean(transferredMap[itemKey(res)]) || !transferOptions.accounts.length"
                @click="handleQuickTransfer(res)"
              >
                {{ transferredMap[itemKey(res)] || "一键转存" }}
              </v-btn>
              <v-btn
                v-else
                size="small"
                variant="tonal"
                color="secondary"
                prepend-icon="mdi-content-copy"
                :disabled="isInvalid(res)"
                title="当前仅支持 115 网盘一键转存，非 115 资源请复制链接手动转存"
                @click="copyText(res.share_url || res.url, '分享链接')"
              >
                复制链接
              </v-btn>
            </div>
          </div>
        </div>
      </v-card-text>

      <v-divider />

      <v-card-actions class="px-4 py-2">
        <span class="text-caption text-medium-emphasis">
          转存目标：{{ targetPath || "/" }}
        </span>
        <v-spacer />
        <v-btn variant="text" size="small" @click="emit('update:modelValue', false)">
          关闭
        </v-btn>
      </v-card-actions>
    </v-card>

    <DirectoryPickerDialog
      v-model="dirPickerOpen"
      :api="api"
      :plugin-id="pluginId"
      mode="cloud"
      :account-id="selectedAccountId || transferOptions.default_account_id || ''"
      :account-name="selectedAccount?.name || ''"
      :provider="selectedAccount?.provider || 'p115'"
      :initial-path="targetPath || '/'"
      :initial-cid="targetCid || '0'"
      title="选择转存目标目录"
      @select="onDirSelected"
    />

    <v-snackbar v-model="snackbar.show" :color="snackbar.color" :timeout="snackbar.timeout" location="top">
      {{ snackbar.text }}
    </v-snackbar>
  </v-dialog>
</template>

<script setup>
import { computed, reactive, ref, watch } from "vue";
import {
  buildPosterProxyUrl,
  createPanHubClient,
  extractErrorMessage,
} from "../../api/http.js";
import { CLOUD_TYPE_OPTIONS, formatBytes } from "../../config/fields.js";
import { useSnackbar } from "../../composables/useSnackbar.js";
import { copyToClipboard } from "../../utils/clipboard.js";
import DirectoryPickerDialog from "./DirectoryPickerDialog.vue";
import LinkCheckBadge from "../LinkCheckBadge.vue";
import { useLinkChecks } from "../../composables/useLinkChecks.js";

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  item: { type: Object, default: null },
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: "PanHub" },
});

const emit = defineEmits(["update:modelValue", "transferred"]);

const { snackbar, success, info, error: showError } = useSnackbar();

const keyword = ref("");
const { check, cancel, statusFor, isInvalid } = useLinkChecks(getClient);
watch(keyword, () => cancel(true), { flush: "sync" });
const selectedCloud = ref("115");
const searching = ref(false);
const hasSearched = ref(false);
const searchError = ref("");
const searchErrors = ref([]);
const results = ref([]);
const total = ref(0);
const tookMs = ref(0);
const posterBroken = ref(false);
const optionsLoaded = ref(false);

const transferOptions = reactive({
  accounts: [],
  default_account_id: "",
  default_target_path: "/",
  movie_target_path: "",
  tv_target_path: "",
});
const selectedAccountId = ref("");
const targetPath = ref("/");
const targetCid = ref("0");
const dirPickerOpen = ref(false);

const transferringKey = ref("");
const transferredMap = reactive({});

let searchSeq = 0;

const cloudQuickOptions = [
  { value: "115", label: "115 网盘" },
  { value: "all", label: "全部网盘" },
  { value: "quark", label: "夸克" },
  { value: "aliyun", label: "阿里云盘" },
  { value: "baidu", label: "百度网盘" },
];

const posterSrc = computed(() => {
  if (!props.item) return "";
  return buildPosterProxyUrl(props.item, props.pluginId);
});

const mediaTypeText = computed(() => {
  const mt = props.item?.media_type;
  if (mt === "movie") return "电影";
  if (mt === "tv") return "剧集";
  return "影视";
});

const accountItems = computed(() =>
  (transferOptions.accounts || []).map((acc) => ({
    title: `${acc.name || acc.id} (${cloudTypeLabel(acc.provider)})`,
    value: acc.id,
  })),
);

const selectedAccount = computed(() => {
  const id = selectedAccountId.value || transferOptions.default_account_id;
  return (
    (transferOptions.accounts || []).find((acc) => acc.id === id) ||
    transferOptions.accounts[0] ||
    null
  );
});

function openDirPicker() {
  dirPickerOpen.value = true;
}

function onDirSelected(sel) {
  if (!sel) return;
  targetPath.value = sel.path || "/";
  targetCid.value = sel.cid || "0";
}

function getClient() {
  return createPanHubClient(props.api, props.pluginId);
}

function itemKey(res) {
  return res.id || res.share_url || res.url || res.title;
}

function cloudTypeLabel(val) {
  const key = String(val || "").toLowerCase();
  if (key === "p115" || key === "115") return "115 网盘";
  const found = CLOUD_TYPE_OPTIONS.find((c) => c.value === key);
  return found ? found.title : val || "网盘";
}

function isP115Resource(res) {
  const key = String(res?.cloud_type || res?.resource_type || "").toLowerCase();
  if (key === "115" || key === "p115") return true;
  const url = String(res?.share_url || res?.url || "").toLowerCase();
  return url.includes("115.com") || url.includes("115cdn.com") || url.includes("anxia.com");
}

function onAccountChange() {
  targetPath.value = resolveDefaultPath(props.item?.media_type);
  targetCid.value = "0";
}

function resolveDefaultPath(mediaType) {
  if (mediaType === "movie" && transferOptions.movie_target_path) {
    return transferOptions.movie_target_path;
  }
  if (mediaType === "tv" && transferOptions.tv_target_path) {
    return transferOptions.tv_target_path;
  }
  return transferOptions.default_target_path || "/";
}

async function ensureTransferOptions() {
  try {
    const data = await getClient().get("transfer/options");
    transferOptions.accounts = Array.isArray(data.accounts) ? data.accounts : [];
    transferOptions.default_account_id = data.default_account_id || "";
    transferOptions.default_target_path = data.default_target_path || "/";
    transferOptions.movie_target_path = data.movie_target_path || "";
    transferOptions.tv_target_path = data.tv_target_path || "";
  } catch {
    // 忽略配置读取失败，保留已有或默认路径
  } finally {
    optionsLoaded.value = true;
  }
}

async function runSearch(refresh = false) {
  const kw = String(keyword.value || "").trim();
  if (!kw) return;
  const seq = ++searchSeq;
  cancel();
  searching.value = true;
  hasSearched.value = true;
  searchError.value = "";
  searchErrors.value = [];
  try {
    const payload = {
      keyword: kw,
      media_type: props.item?.media_type || undefined,
      cloud_types: selectedCloud.value === "all" ? [] : [selectedCloud.value],
      refresh: Boolean(refresh),
      page: 1,
      page_size: 20,
    };
    const data = await getClient().post("search/query", payload);
    if (seq !== searchSeq) return;
    results.value = Array.isArray(data.items) ? data.items : [];
    total.value = data.total ?? results.value.length;
    tookMs.value = data.took_ms ?? 0;
    searchErrors.value = Array.isArray(data.errors) ? data.errors : [];
    if (kw === String(keyword.value || "").trim()) void check(results.value);
  } catch (err) {
    if (seq !== searchSeq) return;
    results.value = [];
    total.value = 0;
    searchError.value = extractErrorMessage(err, "网盘搜索失败");
  } finally {
    if (seq === searchSeq) {
      searching.value = false;
    }
  }
}

function onCloudSelect(val) {
  if (selectedCloud.value === val) return;
  selectedCloud.value = val;
  runSearch(false);
}

async function handleQuickTransfer(res) {
  if (isInvalid(res)) return;
  const key = itemKey(res);
  transferringKey.value = key;
  try {
    const payload = {
      url: res.share_url || res.url || "",
      share_code: res.share_code || undefined,
      password: res.password || "",
      title: res.title || props.item?.title || "",
      resource_type: res.resource_type || res.cloud_type || "115",
      account_id: selectedAccountId.value || undefined,
      media_type: props.item?.media_type || undefined,
      target_path: targetPath.value?.trim() || "/",
      create_subdir: false,
      conflict_policy: "skip",
      source: res.source || "discover",
      source_channel: res.channel || undefined,
      source_url: res.message_url || undefined,
    };
    const resp = await getClient().post("transfer/execute", payload);
    if (resp.duplicate || resp.skipped) {
      transferredMap[key] = "已存在";
      info("该资源此前已转存至目标目录，已自动跳过");
    } else {
      transferredMap[key] = "已转存";
      const count = resp.record?.file_count ?? 0;
      success(`转存成功${count ? `（${count} 项）` : ""}`);
      emit("transferred", { item: props.item, resource: res, response: resp });
    }
  } catch (err) {
    showError(extractErrorMessage(err, "一键转存失败"));
  } finally {
    transferringKey.value = "";
  }
}

async function copyText(text, label = "内容") {
  if (!text) return;
  const ok = await copyToClipboard(String(text));
  if (ok) success(`已复制${label}`);
  else showError("复制失败，请手动复制");
}

watch(
  () => [props.modelValue, props.item],
  async ([open, item]) => {
    const seq = ++searchSeq;
    cancel();
    if (!open) {
      searching.value = false;
      return;
    }
    if (!item) return;
    posterBroken.value = false;
    keyword.value = String(item.title || "").trim();
    selectedCloud.value = "115";
    results.value = [];
    searchError.value = "";
    searchErrors.value = [];
    Object.keys(transferredMap).forEach((k) => delete transferredMap[k]);

    await ensureTransferOptions();
    if (seq !== searchSeq) return;
    selectedAccountId.value =
      transferOptions.default_account_id || transferOptions.accounts[0]?.id || "";
    targetPath.value = resolveDefaultPath(item.media_type);
    targetCid.value = "0";
    await runSearch(false);
  },
  { immediate: true, flush: "sync" },
);
</script>

<style scoped>
.ph-quick-thumb {
  width: 44px;
  height: 64px;
  border-radius: 7px;
  overflow: hidden;
  display: flex;
  align-items: center;
  justify-content: center;
  background-color: rgba(var(--v-theme-on-surface), 0.08);
}

.ph-quick-thumb-img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.ph-quick-toolbar {
  background-color: rgba(var(--v-theme-on-surface), 0.02);
}

.cursor-pointer {
  cursor: pointer;
}
</style>
