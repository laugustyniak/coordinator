// Pure tree-grouping and Cmd-K jumper helpers for coordinator-agents.

export const machineOf = (address) => (typeof address === "string" && address.includes("/") ? address.split("/")[0] : "");

function qualifyAddress(raw, machine) {
  if (!raw || typeof raw !== "string") return null;
  if (raw.includes("/")) return machineOf(raw) === machine ? raw : null;
  return machine ? `${machine}/${raw}` : raw;
}

export function effectiveParent(terminal, liveAddresses, coordinatorByDomain) {
  const labels = terminal?.labels ?? {};
  const machine = machineOf(terminal?.address);
  const explicit = qualifyAddress(labels["fleet.parent"], machine);
  if (explicit && explicit !== terminal.address && liveAddresses.has(explicit)) return explicit;
  if (labels["fleet.role"] === "coordinator") return null;

  const native = terminal?.parent;
  if (native && native !== terminal.address && liveAddresses.has(native)) return native;

  const domain = labels["fleet.domain"];
  const scopedKey = domain ? `${machine}\u0000${domain}` : null;
  const coord = scopedKey ? (coordinatorByDomain.get(scopedKey) ?? (!machine ? coordinatorByDomain.get(domain) : null)) : null;
  if (coord && coord !== terminal.address) return coord;

  return null;
}

export function resolvedParents(all) {
  const live = (all ?? []).filter((x) => x.state === "live");
  const liveAddresses = new Set(live.map((x) => x.address));
  const coordinatorByDomain = new Map();
  for (const t of live) {
    const labels = t.labels ?? {};
    if (labels["fleet.role"] === "coordinator" && labels["fleet.domain"]) {
      coordinatorByDomain.set(`${machineOf(t.address)}\u0000${labels["fleet.domain"]}`, t.address);
    }
  }
  const parentOf = new Map();
  for (const t of live) {
    const parent = effectiveParent(t, liveAddresses, coordinatorByDomain);
    if (parent) parentOf.set(t.address, parent);
  }
  const safe = new Set();
  for (const start of [...parentOf.keys()]) {
    if (safe.has(start) || !parentOf.has(start)) continue;
    const path = [];
    const indexByAddr = new Map();
    let curr = start;
    while (curr && parentOf.has(curr) && !safe.has(curr)) {
      if (indexByAddr.has(curr)) {
        const cycle = path.slice(indexByAddr.get(curr));
        const root = cycle.reduce((best, addr) => (addr < best ? addr : best), cycle[0]);
        parentOf.delete(root);
        break;
      }
      indexByAddr.set(curr, path.length);
      path.push(curr);
      curr = parentOf.get(curr);
    }
    for (const addr of path) safe.add(addr);
  }
  return { live, parentOf };
}

// Coordinators among the live terminals: those labeled fleet.role=coordinator, and any
// terminal another live terminal nests under.
export function coordinatorAddresses(all) {
  const { live, parentOf } = resolvedParents(all);
  const labeled = live.filter((t) => t.labels?.["fleet.role"] === "coordinator").map((t) => t.address);
  return new Set([...labeled, ...parentOf.values()]);
}

export function buildTree(all, rootAddr, lead = [], context = null) {
  let ctx = context;
  if (!ctx) {
    const { live, parentOf } = resolvedParents(all);
    ctx = { live, parentOf, visited: new Set([rootAddr]) };
  }

  const kids = ctx.live.filter((k) => !ctx.visited.has(k.address) && ctx.parentOf.get(k.address) === rootAddr);
  return kids.flatMap((k, i) => {
    const last = i === kids.length - 1;
    const nextCtx = { ...ctx, visited: new Set([...ctx.visited, k.address]) };
    return [
      { t: k, lines: [...lead, last ? "└" : "├"] },
      ...buildTree(all, k.address, [...lead, last ? "" : "│"], nextCtx),
    ];
  });
}

// The entries of a buildTree list that show when each sub-agent with sub-agents of its own is
// folded unless open(address). Each entry gains `kids` (its direct sub-agents), `open`, and
// `hidden` (the terminals its fold hides).
export function foldTree(subs, open) {
  const shown = [];
  for (let i = 0; i < subs.length; i++) {
    const s = subs[i];
    const depth = s.lines.length;
    let end = i + 1;
    while (end < subs.length && subs[end].lines.length > depth) end++;
    const below = subs.slice(i + 1, end);
    const kids = below.filter((k) => k.lines.length === depth + 1).length;
    const isOpen = kids === 0 || open(s.t.address);
    shown.push({ ...s, kids, open: isOpen, hidden: isOpen ? [] : below.map((k) => k.t) });
    if (!isOpen) i = end - 1;
  }
  return shown;
}

const GENERIC_NAMES = new Set(["zsh", "bash", "sh", "fish", "nu", "claude", "claude code", "claude-code", "codex", "omp"]);

function isGenericTitle(raw, terminal) {
  const s = typeof raw === "string" ? raw.trim() : "";
  if (!s || /^\d+$/.test(s)) return true;
  if (s === terminal?.address) return true;
  const lower = s.toLowerCase();
  if (GENERIC_NAMES.has(lower)) return true;
  if (terminal?.program?.name && lower === terminal.program.name.trim().toLowerCase()) return true;
  if (terminal?.program?.key && lower === terminal.program.key.trim().toLowerCase()) return true;
  return false;
}

function whereTab(labels) {
  const w = typeof labels?.["where"] === "string" ? labels["where"] : "";
  const idx = w.indexOf(" / ");
  return idx >= 0 ? w.slice(idx + 3).trim() : "";
}

export function subRowName(k, namesByAddress = null) {
  const labels = k?.labels ?? {};
  const candidates = [
    k?.name,
    namesByAddress?.get(k?.address),
    labels["inbox.title"],
    whereTab(labels),
    k?.template,
    k?.program?.name,
  ];
  for (const raw of candidates) {
    if (typeof raw === "string" && !isGenericTitle(raw, k)) return raw.trim();
  }
  return k?.program?.name || k?.address || "";
}

export function buildJumpRows({
  all,
  topAgents,
  namesByAddress,
  listedStatus,
  agentByAddress,
  paneByTerminal = new Map(),
  filter,
  kidStatusFn,
  needsUserFn,
}) {
  const terminalOf = new Map((all ?? []).map((t) => [t.address, t]));
  const coordinators = coordinatorAddresses(all);
  const rows = [];
  for (const a of topAgents ?? []) {
    const topTerminal = terminalOf.get(a.address) ?? null;
    const topName = namesByAddress.get(a.address) ?? a.name ?? a.address;
    const topPane = paneByTerminal.get(a.address) ?? a.pane ?? null;
    rows.push({
      address: a.address,
      a,
      t: topTerminal,
      pane: topPane,
      name: topName,
      isChild: false,
      hasPane: true,
      parentName: null,
      parentAddress: null,
      status: a.status,
      blocked: Boolean(needsUserFn(a.status, topTerminal?.labels)),
      lines: [],
    });
    for (const s of buildTree(all, a.address)) {
      const k = s.t;
      const paneAgent = agentByAddress.get(k.address) ?? null;
      const childPane = paneByTerminal.get(k.address) ?? paneAgent?.pane ?? null;
      const st = kidStatusFn(k, listedStatus);
      const childBlocked = Boolean(st === "blocked" || k.labels?.["inbox.needs-you"] || k.labels?.["inbox.stop"]);
      const childName = subRowName(k, paneAgent ? namesByAddress : null);
      rows.push({
        address: k.address,
        a: paneAgent,
        t: k,
        pane: childPane,
        name: childName,
        isChild: true,
        isCoordinator: coordinators.has(k.address),
        hasPane: Boolean(childPane),
        parentName: topName,
        parentAddress: a.address,
        status: st,
        blocked: childBlocked,
        lines: s.lines,
      });
    }
  }

  const q = (filter ?? "").trim().toLowerCase();
  if (!q) return rows.filter((row) => !row.isChild || row.blocked);
  return rows.filter((row) => {
    const labels = row.t?.labels ?? {};
    const haystack = `${row.name} ${row.parentName ?? ""} ${row.a?.space_name ?? ""} ${row.t?.name ?? ""} ${labels["fleet.domain"] ?? ""} ${labels["fleet.task"] ?? ""} ${row.status ?? ""}`;
    return haystack.toLowerCase().includes(q);
  });
}

export function buildJumpRowElement(r, i, {
  h_flex,
  div,
  spaceTile,
  icon,
  view,
  t,
  scrolls,
  rowHeight,
  needsUser,
  palette,
  indexOf,
  LABEL,
  onJump,
}) {
  const { a, name, address, isChild, hasPane, parentName, status } = r;
  const selected = i === view.at;
  const focusedRow = Boolean(a?.focused);
  const labels = view.labelsOf.get(address);
  const nameColor = focusedRow || needsUser(status, labels) || status === "blocked" ? t.foreground : t.muted;
  const machine = address.includes("/") ? address.split("/")[0] : null;
  const color = palette(t)[indexOf(labels?.[LABEL])];
  const pic = isChild ? icon(r.t?.program, 13, nameColor, !r.isCoordinator) : null;
  const hint = isChild ? (hasPane ? parentName : `${parentName} · peek`) : machine;
  return h_flex()
    .id(`jump-${address}`)
    .pl(isChild ? 26 : 8)
    .pr(8)
    .h(rowHeight)
    .flex_none()
    .rounded(8)
    .items_center()
    .gap(isChild ? 7 : 9)
    .when(focusedRow && !selected, (el) => el.bg(t.selected))
    .when(selected, (el) => el.bg(t.hover))
    .cursor_pointer()
    .hover((s) => s.bg(t.hover))
    .on_click(() => onJump(view, r))
    .when(scrolls, (el) => el.absolute().left(0).right(0).top(i * rowHeight - view.scroll))
    .child(isChild
      ? h_flex().gap(6).items_center().child(div().text_size(11).text_color(t.dim).child("└")).when(Boolean(pic), (el) => el.child(pic))
      : spaceTile(t, { id: a.space, name: a.space_name, color }))
    .child(view.nameCell(t, address, name, nameColor))
    .when(Boolean(hint), (el) => el.child(div().flex_shrink(0).text_size(10).text_color(t.dim).child(hint)))
    .child(view.status(t, { status }));
}
