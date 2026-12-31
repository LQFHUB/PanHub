<template>
  <v-dialog
    :model-value="modelValue"
    width="720"
    max-width="94vw"
    @update:model-value="onDialogToggle"
  >
    <v-card rounded="lg" class="panhub-ui ph-dir-dialog">
      <!-- 顶栏：标题 + 模式/账号徽章 + 关闭按钮 -->
      <div class="ph-dir-dialog__header">
        <div class="d-flex align-center ga-2 ph-min-w-0">
          <v-avatar
            :color="isCloud ? 'primary' : 'secondary'"
            variant="tonal"
            size="34"
          >
            <v-icon
              :icon="isCloud ? 'mdi-cloud-outline' : 'mdi-folder-outline'"
              size="18"
            />
          </v-avatar>
          <span class="ph-dir-dialog__title text-truncate">{{ dialogTitle }}</span>
          <v-chip
            size="x-small"
            variant="tonal"
            :color="isCloud ? 'primary' : 'secondary'"
            class="flex-shrink-0"
          >
            {{ headerBadgeText }}
          </v-chip>
        </div>
        <v-btn
          icon="mdi-close"
          variant="text"
          size="small"
          density="compact"
          @click="handleClose"
        />
      </div>

      <!-- 导航工具条：返回上级 + 面包屑 + 刷新 + 本地快捷挂载点 + 当前层过滤 -->
      <div class="ph-dir-dialog__toolbar">
        <div class="ph-dir-dialog__nav-row">
          <v-btn
            icon="mdi-arrow-up"
            variant="tonal"
            size="x-small"
            title="返回上级目录"
            :disabled="!canGoParent || loading"
            @click="goParent"
          />

          <div ref="breadcrumbRef" class="ph-dir-breadcrumbs">
            <template v-for="(crumb, idx) in displayBreadcrumbs" :key="crumb.key">
              <v-icon
                v-if="idx > 0"
                icon="mdi-chevron-right"
                size="14"
                class="ph-dir-breadcrumbs__sep"
              />
              <button
                type="button"
                class="ph-dir-breadcrumbs__item"
                :class="{
                  'ph-dir-breadcrumbs__item--active': idx === displayBreadcrumbs.length - 1,
                }"
                :disabled="loading || idx === displayBreadcrumbs.length - 1 || !isCrumbNavigable(crumb)"
                :title="crumb.path || crumb.name"
                @click="navigateToCrumb(crumb)"
              >
                {{ crumb.name }}
              </button>
            </template>
          </div>

          <v-btn
            icon="mdi-refresh"
            variant="text"
            size="x-small"
            title="刷新当前目录"
            :loading="loading"
            @click="refreshCurrent"
          />
        </div>

        <!-- 本地模式快捷挂载点 -->
        <div v-if="!isCloud && normalizedQuickRoots.length" class="ph-dir-quick-roots">
          <span class="ph-dir-quick-roots__label">快捷位置</span>
          <div class="ph-dir-quick-roots__chips">
            <v-chip
              v-for="root in normalizedQuickRoots"
              :key="root.path"
              size="x-small"
              :variant="currentPath === root.path ? 'flat' : 'tonal'"
              :color="currentPath === root.path ? 'primary' : undefined"
              class="ph-dir-quick-roots__chip"
              :disabled="loading"
              @click="navigateLocal(root.path)"
            >
              {{ root.label }}
            </v-chip>
          </div>
        </div>

        <!-- 当前层关键词过滤 -->
        <div class="ph-dir-dialog__search">
          <v-text-field
            v-model="filterKeyword"
            density="compact"
            variant="outlined"
            hide-details
            clearable
            prepend-inner-icon="mdi-magnify"
            placeholder="筛选当前目录子文件夹…"
          />
        </div>
      </div>

      <!-- 目录列表区（独立滚动，固定壳层不抖动） -->
      <div class="ph-dir-dialog__list">
        <!-- 加载骨架 -->
        <div v-if="loading" class="ph-dir-skeleton-list">
          <div v-for="n in 7" :key="n" class="ph-dir-skeleton-row">
            <div class="ph-skeleton ph-dir-skeleton-icon" />
            <div
              class="ph-skeleton ph-dir-skeleton-text"
              :style="{ width: `${42 + ((n * 17) % 38)}%` }"
            />
          </div>
        </div>

        <!-- 错误态 -->
        <div v-else-if="errorText" class="ph-dir-state">
          <v-alert
            type="error"
            variant="tonal"
            density="compact"
            class="w-100 mb-3 text-caption"
          >
            {{ errorText }}
          </v-alert>
          <v-btn
            color="primary"
            variant="tonal"
            size="small"
            prepend-icon="mdi-refresh"
            @click="refreshCurrent"
          >
            重试加载
          </v-btn>
        </div>

        <!-- 过滤无结果 -->
        <div v-else-if="dirs.length > 0 && filteredDirs.length === 0" class="ph-dir-state">
          <v-icon icon="mdi-folder-search-outline" size="34" class="text-medium-emphasis mb-2" />
          <div class="text-body-2 text-medium-emphasis mb-2">
            未找到包含“{{ filterKeyword }}”的子文件夹
          </div>
          <v-btn variant="text" size="small" color="primary" @click="filterKeyword = ''">
            清空筛选
          </v-btn>
        </div>

        <!-- 空目录 -->
        <div v-else-if="dirs.length === 0" class="ph-dir-state">
          <v-icon icon="mdi-folder-open-outline" size="36" class="text-medium-emphasis mb-2" />
          <div class="text-body-2 text-medium-emphasis">当前目录下没有子文件夹</div>
          <div class="text-caption text-medium-emphasis mt-1">
            可直接点击右下角「选择此目录」使用当前路径
          </div>
        </div>

        <!-- 文件夹列表 -->
        <div v-else class="ph-dir-rows">
          <div
            v-for="dir in filteredDirs"
            :key="dir.key"
            class="ph-dir-row"
            :class="{ 'ph-dir-row--selected': isRowSelected(dir) }"
            role="button"
            tabindex="0"
            @click="selectRow(dir)"
            @dblclick="enterDir(dir)"
            @keydown.enter.prevent="enterDir(dir)"
            @keydown.space.prevent="selectRow(dir)"
          >
            <v-icon
              :icon="isRowSelected(dir) ? 'mdi-folder' : 'mdi-folder-outline'"
              size="18"
              :color="isRowSelected(dir) ? 'primary' : undefined"
              class="ph-dir-row__icon"
            />
            <span class="ph-dir-row__name" :title="dir.path || dir.name">
              {{ dir.name }}
            </span>
            <v-btn
              variant="text"
              size="x-small"
              color="primary"
              class="ph-dir-row__enter"
              append-icon="mdi-chevron-right"
              title="进入此目录"
              @click.stop="enterDir(dir)"
            >
              进入
            </v-btn>
          </div>

          <!-- 网盘分页加载更多 -->
          <div v-if="isCloud && hasMore" class="ph-dir-load-more">
            <v-btn
              variant="tonal"
              size="small"
              color="primary"
              :loading="loadingMore"
              @click="loadMoreCloudDirs"
            >
              {{ loadMoreLabel }}
            </v-btn>
          </div>
        </div>
      </div>

      <!-- 底栏：已选完整路径 + CID 徽标 + 取消 / 选择此目录 -->
      <div class="ph-dir-dialog__footer">
        <div class="ph-dir-dialog__preview ph-min-w-0">
          <div class="ph-dir-dialog__preview-label">已选路径</div>
          <div class="d-flex align-center ga-2 ph-min-w-0">
            <span
              class="ph-dir-dialog__preview-path"
              :title="effectiveSelection.path"
            >
              {{ effectiveSelection.path }}
            </span>
            <span
              v-if="isCloud"
              class="ph-dir-dialog__cid-badge"
              :title="`目录 CID: ${effectiveSelection.cid}`"
            >
              CID: {{ effectiveSelection.cid }}
            </span>
          </div>
        </div>

        <div class="d-flex align-center ga-2 flex-shrink-0">
          <v-btn variant="text" size="small" @click="handleClose">
            取消
          </v-btn>
          <v-btn
            color="primary"
            variant="flat"
            size="small"
            :disabled="loading || Boolean(errorText) || !effectiveSelection.path"
            @click="confirmSelection"
          >
            选择此目录
          </v-btn>
        </div>
      </div>
    </v-card>
  </v-dialog>
</template>

<script setup>
import { computed, nextTick, ref, watch } from "vue";
import { createPanHubClient, extractErrorMessage } from "../../api/http.js";

const PAGE_LIMIT = 100;

const props = defineProps({
  modelValue: { type: Boolean, default: false },
  api: { type: Object, required: true },
  pluginId: { type: String, default: "PanHub" },
  mode: {
    type: String,
    default: "cloud",
    validator: (v) => v === "cloud" || v === "local",
  },
  accountId: { type: String, default: "" },
  accountName: { type: String, default: "" },
  provider: { type: String, default: "p115" },
  initialPath: { type: String, default: "/" },
  initialCid: { type: String, default: "0" },
  title: { type: String, default: "" },
});

const emit = defineEmits(["update:modelValue", "select"]);

const loading = ref(false);
const loadingMore = ref(false);
const errorText = ref("");
const filterKeyword = ref("");
const breadcrumbRef = ref(null);

const currentPath = ref("/");
const currentId = ref("0");
const parentId = ref("");
const parentPath = ref("");
const resolvedAccountName = ref("");
const resolvedProvider = ref("");
const breadcrumbs = ref([]);
const dirs = ref([]);
const quickRoots = ref([]);
const total = ref(0);
const hasMore = ref(false);
const offset = ref(0);
const selectedDir = ref(null);
const pathIdMap = ref({ "/": "0" });

let requestSeq = 0;

const isCloud = computed(() => props.mode !== "local");

const dialogTitle = computed(() => {
  if (props.title) return props.title;
  return isCloud.value ? "选择网盘目录" : "选择本地目录";
});

const headerBadgeText = computed(() => {
  if (!isCloud.value) return "本地目录";
  const name = props.accountName || resolvedAccountName.value;
  if (name) return name;
  const prov = (resolvedProvider.value || props.provider || "cloud").toUpperCase();
  return prov === "P115" ? "115网盘" : prov;
});

function joinPath(base, name) {
  const cleanName = String(name || "").replace(/^\/+|\/+$/g, "");
  if (!cleanName) return base || "/";
  const cleanBase = String(base || "/").replace(/\/+$/, "");
  if (!cleanBase) return `/${cleanName}`;
  return `${cleanBase}/${cleanName}`;
}

function getBaseName(pathStr) {
  const clean = String(pathStr || "/").replace(/\/+$/, "");
  if (!clean || clean === "/") return "/";
  const parts = clean.split("/").filter(Boolean);
  return parts[parts.length - 1] || "/";
}

function computeLocalParent(pathStr) {
  const clean = String(pathStr || "/").replace(/\/+$/, "");
  if (!clean || clean === "/") return "";
  const idx = clean.lastIndexOf("/");
  if (idx <= 0) return "/";
  return clean.slice(0, idx);
}

function normalizeCloudPath(pathStr) {
  const raw = String(pathStr || "/").trim();
  if (!raw || raw === "/") return "/";
  const normalized = raw.replace(/\/+/g, "/").replace(/\/+$/, "");
  if (!normalized) return "/";
  return normalized.startsWith("/") ? normalized : `/${normalized}`;
}

function isRootPath(pathStr) {
  return normalizeCloudPath(pathStr) === "/";
}

function resolveKnownCloudId(pathStr, explicitId) {
  const direct = explicitId !== undefined && explicitId !== null ? String(explicitId).trim() : "";
  if (direct) return direct;
  const norm = normalizeCloudPath(pathStr);
  if (norm === "/") return "0";
  return pathIdMap.value[norm] || "";
}

function recordCloudPathIds(pairs) {
  if (!Array.isArray(pairs) || pairs.length === 0) return;
  let changed = false;
  const next = { ...pathIdMap.value };
  for (const [p, idVal] of pairs) {
    const id = idVal !== undefined && idVal !== null ? String(idVal).trim() : "";
    if (!id) continue;
    const norm = normalizeCloudPath(p);
    // 防止非根目录误绑定根目录 CID "0" 导致 path 与 cid 错配
    if (norm !== "/" && id === "0") continue;
    if (next[norm] !== id) {
      next[norm] = id;
      changed = true;
    }
  }
  if (changed) {
    pathIdMap.value = next;
  }
}

function isCrumbNavigable(crumb) {
  if (!crumb) return false;
  if (!isCloud.value) return true;
  const targetId = resolveKnownCloudId(crumb.path, crumb.cid || crumb.id);
  return Boolean(targetId);
}

function normalizeDirItem(item, index) {
  if (typeof item === "string") {
    const path = joinPath(currentPath.value, item);
    return {
      key: `${path}-${index}`,
      id: isCloud.value ? "" : path,
      cid: "",
      name: item,
      path,
    };
  }
  const rawId = item?.id ?? item?.cid ?? item?.file_id ?? "";
  const cid = String(item?.cid ?? rawId ?? "");
  const name = String(item?.name || getBaseName(item?.path) || "未命名目录");
  const path = item?.path ? String(item.path) : joinPath(currentPath.value, name);
  return {
    key: `${cid || path}-${index}`,
    id: isCloud.value ? cid : path,
    cid: isCloud.value ? cid : "",
    name,
    path,
  };
}

const displayBreadcrumbs = computed(() => {
  if (Array.isArray(breadcrumbs.value) && breadcrumbs.value.length > 0) {
    return breadcrumbs.value.map((crumb, idx) => {
      if (typeof crumb === "string") {
        const path = isCloud.value ? normalizeCloudPath(crumb) : crumb;
        const resolvedId = isCloud.value ? resolveKnownCloudId(path, "") : path;
        return {
          key: `crumb-${idx}-${crumb}`,
          id: resolvedId,
          cid: isCloud.value ? resolvedId : "",
          name: idx === 0 && path === "/" ? "根目录" : getBaseName(path),
          path,
        };
      }
      const rawPath = String(crumb?.path ?? (idx === 0 ? "/" : ""));
      const path = isCloud.value ? normalizeCloudPath(rawPath) : rawPath || "/";
      const rawCid = crumb?.cid ?? crumb?.id ?? "";
      const resolvedId = isCloud.value ? resolveKnownCloudId(path, rawCid) : path;
      const rawName = crumb?.name || crumb?.label || (path === "/" ? "根目录" : getBaseName(path));
      return {
        key: `crumb-${idx}-${resolvedId || path || rawName}`,
        id: resolvedId,
        cid: isCloud.value ? resolvedId : "",
        name: rawName === "/" ? "根目录" : rawName,
        path,
      };
    });
  }

  if (!isCloud.value) {
    const parts = String(currentPath.value || "/").split("/").filter(Boolean);
    const list = [{ key: "root", id: "/", cid: "", name: "根目录", path: "/" }];
    let acc = "";
    parts.forEach((part, idx) => {
      acc += `/${part}`;
      list.push({ key: `seg-${idx}-${acc}`, id: acc, cid: "", name: part, path: acc });
    });
    return list;
  }

  return [
    {
      key: `cloud-${currentId.value}`,
      id: currentId.value || "0",
      cid: currentId.value || "0",
      name: currentPath.value === "/" ? "根目录" : getBaseName(currentPath.value),
      path: currentPath.value || "/",
    },
  ];
});

const normalizedQuickRoots = computed(() => {
  if (!Array.isArray(quickRoots.value)) return [];
  return quickRoots.value
    .map((item) => {
      if (typeof item === "string") {
        return { path: item, label: item };
      }
      if (item && typeof item === "object" && item.path) {
        return {
          path: String(item.path),
          label: String(item.label || item.name || item.path),
        };
      }
      return null;
    })
    .filter(Boolean);
});

const filteredDirs = computed(() => {
  const kw = String(filterKeyword.value || "").trim().toLowerCase();
  if (!kw) return dirs.value;
  return dirs.value.filter((d) => String(d.name || "").toLowerCase().includes(kw));
});

const canGoParent = computed(() => {
  if (!isCloud.value) {
    const target = parentPath.value || computeLocalParent(currentPath.value);
    return Boolean(target) && target !== currentPath.value && currentPath.value !== "/";
  }
  if (parentId.value !== "" && parentId.value !== null && parentId.value !== undefined) {
    return String(parentId.value) !== String(currentId.value);
  }
  if (displayBreadcrumbs.value.length > 1) {
    const prevCrumb = displayBreadcrumbs.value[displayBreadcrumbs.value.length - 2];
    return isCrumbNavigable(prevCrumb);
  }
  return false;
});

const loadMoreLabel = computed(() => {
  if (total.value > 0) {
    return `加载更多（已显示 ${dirs.value.length} / ${total.value}）`;
  }
  return "加载更多";
});

const effectiveSelection = computed(() => {
  if (selectedDir.value) {
    return {
      path: selectedDir.value.path || currentPath.value || "/",
      cid: isCloud.value ? String(selectedDir.value.cid || selectedDir.value.id || "0") : "",
      id: isCloud.value
        ? String(selectedDir.value.id || selectedDir.value.cid || "0")
        : selectedDir.value.path || currentPath.value || "/",
      name: selectedDir.value.name || getBaseName(selectedDir.value.path),
      mode: props.mode,
    };
  }
  const path = currentPath.value || "/";
  const cid = isCloud.value ? String(currentId.value || "0") : "";
  return {
    path,
    cid,
    id: isCloud.value ? cid : path,
    name: getBaseName(path),
    mode: props.mode,
  };
});

function scrollBreadcrumbsToEnd() {
  nextTick(() => {
    const el = breadcrumbRef.value;
    if (el) {
      el.scrollLeft = el.scrollWidth;
    }
  });
}

function isRowSelected(dir) {
  if (!selectedDir.value) return false;
  if (isCloud.value && selectedDir.value.cid && dir.cid) {
    return selectedDir.value.cid === dir.cid;
  }
  return selectedDir.value.path === dir.path;
}

function selectRow(dir) {
  selectedDir.value = dir;
}

async function fetchCloud({ parent_id, path, append = false } = {}) {
  const seq = ++requestSeq;
  if (append) {
    loadingMore.value = true;
  } else {
    loading.value = true;
    errorText.value = "";
    selectedDir.value = null;
    filterKeyword.value = "";
  }

  try {
    const client = createPanHubClient(props.api, props.pluginId);
    const nextOffset = append ? offset.value + PAGE_LIMIT : 0;
    const params = {
      limit: PAGE_LIMIT,
      offset: nextOffset,
    };
    if (props.accountId) params.account_id = props.accountId;
    if (props.provider) params.provider = props.provider;
    if (parent_id !== undefined && parent_id !== null && parent_id !== "") {
      params.parent_id = String(parent_id);
    }
    if (path !== undefined && path !== null && path !== "") {
      params.path = String(path);
    }

    const data = await client.browseCloudDirs(params);
    if (seq !== requestSeq) return;

    currentId.value = String(data.current_id ?? parent_id ?? "0");
    currentPath.value = normalizeCloudPath(data.current_path || path || "/");
    parentId.value = data.parent_id !== undefined && data.parent_id !== null ? String(data.parent_id).trim() : "";
    resolvedAccountName.value = String(data.account_name || resolvedAccountName.value || "");
    resolvedProvider.value = String(data.provider || props.provider || "");
    breadcrumbs.value = Array.isArray(data.breadcrumbs) ? data.breadcrumbs : [];
    total.value = Number(data.total ?? 0);
    hasMore.value = Boolean(data.has_more);
    offset.value = Number(data.offset ?? nextOffset);

    const incoming = Array.isArray(data.dirs)
      ? data.dirs.map((item, idx) => normalizeDirItem(item, append ? dirs.value.length + idx : idx))
      : [];
    dirs.value = append ? [...dirs.value, ...incoming] : incoming;

    // 同步记录当前目录、上级目录、面包屑与子目录的真实 path -> id 映射
    const idPairs = [[currentPath.value, currentId.value]];
    if (parentId.value) {
      const rawPrevCrumb =
        breadcrumbs.value.length > 1 ? breadcrumbs.value[breadcrumbs.value.length - 2] : null;
      const rawPrevPath =
        typeof rawPrevCrumb === "string"
          ? rawPrevCrumb
          : rawPrevCrumb?.path || computeLocalParent(currentPath.value);
      if (parentId.value === "0") {
        idPairs.push(["/", "0"]);
      } else if (rawPrevPath) {
        idPairs.push([rawPrevPath, parentId.value]);
      }
    }
    for (const crumb of breadcrumbs.value) {
      if (crumb && typeof crumb === "object") {
        const cId = crumb.cid ?? crumb.id;
        if (cId !== undefined && cId !== null && String(cId).trim() !== "" && crumb.path) {
          idPairs.push([crumb.path, cId]);
        }
      }
    }
    for (const item of incoming) {
      if (item.path && (item.cid || item.id)) {
        idPairs.push([item.path, item.cid || item.id]);
      }
    }
    recordCloudPathIds(idPairs);

    if (!append) {
      scrollBreadcrumbsToEnd();
    }
  } catch (err) {
    if (seq !== requestSeq) return;
    errorText.value = extractErrorMessage(err, "加载网盘目录失败");
  } finally {
    if (seq === requestSeq) {
      loading.value = false;
      loadingMore.value = false;
    }
  }
}

async function fetchLocal(targetPath = "/") {
  const seq = ++requestSeq;
  loading.value = true;
  errorText.value = "";
  selectedDir.value = null;
  filterKeyword.value = "";

  try {
    const client = createPanHubClient(props.api, props.pluginId);
    const data = await client.browseLocalDirs({ path: targetPath || "/" });
    if (seq !== requestSeq) return;

    currentPath.value = String(data.current_path || targetPath || "/");
    parentPath.value = String(data.parent_path ?? computeLocalParent(currentPath.value));
    breadcrumbs.value = Array.isArray(data.breadcrumbs) ? data.breadcrumbs : [];
    quickRoots.value = Array.isArray(data.quick_roots) ? data.quick_roots : quickRoots.value;
    dirs.value = Array.isArray(data.dirs)
      ? data.dirs.map((item, idx) => normalizeDirItem(item, idx))
      : [];
    hasMore.value = false;
    total.value = dirs.value.length;
    scrollBreadcrumbsToEnd();
  } catch (err) {
    if (seq !== requestSeq) return;
    errorText.value = extractErrorMessage(err, "加载本地目录失败");
  } finally {
    if (seq === requestSeq) {
      loading.value = false;
    }
  }
}

function navigateLocal(path) {
  fetchLocal(path || "/");
}

function enterDir(dir) {
  if (!dir || loading.value) return;
  if (isCloud.value) {
    const targetPath = normalizeCloudPath(dir.path);
    const targetId = resolveKnownCloudId(targetPath, dir.cid || dir.id);
    if (!targetId) return;
    recordCloudPathIds([[targetPath, targetId]]);
    fetchCloud({ parent_id: targetId, path: targetPath });
  } else {
    fetchLocal(dir.path);
  }
}

function navigateToCrumb(crumb) {
  if (!crumb || loading.value) return;
  if (isCloud.value) {
    const targetPath = normalizeCloudPath(crumb.path);
    const targetId = resolveKnownCloudId(targetPath, crumb.cid || crumb.id);
    if (!targetId && !isRootPath(targetPath)) {
      return;
    }
    fetchCloud({ parent_id: targetId || "0", path: targetPath });
  } else {
    fetchLocal(crumb.path || "/");
  }
}

function goParent() {
  if (!canGoParent.value || loading.value) return;
  if (!isCloud.value) {
    const target = parentPath.value || computeLocalParent(currentPath.value) || "/";
    fetchLocal(target);
    return;
  }
  const prevCrumb =
    displayBreadcrumbs.value.length > 1
      ? displayBreadcrumbs.value[displayBreadcrumbs.value.length - 2]
      : null;
  if (parentId.value !== "" && parentId.value !== null && parentId.value !== undefined) {
    const fallbackPath = prevCrumb?.path || computeLocalParent(currentPath.value) || "/";
    const targetPath = String(parentId.value) === "0" ? "/" : normalizeCloudPath(fallbackPath);
    fetchCloud({ parent_id: String(parentId.value), path: targetPath });
    return;
  }
  if (prevCrumb && isCrumbNavigable(prevCrumb)) {
    navigateToCrumb(prevCrumb);
  }
}

function refreshCurrent() {
  if (loading.value) return;
  if (isCloud.value) {
    fetchCloud({ parent_id: currentId.value || "0", path: currentPath.value || "/" });
  } else {
    fetchLocal(currentPath.value || "/");
  }
}

function loadMoreCloudDirs() {
  if (!isCloud.value || !hasMore.value || loadingMore.value || loading.value) return;
  fetchCloud({
    parent_id: currentId.value || "0",
    path: currentPath.value || "/",
    append: true,
  });
}

function confirmSelection() {
  emit("select", { ...effectiveSelection.value });
  emit("update:modelValue", false);
}

function handleClose() {
  emit("update:modelValue", false);
}

function onDialogToggle(val) {
  if (!val) {
    handleClose();
  }
}

function initializeAndLoad() {
  errorText.value = "";
  filterKeyword.value = "";
  selectedDir.value = null;
  dirs.value = [];
  breadcrumbs.value = [];
  resolvedAccountName.value = props.accountName || "";
  resolvedProvider.value = props.provider || "";
  currentPath.value = props.initialPath || "/";
  currentId.value = props.initialCid || "0";
  parentId.value = "";
  parentPath.value = "";
  offset.value = 0;
  hasMore.value = false;
  total.value = 0;
  pathIdMap.value = { "/": "0" };

  if (isCloud.value) {
    const initPath = normalizeCloudPath(props.initialPath || "/");
    const initCid = String(props.initialCid || "").trim();
    if (initPath === "/") {
      recordCloudPathIds([["/", initCid || "0"]]);
    } else if (initCid && initCid !== "0") {
      recordCloudPathIds([[initPath, initCid]]);
    }
    fetchCloud({
      parent_id: initCid || "0",
      path: initPath,
    });
  } else {
    fetchLocal(props.initialPath || "/");
  }
}

watch(
  () => props.modelValue,
  (visible) => {
    if (visible) {
      initializeAndLoad();
    } else {
      requestSeq += 1;
    }
  },
  { immediate: true },
);
</script>

<style scoped>
.ph-dir-dialog {
  height: min(76vh, 640px);
  max-height: calc(100dvh - 48px);
  display: flex !important;
  flex-direction: column !important;
  flex: 0 1 auto !important;
  overflow: hidden !important;
}

.ph-dir-dialog__header {
  flex: 0 0 auto;
  min-height: 58px;
  padding: 12px 18px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  border-bottom: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
}

.ph-dir-dialog__title {
  font-size: 16px;
  font-weight: 600;
  color: rgb(var(--v-theme-on-surface));
}

.ph-dir-dialog__toolbar {
  flex: 0 0 auto;
  padding: 12px 18px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  border-bottom: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  background-color: rgba(var(--v-theme-on-surface), 0.018);
}

.ph-dir-dialog__nav-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.ph-dir-breadcrumbs {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 2px;
  overflow-x: auto;
  scrollbar-width: none;
  padding: 4px 10px;
  min-height: 34px;
  border-radius: 8px;
  border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  background-color: rgb(var(--v-theme-surface));
}

.ph-dir-breadcrumbs::-webkit-scrollbar {
  display: none;
}

.ph-dir-breadcrumbs__sep {
  flex: 0 0 auto;
  color: rgba(var(--v-theme-on-surface), 0.4);
}

.ph-dir-breadcrumbs__item {
  flex: 0 0 auto;
  border: none;
  background: transparent;
  padding: 3px 7px;
  border-radius: 6px;
  font-size: 13px;
  line-height: 1.35;
  color: rgba(var(--v-theme-on-surface), 0.74);
  cursor: pointer;
  white-space: nowrap;
  transition: background-color 0.14s ease, color 0.14s ease;
}

.ph-dir-breadcrumbs__item:hover:not(:disabled) {
  background-color: rgba(var(--v-theme-primary), 0.1);
  color: rgb(var(--v-theme-primary));
}

.ph-dir-breadcrumbs__item--active {
  color: rgb(var(--v-theme-on-surface));
  font-weight: 600;
  cursor: default;
}

.ph-dir-quick-roots {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.ph-dir-quick-roots__label {
  flex: 0 0 auto;
  font-size: 12.5px;
  color: rgba(var(--v-theme-on-surface), 0.58);
  white-space: nowrap;
}

.ph-dir-quick-roots__chips {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  overflow-x: auto;
  scrollbar-width: none;
}

.ph-dir-quick-roots__chips::-webkit-scrollbar {
  display: none;
}

.ph-dir-quick-roots__chip {
  flex: 0 0 auto;
  cursor: pointer;
}

.ph-dir-dialog__search {
  width: 100%;
}

.ph-dir-dialog__list {
  flex: 1 1 0% !important;
  min-height: 0 !important;
  overflow-y: auto !important;
  overflow-x: hidden;
  overscroll-behavior: contain;
  -webkit-overflow-scrolling: touch;
  scrollbar-gutter: stable;
  padding: 8px 14px;
}

.ph-dir-skeleton-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 4px;
}

.ph-dir-skeleton-row {
  display: flex;
  align-items: center;
  gap: 10px;
  height: 40px;
  padding: 0 10px;
}

.ph-dir-skeleton-icon {
  width: 18px;
  height: 18px;
  border-radius: 4px;
  flex: 0 0 auto;
}

.ph-dir-skeleton-text {
  height: 13px;
  border-radius: 4px;
}

.ph-dir-state {
  height: 100%;
  min-height: 180px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  padding: 16px;
}

.ph-dir-rows {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.ph-dir-row {
  display: flex;
  align-items: center;
  gap: 10px;
  height: 40px;
  padding: 0 10px 0 12px;
  border-radius: 8px;
  border: 1px solid transparent;
  cursor: pointer;
  user-select: none;
  transition: background-color 0.14s ease, border-color 0.14s ease;
}

.ph-dir-row:hover {
  background-color: rgba(var(--v-theme-on-surface), 0.045);
}

.ph-dir-row--selected {
  background-color: rgba(var(--v-theme-primary), 0.1);
  border-color: rgba(var(--v-theme-primary), 0.32);
}

.ph-dir-row--selected:hover {
  background-color: rgba(var(--v-theme-primary), 0.14);
}

.ph-dir-row__icon {
  flex: 0 0 auto;
  color: rgba(var(--v-theme-on-surface), 0.68);
}

.ph-dir-row__name {
  flex: 1 1 auto;
  min-width: 0;
  font-size: 14px;
  color: rgb(var(--v-theme-on-surface));
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ph-dir-row__enter {
  flex: 0 0 auto;
  opacity: 0.78;
}

.ph-dir-row:hover .ph-dir-row__enter,
.ph-dir-row--selected .ph-dir-row__enter {
  opacity: 1;
}

.ph-dir-load-more {
  display: flex;
  justify-content: center;
  padding: 10px 0 6px;
}

.ph-dir-dialog__footer {
  flex: 0 0 auto;
  min-height: 60px;
  padding: 11px 18px;
  border-top: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  background-color: rgb(var(--v-theme-surface));
}

.ph-dir-dialog__preview {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.ph-dir-dialog__preview-label {
  font-size: 12px;
  line-height: 1.25;
  color: rgba(var(--v-theme-on-surface), 0.56);
}

.ph-dir-dialog__preview-path {
  flex: 0 1 auto;
  min-width: 0;
  font-size: 13.5px;
  font-weight: 500;
  color: rgb(var(--v-theme-on-surface));
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ph-dir-dialog__cid-badge {
  flex: 0 0 auto;
  font-size: 12px;
  line-height: 1.3;
  padding: 2px 7px;
  border-radius: 6px;
  color: rgb(var(--v-theme-primary));
  background-color: rgba(var(--v-theme-primary), 0.1);
  white-space: nowrap;
}
</style>
