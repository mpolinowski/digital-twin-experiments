// The device template registry — the surface's copy of the m9 registry
// (T4): what a device IS, as data. These are the SAME seed files the
// Python loader (milestone-9-app/src/milestone_9_app/
// template_registry.py) validates at the stack's two doors — one
// vocabulary, two consumers. The files arrive as build-time JSON
// imports: no fetching, no DOM, no module logic — the surface renders
// what the registry declares, and the doors refuse a malformed
// template BY NAME before the stack serves a byte.
//
// The templates describe the SAME facts the profiles already declare —
// the wire contract does not change shape (the m9 T4 parity tests pin
// the bytes). Where template and profile diverge (the vibration
// device's `status` state word, the camera's int `alarm_state`), the
// divergence is a RECORDED fact about the wire, not a silent
// reconciliation: the template carries the wire's truth, the profile
// keeps its own vocabulary, and the tests name both.
//
// The hint vocabulary: sparkline and jpeg have renderers today (the
// rail tiles); gauge and table are NAMED DEGRADATION — the hint
// resolves, and no renderer fabricates them (a gauge that pretends to
// be a sparkline is a lie with a needle).

import energyJson from "../../../milestone-9-app/templates/energy.json" with { type: "json" };
import cameraJson from "../../../milestone-9-app/templates/camera.json" with { type: "json" };
import genericJson from "../../../milestone-9-app/templates/generic.json" with { type: "json" };
import humidityJson from "../../../milestone-9-app/templates/humidity.json" with { type: "json" };
import pressureJson from "../../../milestone-9-app/templates/pressure.json" with { type: "json" };
import temperatureJson from "../../../milestone-9-app/templates/temperature.json" with { type: "json" };
import vibrationJson from "../../../milestone-9-app/templates/vibration.json" with { type: "json" };

// The read vocabulary — m4's profiles/1 primitives, byte for byte
// (template_registry.py validates against the same list).
export type ValueType = "float" | "int" | "str" | "bool" | "snapshot";

// The readout hint vocabulary — the Python loader refuses anything
// else BY NAME.
export type ReadoutHint = "sparkline" | "gauge" | "jpeg" | "table";

/** One coded zone: [from, to) — a reading ON a boundary rides the
 * UPPER band (the stricter one). `to: null` is open-ended: the band
 * says "beyond", and the renderer paints it to the canvas top. */
export interface TemplateZone {
  id: string;
  from: number;
  to: number | null;
  label: string;
}

export interface TemplateMetric {
  id: string;
  value_type: ValueType;
  /** The wire's own unit — OMITTED (not empty) when the wire carries
   * none. The empty string is the absence, and the absence is
   * expressed by the missing key (the loader refuses an empty unit). */
  unit?: string;
  range?: { min: number; max: number };
  zones?: TemplateZone[];
}

export interface DeviceTemplate {
  template_id: string;
  schema_version: string;
  /** The schema's source, stated plainly — borrowed schemas, not
   * certification (the loader refuses a template that names no
   * source; the honest absence names itself). */
  standard_ref: string;
  /** The m7 P11 profile this template places devices under — or null,
   * the honest absence (humidity, pressure, energy, generic: no
   * placement, no floor tile, no P10 row). */
  placement_profile: string | null;
  readout: ReadoutHint;
  /** Generic declares NONE — a generic device's metrics arrive on the
   * wire, named at birth (T5); the emptiness IS the schema. */
  metrics: TemplateMetric[];
}

// The JSON imports' inferred shapes are each file's own literal
// (string-typed fields, per-file optionality); the interfaces above
// are the contract both consumers validate against. One cast, at the
// one place the two meet — the Python door is the real validator.
const TEMPLATES = [
  temperatureJson,
  vibrationJson,
  humidityJson,
  pressureJson,
  energyJson,
  cameraJson,
  genericJson,
] as unknown as DeviceTemplate[];

const BY_ID = new Map(TEMPLATES.map((t) => [t.template_id, t]));
const BY_PROFILE = new Map(
  TEMPLATES
    .filter((t) => t.placement_profile !== null)
    .map((t) => [t.placement_profile as string, t]),
);

/** The registry's whole vocabulary, in seed order. */
export function allTemplates(): readonly DeviceTemplate[] {
  return TEMPLATES;
}

/** The template a device is born under — by its declared id (T5's
 * NBIRTH carries template_id + schema_version). Unknown: undefined,
 * never a guess (the loader's discipline, at the surface). */
export function templateForId(templateId: string): DeviceTemplate | undefined {
  return BY_ID.get(templateId);
}

/** The template a PLACED device renders through — by its P11 profile.
 * No template for the profile: undefined — the profile-driven render
 * path runs, exactly as it did before the registry existed. */
export function templateForProfile(profileId: string): DeviceTemplate | undefined {
  return BY_PROFILE.get(profileId);
}

/** The template's readout hint — undefined when there is no template
 * (the profile path renders, no hint consulted). All four hints
 * resolve; gauge and table are named degradation (see the header). */
export function readoutHint(
  template: DeviceTemplate | undefined,
): ReadoutHint | undefined {
  return template?.readout;
}

/** The zone coding — [from, to) on the template's own thresholds: the
 * ONE rule both the Python-side vocabulary and the canvas renderer
 * consume, so a reading can never belong to two bands or to none
 * (below the first band: undefined — an honest absence, never clamped
 * into a band). */
export function zoneFor(
  zones: TemplateZone[] | undefined,
  value: number,
): TemplateZone | undefined {
  return zones?.find((z) => value >= z.from && (z.to === null || value < z.to));
}

/** The unit a metric renders under — TEMPLATE FIRST, profile as the
 * fallback: the template describes the wire's unit when it knows one;
 * the profile's own vocabulary answers for everything else (the
 * byte-identical fallback that keeps the surface unchanged for the
 * seeded devices). The caller supplies the fallback it already had. */
export function unitFor(
  template: DeviceTemplate | undefined,
  metricId: string,
  fallback: string,
): string {
  return template?.metrics.find((m) => m.id === metricId)?.unit ?? fallback;
}