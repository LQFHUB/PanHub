<template>
  <div class="panhub-dev-shell pa-4">
    <div class="d-flex flex-wrap align-center justify-space-between ga-2 mb-4">
      <div class="text-h6 font-weight-bold">PanHub 本地预览</div>
      <v-btn-toggle v-model="view" mandatory density="compact" color="primary">
        <v-btn value="app-main">侧栏主入口</v-btn>
        <v-btn value="app-search">侧栏搜索</v-btn>
        <v-btn value="app-subscribe">侧栏订阅</v-btn>
        <v-btn value="page">状态概览</v-btn>
        <v-btn value="config">插件配置</v-btn>
        <v-btn value="dashboard">仪表板卡片</v-btn>
      </v-btn-toggle>
    </div>

    <AppPage
      v-if="view === 'app-main'"
      :api="mockApi"
      plugin-id="PanHub"
      nav-key="main"
    />
    <AppPageSearch
      v-else-if="view === 'app-search'"
      :api="mockApi"
      plugin-id="PanHub"
      nav-key="search"
    />
    <AppPageSubscribe
      v-else-if="view === 'app-subscribe'"
      :api="mockApi"
      plugin-id="PanHub"
      nav-key="subscribe"
    />
    <div
      v-else-if="view === 'page'"
      class="mx-auto"
      :style="{ width: '100%', maxWidth: previewMaxWidth }"
    >
      <Page
        :api="mockApi"
        @layout="onLayout"
        @switch="view = 'config'"
        @close="view = 'dashboard'"
      />
    </div>
    <div
      v-else-if="view === 'config'"
      class="mx-auto"
      :style="{ width: '100%', maxWidth: previewMaxWidth }"
    >
      <Config
        :api="mockApi"
        :initial-config="devConfig"
        plugin-id="PanHub"
        :show-switch="true"
        @layout="onLayout"
        @save="onSave"
        @switch="view = 'page'"
        @close="view = 'page'"
      />
    </div>
    <Dashboard
      v-else
      :api="mockApi"
      :config="{ key: 'overview', attrs: { title: 'PanHub 网盘中枢' } }"
      :allow-refresh="true"
      :refresh-interval="0"
    />
  </div>
</template>

<script setup>
import { ref } from "vue";
import AppPage from "./components/AppPage.vue";
import AppPageSearch from "./components/AppPageSearch.vue";
import AppPageSubscribe from "./components/AppPageSubscribe.vue";
import Page from "./components/Page.vue";
import Config from "./components/Config.vue";
import Dashboard from "./components/Dashboard.vue";
import { createDefaultConfig } from "./config/fields.js";

const view = ref("app-main");
const devConfig = ref(createDefaultConfig());
const previewMaxWidth = ref("1080px");

function onLayout(payload) {
  if (typeof payload?.maxWidth === "string" && payload.maxWidth.trim()) {
    previewMaxWidth.value = payload.maxWidth.trim();
  }
}

const mockApi = {
  async get(url) {
    if (String(url).endsWith("search/options")) {
      return {
        code: 0,
        msg: "ok",
        data: {
          sources: [
            { id: "pansou", label: "PanSou", enabled: true, configured: true },
            { id: "tg_channel", label: "Telegram 频道", enabled: true, configured: true },
          ],
          cloud_types: [{ value: "115", label: "115 网盘" }],
          default_cloud_types: ["115"],
        },
      };
    }
    if (String(url).endsWith("transfer/options")) {
      return {
        code: 0,
        msg: "ok",
        data: {
          accounts: [{ id: "acc-1", name: "115 主账号", provider: "p115", enabled: true, transfer: true }],
          default_account_id: "acc-1",
          default_target_path: "/影视",
          movie_target_path: "/影视/电影",
          tv_target_path: "/影视/剧集",
        },
      };
    }
    return { code: 0, msg: "ok", data: { items: [], total: 0 } };
  },
  async post() {
    return { code: 0, msg: "ok", data: { items: [], total: 0 } };
  },
  async delete() {
    return { code: 0, msg: "ok", data: { deleted: true } };
  },
};

function onSave(payload) {
  devConfig.value = payload;
}
</script>
