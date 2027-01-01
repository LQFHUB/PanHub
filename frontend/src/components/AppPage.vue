<template>
  <div ref="shell">
    <DiscoverView v-show="!searchRequest" ref="discover" :api="api" :plugin-id="pluginId"
      :active="!searchRequest" @search="showResults" />
    <SearchTransferView v-if="searchRequest" ref="results" :api="api" :plugin-id="pluginId"
      :initial-search="searchRequest" @back="returnToCharts" />
  </div>
</template>

<script setup>
import "../styles/panhub.css";
import { nextTick, ref } from "vue";
import DiscoverView from "./views/DiscoverView.vue";
import SearchTransferView from "./views/SearchTransferView.vue";
import { useMoviePilotSearch } from "../composables/useMoviePilotSearch.js";

defineProps({
  api: { type: Object, default: () => ({}) },
  pluginId: { type: String, default: "PanHub" },
  navKey: { type: String, default: "main" },
});

const shell = ref(null);
const discover = ref(null);
const results = ref(null);
const searchRequest = ref(null);
let savedScroll = [];
let previousFocus;

useMoviePilotSearch(() => !searchRequest.value, (keyword) => showResults({ keyword }));

async function showResults(request) {
  savedScroll = [];
  previousFocus = shell.value?.contains(document.activeElement) ? document.activeElement : null;
  for (let node = shell.value; node; node = node.parentElement) {
    if (node === document.scrollingElement || node.scrollHeight > node.clientHeight) {
      savedScroll.push([node, node.scrollTop]);
    }
  }
  searchRequest.value = request;
  await nextTick();
  results.value?.focusHeading();
}

async function returnToCharts() {
  searchRequest.value = null;
  await nextTick();
  for (const [node, top] of savedScroll) node.scrollTo({ top, behavior: "instant" });
  if (previousFocus?.isConnected) previousFocus.focus({ preventScroll: true });
  else discover.value?.focusCharts();
}
</script>
