// ui/vite.config.mjs
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// base: "./" so assets work in Electron file://
export default defineConfig({
  base: "./",
  plugins: [react()],
  build: {
    outDir: "dist",
    sourcemap: false,
  },
});
