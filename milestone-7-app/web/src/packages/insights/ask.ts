// The ask wire (O5) — the ONE path to the gateway's /v1/ask. Both the
// ask pop-up and the AI panel ride this; the contract is pinned once,
// here, so the two surfaces cannot drift from it.
//
// The gateway owns grounding (events essential, findings/kpis honest
// gaps), citation validation against the real log, and the model call.
// This module owns the wire only: no sentence is composed, no answer is
// second-guished — the edge's response renders verbatim, ungrounded or
// not, and the SURFACE says which it is (ask.ungroundedWarn).

import { postJson, ApiError } from "../../api/client.ts";
import type { AskResponse } from "../../api/client.ts";

/** The edge's question cap (gateway ASK_MAX_QUESTION = 2000). The UI
 * checks it BEFORE the POST so a too-long question is a sentence, not a
 * 400; the edge re-checks anyway — the UI's check is courtesy, the
 * edge's is law. */
export const ASK_MAX_QUESTION = 2000;

export function askOnce(question: string): Promise<AskResponse> {
  return postJson<AskResponse>("/v1/ask", { question });
}

/** The failure's own words, verbatim — a refusal is information. */
export function askErrorDetail(err: unknown): string {
  return err instanceof ApiError
    ? err.message
    : err instanceof Error
      ? err.message
      : String(err);
}