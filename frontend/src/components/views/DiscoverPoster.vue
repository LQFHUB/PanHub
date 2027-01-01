<template>
  <article class="ph-discover-poster">
    <div class="ph-discover-poster__image" :class="{ 'ph-discover-poster__image--rated': rating }">
      <button type="button" class="ph-discover-poster__main" :aria-label="`查看《${item.title}》详情`"
        @click="$emit('select', $event)">
        <img v-if="poster && !broken" :src="poster" alt="" loading="lazy" decoding="async" @error="broken = true" />
        <v-icon v-else class="ph-discover-poster__placeholder" icon="mdi-movie-open-outline" size="32" />
        <span v-if="names.length" class="ph-library-stack" :title="names.join('、')">
          <span v-for="name in names" :key="name" class="ph-library-badge">{{ name }}</span>
        </span>
        <span v-if="rating" class="ph-discover-poster__rating" :title="`评分 ${rating}`">★ {{ rating }}</span>
      </button>
      <button type="button" class="ph-poster-action ph-poster-action--search" title="搜网盘资源" aria-label="搜网盘资源"
        @click="$emit('search')">
        <v-icon icon="mdi-magnify" size="20" />
      </button>
      <button type="button" class="ph-poster-action ph-poster-action--subscribe"
        :class="{ 'ph-poster-action--subscribed': item.subscribed }"
        :title="subscriptionLabel" :aria-label="subscriptionLabel" :aria-busy="busy || undefined"
        @click="$emit('subscription', $event)">
        <v-icon :icon="item.subscribed ? 'mdi-bookmark-check' : 'mdi-bookmark-plus-outline'" size="20" />
      </button>
    </div>
    <div class="ph-discover-poster__caption">
      <strong :title="item.title">{{ item.title }}</strong>
      <span v-if="item.year">{{ item.year }}</span>
    </div>
  </article>
</template>

<script setup>
import { computed, ref, watch } from "vue";
import { embyLibraryNames } from "../../utils/discover.js";
const props = defineProps({ item: { type: Object, required: true }, poster: { type: String, default: "" }, busy: Boolean });
defineEmits(["select", "search", "subscription"]);
const broken = ref(false);
const names = computed(() => embyLibraryNames(props.item));
const rating = computed(() => Number.isFinite(Number(props.item.rating)) && Number(props.item.rating) > 0
  ? Number(props.item.rating).toFixed(1) : "");
const subscriptionLabel = computed(() => props.item.subscribed ? "已订阅 · 管理订阅" : "未订阅 · 追更订阅");
watch(() => props.poster, () => { broken.value = false; });
</script>

<style scoped>
.ph-discover-poster { min-width: 0; text-align: start; }
.ph-discover-poster__image { position: relative; isolation: isolate; aspect-ratio: 2 / 3; border-radius: var(--ph-radius-card); background: rgba(var(--v-theme-on-surface), .09); }
.ph-discover-poster__main { position: absolute; inset: 0; width: 100%; overflow: hidden; border-radius: inherit; }
.ph-discover-poster button:focus-visible { outline: 2px solid rgb(var(--v-theme-primary)); outline-offset: 2px; }
.ph-discover-poster__main img { display: block; width: 100%; height: 100%; object-fit: cover; transition: transform .2s ease; }
@media (hover: hover) and (prefers-reduced-motion: no-preference) {
  .ph-discover-poster:hover img { transform: scale(1.035); }
}
.ph-discover-poster__placeholder { position: absolute; inset: 0; margin: auto; opacity: .45; }
.ph-library-stack { position: absolute; top: 6px; left: 6px; right: 6px; display: flex; flex-direction: column; align-items: flex-start; gap: 3px; text-align: start; }
.ph-discover-poster__image--rated .ph-library-stack { right: 3.25rem; }
.ph-library-badge { display: block; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; padding: 2px 5px; border-radius: 5px; background: #122b26ed; color: #fff; font-size: .68rem; font-weight: 650; line-height: 1.2; }
.ph-discover-poster__rating { position: absolute; top: 6px; right: 6px; padding: 2px 5px; border-radius: 5px; background: #211b15ed; color: #ffd573; font-size: .68rem; font-weight: 700; line-height: 1.2; white-space: nowrap; }
.ph-discover-poster__caption { min-width: 0; padding: 5px 2px 0; }
.ph-discover-poster__caption strong { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: .88rem; }
.ph-discover-poster__caption > span { display: block; font-size: .72rem; opacity: .72; }
.ph-poster-action { position: absolute; bottom: 5px; display: grid; place-items: center; width: 32px; height: 32px; border-radius: 50%; background: #15151be8; color: #fff; transition: opacity .15s, background-color .15s; }
.ph-poster-action:hover { background: #34323f; }
.ph-poster-action--search { left: 5px; }
.ph-poster-action--subscribe { right: 5px; }
.ph-poster-action--subscribed { background: #3a2718f2; color: #ffd573; }
.ph-poster-action--subscribed:hover { background: #523720; }
@media (hover: hover) and (pointer: fine) {
  .ph-poster-action { opacity: 0; pointer-events: none; }
  .ph-discover-poster:hover .ph-poster-action,
  .ph-discover-poster:focus-within .ph-poster-action { opacity: 1; pointer-events: auto; }
}
@media (any-pointer: coarse) {
  .ph-discover-poster .ph-poster-action { opacity: 1; pointer-events: auto; width: 44px; height: 44px; }
}
</style>
