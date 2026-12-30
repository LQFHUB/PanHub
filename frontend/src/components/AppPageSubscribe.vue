<template>
  <SubscribeCenterView :api="api" :plugin-id="pluginId" />
</template>

<script setup>
import "../styles/panhub.css";
import SubscribeCenterView from "./views/SubscribeCenterView.vue";

defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: "PanHub" },
  navKey: { type: String, default: "subscribe" },
});
</script>
