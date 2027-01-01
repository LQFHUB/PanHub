<template>
  <v-dialog :model-value="modelValue" :aria-label="`${item.title} · 影片详情`" max-width="880" scrollable
    @update:model-value="$emit('update:modelValue', $event)" @after-leave="$emit('closed')">
    <v-card class="panhub-ui ph-detail" rounded="xl">
      <v-card-text class="pa-0">
        <header class="ph-detail__hero">
          <img v-if="poster && !broken" class="ph-detail__backdrop" :src="poster" alt="" aria-hidden="true" @error="broken = true" />
          <v-btn class="ph-detail__close" icon="mdi-close" size="small" variant="tonal" title="关闭详情" aria-label="关闭详情"
            @click="$emit('update:modelValue', false)" />
          <div class="ph-detail__poster">
            <img v-if="poster && !broken" :src="poster" alt="" @error="broken = true" />
            <v-icon v-else icon="mdi-movie-open-outline" size="32" />
          </div>
          <div class="ph-detail__heading">
            <p class="text-caption text-medium-emphasis mb-1">{{ sourceLabel }} · {{ item.media_type === 'tv' ? '剧集' : '电影' }}</p>
            <h2>{{ item.title }}</h2>
            <p v-if="subtitle" class="text-body-2 text-medium-emphasis mt-1">{{ subtitle }}</p>
            <div v-if="item.genres?.length" class="d-flex flex-wrap ga-1 mt-2">
              <v-chip v-for="genre in item.genres" :key="genre" size="x-small" variant="tonal">{{ genre }}</v-chip>
            </div>
            <div class="d-flex flex-wrap ga-2 mt-4">
              <v-btn rounded="pill" color="primary" variant="flat" size="small" prepend-icon="mdi-cloud-search-outline" @click="$emit('search')">搜网盘资源</v-btn>
              <v-btn rounded="pill" color="primary" variant="tonal" size="small" :disabled="item.subscribed"
                :loading="subscribing" :prepend-icon="item.subscribed ? 'mdi-bookmark-check' : 'mdi-bookmark-plus-outline'"
                @click="$emit('subscribe')">{{ item.subscribed ? '已订阅' : '追更订阅' }}</v-btn>
            </div>
          </div>
        </header>
        <div class="ph-detail__body">
          <section class="ph-card pa-4">
            <h3 class="text-subtitle-1 font-weight-bold mb-2">剧情简介</h3>
            <p class="text-body-2">{{ item.overview || '暂无剧情简介' }}</p>
          </section>
          <section class="ph-card pa-4">
            <h3 class="text-subtitle-1 font-weight-bold mb-2">影片信息</h3>
            <dl class="ph-detail__facts text-body-2">
              <dt>来源</dt><dd>{{ sourceLabel }}</dd>
              <template v-if="item.year"><dt>年份</dt><dd>{{ item.year }}</dd></template>
              <template v-if="Number(item.rating) > 0"><dt>评分</dt><dd>★ {{ Number(item.rating).toFixed(1) }}</dd></template>
              <template v-if="item.region_label || item.region"><dt>地区</dt><dd>{{ item.region_label || item.region }}</dd></template>
              <template v-if="item.episodes_info"><dt>集数</dt><dd>{{ item.episodes_info }}</dd></template>
              <template v-if="names.length">
                <dt>Emby</dt><dd class="d-flex flex-wrap ga-1">
                  <span v-for="name in names" :key="name" class="ph-detail__library">{{ name }}</span>
                </dd>
              </template>
            </dl>
          </section>
        </div>
      </v-card-text>
    </v-card>
  </v-dialog>
</template>

<script setup>
import { computed, ref, watch } from "vue";
import { embyLibraryNames } from "../../utils/discover.js";
const props = defineProps({
  modelValue: Boolean, item: { type: Object, required: true }, poster: String, sourceLabel: String, subscribing: Boolean,
});
defineEmits(["update:modelValue", "closed", "search", "subscribe"]);
const broken = ref(false);
watch(() => props.poster, () => { broken.value = false; });
const names = computed(() => embyLibraryNames(props.item));
const subtitle = computed(() => [
  props.item.original_title !== props.item.title ? props.item.original_title : "", props.item.year,
].filter(Boolean).join(" · "));
</script>

<style scoped>
.ph-detail__hero { position: relative; isolation: isolate; overflow: hidden; display: grid; grid-template-columns: 140px minmax(0, 1fr); align-items: end; gap: 20px; padding: 34px 24px 20px; }
.ph-detail__hero::before, .ph-detail__backdrop { position: absolute; inset: 0; width: 100%; height: 100%; z-index: -1; }
.ph-detail__backdrop { object-fit: cover; object-position: center 36%; filter: blur(16px); opacity: .22; transform: scale(1.08); }
.ph-detail__hero::before { content: ""; background: linear-gradient(135deg, rgba(var(--v-theme-primary), .13), transparent 70%); }
.ph-detail__close { position: absolute; top: 8px; right: 8px; }
.ph-detail__poster { aspect-ratio: 2 / 3; display: grid; place-items: center; overflow: hidden; border-radius: var(--ph-radius-card); background: rgba(var(--v-theme-on-surface), .07); }
.ph-detail__poster img { width: 100%; height: 100%; object-fit: cover; }
.ph-detail__heading { min-width: 0; overflow-wrap: anywhere; }
.ph-detail__heading h2 { font-size: clamp(1.25rem, 4vw, 2rem); line-height: 1.2; }
.ph-detail__body { display: grid; grid-template-columns: minmax(0, 1.8fr) minmax(0, 1fr); gap: 12px; align-items: start; padding: 0 24px 24px; }
.ph-detail__body p { white-space: pre-line; overflow-wrap: anywhere; }
.ph-detail__facts { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 8px 12px; }
.ph-detail__facts dt { opacity: .72; }
.ph-detail__facts dd, .ph-detail__library { min-width: 0; overflow-wrap: anywhere; }
.ph-detail__library { padding: 1px 6px; border-radius: 5px; background: rgba(var(--v-theme-primary), .12); }
@media (max-width: 599px) {
  .ph-detail__hero { grid-template-columns: 76px minmax(0, 1fr); gap: 12px; padding: 34px 12px 12px; align-items: start; }
  .ph-detail__body { grid-template-columns: minmax(0, 1fr); padding: 0 12px 12px; }
}
</style>
