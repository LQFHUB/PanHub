<template>
  <DiscoverView :api="api" :plugin-id="pluginId" />
</template>

<script setup>
import "../styles/panhub.css";
import DiscoverView from "./views/DiscoverView.vue";

defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: "PanHub" },
  navKey: { type: String, default: "main" },
});
</script>
