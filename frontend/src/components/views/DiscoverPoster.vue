<template>
  <article class="ph-discover-poster">
    <div class="ph-discover-poster__image">
      <button type="button" class="ph-discover-poster__main" :aria-label="`查看《${item.title}》详情`"
        @click="$emit('select', $event)">
        <img v-if="poster && !broken" :src="poster" alt="" loading="lazy" decoding="async" @error="broken = true" />
        <v-icon v-else class="ph-discover-poster__placeholder" icon="mdi-movie-open-outline" size="32" />
        <span v-if="names.length || rating" class="ph-poster-badges">
          <span v-if="names.length" class="ph-library-stack">
            <span v-for="name in names" :key="name" class="ph-library-badge" :title="name">
              <span class="ph-library-badge__name">{{ name }}</span>
            </span>
          </span>
          <span v-if="rating" class="ph-discover-poster__rating" :title="`评分 ${rating}`">★ {{ rating }}</span>
        </span>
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
.ph-discover-poster {
  --action-opacity: 0;
  --action-pointer: none;
  --action-offset: 4px;
  --action-size: 32px;
  --scrim-opacity: 0;
  min-width: 0;
  text-align: start;
}
.ph-discover-poster:has(button:focus-visible) {
  --action-opacity: 1;
  --action-pointer: auto;
  --action-offset: 0px;
  --scrim-opacity: 1;
}
@media (hover: hover) {
  .ph-discover-poster:hover {
    --action-opacity: 1;
    --action-pointer: auto;
    --action-offset: 0px;
    --scrim-opacity: 1;
  }
}
@media (hover: none) {
  .ph-discover-poster {
    --action-opacity: 1;
    --action-pointer: auto;
    --action-offset: 0px;
    --action-size: 44px;
  }
}
.ph-discover-poster__image { position: relative; isolation: isolate; aspect-ratio: 2 / 3; border-radius: var(--ph-radius-card); background: rgba(var(--v-theme-on-surface), .09); }
.ph-discover-poster__image::after {
  content: '';
  position: absolute;
  z-index: 1;
  inset: auto 0 0;
  height: min(42%, 68px);
  border-radius: 0 0 var(--ph-radius-card) var(--ph-radius-card);
  background: linear-gradient(to top, #0a0a12b8, transparent);
  pointer-events: none;
  opacity: var(--scrim-opacity);
  transition: opacity .18s ease;
}
.ph-discover-poster__main { position: absolute; inset: 0; width: 100%; overflow: hidden; border-radius: inherit; }
.ph-discover-poster button:focus-visible { outline: 2px solid rgb(var(--v-theme-primary)); outline-offset: 2px; }
.ph-discover-poster__main img { display: block; width: 100%; height: 100%; object-fit: cover; transition: transform .2s ease; }
@media (hover: hover) and (prefers-reduced-motion: no-preference) {
  .ph-discover-poster:hover img { transform: scale(1.035); }
}
.ph-discover-poster__placeholder { position: absolute; inset: 0; margin: auto; opacity: .45; }
.ph-poster-badges {
  position: absolute;
  inset: 7px 7px 43%;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  grid-template-rows: minmax(0, 1fr);
  align-items: start;
  column-gap: 5px;
  pointer-events: none;
}
.ph-library-stack {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
  min-width: 0;
  max-width: 8.75rem;
  max-height: 100%;
  overflow: auto;
  scrollbar-width: thin;
  text-align: start;
  pointer-events: auto;
}
.ph-library-stack:only-child { max-width: min(8.75rem, 74%); }
.ph-library-badge,
.ph-discover-poster__rating {
  border: 1px solid #ffffff24;
  border-radius: 6px;
  padding: 2px 5px;
  background: #151821b8;
  backdrop-filter: blur(8px) saturate(115%);
  box-shadow: inset 0 1px 0 #ffffff0d, 0 1px 3px #080b1044;
  font-size: .625rem;
  line-height: 1.25;
  white-space: nowrap;
}
.ph-library-badge {
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
  gap: 4px;
  max-width: 100%;
  color: #f1f4fa;
  font-weight: 550;
  letter-spacing: .015em;
}
.ph-library-badge::before {
  content: '';
  flex: 0 0 4px;
  height: 4px;
  border-radius: 50%;
  background: #a7c4de;
}
.ph-library-badge:nth-child(3n + 2)::before { background: #a9ccbd; }
.ph-library-badge:nth-child(3n + 3)::before { background: #c4b4df; }
.ph-library-badge__name { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.ph-discover-poster__rating { grid-column: 2; color: #ffd785; font-weight: 700; font-variant-numeric: tabular-nums; pointer-events: auto; }
.ph-discover-poster__caption { min-width: 0; padding: 5px 2px 0; }
.ph-discover-poster__caption strong { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: .88rem; }
.ph-discover-poster__caption > span { display: block; font-size: .72rem; opacity: .72; }
.ph-poster-action {
  position: absolute;
  z-index: 2;
  bottom: 5px;
  display: grid;
  place-items: center;
  width: var(--action-size);
  height: var(--action-size);
  border: 1px solid #ffffff30;
  border-radius: 50%;
  background: #15151bd4;
  color: #fff;
  opacity: var(--action-opacity);
  pointer-events: var(--action-pointer);
  transform: translateY(var(--action-offset));
  transition: opacity .18s ease, transform .18s ease, background-color .15s ease;
}
.ph-poster-action:hover { background: #34323f; }
.ph-poster-action--search { left: 5px; }
.ph-poster-action--subscribe { right: 5px; }
.ph-poster-action--subscribed { background: #3a2718e8; color: #ffd573; }
.ph-poster-action--subscribed:hover { background: #523720; }
@media (prefers-reduced-motion: reduce) {
  .ph-poster-action,
  .ph-discover-poster__image::after { transition: none; }
}
</style>
