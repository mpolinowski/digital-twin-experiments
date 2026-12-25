import { defineConfig } from "vite";

// Dev loop only: `npm run dev` serves the app on :5173 and proxies the
// canonical log to the Python backend on :8000 (`uv run babylonjs-hello-world`).
// Production path is different: the Python server serves the built dist/.
export default defineConfig({
  server: {
    proxy: {
      "/events.jsonl": "http://127.0.0.1:8000",
    },
  },
});