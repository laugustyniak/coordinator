// The Mac a pane's shell runs on, as a filled tag in the pane header. Each Mac is
// found by its host name. The person names it and picks its color under their
// settings.json's `layouts.<layout>.machines`, keyed by host name:
//   { "Example-Host": { "name": "Studio", "color": "ansi5" } }
// A color is a theme color name or #rrggbb.

export const HOSTS_KEY = "coordinator.machine-hosts";

// Magenta, cyan and green: yellow and red mean agent status, and blue is the focus line.
export const FALLBACK_COLORS = ["ansi5", "ansi6", "ansi2"];

const rgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const hex = (c) => "#" + c.map((v) => Math.round(v).toString(16).padStart(2, "0")).join("");
const mix = (a, b, f) => hex(rgb(a).map((v, i) => v + (rgb(b)[i] - v) * f));
const luminance = (h) => {
  const [r, g, b] = rgb(h).map((v) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};

export function machineTable(settingsText, layoutName) {
  let machines;
  try {
    machines = JSON.parse(settingsText ?? "")?.layouts?.[layoutName]?.machines;
  } catch {
    return {};
  }
  const isTable = machines !== null && typeof machines === "object" && !Array.isArray(machines);
  return isTable ? machines : {};
}

// Tags show once Herdr knows another machine; `machines()` names this computer null.
export function knowsOtherMachines(machineList) {
  return machineList.some((m) => m.name !== null);
}

// The machine a pane's tab lives on: null for this computer, undefined when the tab isn't listed yet.
export function paneMachine(spaceList, tabId) {
  return spaceList.find((s) => s.tabs.some((tab) => tab.id === tabId))?.machine;
}

function fallbackColor(seed) {
  let sum = 0;
  for (const ch of seed) sum = (sum + ch.codePointAt(0)) % 9973;
  return FALLBACK_COLORS[sum % FALLBACK_COLORS.length];
}

// `machine`: the space's machine, null for this computer. `host`: its host name, or null until known.
export function machineTag(t, { machine, host }, table) {
  const entry = host ? table[host] : undefined;
  const namedInTable = typeof entry?.name === "string" && entry.name.trim() !== "";
  const label = namedInTable ? entry.name.trim() : machine ?? host ?? "This computer";
  const key = typeof entry?.color === "string" && entry.color !== "" ? entry.color : fallbackColor(host ?? machine ?? "");
  const color = ((key.startsWith("#") ? key : t[key]) ?? t.accent).slice(0, 7);
  const text = luminance(color) > 0.3 ? mix(color, "#000000", 0.8) : mix(color, "#ffffff", 0.92);
  return { label, color, text };
}
