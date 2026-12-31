// Display formatting only — chrome, not domain. The twin owns every number;
// this module only decides how an already-computed number is written.
// Pure functions, no data access, no plant knowledge.

export function fmtPct(rate: number): string {
  // 1.0 -> "100%", 0.874 -> "87%". Percentages are operator-facing; no
  // false precision.
  return `${Math.round(rate * 100)}%`;
}

export function fmtMinutes(minutes: number): string {
  if (minutes < 60) {
    return `${Math.round(minutes)} min`;
  }
  const h = Math.floor(minutes / 60);
  const m = Math.round(minutes % 60);
  return m === 0 ? `${h} h` : `${h} h ${m} min`;
}

export function fmtOee(oee: number): string {
  return (oee * 100).toFixed(1) + "%";
}

/** 97.57 -> "97.6 kWh". One decimal: a virtual meter's estimate earns no
 * more precision than that. */
export function fmtKwh(kwh: number): string {
  return `${kwh.toFixed(1)} kWh`;
}

/** 23.42 -> "23.42 €". Currency keeps cents — it is billing, not telemetry. */
export function fmtEur(eur: number): string {
  return `${eur.toFixed(2)} €`;
}

/** ms -> "HH:MM" of the plant clock. The log's times are naive-UTC
 * (parseAtMs), so this reads the UTC frame directly — never the browser's
 * timezone (same rule as fmtClock, for the ms-valued fold timestamps). */
export function fmtHhmm(ms: number | null): string {
  if (ms === null) return "—";
  return new Date(ms).toISOString().slice(11, 16);
}

/** ms -> "HH:MM:SS" of the plant clock. P7's Time column states seconds —
 * the canonical log's rows are events, and an event deserves its second.
 * Same UTC frame rule as fmtHhmm (never the browser's timezone). */
export function fmtHhmmss(ms: number | null): string {
  if (ms === null) return "—";
  return new Date(ms).toISOString().slice(11, 19);
}

/** "2026-12-28T09:14:00" -> "09:14" in the string's own local frame.
 * Deliberately NOT toLocaleTimeString: the log's timestamps are the
 * plant's wall clock, and re-basing them to the browser's timezone would
 * misreport what the twin says. */
export function fmtClock(iso: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(iso);
  if (match === null) {
    return iso;
  }
  return `${match[4]}:${match[5]}`;
}

/** "2026-12-28T09:14:56.789Z" -> "09:14:56" in the string's own frame.
 * The live lane's seconds: two readings a minute apart are a fact the
 * operator can act on, so the ingestion readout keeps them (m8 T2).
 * Same UTC-frame rule as fmtClock — the plant's wall clock, never the
 * browser's timezone. Fractional seconds are dropped, not rounded: the
 * second is the resolution the lane observes at. An unparseable stamp
 * rides verbatim — the wire's own word, never a guess. */
export function fmtClockSeconds(iso: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})/.exec(iso);
  if (match === null) {
    return iso;
  }
  return `${match[4]}:${match[5]}:${match[6]}`;
}