import test from "node:test";
import assert from "node:assert/strict";
import { parseTabRequest, tabRequestRetryDue, tabRequestSteps } from "../herdr/mods/coordinator-agents/tab-requests.js";

test("parseTabRequest takes an id and a tab name, and refuses anything else", () => {
  assert.deepEqual(parseTabRequest("a1b2:web [fix: login]"), { id: "a1b2", name: "web [fix: login]" });
  assert.deepEqual(parseTabRequest("x:Café #12 (beta)"), { id: "x", name: "Café #12 (beta)" });
  for (const bad of [undefined, "", "noid", ":name", "UPPER:name", "a b:name", "id:", "id: padded", "id:padded ", "id:line\nbreak", "id:tab\tname", "id:bell\x07", "id:" + "n".repeat(101), "a".repeat(33) + ":name"]) {
    assert.equal(parseTabRequest(bad), null, String(bad));
  }
});

test("tabRequestSteps renames a requested tab once, answers once it has the name, and never renames it again", () => {
  const terminal = (labels) => ({ address: "t5", state: "live", labels: { "fleet.domain": "web", "herdr.space": "sp1", "herdr.tab": "tb1", "coordinator.tab-request": "r1:web [login]", ...labels } });
  const machines = [{ name: null, layout: "ready" }];
  const sent = new Map();
  const steps = (labels, tab, now) => tabRequestSteps({ terminals: [terminal(labels)], machines, spaces: [{ id: "sp1", tabs: [{ id: "tb1", name: "3", named: false, ...tab }] }], sent, now });
  const answer = { step: "answer", terminal: "t5", label: "coordinator.tab-named=r1" };

  assert.deepEqual(steps({}, {}, 0), [{ step: "rename", tab: "tb1", name: "web [login]" }]);
  assert.deepEqual(steps({}, {}, 1000), []);
  assert.deepEqual(steps({}, { name: "web [login]", named: true }, 2000), [answer]);
  assert.deepEqual(steps({}, { name: "Renamed by hand", named: true }, 3000), []);
  assert.deepEqual(steps({}, { name: "Renamed by hand", named: true }, 40000), [answer]);
  assert.deepEqual(steps({ "coordinator.tab-named": "r1" }, { name: "Renamed by hand", named: true }, 50000), []);
  assert.deepEqual(steps({ "coordinator.tab-named": "r0" }, { name: "Renamed by hand", named: true }, 51000), [answer]);
  assert.deepEqual(tabRequestSteps({ terminals: [], machines, spaces: [], sent, now: 52000 }), []);
  assert.equal(sent.size, 0);
});

test("tabRequestSteps retries a rename that never landed, at most three times, and says when a retry is due", () => {
  const terminals = [{ address: "t5", state: "live", labels: { "fleet.domain": "web", "herdr.space": "sp1", "herdr.tab": "tb1", "coordinator.tab-request": "r1:Web" } }];
  const spaces = [{ id: "sp1", tabs: [{ id: "tb1", name: "1", named: false }] }];
  const sent = new Map();
  const at = (now) => tabRequestSteps({ terminals, machines: [{ name: null, layout: "ready" }], spaces, sent, now }).length;
  assert.equal(at(0), 1);
  assert.deepEqual([29999, 30000].map((now) => tabRequestRetryDue(sent, now)), [false, true]);
  assert.deepEqual([29999, 30000, 45000, 60000, 90000, 200000].map(at), [0, 1, 0, 1, 0, 0]);
  assert.equal(tabRequestRetryDue(sent, 200000), false);
});

test("tabRequestSteps waits for a remote machine's layout and names the tab its herdr.tab label gives on that machine", () => {
  const terminals = [{ address: "m2/t8", state: "live", labels: { "fleet.domain": "web", "herdr.space": "sp9", "herdr.tab": "tb9", "coordinator.tab-request": "r2:Web App" } }];
  const spaces = [{ id: "sp9", machine: null, tabs: [{ id: "tb9", name: "Taxes", named: true }] }, { id: "m2/sp9", machine: "m2", tabs: [{ id: "m2/tb9", name: "1", named: false }] }];
  const at = (layout) => tabRequestSteps({ terminals, machines: [{ name: null, layout: "ready" }, { name: "m2", layout }], spaces, sent: new Map(), now: 0 });
  assert.deepEqual(at("loading"), []);
  assert.deepEqual(at("unavailable"), []);
  assert.deepEqual(at("ready"), [{ step: "rename", tab: "m2/tb9", name: "Web App" }]);
});

test("tabRequestSteps acts only on live fleet terminals with a request, a valid name and a tab on their own machine", () => {
  const request = { "fleet.domain": "web", "herdr.space": "sp1", "herdr.tab": "tb1", "coordinator.tab-request": "r1:Web" };
  const spaces = [
    { id: "sp1", machine: null, tabs: [{ id: "tb1", name: "1", named: false }, { id: "tb2", name: "2", named: false }] },
    { id: "m2/sp1", machine: "m2", tabs: [{ id: "m2/tb1", name: "1", named: false }] },
    { id: "m3/sp1", machine: "m3", tabs: [{ id: "m3/tb1", name: "1", named: false }] },
  ];
  const machines = [{ name: null, layout: "ready" }, { name: "m2", layout: "ready" }, { name: "m3", layout: "ready" }];
  const ignored = [
    { address: "t1", state: "live", labels: { ...request, "fleet.domain": undefined } },
    { address: "t2", state: "finished", labels: request },
    { address: "t3", state: "live", labels: { ...request, "coordinator.tab-request": "r1:bad\nname" } },
    { address: "t4", state: "live", labels: { ...request, "herdr.tab": "tb-gone" } },
    { address: "t5", state: "live", labels: { ...request, "herdr.tab": undefined } },
    { address: "t6", state: "live", labels: { ...request, "herdr.space": "m2/sp1", "herdr.tab": "m2/tb1" } },
    { address: "t7", state: "live", labels: { "coordinator.tab-request": "r1:Web" } },
    { address: "m2/t8", state: "live", labels: { ...request, "herdr.tab": "tb2" } },
    { address: "m2/t9", state: "live", labels: { ...request, "herdr.space": "m3/sp1", "herdr.tab": "m3/tb1" } },
  ];
  assert.deepEqual(tabRequestSteps({ terminals: ignored, machines, spaces, sent: new Map(), now: 0 }), []);
});

test("tabRequestSteps names tabs with the ids and space fields the running app shows, on this computer and on the M2, whatever herdr.space says", () => {
  const space = (id, machine, tab) => ({ id, index: 1, name: "~", named: false, folder: "", machine, branch: null, active: false, status: "idle", tabs: [tab] });
  const tab = (id, name, named) => ({ id, index: 1, name, named, active: false, status: "idle", panes: 1, zoomed: false, settled: false, settled_at: null, changed_at: null });
  const spaces = [
    space("sp258f6ee5f7fcd54fe0af04dcca15fd09", null, tab("tb6fdd10b32b6e482ba79c6f65509f16f4", "Web App", true)),
    space("m2/sprcd9715612", "m2", tab("m2/tbrcd9715612", "1", false)),
  ];
  const terminal = (address, space, tab, request) => ({ address, state: "live", labels: { "fleet.domain": "herdr-setup", "herdr.space": space, "herdr.tab": tab, "coordinator.tab-request": request } });
  const terminals = [
    terminal("t26q", "sp258f6ee5f7fcd54fe0af04dcca15fd09", "tb6fdd10b32b6e482ba79c6f65509f16f4", "final1:Web App"),
    terminal("m2/t2k", "sprcd9715612", "tbrcd9715612", "c283382790da:route check d9715612"),
  ];
  const machines = [{ name: null, layout: "ready" }, { name: "m2", layout: "ready" }];
  const expected = [
    { step: "answer", terminal: "t26q", label: "coordinator.tab-named=final1" },
    { step: "rename", tab: "m2/tbrcd9715612", name: "route check d9715612" },
  ];
  const withoutSpace = terminals.map((t) => ({ ...t, labels: { ...t.labels, "herdr.space": undefined } }));
  assert.deepEqual(tabRequestSteps({ terminals, machines, spaces, sent: new Map(), now: 0 }), expected);
  assert.deepEqual(tabRequestSteps({ terminals: withoutSpace, machines, spaces, sent: new Map(), now: 0 }), expected);
});
