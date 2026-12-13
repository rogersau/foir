/// <reference types="node" />
import { fileURLToPath } from "node:url";
import { resolve } from "node:path";

import preact from "@preact/preset-vite";
import { defineConfig } from "vite";

const __dirname = fileURLToPath(new URL(".", import.meta.url));

const API_TARGET = "http://127.0.0.1:8000";

// Forward everything the FastAPI app normally serves during local Vite dev.
// Built assets under /static/dist are served by Vite itself and never proxied.
const proxy = {
  "/api": { target: API_TARGET, changeOrigin: true },
  "/manifest.json": { target: API_TARGET, changeOrigin: true },
  "/sw.js": { target: API_TARGET, changeOrigin: true },
  "/static": {
    target: API_TARGET,
    changeOrigin: true,
    bypass(req: { url?: string }) {
      if (req.url && req.url.startsWith("/static/dist")) return req.url;
      return undefined;
    },
  },
} as const;

export default defineConfig({
  plugins: [preact()],
  base: "/static/dist/",
  build: {
    outDir: "../app/static/dist",
    emptyOutDir: true,
    rollupOptions: {
      input: {
        main: resolve(__dirname, "index.html"),
        admin: resolve(__dirname, "admin.html"),
        pair: resolve(__dirname, "pair.html"),
      },
    },
  },
  server: {
    proxy,
  },
});
