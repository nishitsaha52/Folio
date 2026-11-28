import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, "..", "DOCAGENT_BASE_PATH");
  const basePath = (env.DOCAGENT_BASE_PATH || "").trim().replace(/\/+$/, "");
  return {
    base: `${basePath}/`,
    plugins: [react()],
    server: {
      proxy: {
        [`${basePath}/api`]: {
          target: "http://localhost:8000",
          rewrite: (path: string) => path.slice(basePath.length),
        },
      },
    },
    build: { chunkSizeWarningLimit: 700 },
  };
});
