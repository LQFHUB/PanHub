<template>
  <v-app>
  <div class="panhub-dev-shell pa-2 pa-sm-4">
    <div class="d-flex flex-wrap align-center justify-space-between ga-2 mb-4">
      <div class="text-h6 font-weight-bold">PanHub 本地预览</div>
      <v-btn-toggle v-model="view" mandatory density="compact" color="primary" class="flex-wrap h-auto">
        <v-btn value="app-main">网盘榜单</v-btn>
        <v-btn value="app-subscribe">网盘订阅</v-btn>
        <v-btn value="app-search">独立搜索组件预览</v-btn>
        <v-btn value="page">状态概览</v-btn>
        <v-btn value="config">插件配置</v-btn>
        <v-btn value="dashboard">仪表板卡片</v-btn>
      </v-btn-toggle>
    </div>

    <AppPage
      v-if="view === 'app-main'"
      :api="mockApi"
      plugin-id="PanHub"
      nav-key="main"
    />
    <AppPageSearch
      v-else-if="view === 'app-search'"
      :api="mockApi"
      plugin-id="PanHub"
      nav-key="search"
    />
    <AppPageSubscribe
      v-else-if="view === 'app-subscribe'"
      :api="mockApi"
      plugin-id="PanHub"
      nav-key="subscribe"
    />
    <div
      v-else-if="view === 'page'"
      class="mx-auto"
      :style="{ width: '100%', maxWidth: previewMaxWidth }"
    >
      <Page
        :api="mockApi"
        @layout="onLayout"
        @switch="view = 'config'"
        @close="view = 'dashboard'"
      />
    </div>
    <div
      v-else-if="view === 'config'"
      class="mx-auto"
      :style="{ width: '100%', maxWidth: previewMaxWidth }"
    >
      <Config
        :api="mockApi"
        :initial-config="devConfig"
        plugin-id="PanHub"
        :show-switch="true"
        @layout="onLayout"
        @save="onSave"
        @switch="view = 'page'"
        @close="view = 'page'"
      />
    </div>
    <Dashboard
      v-else
      :api="mockApi"
      :config="{ key: 'overview', attrs: { title: 'PanHub 网盘中枢' } }"
      :allow-refresh="true"
      :refresh-interval="0"
    />
  </div>
  </v-app>
</template>

<script setup>
import { ref } from "vue";
import AppPage from "./components/AppPage.vue";
import AppPageSearch from "./components/AppPageSearch.vue";
import AppPageSubscribe from "./components/AppPageSubscribe.vue";
import Page from "./components/Page.vue";
import Config from "./components/Config.vue";
import Dashboard from "./components/Dashboard.vue";
import { createDefaultAccount, createDefaultConfig, createDefaultMapping } from "./config/fields.js";

const view = ref("app-main");
const fixtureParams = new URLSearchParams(window.location.search);
const configFixture = fixtureParams.has("config-fixture");
const config = createDefaultConfig();
if (configFixture) {
  const account = { ...createDefaultAccount(), id: "acc-1", name: "115 网盘" };
  config.accounts = [account];
  config.strm_mappings = [{ ...createDefaultMapping(account.id), account_id: account.id,
    remote_path: "/影视", local_path: "/media/strm" }];
  config.search.tg_channels = ["legacy_channel", { username: "existing_channel", label: "已有中文名" }];
  config.search.pansou_timeout_seconds = 47;
  Object.assign(config.gateway, {
    enabled: false, sign_enabled: false, sign_secret: "***", token_ttl_seconds: 720,
    link_cache_ttl_seconds: 45, cache_max_entries: 987, user_agent: "Fixture UA",
    allowed_client_cidrs: ["192.0.2.0/24"],
  });
  Object.assign(config.mediawarp, {
    managed: false, base_url: "http://legacy.invalid", config_dir: "/fixture/mediawarp",
    binary_path: "/fixture/bin/mediawarp", emby_server_name: "MoviePilot Emby",
    use_custom_emby: true, emby_host: "https://legacy-emby.invalid", emby_api_key: "***",
    listen_port: 9099,
    overrides: {
      Port: 8098, server: { port: 8097, emby_url: "https://legacy-emby.invalid" },
      proxy: { enable: false, instances: [{ api_key: "***", timeout: 15 }] },
      strm: { enable: false }, custom: { external_player: { enable: false } },
      Web: { VideoTogether: false, Head: "<meta name=fixture>" },
      HTTPStrm: { FinalURL: false, PrefixList: ["/fixture/legacy-prefix"] },
    },
  });
  config.transfer.default_target_path = "/影视";
  config.transfer.default_target_cid = "1234567890123456789";
  config.transfer.movie_target_path = "/影视/电影";
  config.transfer.default_account_id = account.id;
  const hostSyncScope = fixtureParams.get("host-sync-scope");
  if (hostSyncScope === "subscription" || hostSyncScope === "discover") {
    config[hostSyncScope] = {};
    config.auto_sync_host_subscribe = false;
    if (hostSyncScope === "subscription") config.discover = { auto_sync_host_subscribe: false };
  } else {
    delete config.auto_sync_host_subscribe; // Old configurations did not include a switch.
  }
}
const devConfig = ref(config);
const previewMaxWidth = ref("1080px");

function onLayout(payload) {
  if (typeof payload?.maxWidth === "string" && payload.maxWidth.trim()) {
    previewMaxWidth.value = payload.maxWidth.trim();
  }
}

const fixturesPoster = `data:image/svg+xml,${encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 180 270"><defs><linearGradient id="a" x2="1" y2="1"><stop stop-color="#604885"/><stop offset="1" stop-color="#183451"/></linearGradient></defs><rect width="180" height="270" fill="url(#a)"/><circle cx="90" cy="106" r="38" fill="#be9ff2"/><path d="M0 232 80 137l100 81v52H0" fill="#36365e"/></svg>')}`;
const fixtureLibraries = [
  ["家庭影院", "高画质馆藏", "用于验证截断的超长媒体库显示名称示例"],
  [],
  ["电影"],
  ["这是一个需要截断但仍可查看完整名称的单库媒体库样例"],
];
const sampleOverview = Array.from({ length: 9 }, (_, index) =>
  `第 ${index + 1} 幕。此合成示例用于本地验证影片详情、追更订阅以及从榜单发起网盘资源搜索。画面沿着夜色渐入海岸，街巷里的灯光逐一亮起。`,
).join("\n\n");
const subscriptionFixture = fixtureParams.has("subscription-fixture");
const fixtureSubscriptions = subscriptionFixture ? [
  ...Array.from({ length: 21 }, (_, index) => ({
    id: `movie-${index + 1}`, title: `电影订阅 ${index + 1}`, media_type: "movie", status: "active", season: 9,
  })),
  { id: "tv-1", title: "电视剧订阅：群星", media_type: "tv", status: "active", season: 2,
    target_path: `/影视/${"LongFolderName".repeat(12)}`, total_episodes: 24, start_episode: 1,
    collected_episodes: 8, downloaded_episodes: [1, 2, 3, 4, 5, 6, 7, 8],
    missing_episodes: Array.from({ length: 16 }, (_, i) => i + 9),
    original_title: "Stars", tmdb_id: 1400, sources: ["tg_channel"], cloud_types: ["115"],
    keywords: ["原有关键词"], exclude_keywords: ["原有排除词"], auto_transfer: false, min_size_mb: 500,
    max_size_mb: 2000, account_id: "acc-1", cron: "0 3 * * *",
    quality_rules: { min_quality: "1080p", prefer_remux: false, prefer_4k: true, upgrade_enabled: false } },
  { id: "tv-2", title: "电视剧订阅：海岸", media_type: "tv", status: "completed", season: 1,
    total_episodes: 24, start_episode: 5, collected_episodes: 20,
    downloaded_episodes: Array.from({ length: 20 }, (_, i) => i + 5), missing_episodes: [] },
  { id: "mixed-1", title: "历史混合规则", media_type: "mixed", status: "paused" },
] : [];
function emitSubscriptionFixture(patch, subscription) {
  const detail = JSON.parse(JSON.stringify({ patch, subscription }));
  window.dispatchEvent(new CustomEvent("panhub:subscription-fixture", { detail }));
}
const mockApi = {
  async get(url, { params = {} } = {}) {
    if (/^media\/\d+$/.test(url)) {
      return { title: "合成详情", runtime: 118, overview: sampleOverview, production_countries: [{ name: "示例地区" }],
        directors: [{ name: "示例导演" }], actors: [{ name: "示例主演" }], backdrop_path: fixturesPoster };
    }
    if (url.endsWith("/discover")) {
      const { source = "douban", media_type = "movie", page = 1 } = params;
      const items = Array.from({ length: 30 }, (_, index) => ({
        id: `${page}-${index}`, source, media_type,
        ...(source === "tmdb" ? { tmdb_id: page * 100 + index } : { douban_id: String(page * 100 + index) }),
        title: `${source === "tmdb" ? "TMDB" : "豆瓣"}${media_type === "tv" ? "剧集" : "电影"} · 样片 ${(page - 1) * 30 + index + 1}`,
        original_title: "Sample title", year: Number(params.year) || 2025,
        rating: index === 1 ? null : Math.max(8.4, params.min_rating || 0),
        genres: [params.genre === "all" ? "剧情" : params.genre],
        overview: "此合成示例用于本地验证影片详情、追更订阅以及从榜单发起网盘资源搜索。",
        poster_url: fixturesPoster, region_label: "示例地区",
        emby_library_names: fixtureLibraries[index] ?? [],
      }));
      return { code: 0, data: { items, page, total: 60, has_more: page === 1 } };
    }
    if (subscriptionFixture && url === "plugin/PanHub/subscriptions") {
      const { keyword = "", status, page = 1, page_size = 50 } = params;
      const matches = fixtureSubscriptions.filter((item) => item.title.includes(keyword) && (!status || item.status === status));
      const size = Math.min(page_size, 8); // Force multiple API pages even with a small fixture.
      return { code: 0, data: { items: matches.slice((page - 1) * size, page * size), total: matches.length } };
    }
    if (String(url).endsWith("search/options")) {
      return {
        code: 0,
        msg: "ok",
        data: {
          sources: [
            { id: "pansou", label: "PanSou", enabled: true, configured: true },
            { id: "tg_channel", label: "Telegram 频道", enabled: true, configured: true },
          ],
          cloud_types: [{ value: "115", label: "115 网盘" }],
          default_cloud_types: ["115"],
        },
      };
    }
    if (configFixture && String(url).endsWith("transfer/history")) {
      return { code: 0, data: { items: [{ id: "fixture-transfer", status: "success",
        title: "示例独立运行日志", target_path: "/影视/电影" }], total: 1 } };
    }
    if (String(url).endsWith("transfer/options")) {
      return {
        code: 0,
        msg: "ok",
        data: {
          accounts: [{ id: "acc-1", name: "115 主账号", provider: "p115", enabled: true, transfer: true }],
          default_account_id: "acc-1",
          default_target_path: "/影视",
          movie_target_path: "/影视/电影",
          tv_target_path: "/影视/剧集",
        },
      };
    }
    return { code: 0, msg: "ok", data: { items: [], total: 0 } };
  },
  async post(url, body) {
    if (url === "plugin/PanHub/subscriptions") {
      const subscription = { id: `example-subscription-${fixtureSubscriptions.length}`, ...body };
      if (subscriptionFixture) {
        fixtureSubscriptions.unshift(subscription);
        emitSubscriptionFixture(body, subscription);
      }
      return { code: 0, data: { subscription } };
    }
    if (subscriptionFixture && /^plugin\/PanHub\/subscriptions\/[^/]+$/.test(url)) {
      const subscription = fixtureSubscriptions.find(({ id }) => id === url.split("/").pop());
      if (subscription) {
        const qualityRules = { ...subscription.quality_rules, ...body.quality_rules };
        Object.assign(subscription, body, { quality_rules: qualityRules });
        emitSubscriptionFixture(body, subscription);
      }
      return { code: 0, data: { subscription } };
    }
    if (url.endsWith("/search/query")) {
      const [source] = body.sources || ["pansou"];
      const sourceLabel = source === "tg_channel" ? "Telegram 频道" : "PanSou";
      if (body.keyword === "验活慢查询" && source === "pansou") {
        // Ignore the signal here so UI tests cover a transport that completes after a source change.
        await new Promise((resolve) => setTimeout(resolve, 2200));
      }
      if (configFixture && body.keyword === "频道来源" && source === "tg_channel") {
        const items = devConfig.value.search.tg_channels.map((entry, index) => {
          const channel = entry.channel || entry.username || entry;
          return { id: `tg-${index}`, title: `频道来源资源 ${index + 1}`, cloud_type: "115",
            source: "tg_channel", source_label: "Telegram", channel, channel_name: entry.name || entry.label,
            share_url: `https://115.com/s/tg${index}` };
        });
        return { code: 0, data: { total: items.length, items } };
      }
      if (body.keyword.startsWith("验活")) {
        const codes = {
          验活旧词: ["race"],
          验活新词: ["race", "fresh"],
          验活批次: ["first1", "first2", "first3", "first4", "first5", "second"],
          验活全失效: ["gone", "also-gone"],
          验活无结果: [],
          验活换筛选: body.media_type === "movie" ? ["race", "fresh"] : ["race"],
          验活换来源: source === "tg_channel" ? ["race", "fresh"] : ["race"],
          验活慢查询: source === "tg_channel" ? ["fast-query"] : ["slow-query"],
        }[body.keyword] || ["ok", "gone", "maybe"];
        return { code: 0, data: { total: codes.length, items: codes.map((code) => ({
          id: code, title: `${body.keyword} · ${code}`, cloud_type: "115", share_url: `https://115.com/s/${code}`,
          source, source_label: sourceLabel,
          // The old/new race shares the same URL/key; only the API test harness changes its verdict.
        })) } };
      }
      return { code: 0, data: { total: 1, took_ms: 12, items: [{
        id: "example-result", title: `${body.keyword} · 网盘示例资源`, cloud_type: "115", source,
        source_label: sourceLabel, share_url: "https://115.com/s/example",
      }] } };
    }
    if (url.endsWith("/search/check-links")) {
      const urls = body.links.map((link) => link.url);
      const old = urls.length === 1 && urls[0].endsWith("/race");
      await new Promise((resolve) => setTimeout(resolve, old ? 2400 : urls[0].endsWith("/first1") ? 1700 : 700));
      return { code: 0, data: { items: urls.map((link) => old || link.endsWith("gone")
        ? { status: "invalid", reason: "分享已取消" }
        : link.endsWith("/maybe") ? { status: "unknown", reason: "检测超时" } : { status: "valid" }) } };
    }
    return { code: 0, msg: "ok", data: { items: [], total: 0 } };
  },
  async delete() {
    return { code: 0, msg: "ok", data: { deleted: true } };
  },
};

function onSave(payload) {
  devConfig.value = payload;
  if (configFixture) window.dispatchEvent(new CustomEvent("panhub:config-saved", { detail: payload }));
}
</script>
