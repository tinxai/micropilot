import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import path from "node:path";

const BACKEND = process.env.MICROPILOT_BACKEND ?? "http://127.0.0.1:8000";
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": path.resolve(__dirname, "src") } },
  server: {
    port: 5173,
    proxy: { "/api": BACKEND, "/ws": { target: BACKEND.replace("http", "ws"), ws: true } },
  },
  build: { chunkSizeWarningLimit: 4000 },
});
