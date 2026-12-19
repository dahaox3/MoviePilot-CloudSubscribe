import { defineConfig } from "vite"
import vue from "@vitejs/plugin-vue"
import federation from "@originjs/vite-plugin-federation"
import { resolve } from "node:path"

const page = "./src/components/YihuaPage.vue"
export default defineConfig({
  base: "/",
  plugins: [
    vue(),
    federation({
      name: "cloudsubscribe",
      filename: "remoteEntry.js",
      exposes: { "./AppPage": page, "./Page": "./src/yhg-detail.js", "./Config": "./src/yhg-config.js" },
      shared: { vue: { requiredVersion: false, generate: false } },
    }),
  ],
  build: {
    target: "esnext",
    outDir: "dist/assets",
    assetsDir: "",
    cssCodeSplit: true,
    rollupOptions: { input: resolve("src/api/client.js") },
  },
})
