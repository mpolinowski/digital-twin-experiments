// Pop-up primitive (DESIGN §4). The standard anatomy every pop-up in this
// app will share:
//
//   ┌─────────────────────────────────────┐
//   │  icon · title                 [×]   │  header — always present
//   │  [tab] [tab] [tab]                 │  tab row — OPTIONAL
//   │                                     │
//   │  body                               │  body — filled by callers
//   └─────────────────────────────────────┘
//
// O1 lands this UNPOPULATED: the primitive exists, its anatomy is fixed,
// and O2's unit pop-up / P1–P4 are registry instances of it — not new
// chrome. Pure builder below so tests can assert anatomy without a DOM;
// the DOM layer only wires events.

export interface PopupOptions {
  title: string;
  icon?: string; // single glyph; decorative chrome, never data
  tabs?: string[]; // optional tab row; empty/omitted = no tabs
}

export interface PopupStructure {
  header: { icon: string | null; title: string; close: "×" };
  tabs: string[] | null; // null = no tab row rendered
  body: "empty"; // callers fill; the primitive never ships content
}

/** Pure anatomy builder — the contract tests assert against. */
export function popupStructure(opts: PopupOptions): PopupStructure {
  if (opts.title.trim() === "") {
    throw new Error("popup: title is required — a pop-up with no title is noise");
  }
  const tabs = opts.tabs !== undefined && opts.tabs.length > 0 ? [...opts.tabs] : null;
  return {
    header: { icon: opts.icon ?? null, title: opts.title, close: "×" },
    tabs,
    body: "empty",
  };
}

export interface PopupHandle {
  el: HTMLElement;
  close(): void;
  /** Callers append their content into the body slot. */
  body(): HTMLElement;
  /** Activate one of the declared tabs (no-op when the pop-up has none). */
  selectTab(name: string): void;
}

// Element -> its teardown, so the replacement path below can run close()
// on the pop-up it evicts. Removing a node alone leaves its document-level
// keydown listener registered — REPORT bug 4.
const teardowns = new WeakMap<HTMLElement, () => void>();

/** DOM instantiation. One pop-up at a time by design: a second open
 * replaces the first, because an operator surface that stacks dialogs is
 * how alarms get missed. */
export function openPopup(opts: PopupOptions, mount: HTMLElement): PopupHandle {
  const structure = popupStructure(opts);

  const el = document.createElement("div");
  el.className = "popup";
  el.setAttribute("role", "dialog");
  el.setAttribute("aria-label", structure.header.title);

  // Header: icon + title + close.
  const header = document.createElement("div");
  header.className = "popup-header";
  if (structure.header.icon !== null) {
    const icon = document.createElement("span");
    icon.className = "popup-icon";
    icon.textContent = structure.header.icon;
    header.appendChild(icon);
  }
  const title = document.createElement("h2");
  title.className = "popup-title";
  title.textContent = structure.header.title;
  header.appendChild(title);
  const closeBtn = document.createElement("button");
  closeBtn.className = "popup-close";
  closeBtn.type = "button";
  closeBtn.setAttribute("aria-label", "Close");
  closeBtn.textContent = structure.header.close;
  header.appendChild(closeBtn);
  el.appendChild(header);

  // Optional tab row.
  let tabButtons: HTMLButtonElement[] = [];
  if (structure.tabs !== null) {
    const row = document.createElement("div");
    row.className = "popup-tabs";
    tabButtons = structure.tabs.map((name) => {
      const b = document.createElement("button");
      b.className = "popup-tab";
      b.type = "button";
      b.textContent = name;
      row.appendChild(b);
      return b;
    });
    el.appendChild(row);
  }

  // Body slot — empty until a caller fills it.
  const bodyEl = document.createElement("div");
  bodyEl.className = "popup-body";
  el.appendChild(bodyEl);

  const close = (): void => {
    el.remove();
    document.removeEventListener("keydown", onKey);
  };
  const onKey = (e: KeyboardEvent): void => {
    if (e.key === "Escape") close();
  };

  closeBtn.addEventListener("click", close);
  document.addEventListener("keydown", onKey);

  // Replace any pop-up already on screen (one-at-a-time rule above). Run
  // the evicted pop-up's teardown, not just remove(): a detached node
  // still holds its document-level keydown listener, and Escape on a
  // pop-up that isn't there is a ghost an operator can never exorcise.
  mount.querySelectorAll<HTMLElement>(".popup").forEach((old) => {
    const teardown = teardowns.get(old);
    if (teardown !== undefined) teardown();
    else old.remove(); // not built by openPopup — removal is all we owe it
  });
  teardowns.set(el, close);
  mount.appendChild(el);

  return {
    el,
    close,
    body: () => bodyEl,
    selectTab(name: string): void {
      const idx = structure.tabs?.indexOf(name) ?? -1;
      if (idx < 0) return;
      tabButtons.forEach((b, i) => b.classList.toggle("active", i === idx));
    },
  };
}