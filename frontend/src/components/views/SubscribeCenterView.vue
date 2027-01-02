<template>
  <div class="ph-page panhub-ui">
    <!-- 统一简洁页头 + 双子标签切换 -->
    <div class="ph-page-header">
      <h1 class="ph-page-title">订阅管理</h1>
      <div class="ph-sub-view-toggle" role="group" aria-label="订阅视图">
        <v-btn v-for="tab in tabs" :key="tab.value" :icon="tab.icon" variant="text"
          class="ph-icon-action" :title="tab.label" :aria-label="tab.label"
          :aria-pressed="activeTab === tab.value" @click="activeTab = tab.value" />
      </div>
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
  { value: "charts", label: "榜单订阅", icon: "mdi-trophy-outline" },
];
</script>

<style scoped>
.ph-sub-view-toggle {
  display: inline-flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 5px;
  padding: 4px;
  border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  border-radius: 13px;
  background-color: rgba(var(--v-theme-on-surface), .06);
}

.ph-sub-view-toggle .v-btn[aria-pressed="true"] {
  color: rgb(var(--v-theme-primary));
  background-color: rgba(var(--v-theme-primary), .16);
}
</style>
