// Tab names that coordinator scripts ask for. A script can run on another machine than this app,
// where it can't call the app, so it labels its own terminal and the sidebar does the rename.
// A script sets `coordinator.tab-request=<id>:<name>` on a terminal that carries `fleet.domain`.
// The sidebar names that terminal's tab once per id, then answers `coordinator.tab-named=<id>`.

import { machineOf } from "./grouping.js";

export const TAB_REQUEST = "coordinator.tab-request";
export const TAB_NAMED = "coordinator.tab-named";
const REQUEST_ID = /^[a-z0-9]{1,32}$/;
const TAB_NAME = /^[\p{L}\p{M}\p{N}\p{P}\p{S} ]{1,100}$/u;
const RETRY_MS = 30000;
const MAX_TRIES = 3;

export function parseTabRequest(value) {
  if (typeof value !== "string") return null;
  const colon = value.indexOf(":");
  const id = value.slice(0, colon);
  const name = value.slice(colon + 1);
  const valid = colon > 0 && REQUEST_ID.test(id) && TAB_NAME.test(name) && name.trim() === name;
  return valid ? { id, name } : null;
}

// What to do now for each open request: rename its tab, or answer once the tab has the name.
// `sent` remembers each step already taken, by terminal and request id, across renders:
// a step is taken again only after RETRY_MS without its effect, at most MAX_TRIES times.
export function tabRequestSteps({ terminals, spaces, machines, sent, now }) {
  const ready = new Set(machines.filter((m) => m.layout === "ready").map((m) => m.name ?? ""));
  const tabs = new Map(spaces.flatMap((s) => s.tabs).map((tab) => [tab.id, tab]));
  const open = new Set();
  const steps = [];
  for (const t of terminals) {
    const labels = t.labels ?? {};
    const request = parseTabRequest(labels[TAB_REQUEST]);
    const tabId = labels["herdr.tab"];
    const acceptable = t.state === "live" && request && labels["fleet.domain"] && typeof tabId === "string" && !tabId.includes("/");
    if (!acceptable || labels[TAB_NAMED] === request.id) continue;
    const key = `${t.address} ${request.id}`;
    open.add(key);
    const machine = machineOf(t.address);
    const tab = ready.has(machine) ? tabs.get(machine ? `${machine}/${tabId}` : tabId) : null;
    if (!tab) continue;
    const step = tab.named && tab.name === request.name ? "answer" : "rename";
    const last = sent.get(key);
    const tries = last?.step === step ? last.tries : 0;
    if (tries && (now - last.at < RETRY_MS || tries >= MAX_TRIES)) continue;
    sent.set(key, { step, at: now, tries: tries + 1 });
    steps.push(step === "rename"
      ? { step, tab: tab.id, name: request.name }
      : { step, terminal: t.address, label: `${TAB_NAMED}=${request.id}` });
  }
  for (const key of sent.keys()) if (!open.has(key)) sent.delete(key);
  return steps;
}
