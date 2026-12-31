import { defineConfig } from "vite";

// Dev loop only: `npm run dev` serves the shell on :5173 and proxies the
// ONE data path (/v1/) to the gateway the dev lane starts — the same
// topology production runs (O4): authn + RBAC at the edge, narrow write
// path for decisions, the twin upstream behind it.
//
// m8 T3: the proxy injects NOTHING. The bearer the browser sends is the
// signed-in user's session token (src/session.ts, tab-scoped) and it
// passes through untouched — the m8 stack (m8-gateway, via run/dev.sh
// once that lane is settled) owns the login lane. The M7 dev stack with
// static tokens still works for everything EXCEPT login: its auth family
// answers 503 by name ("no session layer is configured on this edge"),
// and the login card renders that verbatim.
//
// The built app is served by src/milestone_7_app/serve.py (static only,
// proxies NOTHING) or, in production, by the gateway's static serving.
const gatewayPort = process.env.M7_GATEWAY_PORT ?? "8798";

export default defineConfig({
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      "/v1/": {
        target: `http://127.0.0.1:${gatewayPort}`,
      },
    },
  },
});
