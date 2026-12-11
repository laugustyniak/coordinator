// Tab names that coordinator scripts ask for. A script can run on another machine than this app,
// where it can't call the app, so it labels its own terminal and the sidebar does the rename.
// A script sets `coordinator.tab-request=<id>:<name>` on a terminal that carries `fleet.domain`.
// The sidebar names the tab that shows that terminal once per id, then answers `coordinator.tab-named=<id>`.

import { machineOf } from "./grouping.js";

export const TAB_REQUEST = "coordinator.tab-request";
export const TAB_NAMED = "coordinator.tab-named";
const REQUEST_ID = /^[a-z0-9]{1,32}$/;
const TAB_NAME = /^[\p{L}\p{M}\p{N}\p{P}\p{S} ]{1,100}$/u;
export const RETRY_MS = 30000;
const MAX_TRIES = 3;

export function parseTabRequest(value) {
  if (typeof value !== "string") return null;
  const colon = value.indexOf(":");
  const id = value.slice(0, colon);
  const name = value.slice(colon + 1);
  const valid = colon > 0 && REQUEST_ID.test(id) && TAB_NAME.test(name) && name.trim() === name;
  return valid ? { id, name } : null;
}

// What to do now for each open request: rename its tab, or answer once the tab has had the name.
// `sent` remembers, by terminal and request id, the last step taken, across renders, for as long
// as the request label stays. A step is taken again only after RETRY_MS without its effect, at
// most MAX_TRIES times. Once a request is answered it is never renamed again, so a rename by hand
// stays, and a lost or overwritten answer is sent again.
// The tab is the one the terminal's `herdr.space` and `herdr.tab` labels place it in, as Herdr
// shows terminals. Those labels use ids local to the terminal's machine, so a remote terminal's ids
// get its machine's prefix, and the tab must be in that space on that same machine.
export function tabRequestSteps({ terminals, machines, spaces, sent, now }) {
  const ready = new Set(machines.filter((m) => m.layout === "ready").map((m) => m.name ?? ""));
  const tabs = new Map(spaces.flatMap((s) => s.tabs.map((tab) => [tab.id, { ...tab, space: s.id, machine: s.machine ?? "" }])));
  const open = new Set();
  const steps = [];
  for (const t of terminals) {
    const labels = t.labels ?? {};
    const request = parseTabRequest(labels[TAB_REQUEST]);
    if (t.state !== "live" || !request || !labels["fleet.domain"]) continue;
    const key = `${t.address} ${request.id}`;
    open.add(key);
    const last = sent.get(key);
    if (labels[TAB_NAMED] === request.id) {
      sent.set(key, { step: "done" });
      continue;
    }
    const machine = machineOf(t.address);
    if (!ready.has(machine)) continue;
    const onMachine = (id) => (typeof id === "string" ? (machine ? `${machine}/${id}` : id) : null);
    const found = tabs.get(onMachine(labels["herdr.tab"]));
    const tab = found && found.machine === machine && found.space === onMachine(labels["herdr.space"]) ? found : null;
    const answered = last && last.step !== "rename";
    const named = tab && tab.named && tab.name === request.name;
    const step = answered || named ? "answer" : "rename";
    if (step === "rename" && !tab) continue;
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

// True when a step sent earlier has had RETRY_MS to take effect and may be sent again.
export function tabRequestRetryDue(sent, now) {
  return [...sent.values()].some((s) => s.step !== "done" && s.tries < MAX_TRIES && now - s.at >= RETRY_MS);
}
