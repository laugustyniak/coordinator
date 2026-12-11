"""claude_transcripts.py finds sessions and transcripts under CLAUDE_CONFIG_DIR as well as ~/.claude."""
from __future__ import annotations

import json
import unittest

from tests.helpers import Sandbox


class TestClaudeConfigDir(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()
        self.home = self.sb.root / "home"
        self.other = self.sb.root / "other-account"
        (self.home / ".claude" / "projects" / "demo").mkdir(parents=True)
        (self.other / "projects" / "demo").mkdir(parents=True)
        (self.other / "sessions").mkdir(parents=True)
        (self.other / "projects" / "demo" / "sess-other.jsonl").write_text(
            '{"type":"assistant","timestamp":"2026-11-23T00:00:00Z","message":{"usage":{"input_tokens":1}}}\n'
        )
        (self.other / "sessions" / "1.json").write_text(json.dumps({"sessionId": "sess-other", "version": "9.9.9"}))
        (self.home / ".claude" / "projects" / "demo" / "sess-home.jsonl").write_text("{}\n")

    def tearDown(self):
        self.sb.cleanup()

    def lookup(self, env: dict) -> list[str]:
        res = self.sb.run_python(
            "import claude_transcripts as c\n"
            "print(c.claude_transcript('sess-other'))\n"
            "print(c.claude_transcript('sess-home'))\n"
            "print(c.claude_code_version('sess-other'))",
            env_extra={"HOME": str(self.home), **env},
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        return res.stdout.splitlines()

    def test_finds_both_accounts_when_claude_config_dir_is_set(self):
        other, home, version = self.lookup({"CLAUDE_CONFIG_DIR": str(self.other)})
        self.assertEqual(other, str(self.other / "projects" / "demo" / "sess-other.jsonl"))
        self.assertEqual(home, str(self.home / ".claude" / "projects" / "demo" / "sess-home.jsonl"))
        self.assertEqual(version, "9.9.9")

    def test_reads_only_home_claude_without_claude_config_dir(self):
        other, home, version = self.lookup({"CLAUDE_CONFIG_DIR": ""})
        self.assertEqual(other, "None")
        self.assertTrue(home.endswith("sess-home.jsonl"))
        self.assertEqual(version, "?")


if __name__ == "__main__":
    unittest.main()
