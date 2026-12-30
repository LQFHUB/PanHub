<template>
  <div class="ph-page panhub-ui">
    <!-- 统一简洁页头 + 双子标签切换 -->
    <div class="ph-page-header">
      <div class="d-flex flex-wrap align-center ga-3">
        <span class="ph-page-title">订阅管理</span>
        <v-btn-toggle
          v-model="activeTab"
          mandatory
          color="primary"
          variant="tonal"
          density="compact"
          rounded="lg"
        >
          <v-btn value="subscriptions" size="small" prepend-icon="mdi-bookmark-check-outline" class="px-4 font-weight-medium">
            追更订阅
          </v-btn>
          <v-btn value="charts" size="small" prepend-icon="mdi-trophy-outline" class="px-4 font-weight-medium">
            自动榜单
          </v-btn>
        </v-btn-toggle>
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
</script>
