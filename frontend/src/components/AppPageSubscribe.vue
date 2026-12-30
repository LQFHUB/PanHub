<template>
  <div class="panhub-app-subscribe pa-2 pa-sm-4">
    <v-card flat class="border rounded-lg">
      <v-card-item class="py-3 px-4">
        <template #prepend>
          <v-avatar color="primary" variant="tonal" size="40">
            <v-icon icon="mdi-cloud-sync-outline" size="22" />
          </v-avatar>
        </template>
        <v-card-title class="text-h6 font-weight-bold">
          网盘订阅中心
        </v-card-title>
        <v-card-subtitle class="text-caption">
          管理独立追更订阅（支持画质洗版）与豆瓣 / TMDB 自动化榜单订阅
        </v-card-subtitle>
      </v-card-item>

      <v-divider />

      <v-tabs
        v-model="activeTab"
        color="primary"
        density="comfortable"
        class="px-3"
      >
        <v-tab value="subscriptions" prepend-icon="mdi-bookmark-multiple-outline">
          独立订阅
        </v-tab>
        <v-tab value="charts" prepend-icon="mdi-trophy-outline">
          榜单订阅（豆瓣 &amp; TMDB）
        </v-tab>
      </v-tabs>

      <v-divider />

      <v-card-text class="pa-3 pa-sm-4">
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
      </v-card-text>
    </v-card>
  </div>
</template>

<script setup>
import { ref } from "vue";
import SubscriptionsView from "./views/SubscriptionsView.vue";
import ChartsView from "./views/ChartsView.vue";

defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: "PanHub" },
  navKey: { type: String, default: "subscribe" },
});

const activeTab = ref("subscriptions");
</script>
