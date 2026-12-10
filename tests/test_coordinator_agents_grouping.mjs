import test from "node:test";
import assert from "node:assert/strict";
import { onlyWaiting } from "../herdr/mods/coordinator-agents/waiting.js";
import { parseTabRequest, tabRequestRetryDue, tabRequestSteps } from "../herdr/mods/coordinator-agents/tab-requests.js";
import { buildJumpRowElement, buildJumpRows, buildTree, effectiveParent, subRowName } from "../herdr/mods/coordinator-agents/grouping.js";

const needsUser = (status, labels) =>
  Boolean(labels?.["inbox.needs-you"] || labels?.["inbox.stop"]) ||
  status === "blocked" ||
  status === "error" ||
  status === "done";

const kidStatus = (k, listed) => {
  const s = listed.get(k.address) ?? k.status;
  return s === "error" ? "blocked" : s === "done" ? "idle" : s;
};

function makeFakeGpuiElement(tag, initialChildren = []) {
  const node = {
    tag,
    props: {},
    children: [...initialChildren],
    clickHandler: null,
    id(v) { this.props.id = v; return this; },
    pl(v) { this.props.pl = v; return this; },
    pr(v) { this.props.pr = v; return this; },
    h(v) { this.props.h = v; return this; },
    flex_none() { this.props.flex_none = true; return this; },
    flex_shrink(v) { this.props.flex_shrink = v; return this; },
    rounded(v) { this.props.rounded = v; return this; },
    items_center() { this.props.items_center = true; return this; },
    gap(v) { this.props.gap = v; return this; },
    bg(v) { this.props.bg = v; return this; },
    text_size(v) { this.props.text_size = v; return this; },
    text_color(v) { this.props.text_color = v; return this; },
    cursor_pointer() { this.props.cursor_pointer = true; return this; },
    hover(fn) { fn(makeFakeGpuiElement("hover")); return this; },
    absolute() { this.props.absolute = true; return this; },
    left(v) { this.props.left = v; return this; },
    right(v) { this.props.right = v; return this; },
    top(v) { this.props.top = v; return this; },
    on_click(fn) { this.clickHandler = fn; return this; },
    child(c) { this.children.push(c); return this; },
    // Faithful GPUI semantics: `.when(cond, fn)` replaces the element with `fn(this)`.
    when(cond, fn) { return cond ? fn(this) : this; },
  };
  return node;
}

test("buildTree keeps native parent, regroups via fleet.parent and fleet.domain, avoids cycles and coordinator nesting", () => {
  const all = [
    { address: "t9", state: "live", parent: null, labels: { "fleet.role": "coordinator", "fleet.domain": "demo" } },
    // 1. Native live parent
    { address: "t2", state: "live", parent: "t9", labels: { "fleet.domain": "demo" } },
    // 2. Old native parent t1 is dead/gone, regrouped via explicit fleet.parent=t9
    { address: "t3", state: "live", parent: "t1", labels: { "fleet.parent": "t9", "fleet.domain": "other" } },
    // 3. Old native parent t1 is dead and no fleet.parent, regrouped via fleet.domain -> live coordinator t9
    { address: "t4", state: "live", parent: "t1", labels: { "fleet.domain": "demo" } },
    // 4. Child of a child, plus cycle attempt pointing back at root
    { address: "t5", state: "live", parent: "t2", labels: { "fleet.domain": "demo" } },
    // 5. Coordinator must never nest under a delegate even if labeled
    { address: "t10", state: "live", parent: "t2", labels: { "fleet.role": "coordinator", "fleet.domain": "alpha" } },
    // 6. Ended terminal ignored
    { address: "t1", state: "ended", parent: null, labels: {} },
  ];

  const tree = buildTree(all, "t9");
  assert.deepEqual(
    tree.map((s) => [s.t.address, s.lines]),
    [
      ["t2", ["├"]],
      ["t5", ["│", "└"]],
      ["t3", ["├"]],
      ["t4", ["└"]],
    ],
  );

  // Cycle guard: mutual fleet.parent between a1 and a2 does not infinite loop
  const cyclic = [
    { address: "a1", state: "live", parent: null, labels: { "fleet.parent": "a2" } },
    { address: "a2", state: "live", parent: null, labels: { "fleet.parent": "a1" } },
  ];
  assert.deepEqual(buildTree(cyclic, "a1").map((s) => s.t.address), ["a2"]);
  assert.equal(
    effectiveParent(all[5], new Set(["t9", "t2", "t10"]), new Map([["demo", "t9"]])),
    null,
  );
});

test("buildJumpRows surfaces blocked children on empty filter and all matching children when filtering", () => {
  const coord = { address: "t9", name: null, pane: "p9", status: "idle", space: "sp1", space_name: "demo" };
  const paneChild = { address: "t2", name: "fix-auth", pane: "p2", status: "blocked", space: "sp1", space_name: "demo" };
  const all = [
    { address: "t9", state: "live", parent: null, status: "idle", labels: { "fleet.role": "coordinator", "fleet.domain": "demo" } },
    // Pane-backed blocked child
    { address: "t2", state: "live", parent: "t9", status: "blocked", name: "fix-auth", labels: { "fleet.domain": "demo", "fleet.task": "fix auth" } },
    // Pane-less blocked child
    { address: "t3", state: "live", parent: "t9", status: "error", name: "bg-worker", labels: { "fleet.domain": "demo", "fleet.task": "migrate db" } },
    // Quiet idle child
    { address: "t4", state: "live", parent: "t9", status: "done", name: "quiet-task", labels: { "fleet.domain": "demo", "fleet.task": "clean lint" } },
  ];
  const every = [coord, paneChild];
  const listedStatus = new Map(every.map((a) => [a.address, a.status]));
  const agentByAddress = new Map(every.map((a) => [a.address, a]));
  const namesByAddress = new Map([["t9", "Demo"], ["t2", "fix auth"]]);

  const emptyRows = buildJumpRows({
    all,
    topAgents: [coord],
    namesByAddress,
    listedStatus,
    agentByAddress,
    filter: "",
    kidStatusFn: kidStatus,
    needsUserFn: needsUser,
  });
  assert.deepEqual(emptyRows.map((r) => [r.address, r.isChild, r.hasPane, r.status]), [
    ["t9", false, true, "idle"],
    ["t2", true, true, "blocked"],
    ["t3", true, false, "blocked"],
  ]);

  const searchQuiet = buildJumpRows({
    all,
    topAgents: [coord],
    namesByAddress,
    listedStatus,
    agentByAddress,
    filter: "lint",
    kidStatusFn: kidStatus,
    needsUserFn: needsUser,
  });
  assert.deepEqual(searchQuiet.map((r) => [r.address, r.isChild, r.hasPane]), [["t4", true, false]]);

  const searchDomain = buildJumpRows({
    all,
    topAgents: [coord],
    namesByAddress,
    listedStatus,
    agentByAddress,
    filter: "migrate",
    kidStatusFn: kidStatus,
    needsUserFn: needsUser,
  });
  assert.deepEqual(searchDomain.map((r) => [r.address, r.isChild, r.hasPane, r.blocked]), [["t3", true, false, true]]);

  // Pane lookup from panes() grants hasPane=true even when agentByAddress omits the child.
  const paneOnlyChild = buildJumpRows({
    all,
    topAgents: [coord],
    namesByAddress,
    listedStatus,
    agentByAddress: new Map([[coord.address, coord]]),
    paneByTerminal: new Map([["t2", "pane-2"], ["t3", "pane-3"]]),
    filter: "migrate",
    kidStatusFn: kidStatus,
    needsUserFn: needsUser,
  });
  assert.deepEqual(paneOnlyChild.map((r) => [r.address, r.hasPane, r.pane]), [["t3", true, "pane-3"]]);
});

test("buildJumpRowElement preserves row identity, click handler, name, hint, and status under GPUI .when()", () => {
  const div = () => makeFakeGpuiElement("div");
  const h_flex = () => makeFakeGpuiElement("h_flex");
  const spaceTile = (_t, s) => makeFakeGpuiElement("spaceTile", [s.name]);
  const icon = () => makeFakeGpuiElement("icon");
  const t = { foreground: "#fff", muted: "#aaa", dim: "#666", selected: "#222", hover: "#333" };
  let jumped = null;
  const view = {
    at: 0,
    scroll: 0,
    labelsOf: new Map([["t2", {}], ["vps/t9", {}]]),
    nameCell: (_t, _addr, name) => makeFakeGpuiElement("nameCell", [name]),
    status: (_t, { status }) => makeFakeGpuiElement("status", [status]),
  };
  const ui = {
    h_flex, div, spaceTile, icon, view, t, scrolls: false, rowHeight: 30,
    needsUser, palette: () => ["#111"], indexOf: () => 0, LABEL: "herdr.color",
    onJump: (_v, r) => { jumped = r.address; },
  };

  const childRow = {
    address: "t2", a: null, t: { program: null }, name: "fix auth",
    isChild: true, hasPane: false, parentName: "Demo", status: "blocked",
  };
  const childEl = buildJumpRowElement(childRow, 0, ui);
  assert.equal(childEl.tag, "h_flex");
  assert.equal(childEl.props.id, "jump-t2");
  assert.equal(typeof childEl.clickHandler, "function");
  childEl.clickHandler();
  assert.equal(jumped, "t2");
  assert.equal(childEl.children[1].children[0], "fix auth");
  assert.equal(childEl.children[2].children[0], "Demo · peek");
  assert.equal(childEl.children[3].children[0], "blocked");

  const remoteTopRow = {
    address: "vps/t9", a: { focused: false, space: "s1", space_name: "VPS" }, t: {},
    name: "Remote Coord", isChild: false, hasPane: true, parentName: null, status: "idle",
  };
  const remoteEl = buildJumpRowElement(remoteTopRow, 1, ui);
  assert.equal(remoteEl.props.id, "jump-vps/t9");
  assert.equal(remoteEl.children[1].children[0], "Remote Coord");
  assert.equal(remoteEl.children[2].children[0], "vps");
  assert.equal(remoteEl.children[3].children[0], "idle");
});

test("remote namespaces keep parents isolated by machine and reciprocal cycles remain visible in ordered()", () => {
  const mixedMachines = [
    { address: "t7", state: "live", parent: null, labels: { "fleet.role": "coordinator", "fleet.domain": "demo" } },
    { address: "vps/t7", state: "live", parent: null, labels: { "fleet.role": "coordinator", "fleet.domain": "demo" } },
    // Bare fleet.parent=t7 on vps/t8 resolves to vps/t7, NOT local t7; native vps/t7 also stays scoped.
    { address: "vps/t8", state: "live", parent: "vps/t7", labels: { "fleet.parent": "t7", "fleet.domain": "demo" } },
    // Domain fallback on vps/t9 goes to vps/t7, not local t7.
    { address: "vps/t9", state: "live", parent: "vps/gone", labels: { "fleet.domain": "demo" } },
  ];
  assert.deepEqual(buildTree(mixedMachines, "t7"), []);
  assert.deepEqual(buildTree(mixedMachines, "vps/t7").map((s) => s.t.address), ["vps/t8", "vps/t9"]);

  // Remote child with already-normalized local native parent nests under local t7, not vps/t7.
  const crossMachineNative = [
    { address: "t7", state: "live", parent: null, labels: {} },
    { address: "vps/t7", state: "live", parent: null, labels: {} },
    { address: "vps/t8", state: "live", parent: "t7", labels: {} },
  ];
  assert.deepEqual(buildTree(crossMachineNative, "vps/t7"), []);
  assert.deepEqual(buildTree(crossMachineNative, "t7").map((s) => s.t.address), ["vps/t8"]);

  // Reciprocal fleet.parent between two unpinned agents keeps one visible root in ordered().
  const cyclic = [
    { address: "a1", state: "live", parent: null, labels: { "fleet.parent": "a2" } },
    { address: "a2", state: "live", parent: null, labels: { "fleet.parent": "a1" } },
  ];
  const nested = new Set(cyclic.flatMap((a) => buildTree(cyclic, a.address).map((s) => s.t.address)));
  const visibleRoots = cyclic.filter((a) => !nested.has(a.address)).map((a) => a.address);
  assert.deepEqual(visibleRoots, ["a1"]);
  assert.deepEqual(buildTree(cyclic, "a1").map((s) => s.t.address), ["a2"]);
});

test("3-level coordinator hierarchy nests child coordinators with fleet.parent and breaks coordinator cycles", () => {
  const all = [
    { address: "t0", state: "live", parent: null, labels: { "fleet.role": "coordinator", "fleet.domain": "meta" } },
    { address: "t1", state: "live", parent: null, labels: { "fleet.role": "coordinator", "fleet.domain": "inbox", "fleet.parent": "t0" } },
    { address: "t2", state: "live", parent: "t1", labels: { "fleet.domain": "inbox" } },
    { address: "t3", state: "live", parent: null, labels: { "fleet.role": "coordinator", "fleet.domain": "release", "fleet.parent": "t0" } },
    { address: "t4", state: "live", parent: "t3", labels: { "fleet.role": "coordinator", "fleet.domain": "release" } },
  ];
  // Top-level coordinator without fleet.parent stays root even if a native parent were present later.
  assert.equal(effectiveParent(all[0], new Set(["t0", "t1"]), new Map()), null);
  assert.deepEqual(
    buildTree(all, "t0").map((s) => [s.t.address, s.lines]),
    [
      ["t1", ["├"]],
      ["t2", ["│", "└"]],
      ["t3", ["└"]],
    ],
  );
  // Reciprocal coordinator fleet.parent cycle breaks deterministically without infinite recursion.
  const coordCycle = [
    { address: "c1", state: "live", parent: null, labels: { "fleet.role": "coordinator", "fleet.parent": "c2" } },
    { address: "c2", state: "live", parent: null, labels: { "fleet.role": "coordinator", "fleet.parent": "c1" } },
  ];
  assert.deepEqual(buildTree(coordCycle, "c1").map((s) => s.t.address), ["c2"]);
});

test("subRowName reads a name instead of the program for child rows", () => {
  const claude = { name: "Claude Code", key: "claude-code" };
  const names = new Map([
    ["t-tab", "Web Team"],
    ["t-gen", "Claude Code"],
    ["t-named", "some tab"],
  ]);
  const name = (k) => subRowName({ name: null, program: claude, labels: {}, ...k }, names);
  assert.equal(name({ address: "t-web", labels: { "inbox.title": "Web Priority", where: "webapp / Web Priority" } }), "Web Priority");
  assert.equal(name({ address: "t-del", name: "unread-dot-fix", labels: { "inbox.title": "Other", "fleet.task": "x" } }), "unread-dot-fix");
  assert.equal(name({ address: "t-named", name: "worker", labels: { "inbox.title": "Other" } }), "worker");
  assert.equal(name({ address: "t-tab", labels: { "inbox.title": "Other" } }), "Web Team");
  assert.equal(name({ address: "t-gen", labels: { where: "work / Web Arc" } }), "Web Arc");
  assert.equal(name({ address: "t-gen", name: "zsh", labels: { "inbox.title": "7" } }), "Claude Code");
  assert.equal(name({ address: "t-raw" }), "Claude Code");
});

test("onlyWaiting accepts every wording of the still-running message that background_tasks.py accepts", () => {
  const waiter = (msg, ids) => ({
    report: { msg },
    records: Object.fromEntries(ids.map((id) => [id, { state: "working" }])),
    labels: Object.fromEntries(ids.map((id) => ["fleet.waiting." + id, "fleet_watch.py"])),
  });
  assert.equal(onlyWaiting(waiter("1 shell still running", ["a"])), true);
  assert.equal(onlyWaiting(waiter("1 background shell still running", ["a"])), true);
  assert.equal(onlyWaiting(waiter("2 shells still running", ["a", "b"])), true);
  assert.equal(onlyWaiting(waiter("1 shell, 1 monitor still running", ["a", "b"])), true);
  assert.equal(onlyWaiting(waiter("1 shell and 2 subagents still running", ["a", "b", "c"])), true);
  assert.equal(onlyWaiting(waiter("thinking", ["a"])), false);
  assert.equal(onlyWaiting({ ...waiter("1 shell, 1 monitor still running", ["a", "b"]), labels: { "fleet.waiting.a": "fleet_watch.py" } }), false);
});

test("parseTabRequest takes an id and a tab name, and refuses anything else", () => {
  assert.deepEqual(parseTabRequest("a1b2:web [fix: login]"), { id: "a1b2", name: "web [fix: login]" });
  assert.deepEqual(parseTabRequest("x:Café #12 (beta)"), { id: "x", name: "Café #12 (beta)" });
  for (const bad of [undefined, "", "noid", ":name", "UPPER:name", "a b:name", "id:", "id: padded", "id:padded ", "id:line\nbreak", "id:tab\tname", "id:bell\x07", "id:" + "n".repeat(101), "a".repeat(33) + ":name"]) {
    assert.equal(parseTabRequest(bad), null, String(bad));
  }
});

test("tabRequestSteps renames a requested tab once, answers once it has the name, and never renames it again", () => {
  const terminal = (labels) => ({ address: "t5", state: "live", labels: { "fleet.domain": "web", "coordinator.tab-request": "r1:web [login]", ...labels } });
  const panes = [{ pane: "p1", terminal: "t5", tab: "tb1" }];
  const machines = [{ name: null, layout: "ready" }];
  const sent = new Map();
  const steps = (labels, tab, now) => tabRequestSteps({ terminals: [terminal(labels)], panes, machines, spaces: [{ tabs: [{ id: "tb1", name: "3", named: false, ...tab }] }], sent, now });
  const answer = { step: "answer", terminal: "t5", label: "coordinator.tab-named=r1" };

  assert.deepEqual(steps({}, {}, 0), [{ step: "rename", tab: "tb1", name: "web [login]" }]);
  assert.deepEqual(steps({}, {}, 1000), []);
  assert.deepEqual(steps({}, { name: "web [login]", named: true }, 2000), [answer]);
  assert.deepEqual(steps({}, { name: "Renamed by hand", named: true }, 3000), []);
  assert.deepEqual(steps({}, { name: "Renamed by hand", named: true }, 40000), [answer]);
  assert.deepEqual(steps({ "coordinator.tab-named": "r1" }, { name: "Renamed by hand", named: true }, 50000), []);
  assert.deepEqual(steps({ "coordinator.tab-named": "r0" }, { name: "Renamed by hand", named: true }, 51000), [answer]);
  assert.deepEqual(tabRequestSteps({ terminals: [], panes, machines, spaces: [], sent, now: 52000 }), []);
  assert.equal(sent.size, 0);
});

test("tabRequestSteps retries a rename that never landed, at most three times, and says when a retry is due", () => {
  const terminals = [{ address: "t5", state: "live", labels: { "fleet.domain": "web", "coordinator.tab-request": "r1:Web" } }];
  const spaces = [{ tabs: [{ id: "tb1", name: "1", named: false }] }];
  const sent = new Map();
  const at = (now) => tabRequestSteps({ terminals, panes: [{ terminal: "t5", tab: "tb1" }], machines: [{ name: null, layout: "ready" }], spaces, sent, now }).length;
  assert.equal(at(0), 1);
  assert.deepEqual([29999, 30000].map((now) => tabRequestRetryDue(sent, now)), [false, true]);
  assert.deepEqual([29999, 30000, 45000, 60000, 90000, 200000].map(at), [0, 1, 0, 1, 0, 0]);
  assert.equal(tabRequestRetryDue(sent, 200000), false);
});

test("tabRequestSteps waits for a remote machine's layout and names the tab its pane is in", () => {
  const terminals = [{ address: "m2/t8", state: "live", labels: { "fleet.domain": "web", "herdr.tab": "tb-other", "coordinator.tab-request": "r2:Web App" } }];
  const panes = [{ terminal: "m2/t8", tab: "m2/tb9" }];
  const spaces = [{ machine: "m2", tabs: [{ id: "m2/tb9", name: "1", named: false }, { id: "m2/tb-other", name: "Taxes", named: true }] }];
  const at = (layout) => tabRequestSteps({ terminals, panes, machines: [{ name: null, layout: "ready" }, { name: "m2", layout }], spaces, sent: new Map(), now: 0 });
  assert.deepEqual(at("loading"), []);
  assert.deepEqual(at("unavailable"), []);
  assert.deepEqual(at("ready"), [{ step: "rename", tab: "m2/tb9", name: "Web App" }]);
});

test("tabRequestSteps acts only on live fleet terminals with a request, a valid name and a pane on their own machine", () => {
  const request = { "fleet.domain": "web", "coordinator.tab-request": "r1:Web" };
  const panes = [
    { terminal: "t1", tab: "tb1" }, { terminal: "t2", tab: "tb1" }, { terminal: "t3", tab: "tb1" },
    { terminal: "t6", tab: "m2/tb1" }, { terminal: "t7", tab: "tb1" }, { terminal: "m2/t8", tab: "tb1" },
  ];
  const spaces = [{ tabs: [{ id: "tb1", name: "1", named: false }, { id: "m2/tb1", name: "1", named: false }] }];
  const machines = [{ name: null, layout: "ready" }, { name: "m2", layout: "ready" }];
  const ignored = [
    { address: "t1", state: "live", labels: { ...request, "fleet.domain": undefined } },
    { address: "t2", state: "finished", labels: request },
    { address: "t3", state: "live", labels: { ...request, "coordinator.tab-request": "r1:bad\nname" } },
    { address: "t4", state: "live", labels: { ...request, "herdr.tab": "tb1" } },
    { address: "t6", state: "live", labels: request },
    { address: "t7", state: "live", labels: { "coordinator.tab-request": "r1:Web" } },
    { address: "m2/t8", state: "live", labels: request },
  ];
  assert.deepEqual(tabRequestSteps({ terminals: ignored, panes, machines, spaces, sent: new Map(), now: 0 }), []);
});
