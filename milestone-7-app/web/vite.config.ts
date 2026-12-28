import { defineConfig } from "vite";

// Dev loop only: `npm run dev` serves the shell on :5173 and proxies the
// ONE data path (/v1/) to the twin that run/dev.sh starts (default :8799).
//
// The proxy injects the dev bearer here, so no token ever lands in the
// bundle — in production the m6 gateway terminates authn at the edge (O3),
// and the client's same-origin /v1/ calls do not change.
//
// The built app is served by src/milestone_7_app/serve.py (static only,
// proxies NOTHING) or, in production, by the m6 gateway's static serving.
const twinPort = process.env.M7_TWIN_PORT ?? "8799";
const devToken = process.env.M7_DEV_TOKEN ?? "local-dev-token";

export default defineConfig({
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      "/v1/": {
        target: `http://127.0.0.1:${twinPort}`,
        headers: { Authorization: `Bearer ${devToken}` },
      },
    },
  },
});
