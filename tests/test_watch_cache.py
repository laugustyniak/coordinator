"""Tests for terminal_snapshot.py and watch_cache.py (shared PR cache, StateSaver, pruning, backoff)."""
from __future__ import annotations

import fcntl
import os
import time
import unittest
from unittest import mock

from tests.helpers import Sandbox, add_script_paths

add_script_paths()
import fleet  # noqa: E402
import terminal_snapshot  # noqa: E402
import watch_cache  # noqa: E402


class TestWatchCache(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()

    def tearDown(self):
        self.sb.cleanup()

    def test_terminal_snapshot_is_shared_while_fresh_and_read_again_after_a_change_or_a_held_lock(self):
        listed = [
            {"address": "t1", "agent": "claude-code", "status": "done", "turn": 5},
            {"address": "t2", "agent": None, "status": None},
            {"address": "t3", "agent": "claude-code", "status": "working", "turn": 2},
        ]
        gets: list[str] = []

        def fake_get(addr):
            gets.append(addr)
            argv = ["zsh"] if addr == "t2" else ["claude"]
            return {"address": addr, "labels": {"fleet.domain": "demo"}, "status": {"state": "done"},
                    "foreground": {"pid": 1, "argv": argv}}

        def addresses(agents):
            return [a["address"] for a in agents]

        with mock.patch.object(fleet, "STATE_DIR", self.sb.state_dir), \
                mock.patch.object(fleet, "listed_terminals", side_effect=lambda: listed), \
                mock.patch.object(fleet, "terminal_or_none", side_effect=fake_get):
            changed_at = time.time() - 1
            self.assertEqual(addresses(fleet.load_agents(fresh_after=changed_at)), ["t1", "t3"])
            self.assertEqual(addresses(fleet.load_agents(fresh_after=changed_at)), ["t1", "t3"])
            self.assertEqual(gets, ["t1", "t2", "t3"])

            gets.clear()
            with mock.patch.object(terminal_snapshot, "FRESH_SECONDS", 0.0):
                self.assertEqual(addresses(fleet.load_agents(fresh_after=changed_at)), ["t1", "t3"])
                self.assertEqual(gets, ["t3"])
                listed[0] = dict(listed[0], turn=6)
                fleet.load_agents(fresh_after=changed_at)
                self.assertEqual(gets, ["t3", "t1", "t3"])

            gets.clear()
            fleet.load_agents(fresh_after=time.time())
            self.assertEqual(gets, ["t1", "t2", "t3"])

            gets.clear()
            with open(f"{terminal_snapshot.snapshot_path(self.sb.state_dir)}.lock", "a") as held, \
                    mock.patch.object(terminal_snapshot, "LOCK_WAIT_SECONDS", 0.1):
                fcntl.flock(held, fcntl.LOCK_EX)
                past_lock = time.time()
                self.assertEqual(addresses(fleet.load_agents(fresh_after=past_lock)), ["t1", "t3"])
                self.assertEqual(gets, ["t1", "t2", "t3"])
                fleet.load_agents(fresh_after=past_lock)
                self.assertEqual(gets, ["t1", "t2", "t3"])

    def test_shared_pr_cache_reuses_within_ttl_and_refreshes_after(self):
        calls = 0

        def fake_open(slug):
            nonlocal calls
            calls += 1
            return [10, 20] if calls == 1 else [10, 21]

        with mock.patch.object(fleet, "STATE_DIR", self.sb.state_dir), \
                mock.patch.object(fleet, "open_pull_request_numbers", side_effect=fake_open):
            self.assertEqual(watch_cache.cached_open_pr_numbers("org/repo", ttl=60.0, now=1000.0), [10, 20])
            self.assertEqual(watch_cache.cached_open_pr_numbers("org/repo", ttl=60.0, now=1030.0), [10, 20])
            self.assertEqual(calls, 1)
            self.assertEqual(watch_cache.cached_open_pr_numbers("org/repo", ttl=60.0, now=1061.0), [10, 21])
            self.assertEqual(calls, 2)

    def test_state_saver_skips_clock_only_writes_until_heartbeat_or_change(self):
        state_path = str(self.sb.state_dir / "watch.json")
        saver = watch_cache.StateSaver(state_path, heartbeat_seconds=60.0)
        base = {"source": "hc", "agents": {}, "prs": {}, "pending": [], "clock": [100.0, 50.0, 0]}

        self.assertTrue(saver.save(base, now=100.0))
        self.assertFalse(saver.save({**base, "clock": [105.0, 55.0, 0]}, now=105.0))
        self.assertTrue(saver.save({**base, "pending": ["gone a"], "clock": [110.0, 60.0, 0]}, now=110.0))
        self.assertFalse(saver.save({**base, "pending": ["gone a"], "clock": [120.0, 70.0, 0]}, now=120.0))
        # Heartbeat elapsed -> saves even when only clock moved
        self.assertTrue(saver.save({**base, "pending": ["gone a"], "clock": [175.0, 125.0, 0]}, now=175.0))
        # Force always writes
        self.assertTrue(saver.save({**base, "pending": ["gone a"], "clock": [176.0, 126.0, 0]}, force=True, now=176.0))
        self.assertTrue(os.path.exists(state_path))

    def test_prune_state_drops_stale_unwatched_agents_and_closed_prs(self):
        agents_seen = {
            "active": {"present": True},
            "still-live-unwatched": {"present": True},
            "old-gone": {"present": False},
            "old-stale-true": {"present": True},
        }
        prs_seen = {
            "org/repo#1": {"slug": "org/repo", "state": "OPEN"},
            "/tmp/repo#1": {"slug": "org/repo", "state": "OPEN"},  # alias of watched #1
            "org/repo#2": {"slug": "org/repo", "state": "MERGED"},
            "org/repo#3": {"slug": "org/repo", "state": "OPEN"},  # no longer in open_numbers
            "org/repo#4": {"slug": "org/repo", "state": "OPEN"},  # still open in open_numbers
            "org/repo#5": {"slug": "org/repo", "state": "CLOSED"},
            "org/repo#6": {"slug": "org/repo", "state": "MISSING"},
        }
        live = [{"address": "t1", "name": "active"}, {"address": "t2", "name": "still-live-unwatched"}]

        def prune(now):
            watch_cache.prune_state(
                agents_seen,
                prs_seen,
                watched_agents={"active"},
                watched_prs={"org/repo#1"},
                live_agents=live,
                open_numbers={"org/repo": [1, 4]},
                now=now,
            )

        prune(now=1000.0)
        self.assertEqual(set(agents_seen), {"active", "still-live-unwatched"})
        self.assertEqual(len(prs_seen), 7)
        prune(now=1000.0 + 23 * 3600)
        self.assertEqual(len(prs_seen), 7)
        prune(now=1000.0 + 24 * 3600)
        self.assertEqual(set(prs_seen), {"org/repo#1", "/tmp/repo#1", "org/repo#4"})

    def test_failing_since_carries_over_only_between_back_to_back_watchers(self):
        saved = {"clock": [5000.0, 10.0, 0.0], "github_failing_since": {"org/repo": 4000.0}}
        self.assertEqual(watch_cache.failures_carried_over(saved, started_at=5060.0), {"org/repo": 4000.0})
        self.assertEqual(watch_cache.failures_carried_over(saved, started_at=5000.0 + 3600), {})
        self.assertEqual(watch_cache.failures_carried_over({}, started_at=5060.0), {})

    def test_blind_line_counts_from_the_first_failure_and_clears_on_success(self):
        class Clock:
            def awake_seconds_since(self, wall_time):
                return 10_000.0 - wall_time

        failing = {"org/repo": 10_000.0 - 3599}
        self.assertIsNone(watch_cache.github_blind_line("org/repo", "dial tcp: i/o timeout", failing, Clock(), 900))
        failing = {"org/repo": 10_000.0 - 3600}
        line = watch_cache.github_blind_line("org/repo", "dial tcp: i/o timeout", failing, Clock(), 900)
        self.assertEqual(line, "blind repo · GitHub queries failed for 60 minutes · dial tcp: i/o timeout")
        self.assertEqual(failing, {})
        failing = {"org/repo": 10_000.0 - 900}
        self.assertIn("for 15 minutes", watch_cache.github_blind_line("org/repo", "HTTP 401", failing, Clock(), 900))
        self.assertIsNone(watch_cache.github_blind_line("org/repo", None, failing, Clock(), 900))
        self.assertEqual(failing, {})

    def test_network_error_classification_and_backoff(self):
        self.assertTrue(watch_cache.is_transient_network_error("error connecting to api.github.com"))
        self.assertTrue(watch_cache.is_transient_network_error("dial tcp: lookup api.github.com: no such host"))
        self.assertTrue(watch_cache.is_transient_network_error("HTTP 503 Service Unavailable"))
        self.assertFalse(watch_cache.is_transient_network_error("gh auth login required"))
        self.assertEqual(watch_cache.github_blind_limit("TLS handshake timeout"), watch_cache.BLIND_NET_SECONDS)
        self.assertEqual(watch_cache.github_blind_limit("HTTP 401 Unauthorized"), 900)
        self.assertEqual(watch_cache.pr_poll_delay(0, base=90, cap=300), 90)
        self.assertEqual(watch_cache.pr_poll_delay(1, base=90, cap=300), 90)
        self.assertEqual(watch_cache.pr_poll_delay(2, base=90, cap=300), 180)
        self.assertEqual(watch_cache.pr_poll_delay(3, base=90, cap=300), 300)
        self.assertEqual(watch_cache.pr_poll_delay(8, base=90, cap=300), 300)


if __name__ == "__main__":
    unittest.main()
