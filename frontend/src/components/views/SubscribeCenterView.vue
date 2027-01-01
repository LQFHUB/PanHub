<template>
  <div class="ph-page panhub-ui">
    <!-- 统一简洁页头 + 双子标签切换 -->
    <div class="ph-page-header">
      <h1 class="ph-page-title">订阅管理</h1>
      <v-btn-toggle v-model="activeTab" mandatory color="primary" variant="tonal" density="compact"
        rounded="lg" aria-label="订阅视图">
        <v-btn v-for="tab in tabs" :key="tab.value" :value="tab.value" :icon="tab.icon" size="small"
          :title="tab.label" :aria-label="tab.label" :aria-pressed="activeTab === tab.value" />
      </v-btn-toggle>
    </div>

    <KeepAlive>
      <SubscriptionsView
        v-if="activeTab === 'subscriptions'"
        :api="api"
        :plugin-id="pluginId"
      />
      <ChartsView
        v-else
        :api="api"
        :plugin-id="pluginId"
      />
    </KeepAlive>
  </div>
</template>

<script setup>
import { ref } from "vue";
import SubscriptionsView from "./SubscriptionsView.vue";
import ChartsView from "./ChartsView.vue";

defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: "PanHub" },
});

const activeTab = ref("subscriptions");
const tabs = [
  { value: "subscriptions", label: "追更订阅", icon: "mdi-bookmark-check-outline" },
  { value: "charts", label: "自动榜单", icon: "mdi-trophy-outline" },
];
</script>
