// i18n — EN-only by decision (Q7), but the discipline is built as if more
// locales were coming: every user-facing string lives in locales/en.json and
// is reached only through t(). A reference to a key that does not exist
// throws AT FIRST USE with the offending key named — a missing key is a
// build/test failure, never a UI showing the raw key or an empty box.
//
// tests/i18n.test.ts enforces both directions: no hard-coded UI strings
// outside the locale file, and every key reachable through t().

import en from "../locales/en.json" with { type: "json" };

const locales: Record<string, Record<string, unknown>> = { en };

let currentLocale = "en";

export function setLocale(locale: string): void {
  if (!(locale in locales)) {
    throw new Error(`i18n: unknown locale "${locale}"`);
  }
  currentLocale = locale;
}

export function current(): string {
  return currentLocale;
}

function lookup(locale: string, key: string): unknown {
  const table = locales[locale];
  if (table === undefined) {
    throw new Error(`i18n: unknown locale "${locale}"`);
  }
  // Dot paths only; JSON nesting is one level of object, nothing more.
  const parts = key.split(".");
  let node: unknown = table;
  for (const part of parts) {
    if (typeof node !== "object" || node === null || !(part in node)) {
      return undefined;
    }
    node = (node as Record<string, unknown>)[part];
  }
  return node;
}

export function t(key: string): string {
  const value = lookup(currentLocale, key);
  if (value === undefined) {
    // Fail loudly at first use, naming the key. No fallback to the key
    // string itself — a raw key in the UI is the silent failure we forbid.
    throw new Error(
      `i18n: missing key "${key}" in locale "${currentLocale}" — add it to web/locales/en.json`,
    );
  }
  if (typeof value !== "string") {
    throw new Error(
      `i18n: key "${key}" is not a string (locale "${currentLocale}")`,
    );
  }
  return value;
}

/** Every key present in the EN table, flattened with dot paths. Used by the
 * missing-key test to prove coverage instead of assuming it. */
export function allKeys(): string[] {
  const out: string[] = [];
  const walk = (node: unknown, prefix: string): void => {
    if (typeof node === "object" && node !== null) {
      for (const [k, v] of Object.entries(node as Record<string, unknown>)) {
        walk(v, prefix === "" ? k : `${prefix}.${k}`);
      }
    } else {
      out.push(prefix);
    }
  };
  walk(locales.en, "");
  return out.sort();
}