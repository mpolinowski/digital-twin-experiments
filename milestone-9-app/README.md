# milestone-9-app — Deployable

The leg that makes the stack **deployable**: the live store becomes
TimescaleDB (the canonical log stays sacred — the store is a
regenerable projection of it), the whole stack runs as one
`docker compose` command including a hardened broker, telemetry rides
the TSDB with retention that never touches the log, and devices join
the twin **dynamically** — a client that publishes the right payload to
the right topic becomes placeable automatically, with its readouts
rendered from a coded device template.

**Build order and gates:** [`MISSION.md`](MISSION.md) — the source of
truth. T1 (store swap) → T2 (one-command stack) → T3 (telemetry into
the TSDB) → T4 (the template registry) → T5 (dynamic onboarding) → T6
(observability + recovery). Every gate closes against explicit
criteria — tool output or Mike's sign-off, never self-certified. The
verification log in `MISSION.md` is the record of what closed and how.

## The device template registry (T4)

What a device **IS**, as data: metrics, units, ranges, coded zones —
`templates/`, one JSON file per template. The registry is the
vocabulary the stack and the surface both speak about devices; it is
**data, never code**, and it is fail-closed at the door.

### The files

Each template carries:

| field | what it is |
| --- | --- |
| `template_id` | the name devices are born under (T5's NBIRTH carries it) |
| `schema_version` | the registry's own version key — `templates/1` today |
| `standard_ref` | the schema's SOURCE, stated plainly — or the honest absence |
| `metrics[]` | id, value type, unit (omitted = the wire carries none), range where a standard defines one, coded zones |
| `readout` | the hint: `sparkline` / `gauge` / `jpeg` / `table` |
| `placement_profile` | the m7 P11 profile this template places devices under — or `null`, the honest absence |

The seeds:

- **temperature** — °C; IEC 60751 probe-class naming borrowed. Placed
  under `cold-store-temp`; sparkline.
- **vibration** — mm/s RMS; ISO 20816-1 zone bands A/B/C/D as coded
  thresholds (boundaries borrowed from ISO 20816-3:2022 Table A.2,
  Group 2 rigid: A/B 1.4, B/C 2.8, C/D 4.5). The first template where
  the readout **paints zones** — the registry drives rendering. Placed
  under `work-center-vibration`; sparkline.
- **humidity** — %RH, gauge. **pressure** — bar, gauge. Both name the
  absence: a unit convention, no standard behind the readout schema.
- **energy** — kWh; IEC 62053 meter-class naming borrowed. Sparkline.
- **camera** — the EXISTING INSTAR vocabulary (base64/JPEG snapshot,
  alarm state, trigger counter); the device's own vocabulary is its
  standard. Placed under `vision-cam`; jpeg.
- **generic** — the honest fallback: declares NO metrics, because a
  generic device's metrics arrive on the wire, named at birth. Table.

### Borrowed schemas, not certification

Every `standard_ref` names what the template borrows and where the
boundary sits: the standard's class tables, its zone bands, its unit
conventions. **Nobody claims certification of any device, probe, or
machine.** A zone band borrowed from ISO 20816 is a rendering schema,
not a statement that this plant's machines pass or fail anything — the
standard itself disclaims the boundaries as acceptance specifications.
Where there is no standard, the template says so (humidity, pressure,
camera, generic). The README's plain statement lives here, in every
`standard_ref`, and in the loader's refusal of a template that names
no source.

### The doors — fail-closed, by name

The registry is validated **at startup, at both entry points**
(`stack.py` the gateway, `twin.py` the twin — the T1 two-doors
precedent): every template parses and validates or the stack refuses
to start, and the refusal **names** the broken file and the field that
broke. A broken registry never serves invented facts.

- Unknown `schema_version` is **named, never guessed** (m6 R5's
  discipline): the claimed tag and the full known vocabulary appear in
  the refusal. The version key is a vocabulary — a new template schema
  JOINS it, never replaces it, so old devices keep replaying under the
  schema they were born with.
- Ranges, zones, value types, placement profiles: each validated
  against its own vocabulary (profiles/1's read primitives, the P11
  profile ids, contiguous ascending zones open at the top, `[from, to)`
  coding with a boundary riding the upper band).
- Missing registry: a named refusal listing every path tried — never
  an empty vocabulary.

**Path resolution** (first existing wins): an explicit argument >
`$TEMPLATE_REGISTRY_PATH` > `/opt/templates` (the image's explicit
COPY) > the repo's `templates/`. The knob is authoritative when set —
a typo'd knob that quietly served the packaged copy would be worse
than a refusal. The compose stack hardcodes `/opt/templates` in its
own environment blocks (container env is the only knob inside the
image); the knob is for running the pieces outside compose.

### The surface's copy

`milestone-7-app/web/src/device-templates.ts` imports the SAME seed
files at build time (JSON imports — data, no fetching, no logic):
hint resolution, the zone coding, the unit lookup (template-first,
the profile's vocabulary as fallback), and the id/profile lookups
(unknown: `undefined`, never a guess). The web suite pins the surface's
reads; the Python suite pins the validator; the parity tests pin that
where template and profile agree, the rendered bytes are identical.

Two divergences are **recorded, not reconciled**: the vibration
device's `status` rides the wire as a string while the profile's
vocabulary says int, and the camera's `alarm_state` rides as an int
while the profile says string. The template carries the wire's truth;
the profile keeps its own vocabulary; both render through the same
text branch, so the surface's bytes never changed. The divergence is
pinned in `tests/test_t4_templates.py` as a fact about the wire.

### Tests

- `tests/test_t4_templates.py` — the loader's vocabulary, every
  refusal by name, the seed facts against m4's profiles (the parity
  surface), the twin's door refusing a corrupt registry end to end
  (PG-dependent; skips by name when no server answers).
- `milestone-7-app/web/tests/device-templates.test.ts` — the
  surface's reads: hints, zone coding, unit fallback, lookups.
- The m8 suite (unmodified) stays the wire oracle: the template is
  the new DESCRIPTION of the same facts, and the camera/temp/vibration
  readouts re-render byte-identically.

## Status

Gates close against `MISSION.md`'s verification log — mechanically,
or with Mike's sign-off, never self-certified. T1–T4 closed
mechanically (sign-off deferred); T5 (dynamic onboarding) and T6
(observability + recovery) follow.