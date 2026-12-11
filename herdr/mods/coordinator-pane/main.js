// A pane's header, for layouts that frame their panes:
//   { "tab": "active", "pane": { "header": { "content": { "mod": "coordinator-pane" } } } }
// Shows the program's icon (the app's program table), the agent's name or
// the terminal's title, the Mac the terminal runs on, the folder, and the agent's status; buttons split, zoom and close
// this pane. Props from the app: { pane, terminal }. Click: focus the pane.

import { View, div, svg, image } from "gpui-kit";
import { h_flex } from "gpui-base";
import { panes, props, run, theme, home, layout, spaces, machines, exec, readTextFile, appHome, shared, setShared, checking } from "herdr";
import { HOSTS_KEY, knownHost, knowsOtherMachines, machineTable, machineTag, paneMachine } from "./machine-tag.js";

const RETRY_MS = 60000;

// Module scope is shared by every header. `table` is the newest read of the person's table.
// `lookups` maps a machine name ("" for this computer) to when its host name was last asked for and whether it answered.
let table = {};
const lookups = new Map();

async function readTable() {
  try {
    return machineTable(await readTextFile(`${appHome()}/settings.json`), shared("layout"));
  } catch {
    return {};
  }
}

async function hostName(machine) {
  const commands = [{ command: "scutil", args: ["--get", "LocalHostName"] }, { command: "hostname", args: ["-s"] }];
  for (const { command, args } of commands) {
    try {
      const result = await exec(command, args, { on: machine, timeout: 10000 });
      const name = result.code === 0 ? result.stdout.trim() : "";
      if (name) return name;
    } catch {}
  }
  return null;
}

// Match the first visible tab frame, including the active child of a stack.
function paneFrame(node) {
  if (!node || node.hidden) return null;
  if (node.content?.tab && node.content.pane) return node.content.pane;
  let children = node.children ?? [];
  if (node.type === "stack") {
    const visible = children.filter(child => !child.hidden);
    children = [visible.find(child => child.id === node.active) ?? visible[0]];
  }
  for (const child of children) {
    const frame = paneFrame(child);
    if (frame) return frame;
  }
  return null;
}

function icon(p, size, color) {
  if (!p?.icon) return null;
  return p.tint ? svg(p.icon).size(size).flex_none().text_color(color) : image(p.icon).w(size).h(size).flex_none();
}

function folder(cwd) {
  if (!cwd) return "";
  const h = home();
  return cwd === h ? "~" : cwd.startsWith(h + "/") ? "~" + cwd.slice(h.length) : cwd;
}

export default class Pane extends View {
  init(cx) {
    this.hovered = false;
    if (checking()) return;
    cx.spawn(async (cx) => {
      table = await readTable();
      cx.notify();
    });
  }

  lookUpHost(cx, machine) {
    if (checking()) return;
    const key = machine ?? "";
    const last = lookups.get(key);
    const isReachable = machine === null || machines().some((m) => m.name === machine && m.layout === "ready");
    const isSettled = last !== undefined && (last.found || Date.now() - last.at < RETRY_MS);
    if (!isReachable || isSettled) return;
    lookups.set(key, { at: Date.now(), found: false });
    cx.spawn(async () => {
      const host = await hostName(machine);
      if (!host) return;
      lookups.set(key, { at: Date.now(), found: true });
      const stored = shared(HOSTS_KEY);
      const hosts = stored !== null && typeof stored === "object" && !Array.isArray(stored) ? stored : {};
      if (hosts[key] !== host) setShared(HOSTS_KEY, { ...hosts, [key]: host });
    }, { owner: null });
  }

  tag(t, machine) {
    const host = knownHost(shared(HOSTS_KEY), machine);
    const tag = machineTag(t, { machine, host }, table);
    return h_flex()
      .flex_none()
      .h(18)
      .px(6)
      .gap(5)
      .items_center()
      .rounded(5)
      .bg(tag.color)
      .text_color(tag.text)
      .text_size(11.5)
      .font_semibold()
      .child(svg(`mods/workspace-chrome/${machine ? "server" : "monitor"}.svg`).size(12).flex_none().text_color(tag.text))
      .child(div().truncate().max_w(160).child(tag.label));
  }

  me() {
    return panes().find((p) => p.pane === props()?.pane);
  }

  button(t, id, icon, command, args) {
    return div()
      .id(id)
      .p(3)
      .rounded(4)
      .text_color(t.dim)
      .hover((s) => s.bg(t.hover).text_color(t.foreground))
      .on_click((_e, cx) => {
        cx.stop_propagation();
        run(command, args);
      })
      .child(svg(`mods/pane/${icon}.svg`).size(14));
  }

  render(cx) {
    const t = theme();
    const p = this.me();
    if (!p) return div();
    const machine = p.terminal ? paneMachine(spaces(), p.tab) : undefined;
    const showsMachine = machine !== undefined && knowsOtherMachines(machines());
    if (showsMachine) this.lookUpHost(cx, machine);
    const name = p.name || ((p.program?.agent || p.program?.shell) && p.program.name) || p.title || p.program?.name || "shell";
    const pic = icon(p.program, 14, t.dim);
    const st = p.status;
    const pane = p.pane;
    const bottom = paneFrame(layout())?.header?.position === "bottom";
    return h_flex()
      .id(`pane-head-${pane}`)
      .size_full()
      .px(10)
      .gap(8)
      .items_center()
      .bg(t.background)
      .when(bottom, el => el.border_t(1))
      .when(!bottom, el => el.border_b(1))
      .border_color(t.border)
      .text_size(12)
      .on_hover((hovered, cx) => { this.hovered = hovered; cx.notify(); })
      .on_click(() => run("pane.focus", { pane }))
      .when(Boolean(pic), (el) => el.child(pic))
      .child(div().flex_none().truncate().max_w(260).font_medium().text_color(t.foreground).child(name))
      .when(showsMachine, el => el.child(this.tag(t, machine)))
      .child(div().flex_1().truncate().text_color(t.dim).child(folder(p.cwd)))
      .when(st === "working", el => el.child(svg("mods/workspace-chrome/spinner.svg").size(12).flex_none().text_color(t.working).spin(900)))
      .when(st === "blocked", el => el.child(div().flex_none().px(6).h(18).flex().items_center().rounded(5).bg(t.blocked + "26").text_size(10.5).font_semibold().text_color(t.blocked).child("Needs you")))
      .when(st === "done", el => el.child(div().size(7).flex_none().rounded(4).bg(t.done)))
      .when(this.hovered, el => el
        .child(this.button(t, `ph-r-${pane}`, "split-right", "pane.split", { direction: "right", pane }))
        .child(this.button(t, `ph-d-${pane}`, "split-down", "pane.split", { direction: "down", pane }))
        .child(this.button(t, `ph-z-${pane}`, p.zoomed ? "unzoom" : "zoom", "pane.zoom", { pane }))
        .child(this.button(t, `ph-x-${pane}`, "close", "pane.close", { pane })));
  }
}
