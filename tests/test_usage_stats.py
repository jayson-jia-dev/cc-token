"""Tests for local token usage scanning across Codex / Claude / agy profiles."""
import importlib.util
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

PLUGIN = Path(__file__).resolve().parents[1] / "cc-token.5m.py"


def load_plugin():
    spec = importlib.util.spec_from_file_location("quota_monitor_usage", PLUGIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


class UsageStatsTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_plugin()
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.home = Path(self.directory.name)
        self.mod.USAGE_CACHE_FILE = self.home / "usage-cache.json"
        self.mod.USAGE_SNAPSHOT_FILE = self.home / "usage-snapshot.json"
        self.now = time.time()
        self.day = time.strftime("%Y-%m-%d", time.localtime(self.now - 3600))

    def write(self, relative, lines):
        path = self.home / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(line) for line in lines) + "\n")
        return path

    def scan(self):
        with patch.object(Path, "home", return_value=self.home):
            self.mod.CFG = dict(self.mod.DEFAULTS)
            return self.mod.scan_usage()

    def codex_event(self, ordinal, input_tokens, output_tokens, ts):
        return {
            "timestamp": iso(ts),
            "ordinal": ordinal,
            "type": "event_msg",
            "payload": {
                "type": "token_count",
                "info": {
                    "last_token_usage": {
                        "input_tokens": input_tokens,
                        "cached_input_tokens": 5,
                        "output_tokens": output_tokens,
                        "reasoning_output_tokens": 1,
                    }
                },
            },
        }

    def test_scan_all_sources_dedups_copies_and_duplicate_claude_messages(self):
        base = self.now - 7200
        self.write(".codex/sessions/2026/12/10/rollout-a.jsonl", [
            {"type": "session_meta", "payload": {"id": "session-a"}},
            {"type": "turn_context", "payload": {"model": "gpt-test"}},
            self.codex_event(1, 100, 10, base),
            self.codex_event(2, 50, 5, base + 60),
        ])
        (self.home / ".codex-openai-account-2/sessions/2026/12/10").mkdir(parents=True)
        (self.home / ".codex-openai-account-2/sessions/2026/12/10/rollout-a.jsonl").write_text(
            (self.home / ".codex/sessions/2026/12/10/rollout-a.jsonl").read_text()
            + json.dumps(self.codex_event(3, 20, 2, base + 120)) + "\n"
        )
        (self.home / ".codex-sub2api").mkdir()
        (self.home / ".codex-sub2api/sessions").symlink_to(self.home / ".codex/sessions")

        claude_usage = {"input_tokens": 10, "cache_creation_input_tokens": 1,
                        "cache_read_input_tokens": 5, "output_tokens": 2,
                        "output_tokens_details": {"thinking_tokens": 1}}
        self.write(".claude/projects/project/session.jsonl", [
            {"type": "assistant", "timestamp": iso(base),
             "message": {"id": "m1", "usage": claude_usage}},
            {"type": "assistant", "timestamp": iso(base),
             "message": {"id": "m1", "usage": claude_usage}},
            {"type": "assistant", "timestamp": iso(base + 1),
             "message": {"id": "m2", "usage": claude_usage}},
        ])

        agy_home = self.home / ".config/ai-config/private/agy-profiles/agy-1"
        self.write(str(agy_home.relative_to(self.home)) +
                   "/.gemini/antigravity-cli/brain/s1/.system_generated/logs/transcript.jsonl", [
            {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE",
             "created_at": iso(base), "input_tokens": 10, "cache_read_tokens": 2, "output_tokens": 3},
            {"step_index": 2, "source": "MODEL", "type": "PLANNER_RESPONSE",
             "created_at": iso(base + 1), "input_tokens": 4, "cache_read_tokens": 0, "output_tokens": 1},
        ])

        payload = self.scan()
        by_name = {source["name"]: source for source in payload["sources"]}

        codex = by_name["Codex"]["days"][self.day]
        self.assertEqual(codex["requests"], 2)
        self.assertEqual(codex["input"], 150)
        self.assertEqual(codex["output"], 15)
        self.assertEqual(by_name["Codex-2"]["days"][self.day]["requests"], 1)
        self.assertEqual(by_name["Codex-sub2api"]["days"], {})

        claude = by_name["Claude Code"]["days"][self.day]
        self.assertEqual(claude["requests"], 2)
        self.assertEqual(claude["input"], 32)
        self.assertEqual(claude["output"], 4)
        self.assertEqual(claude["cached"], 10)

        agy = by_name["Antigravity · agy-1"]["days"][self.day]
        self.assertEqual(agy["requests"], 2)
        self.assertEqual(agy["input"], 16)
        self.assertEqual(agy["output"], 4)

        # A second scan must reuse the cache without changing results.
        again = self.scan()
        self.assertEqual(again["sources"], payload["sources"])

    def test_claude_split_by_model_family(self):
        base = self.now - 3600
        usage = {"input_tokens": 10, "cache_creation_input_tokens": 0,
                 "cache_read_input_tokens": 0, "output_tokens": 1}
        self.write(".claude/projects/project/session.jsonl", [
            {"type": "assistant", "timestamp": iso(base),
             "message": {"id": "a", "model": "deepseek-flash", "usage": usage}},
            {"type": "assistant", "timestamp": iso(base),
             "message": {"id": "b", "model": "k3.1-pro", "usage": usage}},
            {"type": "assistant", "timestamp": iso(base),
             "message": {"id": "c", "model": "claude-sonnet-5", "usage": usage}},
        ])
        payload = self.scan()
        by_name = {source["name"]: source for source in payload["sources"]}
        self.assertEqual(by_name["Claude-2 · DeepSeek"]["days"][self.day]["requests"], 1)
        self.assertEqual(by_name["Claude-1 · Kimi"]["days"][self.day]["requests"], 1)
        self.assertEqual(by_name["Claude Code"]["days"][self.day]["requests"], 1)

    def test_truncated_codex_file_can_restart_ordinals(self):
        base = self.now - 3600
        path = self.write(".codex/sessions/2026/12/10/rollout-a.jsonl", [
            {"type": "session_meta", "payload": {"id": "session-c"}},
            self.codex_event(5, 100, 10, base),
        ])
        first = self.scan()
        self.assertEqual(first["sources"][0]["days"][self.day]["requests"], 1)

        path.write_text("\n".join(json.dumps(item) for item in [
            {"type": "session_meta", "payload": {"id": "session-c"}},
            self.codex_event(1, 50, 5, base + 60),
        ]) + "\n")
        second = self.scan()
        self.assertEqual(second["sources"][0]["days"][self.day]["requests"], 1)
        self.assertEqual(second["sources"][0]["days"][self.day]["input"], 50)

    def test_rewritten_codex_file_resets_stale_ordinals_when_size_grows(self):
        base = self.now - 3600
        path = self.write(".codex/sessions/2026/12/10/rollout-a.jsonl", [
            {"type": "session_meta", "payload": {"id": "session-d"}},
            self.codex_event(5, 100, 10, base),
        ])
        first = self.scan()
        self.assertEqual(first["sources"][0]["days"][self.day]["requests"], 1)

        path.write_text("\n".join(json.dumps(item) for item in [
            {"type": "session_meta", "payload": {"id": "session-d"}},
            self.codex_event(1, 50, 5, base + 60),
            self.codex_event(2, 10, 1, base + 120),
        ]) + "\n")
        second = self.scan()
        self.assertEqual(second["sources"][0]["days"][self.day]["requests"], 2)
        self.assertEqual(second["sources"][0]["days"][self.day]["input"], 60)

    def test_cc_switch_rollups_backfill_only_days_before_local_logs(self):
        import sqlite3
        base = self.now - 3600
        self.write(".codex/sessions/2026/12/10/rollout-a.jsonl", [
            {"type": "session_meta", "payload": {"id": "session-g"}},
            self.codex_event(1, 100, 10, base),
        ])
        db_dir = self.home / ".cc-switch"
        db_dir.mkdir(parents=True)
        connection = sqlite3.connect(db_dir / "cc-switch.db")
        connection.execute(
            "CREATE TABLE usage_daily_rollups (date TEXT, provider_id TEXT, model TEXT, "
            "request_count INTEGER, input_tokens INTEGER, output_tokens INTEGER, "
            "cache_read_tokens INTEGER, cache_creation_tokens INTEGER)"
        )
        connection.execute("INSERT INTO usage_daily_rollups VALUES ('2026-01-01','_codex_session','gpt-test',10,1000,100,2000,0)")
        connection.execute("INSERT INTO usage_daily_rollups VALUES (?, '_codex_session', 'gpt-test', 5, 50, 5, 0, 0)", (self.day,))
        connection.commit()
        connection.close()

        payload = self.scan()
        codex = next(item for item in payload["sources"] if item["name"] == "Codex")
        self.assertIn("2026-01-01", codex["days"])
        self.assertEqual(codex["days"]["2026-01-01"]["total"], 3100)
        self.assertEqual(codex["days"][self.day]["requests"], 1)  # overlapping rollup is not added
        self.assertIn("本地日志未覆盖的历史由 cc-switch 归档补齐", payload["notes"])

    def test_cc_switch_rollups_fill_missing_days_after_local_start(self):
        import sqlite3
        base = self.now - 3600
        yesterday = time.strftime("%Y-%m-%d", time.localtime(self.now - 86400))
        self.write(".codex/sessions/2026/12/10/rollout-a.jsonl", [
            {"type": "session_meta", "payload": {"id": "session-h"}},
            self.codex_event(1, 100, 10, base),
        ])
        db_dir = self.home / ".cc-switch"
        db_dir.mkdir(parents=True)
        connection = sqlite3.connect(db_dir / "cc-switch.db")
        connection.execute(
            "CREATE TABLE usage_daily_rollups (date TEXT, provider_id TEXT, model TEXT, "
            "request_count INTEGER, input_tokens INTEGER, output_tokens INTEGER, "
            "cache_read_tokens INTEGER, cache_creation_tokens INTEGER)"
        )
        connection.execute("INSERT INTO usage_daily_rollups VALUES (?, '_codex_session','gpt-test',7,700,70,0,0)", (yesterday,))
        connection.commit()
        connection.close()

        payload = self.scan()
        codex = next(item for item in payload["sources"] if item["name"] == "Codex")
        self.assertEqual(codex["days"][yesterday]["requests"], 7)
        self.assertEqual(codex["days"][self.day]["requests"], 1)

    def test_today_hourly_buckets_are_reported(self):
        base = self.now - 600
        hour = time.localtime(base).tm_hour
        self.write(".codex/sessions/2026/12/10/rollout-a.jsonl", [
            {"type": "session_meta", "payload": {"id": "session-i"}},
            self.codex_event(1, 100, 10, base),
        ])
        payload = self.scan()
        source = next(item for item in payload["sources"] if item["name"] == "Codex")
        self.assertEqual(len(source["hours"]), 24)
        self.assertEqual(source["hours"][hour], 110)

    def test_future_dated_events_are_not_counted(self):
        future = self.now + 86400
        future_day = time.strftime("%Y-%m-%d", time.localtime(future))
        self.write(".codex/sessions/2026/12/10/rollout-a.jsonl", [
            {"type": "session_meta", "payload": {"id": "session-f"}},
            self.codex_event(1, 100, 10, future),
        ])
        payload = self.scan()
        source = next(item for item in payload["sources"] if item["name"] == "Codex")
        self.assertNotIn(future_day, source["days"])

    def test_rewritten_claude_file_resets_stale_counts(self):
        base = self.now - 3600
        usage = {"input_tokens": 10, "cache_creation_input_tokens": 0,
                 "cache_read_input_tokens": 0, "output_tokens": 1}
        path = self.write(".claude/projects/project/session.jsonl", [
            {"type": "assistant", "timestamp": iso(base),
             "message": {"id": "a", "model": "deepseek-flash", "usage": usage}},
            {"type": "assistant", "timestamp": iso(base),
             "message": {"id": "b", "model": "deepseek-flash", "usage": usage}},
        ])
        first = self.scan()
        by_name = {source["name"]: source for source in first["sources"]}
        self.assertEqual(by_name["Claude-2 · DeepSeek"]["days"][self.day]["requests"], 2)

        path.write_text(json.dumps({
            "type": "assistant", "timestamp": iso(base),
            "message": {"id": "c", "model": "deepseek-flash", "usage": usage},
        }) + "\n")
        second = self.scan()
        by_name = {source["name"]: source for source in second["sources"]}
        self.assertEqual(by_name["Claude-2 · DeepSeek"]["days"][self.day]["requests"], 1)

    def test_incremental_scan_only_adds_new_events(self):
        base = self.now - 7200
        path = self.write(".codex/sessions/2026/12/10/rollout-a.jsonl", [
            {"type": "session_meta", "payload": {"id": "session-b"}},
            self.codex_event(1, 100, 10, base),
        ])
        first = self.scan()
        self.assertEqual(first["sources"][0]["days"][self.day]["requests"], 1)

        with path.open("a") as handle:
            handle.write(json.dumps(self.codex_event(2, 50, 5, base + 60)) + "\n")
        second = self.scan()
        self.assertEqual(second["sources"][0]["days"][self.day]["requests"], 2)
        self.assertEqual(second["sources"][0]["days"][self.day]["input"], 150)


if __name__ == "__main__":
    unittest.main()
