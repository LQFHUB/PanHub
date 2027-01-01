<template>
  <button type="button" class="ph-discover-poster" :aria-label="`查看《${item.title}》详情`" @click="$emit('select', $event)">
    <div class="ph-discover-poster__image">
      <img v-if="poster && !broken" :src="poster" alt="" loading="lazy" decoding="async" @error="broken = true" />
      <v-icon v-else class="ph-discover-poster__placeholder" icon="mdi-movie-open-outline" size="32" />
      <div v-if="names.length" class="ph-library-stack" :title="names.join('、')">
        <span v-for="name in names.slice(0, 2)" :key="name" class="ph-library-badge">{{ name }}</span>
        <span v-if="names.length > 2" class="ph-library-badge">+{{ names.length - 2 }}</span>
      </div>
      <span v-if="item.subscribed" class="ph-discover-poster__subscribed" title="已订阅">
        <v-icon icon="mdi-bookmark-check" size="14" />
      </span>
      <div class="ph-discover-poster__caption">
        <strong :title="item.title">{{ item.title }}</strong>
        <span v-if="item.year || Number(item.rating) > 0">
          <span>{{ item.year }}</span>
          <span v-if="Number(item.rating) > 0" class="ph-discover-poster__rating">★ {{ Number(item.rating).toFixed(1) }}</span>
        </span>
      </div>
    </div>
  </button>
</template>

<script setup>
import { computed, ref, watch } from "vue";
import { embyLibraryNames } from "../../utils/discover.js";
const props = defineProps({ item: { type: Object, required: true }, poster: { type: String, default: "" } });
defineEmits(["select"]);
const broken = ref(false);
const names = computed(() => embyLibraryNames(props.item));
watch(() => props.poster, () => { broken.value = false; });
</script>

<style scoped>
.ph-discover-poster { width: 100%; min-width: 0; border-radius: var(--ph-radius-card); text-align: start; }
.ph-discover-poster:focus-visible { outline: 2px solid rgb(var(--v-theme-primary)); outline-offset: 2px; }
.ph-discover-poster__image { position: relative; isolation: isolate; overflow: hidden; aspect-ratio: 2 / 3; border-radius: inherit; background: rgba(var(--v-theme-on-surface), .09); }
.ph-discover-poster__image img { display: block; width: 100%; height: 100%; object-fit: cover; transition: transform .2s ease; }
@media (hover: hover) and (prefers-reduced-motion: no-preference) {
  .ph-discover-poster:hover img { transform: scale(1.035); }
}
.ph-discover-poster__placeholder { position: absolute; inset: 0; margin: auto; opacity: .45; }
.ph-library-stack { position: absolute; top: 6px; left: 6px; max-width: 74%; display: flex; flex-direction: column; align-items: flex-start; gap: 3px; }
.ph-library-badge { display: block; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; padding: 2px 6px; border-radius: 5px; background: #122b26ed; color: #fff; font-size: .68rem; font-weight: 650; line-height: 1.2; }
.ph-discover-poster__subscribed { position: absolute; top: 6px; right: 6px; display: grid; place-items: center; width: 20px; height: 20px; border-radius: 5px; color: #fff; background: #163122df; }
.ph-discover-poster__caption { position: absolute; inset: auto 0 0; padding: 22px 8px 8px; background: linear-gradient(transparent, #121215eb 58%); color: white; }
.ph-discover-poster__caption strong { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: .88rem; }
.ph-discover-poster__caption > span { display: flex; justify-content: space-between; font-size: .72rem; }
.ph-discover-poster__rating { color: #ffd573; white-space: nowrap; }
@media (max-width: 599px) { .ph-library-stack { max-width: 68%; } }
</style>
