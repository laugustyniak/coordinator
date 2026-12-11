import test from "node:test";
import assert from "node:assert/strict";
import { FALLBACK_COLORS, knowsOtherMachines, machineTable, machineTag, paneMachine } from "../herdr/mods/coordinator-pane/machine-tag.js";

const theme = {
  accent: "#61afef",
  ansi1: "#e06c75",
  ansi2: "#98c379",
  ansi3: "#e5c07b",
  ansi4: "#61afef",
  ansi5: "#c678dd",
  ansi6: "#56b6c2",
};

const settings = JSON.stringify({
  zoom: 1,
  layouts: {
    coordinator: {
      machines: {
        "Studio-Host": { name: "Studio", color: "ansi5" },
        "Laptop-Host": { name: "Laptop", color: "#56b6c2" },
        "Blank-Name": { name: "  ", color: "ansi2" },
      },
    },
  },
});

test("machineTable reads the shown layout's machines and ignores anything else", () => {
  assert.deepEqual(Object.keys(machineTable(settings, "coordinator")), ["Studio-Host", "Laptop-Host", "Blank-Name"]);
  assert.deepEqual(machineTable(settings, "main"), {});
  assert.deepEqual(machineTable("{ not json", "coordinator"), {});
  assert.deepEqual(machineTable(null, "coordinator"), {});
  assert.deepEqual(machineTable(JSON.stringify({ layouts: { coordinator: { machines: ["a"] } } }), "coordinator"), {});
});

test("a host in the table shows its own name and color, whichever machine name Herdr gives it", () => {
  const table = machineTable(settings, "coordinator");
  assert.deepEqual(machineTag(theme, { machine: "m4", host: "Studio-Host" }, table).label, "Studio");
  assert.equal(machineTag(theme, { machine: null, host: "Studio-Host" }, table).color, "#c678dd");
  assert.equal(machineTag(theme, { machine: null, host: "Laptop-Host" }, table).color, "#56b6c2");
});

test("without a usable table entry the tag falls back to Herdr's names and a color outside status and focus", () => {
  const table = machineTable(settings, "coordinator");
  assert.equal(machineTag(theme, { machine: "m2", host: null }, table).label, "m2");
  assert.equal(machineTag(theme, { machine: null, host: "Other-Host" }, table).label, "Other-Host");
  assert.equal(machineTag(theme, { machine: null, host: null }, table).label, "This computer");
  assert.equal(machineTag(theme, { machine: "m2", host: "Blank-Name" }, table).label, "m2");
  const allowed = FALLBACK_COLORS.map((key) => theme[key]);
  for (const host of ["a", "bb", "Other-Host", "claude", "xyz-2025"]) {
    assert.ok(allowed.includes(machineTag(theme, { machine: null, host }, {}).color));
  }
});

test("the tag's text is dark on a light color and light on a dark one", () => {
  const light = machineTag(theme, { machine: null, host: "h" }, { h: { color: "#c678dd" } });
  const dark = machineTag(theme, { machine: null, host: "h" }, { h: { color: "#203040" } });
  assert.ok(parseInt(light.text.slice(1, 3), 16) < 64);
  assert.ok(parseInt(dark.text.slice(1, 3), 16) > 192);
});

test("a pane's machine comes from its tab's space, and tags wait for a second machine", () => {
  const spaceList = [
    { machine: null, tabs: [{ id: "tb1" }] },
    { machine: "m4", tabs: [{ id: "m4/tb2" }] },
  ];
  assert.equal(paneMachine(spaceList, "tb1"), null);
  assert.equal(paneMachine(spaceList, "m4/tb2"), "m4");
  assert.equal(paneMachine(spaceList, "missing"), undefined);
  assert.equal(knowsOtherMachines([{ name: null }]), false);
  assert.equal(knowsOtherMachines([{ name: null }, { name: "m4" }]), true);
});
