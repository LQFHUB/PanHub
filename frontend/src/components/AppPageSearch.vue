<template>
  <div class="panhub-app-search pa-2 pa-sm-4">
    <v-card flat class="border rounded-lg">
      <v-card-item class="py-3 px-4">
        <template #prepend>
          <v-avatar color="primary" variant="tonal" size="40">
            <v-icon icon="mdi-cloud-search-outline" size="22" />
          </v-avatar>
        </template>
        <v-card-title class="text-h6 font-weight-bold">
          网盘资源搜索与转存
        </v-card-title>
        <v-card-subtitle class="text-caption">
          聚合检索 PanSou / Telegram 频道，支持目录预览、一键转存与历史重试
        </v-card-subtitle>
        <template #append>
          <v-btn
            size="small"
            variant="tonal"
            color="primary"
            :prepend-icon="subTab === 'history' ? 'mdi-cloud-search-outline' : 'mdi-history'"
            @click="subTab = subTab === 'history' ? 'search' : 'history'"
          >
            {{ subTab === "history" ? "返回资源搜索" : "查看转存历史" }}
          </v-btn>
        </template>
      </v-card-item>

      <v-divider />

      <v-card-text class="pa-3 pa-sm-4">
        <SearchTransferView
          :api="api"
          :plugin-id="pluginId"
          :initial-sub-tab="subTab"
        />
      </v-card-text>
    </v-card>
  </div>
</template>

<script setup>
import { ref } from "vue";
import SearchTransferView from "./views/SearchTransferView.vue";

defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: "PanHub" },
  navKey: { type: String, default: "search" },
});

const subTab = ref("search");
</script>
