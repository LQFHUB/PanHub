// SPDX-License-Identifier: GPL-3.0-or-later
import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";
import federation from "@originjs/vite-plugin-federation";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";

const outputDir = resolve(
  fileURLToPath(new URL(".", import.meta.url)),
  "../plugins.v3/panhub/dist/assets",
);

export default defineConfig({
  base: "./",
  plugins: [
    vue(),
    federation({
      name: "PanHub",
      filename: "remoteEntry.js",
      format: "esm",
      exposes: {
        "./Page": "./src/components/Page.vue",
        "./Config": "./src/components/Config.vue",
        "./Dashboard": "./src/components/Dashboard.vue",
        "./AppPage": "./src/components/AppPage.vue",
        "./AppPageSearch": "./src/components/AppPageSearch.vue",
        "./AppPageSubscribe": "./src/components/AppPageSubscribe.vue",
      },
      shared: {
        vue: { requiredVersion: false, generate: false },
        vuetify: { requiredVersion: false, generate: false, singleton: true },
        "vuetify/styles": {
          requiredVersion: false,
          generate: false,
          singleton: true,
        },
      },
    }),
  ],
  build: {
    target: "esnext",
    minify: "esbuild",
    cssCodeSplit: true,
    emptyOutDir: true,
    outDir: outputDir,
    assetsDir: "",
  },
});
