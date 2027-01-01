// SPDX-License-Identifier: GPL-3.0-or-later
import { createApp } from "vue";
import App from "./App.vue";

const app = createApp(App);
// 联邦组件由 MoviePilot 注入 Vuetify；只有本地预览需要独立宿主。
if (import.meta.env.DEV) {
  const [{ createVuetify }, components, directives] = await Promise.all([
    import("vuetify"), import("vuetify/components"), import("vuetify/directives"),
    import("vuetify/styles"), import("@mdi/font/css/materialdesignicons.min.css"),
  ]);
  app.use(createVuetify({ components, directives }));
}
app.mount("#app");
