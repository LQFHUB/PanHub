<template>
  <SearchTransferView :api="api" :plugin-id="pluginId" />
</template>

<script setup>
import "../styles/panhub.css";
import SearchTransferView from "./views/SearchTransferView.vue";

defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: "PanHub" },
  navKey: { type: String, default: "search" },
});
</script>
