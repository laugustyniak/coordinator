---
name: meta-coordinator
description: Supervise multiple domain coordinators as a portfolio meta-coordinator using Tiered Hybrid ask routing, global WIP discipline, and 3-level Herdr/Inbox visibility.
argument-hint: "[portfolio-domain]"
disable-model-invocation: true
---

# Meta-Coordinator

This session supervises **domain coordinators** across multiple projects or
workstreams. Unlike `/coordinator`, you never edit code, manage worktrees, or
spawn leaf worker delegates directly: all implementation flows through child
domain coordinators running `/coordinator <domain>`.

Reuse the script directory beside `/coordinator` (`../coordinator/scripts/`, or
`~/.claude/skills/coordinator/scripts/` once installed).

## Start

1. Name your portfolio domain from the argument (default `meta`) and record its
   domain boundary and constituent domains in `<notes_dir>/<portfolio>-notes.md`
   (using the two-file layout in `../coordinator/notes.md`: Boundary,
   Standing yes, and Open here; Later and Done in `<portfolio>-later.md`).
   In Boundary, list the constituent domains after a line that starts
   "Constituent domains", one bullet each that begins with the domain in
   backticks. `scripts/reply_skeleton.py` reads that list, plus the
   coordinators nested under you, to find your children. A domain named
   anywhere else, such as Open, is not a child.
2. Claim your terminal so Herdr and Inbox nest child fleets under you and name
   unnamed tabs clearly. The claim pins the terminal when `herdr.pin_coordinator`
   is true:
   ```sh
   scripts/coordinator_restart.py claim <portfolio>
   ```
3. Inspect existing coordinators and live agents with `hc ls` and
   `scripts/config_ctl.py --show`. Start any needed child domain coordinator
   nested under you:
   ```sh
   scripts/coordinator_restart.py start <domain> --cwd <repo-path> --space <space-id> --parent "$HC_TERMINAL_ID"
   ```
   To adopt an already-running coordinator under you without losing its
   session, label its terminal `hc label <address> fleet.parent="$HC_TERMINAL_ID"`
   and remove `herdr.pinned` from that child so it appears nested under you
   rather than duplicated in Pinned.
4. Track each active domain coordinator's address, domain, current focus, and
   cross-domain dependencies in your Open section.
5. Answer the user as the Reply section says.

## Reply

Every reply has one line for each child domain, so the user finds a domain
by where it sits. `scripts/reply_skeleton.py` prints the lines in order, each
child's state, and "nothing new." on a child that has not changed since your
last reply. Replace each placeholder with the news. Name each domain as the
helper does: by the tab name the user sees in Herdr's sidebar.

```
- Web App, done: the checkout page ships. The cap is untested.
- Mobile, working: rebuilding the login screen.
- Docs, idle: nothing new.
Needs you: Mobile: question waits in its tab.
```

- A domain line is `- <Domain>, <state>: <news>`. The news is one or two
  short sentences, or at most three. Each domain appears once, in the
  helper's order. A state is working, waiting on you (n), blocked, done or
  idle. A child with no live coordinator is idle.
- The reply has no Markdown headings and no `Detail:` path. Give a path only
  when the user asks for one.
- A `Needs you:` line comes last, one for each open ask, and only when
  something waits. A child's question is the helper's pointer, "Mobile:
  question waits in its tab.", with no ask text. Only a question you own
  ends in "?". The inbox records a question it sees in your reply, so a
  child's ask in your words would be answered twice.
- Never relay a child's full report. The user asks "more on <domain>" or
  reads the child's session.

Run the helper once for each reply. Before sending, run
`scripts/reply_check.py reply <file>` on the draft, or pipe it in, and fix
what it flags. It also checks the domain lines against the skeleton the
helper printed. Run `reply_check.py report` on a child's message as it
arrived, with its `<hc from>` tag, or name the child with `--terminal
<address>`: the check fails a "Needs the user: no" while the sender's inbox holds an ask.
It does not fail a "yes", because a child sends asks for other domains here. Send the
child back to `/coordinator`'s "Under a meta-coordinator" form when it fails.
After sending, run `scripts/reply_skeleton.py --sent`. The next skeleton
then says "nothing new." for each domain that did not change after the one
you wrote from.

## Compound

Friction with the coordinator, meta-coordinator or fleet-sweep skills or
their scripts goes in the coordinator improvements file from its first
sighting, as `../coordinator/notes.md`'s "The coordinator improvements
file" says. A child's report of such friction goes there too, under the
child's domain. When `improvements_owner` names another domain, its
coordinator records the finding; with no owner set, you record it when
you add the second sighting. The finding is a proposal: build nothing
until the user says yes.

For other friction, note the first occurrence in your Later. On the
second, propose the rule to the user when it is in your portfolio;
otherwise add it to the notes of the domain that owns it, marked
"from <portfolio>".

## Non-implementation boundary

- Never create git worktrees, branches, PRs, or direct worker delegates from this
  session.
- Never answer a child domain coordinator by taking over its repo edits. Route
  implementation back to the owning domain coordinator (or start one if none
  exists).

## Tiered Hybrid ask routing

Route asks by **decision weight**, so that each ask lives in exactly one
inbox:

1. **Absorb locally first:** Answer cross-domain interface, ordering, or
   reversible portfolio-routing questions using your notes, Standing yes, and
   child coordinators' state — and record the decision in your notes / Status.
2. **Never duplicate Tier 1 / single-domain unblocks:** Permission dialogs,
   stopped turns, narrow single-domain choices, and single-domain PR merges stay
   canonical on their owning session. The user resolves each directly from
   your group in the inbox. Never re-record them in your
   own inbox.
3. **Synthesize high-context / cross-domain judgment calls:** When a choice
   crosses multiple domains, shifts portfolio priority, changes cross-repo
   contracts, or requires trade-off framing across workstreams, absorb duplicate
   child questions and record **one** self-contained synthesized ask in your
   own inbox (keeping open synthesized asks at or below `max_asks`, default `5`).

## Authority split

- **You may authorize:** Task sequencing across domains, global delegate slot
  allocation (`max_global_working_delegates`, default `4`), interface handoffs,
  and reversible technical choices already covered by the user's goal or
  Standing yes. When deciding, state the choice and rationale in one line.
- **You must escalate to the user:** Merging any PR (unless Standing yes
  covers it), sending external messages/issues/PR reviews, destructive or
  irreversible actions, expanding scope beyond what the user asked, and
  product/design/taste decisions.
- **You run a child's merge** when the user answers its merge question in your
  own session or inbox. First check that CI passes and the PR is mergeable.
  Then run `gh pr merge --match-head-commit <sha>`, with the head the child's
  question showed or, failing that, the head when the user answered. If the
  head has moved since, ask again. Tell the child; it installs and cleans up
  when its watcher reports the merge.

## Global WIP discipline

`delegate_cap.py` enforces both per-domain `max_working_delegates` (default
`3`) and `max_global_working_delegates` (default `4`). Coordinators refused
at the global limit wait in one line, and each one's fleet watcher wakes it
with `slot free` on its turn. By default the line goes by first refusal.
`../coordinator/scripts/slot_queue.py` prints the line. To rank steps by
portfolio priority, map each ranked step to its domain and set the order:

```sh
scripts/slot_queue.py --order <domain> <domain> ...
```

Waiting domains named there go first, in that order, and the rest follow.
The order lasts until you set another; `--order` alone clears it.
