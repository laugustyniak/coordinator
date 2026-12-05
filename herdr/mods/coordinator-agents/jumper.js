// Agent jumper overlay (Cmd-K) for coordinator-agents, showing top-level agents
// plus blocked (or searched) child delegates so a user can jump or peek directly.

import { div, svg } from "gpui-kit";
import { h_flex, v_flex, Input, InputState } from "gpui-base";
import { agents, closeOverlay, panes, props, run, terminals } from "herdr";
import { icon } from "./icon.js";
import { LABEL, indexOf, palette } from "./colors.js";
import { buildJumpRowElement, buildJumpRows } from "./grouping.js";
import { agentsWithWaitingAsIdle } from "./waiting.js";
import { spaceTile } from "./tile.js";

const JUMP_ROW_HEIGHT = 30;
const JUMP_LIST_HEIGHT = 360;

export function initJumper(view, cx, kidStatus, needsUser) {
  view.filter = "";
  view.at = null;
  view.scroll = 0;
  view.handle = cx.focus_handle();
  view.input = InputState.new({ placeholder: "Go to an agent\u2026" });
  view.input.on("change", (_e, cx) => {
    view.filter = view.input.value();
    view.at = 0;
    cx.notify();
  });
  view.input.on("submit", () => jumpTo(view, jumpRowsFor(view, terminals(), kidStatus, needsUser)[view.at]));
  view.input.focus();
  cx.timer.after(600, () => view.input.focus());
}

export function jumpRowsFor(view, all, kidStatus, needsUser) {
  const every = agentsWithWaitingAsIdle(agents(), all);
  view.listed = new Map(every.map((a) => [a.address, a.status]));
  const agentByAddress = new Map(every.map((a) => [a.address, a]));
  const paneByTerminal = new Map(panes().filter((p) => p.terminal).map((p) => [p.terminal, p.pane]));
  const { list, nested } = view.ordered(all, false);
  const top = list.filter((a) => !nested.has(a.address));
  const names = view.names(every);
  return buildJumpRows({
    all, topAgents: top, namesByAddress: names, listedStatus: view.listed,
    agentByAddress, paneByTerminal, filter: view.filter, kidStatusFn: kidStatus, needsUserFn: needsUser,
  });
}

export function jumpTo(view, r) {
  if (!r) return;
  closeOverlay(props().overlay);
  if (r.hasPane) run("pane.focus", r.pane ? { pane: r.pane } : { terminal: r.address });
  else view.peek(r.address);
}

export function renderJumper(view, t, { kidStatus, needsUser, zoom }) {
  const all = terminals();
  const rows = jumpRowsFor(view, all, kidStatus, needsUser);
  view.labelsOf = new Map(all.map((x) => [x.address, x.labels ?? {}]));
  if (view.at === null) view.at = Math.max(0, rows.findIndex((r) => Boolean(r.a?.focused)));
  view.at = Math.max(0, Math.min(view.at, rows.length - 1));

  const total = rows.length * JUMP_ROW_HEIGHT;
  const height = Math.min(JUMP_LIST_HEIGHT, view.listHeight ?? JUMP_LIST_HEIGHT);
  const scrolls = total > height;
  const maxScroll = Math.max(0, total - height);
  view.scroll = Math.max(0, Math.min(view.scroll, maxScroll));
  const selectedTop = view.at * JUMP_ROW_HEIGHT;
  if (selectedTop < view.scroll) view.scroll = selectedTop;
  if (selectedTop + JUMP_ROW_HEIGHT > view.scroll + height) view.scroll = selectedTop + JUMP_ROW_HEIGHT - height;
  const inView = (i) => !scrolls || ((i + 1) * JUMP_ROW_HEIGHT > view.scroll && i * JUMP_ROW_HEIGHT < view.scroll + height);

  const rowUi = {
    h_flex, div, spaceTile, icon, view, t, scrolls,
    rowHeight: JUMP_ROW_HEIGHT, needsUser, palette, indexOf, LABEL, onJump: jumpTo,
  };

  return v_flex()
    .id("jumper")
    .track_focus(view.handle)
    .w_full()
    .min_h(0)
    .p(18)
    .gap(10)
    .bg(t.popover)
    .text_size(13)
    .on_key_down((e, cx) => {
      if (e.key === "escape") return closeOverlay(props().overlay);
      if (!rows.length) return;
      if (e.key === "down") view.at = (view.at + 1) % rows.length;
      else if (e.key === "up") view.at = (view.at + rows.length - 1) % rows.length;
      else return;
      cx.stop_propagation();
      cx.notify();
    })
    .child(h_flex().items_center()
      .child(div().flex_1().text_size(15).font_semibold().text_color(t.foreground).child("Go to an agent"))
      .child(div().id("jumper-esc").px(6).py(2).rounded(5).text_size(11).text_color(t.dim).cursor_pointer()
        .hover((s) => s.bg(t.hover).text_color(t.foreground))
        .on_click(() => closeOverlay(props().overlay))
        .child("Esc")))
    .child(h_flex().h(36).flex_none().px(10).gap(8).items_center().rounded(9).border_1().border_color(t.accent).bg(t.background)
      .child(svg("mods/workspace-chrome/search.svg").size(15).text_color(t.dim))
      .child(Input.new(view.input).flex_1().h_full().text_size(12.8).text_color(t.foreground)))
    .child(rows.length === 0
      ? div().px(8).py(6).mb(6).text_size(12).text_color(t.dim).child(view.filter ? "No agent matches." : "No agents yet.")
      : v_flex()
        .id("jump-list")
        .on_size_change((size, cx) => {
          view.listHeight = size.height / zoom();
          cx.notify();
        })
        .h(Math.min(JUMP_LIST_HEIGHT, total))
        .min_h(0)
        .mb(6)
        .when(scrolls, (el) => el.relative().overflow_hidden().on_scroll_wheel((e, cx) => {
          view.scroll = Math.max(0, Math.min(view.scroll - e.delta.y, maxScroll));
          view.at = Math.max(Math.ceil(view.scroll / JUMP_ROW_HEIGHT), Math.min(view.at, Math.floor((view.scroll + height) / JUMP_ROW_HEIGHT) - 1));
          cx.notify();
        }))
        .children(rows.map((r, i) => (inView(i) ? buildJumpRowElement(r, i, rowUi) : null)).filter(Boolean)));
}
