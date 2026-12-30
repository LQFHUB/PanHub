<template>
  <div class="panhub-app-page pa-2 pa-sm-4">
    <v-card flat class="border rounded-lg">
      <!-- 顶部主应用栏 -->
      <v-card-item class="py-3 px-4">
        <template #prepend>
          <v-avatar color="primary" variant="tonal" size="42">
            <v-icon icon="mdi-hub-outline" size="24" />
          </v-avatar>
        </template>
        <v-card-title class="text-h6 font-weight-bold d-flex flex-wrap align-center ga-2">
          <span>PanHub 网盘中枢</span>
          <v-chip size="x-small" color="primary" variant="tonal">
            Phase 2
          </v-chip>
        </v-card-title>
        <v-card-subtitle class="text-caption">
          跨源搜索 · 一键转存 · 独立追更订阅 · 豆瓣/TMDB 榜单订阅 · 资产与 STRM 运维
        </v-card-subtitle>
      </v-card-item>

      <v-divider />

      <!-- 四大视图主导航 -->
      <v-tabs
        v-model="activeView"
        color="primary"
        density="comfortable"
        class="px-3"
        show-arrows
      >
        <v-tab value="search" prepend-icon="mdi-cloud-search-outline">
          资源搜索与转存
        </v-tab>
        <v-tab value="subscriptions" prepend-icon="mdi-bookmark-multiple-outline">
          独立订阅
        </v-tab>
        <v-tab value="charts" prepend-icon="mdi-trophy-outline">
          榜单订阅（豆瓣 &amp; TMDB）
        </v-tab>
        <v-tab value="overview" prepend-icon="mdi-view-dashboard-outline">
          中枢概览
        </v-tab>
      </v-tabs>

      <v-divider />

      <v-card-text class="pa-3 pa-sm-4">
        <SearchTransferView
          v-if="activeView === 'search'"
          :api="api"
          :plugin-id="pluginId"
        />
        <SubscriptionsView
          v-else-if="activeView === 'subscriptions'"
          :api="api"
          :plugin-id="pluginId"
        />
        <ChartsView
          v-else-if="activeView === 'charts'"
          :api="api"
          :plugin-id="pluginId"
        />
        <Page
          v-else
          :api="api"
        />
      </v-card-text>
    </v-card>
  </div>
</template>

<script setup>
import { ref, watch } from "vue";
import SearchTransferView from "./views/SearchTransferView.vue";
import SubscriptionsView from "./views/SubscriptionsView.vue";
import ChartsView from "./views/ChartsView.vue";
import Page from "./Page.vue";

const props = defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: "PanHub" },
  navKey: { type: String, default: "main" },
});

function resolveInitialView(navKey) {
  if (navKey === "search") return "search";
  if (navKey === "subscribe") return "subscriptions";
  if (navKey === "charts") return "charts";
  if (navKey === "overview") return "overview";
  return "search";
}

const activeView = ref(resolveInitialView(props.navKey));

watch(
  () => props.navKey,
  (val) => {
    if (val && val !== "main") {
      activeView.value = resolveInitialView(val);
    }
  },
);
</script>
