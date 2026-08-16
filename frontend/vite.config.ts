import { readFileSync } from "node:fs";
import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// Dev server mirrors what Firebase Hosting does in production: everything under
// /api/** is forwarded to the API (Cloud Run there, uvicorn here). The journey
// also accepts an explicit ?api=<origin> override, which is what the local
// dev-local stack uses — no proxy needed in that mode.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const httpsKey = env.VITE_HTTPS_KEY;
  const httpsCert = env.VITE_HTTPS_CERT;
  const backendTarget = env.VITE_BACKEND_TARGET || "http://localhost:8000";

  return {
    plugins: [react()],
    server: {
      allowedHosts: [".trycloudflare.com"],
      https:
        httpsKey && httpsCert
          ? { key: readFileSync(httpsKey), cert: readFileSync(httpsCert) }
          : undefined,
      proxy: {
        "/api": { target: backendTarget, rewrite: (p) => p.replace(/^\/api/, "") },
      },
    },
  };
});
