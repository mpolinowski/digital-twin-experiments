// The tab-row doorway set (DESIGN §3.2 + §7): one entry per doorway, in
// the reference's order. Doorways are CHROME — a label key and the id of
// the pop-up they open — never payloads. Payloads live in packages and
// arrive through the registry; a doorway whose popupId has no registered
// opener renders inert ("registered but empty") until the gate that
// fills it lands. O2: Orders + Traceability live; Efficiency,
// Utilisation, Maintenance, Consumption, Event log wait for O4/O5/O6.
//
// This is one reviewed list on purpose: the tab row is the dashboard's
// public face, and its order is a design decision, not a side effect of
// import order.

export interface DoorwayDef {
  id: string;
  labelKey: string;
  /** Registry pop-up id, or null when the doorway has no pop-up at all
   * (Consumption's ledger arrives with O5 and is not in the P-catalog). */
  popupId: string | null;
}

export const DOORWAYS: readonly DoorwayDef[] = [
  { id: "orders", labelKey: "doorway.orders", popupId: "orders-list" },
  { id: "efficiency", labelKey: "doorway.efficiency", popupId: "P6" },
  { id: "utilisation", labelKey: "doorway.utilisation", popupId: "P6" },
  { id: "maintenance", labelKey: "doorway.maintenance", popupId: "P5" },
  { id: "consumption", labelKey: "doorway.consumption", popupId: null },
  { id: "eventlog", labelKey: "doorway.eventlog", popupId: "P7" },
  { id: "traceability", labelKey: "doorway.traceability", popupId: "P8" },
];
