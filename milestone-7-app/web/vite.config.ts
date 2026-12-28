import { defineConfig } from "vite";

// Dev loop only: `npm run dev` serves the shell on :5173 and proxies the
// ONE data path (/v1/) to the m6 GATEWAY that run/dev.sh starts (default
// :8798) — the same topology production runs (O4): authn + RBAC at the
// edge, narrow write path for alarm decisions, the twin upstream behind
// it (default :8799). The proxy injects the dev bearer here, so no token
// ever lands in the bundle; the gateway forwards it to the twin, which
// re-verifies it (both edges share the token — dev stands in for the
// real credential story).
//
// The built app is served by src/milestone_7_app/serve.py (static only,
// proxies NOTHING) or, in production, by the m6 gateway's static serving.
const gatewayPort = process.env.M7_GATEWAY_PORT ?? "8798";
const devToken = process.env.M7_DEV_TOKEN ?? "local-dev-token";

export default defineConfig({
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      "/v1/": {
        target: `http://127.0.0.1:${gatewayPort}`,
        headers: { Authorization: `Bearer ${devToken}` },
      },
    },
  },
});
