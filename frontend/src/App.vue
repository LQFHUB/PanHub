<template>
  <div class="panhub-dev-shell pa-4">
    <div class="d-flex align-center justify-space-between mb-4">
      <div class="text-h6 font-weight-bold">PanHub 本地预览</div>
      <v-btn-toggle v-model="view" mandatory density="compact" color="primary">
        <v-btn value="page">状态概览</v-btn>
        <v-btn value="config">插件配置</v-btn>
        <v-btn value="dashboard">仪表板卡片</v-btn>
      </v-btn-toggle>
    </div>

    <Page
      v-if="view === 'page'"
      :api="mockApi"
      @switch="view = 'config'"
      @close="view = 'dashboard'"
    />
    <Config
      v-else-if="view === 'config'"
      :api="mockApi"
      :initial-config="devConfig"
      plugin-id="PanHub"
      :show-switch="true"
      @save="onSave"
      @switch="view = 'page'"
      @close="view = 'page'"
    />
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
import Page from "./components/Page.vue";
import Config from "./components/Config.vue";
import Dashboard from "./components/Dashboard.vue";
import { createDefaultConfig } from "./config/fields.js";

const view = ref("page");
const devConfig = ref(createDefaultConfig());

const mockApi = {
  async get() {
    return { code: 0, msg: "ok", data: {} };
  },
  async post() {
    return { code: 0, msg: "ok", data: {} };
  },
  async delete() {
    return { code: 0, msg: "ok", data: {} };
  },
};

function onSave(payload) {
  devConfig.value = payload;
}
</script>
