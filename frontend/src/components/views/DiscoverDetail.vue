<template>
  <v-dialog :model-value="modelValue" :aria-label="`${item.title} · 影片详情`" max-width="880" scrollable
    @update:model-value="$emit('update:modelValue', $event)" @after-leave="$emit('closed')">
    <v-card class="panhub-ui ph-detail" rounded="xl">
      <v-btn class="ph-detail__close" icon="mdi-close" size="small" variant="flat" title="关闭详情" aria-label="关闭详情"
        @click="$emit('update:modelValue', false)" />
      <v-card-text class="ph-detail__scroll pa-0">
        <header class="ph-detail__hero">
          <img v-if="heroArt && heroArt !== brokenBackdrop" class="ph-detail__backdrop" :src="heroArt" alt="" aria-hidden="true"
            @error="brokenBackdrop = heroArt" />
          <div class="ph-detail__poster">
            <img v-if="poster && !brokenPoster" :src="poster" alt="" @error="brokenPoster = true" />
            <v-icon v-else icon="mdi-movie-open-outline" size="34" />
          </div>
          <div class="ph-detail__heading">
            <p class="ph-detail__eyebrow">{{ item.media_type === 'tv' ? '剧集' : '电影' }} · {{ sourceLabel }}</p>
            <h2>{{ item.title }}</h2>
            <p v-if="originalTitle" class="ph-detail__original">{{ originalTitle }}</p>
            <p v-if="summary" class="ph-detail__summary">{{ summary }}</p>
            <div v-if="rating || genres.length" class="ph-detail__chips">
              <span v-if="rating" class="ph-detail__rating" :title="`${sourceLabel}评分（满分 10）`">
                <v-icon icon="mdi-star" size="17" /><strong>{{ rating }}</strong><small>/ 10</small>
              </span>
              <span v-for="genre in genres" :key="genre" class="ph-detail__genre">{{ genre }}</span>
            </div>
            <div v-if="names.length" class="ph-detail__libraries" aria-label="Emby 入库媒体库">
              <v-icon icon="mdi-play-box-multiple-outline" size="16" title="Emby 入库媒体库" />
              <span v-for="name in names" :key="name" class="ph-detail__library" :title="name">{{ name }}</span>
            </div>
          </div>
          <div class="ph-detail__actions">
            <v-btn rounded="lg" color="primary" variant="flat" prepend-icon="mdi-cloud-search-outline" @click="$emit('search')">搜索网盘资源</v-btn>
            <v-btn rounded="lg" variant="tonal" :disabled="item.subscribed" :loading="subscribing"
              :prepend-icon="item.subscribed ? 'mdi-bookmark-check' : 'mdi-bookmark-plus-outline'"
              @click="$emit('subscribe')">{{ item.subscribed ? '已订阅追更' : '添加追更订阅' }}</v-btn>
          </div>
        </header>
        <div class="ph-detail__body">
          <section class="ph-detail__story">
            <h3>剧情简介</h3>
            <p>{{ overview || '暂无剧情简介' }}</p>
          </section>
          <section class="ph-detail__metadata">
            <h3>{{ directors.length || actors.length ? '演职员与影片信息' : '影片信息' }}</h3>
            <dl class="ph-detail__facts">
              <template v-if="directors.length"><dt>导演</dt><dd>{{ directors.join('、') }}</dd></template>
              <template v-if="actors.length"><dt>主演</dt><dd>{{ actors.join('、') }}</dd></template>
              <template v-if="releaseDate"><dt>{{ item.media_type === 'tv' ? '首播' : '上映' }}</dt><dd>{{ releaseDate }}</dd></template>
              <template v-if="episodes"><dt>集数</dt><dd>{{ episodes }}</dd></template>
              <dt>来源</dt><dd>{{ sourceLabel }}</dd>
            </dl>
          </section>
        </div>
      </v-card-text>
    </v-card>
  </v-dialog>
</template>

<script setup>
import { computed, ref, watch } from "vue";
import { buildPosterProxyUrl, unwrapResponse } from "../../api/http.js";
import { embyLibraryNames } from "../../utils/discover.js";

const props = defineProps({
  modelValue: Boolean, item: { type: Object, required: true }, poster: String, sourceLabel: String, subscribing: Boolean,
  api: Object, pluginId: String,
});
defineEmits(["update:modelValue", "closed", "search", "subscribe"]);
const brokenPoster = ref(false);
const brokenBackdrop = ref("");
const details = ref({});
watch(() => props.poster, () => { brokenPoster.value = false; });
const identity = computed(() => {
  const item = props.item;
  const douban = item.source === "douban";
  return { id: douban ? item.douban_id : item.tmdb_id, source: douban ? "douban" : "themoviedb", type: item.media_type };
});
watch(() => [props.modelValue, identity.value.id, identity.value.source, identity.value.type],
  async ([open, id, source, type], _, onCleanup) => {
    if (!open) return;
    details.value = {};
    brokenBackdrop.value = "";
    if (!/^\d+$/.test(String(id || "")) || !["movie", "tv"].includes(type) || !props.api?.get) return;
    const controller = new AbortController();
    onCleanup(() => controller.abort());
    try {
      const data = unwrapResponse(await props.api.get(`media/${encodeURIComponent(id)}`, {
        params: { media_source: source, type_name: type }, signal: controller.signal, feedback: "silent",
      }));
      if (!controller.signal.aborted && data?.title) details.value = data;
    } catch {
      // The discovery item remains usable on hosts without this API or if the source is unavailable.
    }
  }, { immediate: true });

const names = computed(() => embyLibraryNames(props.item));
const textList = (items) => Array.isArray(items) ? [...new Set(items.map((it) => it?.name || (typeof it === "string" ? it : "")).filter(Boolean))] : [];
const firstList = (...items) => items.map(textList).find((list) => list.length) || [];
const backdrop = computed(() => buildPosterProxyUrl(details.value.backdrop_path || props.item.backdrop_url || "", props.pluginId));
const heroArt = computed(() => backdrop.value && brokenBackdrop.value !== backdrop.value ? backdrop.value : (!brokenPoster.value && props.poster));
const originalTitle = computed(() => {
  const original = details.value.original_title || details.value.original_name || props.item.original_title;
  return original !== props.item.title ? original : "";
});
const genres = computed(() => firstList(details.value.genres, props.item.genres).slice(0, 8));
const directors = computed(() => firstList(details.value.directors, props.item.directors).slice(0, 4));
const actors = computed(() => firstList(details.value.actors, props.item.actors, props.item.casts).slice(0, 8));
const rating = computed(() => {
  const value = Number(props.item.rating || details.value.vote_average);
  return Number.isFinite(value) && value > 0 ? value.toFixed(1) : "";
});
const regionNames = new Intl.DisplayNames(["zh-CN"], { type: "region" });
const summary = computed(() => {
  const runtime = Number(details.value.runtime || details.value.episode_run_time?.[0] || props.item.runtime);
  const regionCodes = textList(details.value.origin_country).map((code) => /^[A-Z]{2}$/.test(code) ? regionNames.of(code) : code);
  const regions = textList(details.value.production_countries);
  return [details.value.year || props.item.year, runtime > 0 ? `${runtime} 分钟` : "",
    (regions.length ? regions : regionCodes).join("、") || props.item.region_label || props.item.region,
  ].filter(Boolean).join("  ·  ");
});
const overview = computed(() => details.value.overview || props.item.overview);
const releaseDate = computed(() => details.value.release_date || details.value.first_air_date || props.item.release_date);
const episodes = computed(() => details.value.number_of_episodes || props.item.episodes_info);
</script>

<style scoped>
.ph-detail { --detail-pad: clamp(24px, 5vw, 48px); position: relative; }
.ph-detail__scroll { overflow-x: hidden; overscroll-behavior-y: contain; }
.ph-detail__hero {
  display: grid;
  grid-template-columns: clamp(144px, 22vw, 192px) minmax(0, 1fr);
  grid-template-areas: "poster heading" "poster actions";
  grid-template-rows: 1fr auto;
  align-items: end;
  column-gap: clamp(22px, 4vw, 36px);
  row-gap: 20px;
  position: relative;
  isolation: isolate;
  overflow: hidden;
  padding: 46px var(--detail-pad) 30px;
}
.ph-detail__hero::before, .ph-detail__backdrop { position: absolute; inset: 0; width: 100%; height: 100%; }
.ph-detail__backdrop { z-index: -2; object-fit: cover; object-position: 50% 35%; filter: blur(14px) saturate(.85); opacity: .55; transform: scale(1.07); }
.ph-detail__hero::before {
  z-index: -1;
  content: "";
  background: linear-gradient(0deg, rgb(var(--v-theme-surface)) 0%, rgba(var(--v-theme-surface), .83) 33%, transparent 100%),
    linear-gradient(110deg, rgba(var(--v-theme-surface), .18), rgba(var(--v-theme-surface), .79) 75%),
    radial-gradient(ellipse at 16% 0%, rgba(var(--v-theme-primary), .22), transparent 64%);
}
.ph-detail__close { position: absolute; z-index: 1; top: 12px; right: 12px; background: rgba(var(--v-theme-surface), .88); }
.ph-detail__poster { grid-area: poster; align-self: start; aspect-ratio: 2 / 3; display: grid; place-items: center; overflow: hidden; border-radius: 12px; background: rgba(var(--v-theme-on-surface), .08); box-shadow: 0 10px 26px #11172540, 0 0 0 1px #ffffff22; }
.ph-detail__poster img { display: block; width: 100%; height: 100%; object-fit: cover; }
.ph-detail__heading { grid-area: heading; min-width: 0; overflow-wrap: anywhere; }
.ph-detail__heading h2 { font-size: clamp(1.65rem, 4vw, 2.65rem); font-weight: 760; letter-spacing: -.025em; line-height: 1.13; }
.ph-detail__eyebrow { font-size: .75rem; font-weight: 650; letter-spacing: .1em; opacity: .75; margin-bottom: 7px; }
.ph-detail__original { font-size: .98rem; opacity: .77; margin-top: 5px; }
.ph-detail__summary { font-size: .875rem; line-height: 1.55; opacity: .79; margin-top: 8px; }
.ph-detail__chips, .ph-detail__libraries, .ph-detail__actions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.ph-detail__chips { margin-top: 12px; }
.ph-detail__rating { display: inline-flex; align-items: center; gap: 4px; padding-right: 5px; font-variant-numeric: tabular-nums; }
.ph-detail__rating .v-icon { color: #d99726; }
.ph-detail__rating strong { font-size: 1.2rem; font-weight: 750; }
.ph-detail__rating small { opacity: .61; }
.ph-detail__genre, .ph-detail__library { border-radius: 999px; padding: 2px 8px; font-size: .72rem; line-height: 1.55; }
.ph-detail__genre { border: 1px solid rgba(var(--v-theme-on-surface), .14); background: rgba(var(--v-theme-surface), .42); }
.ph-detail__libraries { margin-top: 11px; color: rgb(var(--v-theme-on-surface)); }
.ph-detail__libraries .v-icon { opacity: .68; }
.ph-detail__library { max-width: 100%; background: rgba(var(--v-theme-primary), .12); }
.ph-detail__actions { grid-area: actions; gap: 8px; }
.ph-detail__body { display: grid; grid-template-columns: minmax(0, 1.65fr) minmax(0, 1fr); gap: clamp(18px, 3.5vw, 32px); align-items: start; padding: 0 var(--detail-pad) var(--detail-pad); }
.ph-detail__body h3 { font-size: 1rem; font-weight: 730; margin-bottom: 9px; }
.ph-detail__body p { max-width: 58ch; white-space: pre-line; overflow-wrap: anywhere; font-size: .9rem; line-height: 1.85; opacity: .84; }
.ph-detail__story { border-top: 1px solid rgba(var(--v-theme-on-surface), .12); padding-top: 15px; }
.ph-detail__metadata { background: rgba(var(--v-theme-on-surface), .035); border: 1px solid rgba(var(--v-theme-on-surface), .09); border-radius: 13px; padding: 14px 16px; }
.ph-detail__facts { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 7px 10px; line-height: 1.55; }
.ph-detail__facts dt { opacity: .70; }
.ph-detail__facts dd { margin: 0; min-width: 0; overflow-wrap: anywhere; }
@media (max-width: 599px) {
  .ph-detail { --detail-pad: 16px; }
  .ph-detail__hero { grid-template-columns: clamp(78px, 23vw, 114px) minmax(0, 1fr); grid-template-areas: "poster heading" "actions actions"; align-items: start; column-gap: 13px; row-gap: 17px; padding-top: 43px; padding-bottom: 19px; }
  .ph-detail__heading h2 { font-size: clamp(1.18rem, 5.2vw, 1.55rem); }
  .ph-detail__original, .ph-detail__summary { font-size: .78rem; }
  .ph-detail__body { grid-template-columns: minmax(0, 1fr); }
  .ph-detail__actions > .v-btn { flex: 1 1 auto; }
}
</style>
