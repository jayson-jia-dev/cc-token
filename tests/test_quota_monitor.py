"""Behavioral checks for account attribution, quota meaning, and private transport."""
import contextlib
import base64
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

PLUGIN = Path(__file__).resolve().parents[1] / "cc-token.5m.py"


def load_plugin():
    spec = importlib.util.spec_from_file_location("quota_monitor", PLUGIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class QuotaContracts(unittest.TestCase):
    def setUp(self):
        self.mod = load_plugin()
        active = patch.object(self.mod, "polling_active", return_value=True)
        active.start()
        self.addCleanup(active.stop)

    def test_model_groups_render_compactly_with_five_hour_and_weekly_percentages(self):
        names = ["Gemini Models · Weekly Limit Remaining",
                 "Claude and GPT models · Five Hour Limit Remaining",
                 "Gemini 4 Argon · Gemini 4 Argon Weekly Limit",
                 "Gemini Models · Five Hour Limit Remaining",
                 "Claude and GPT models · Weekly Limit Remaining"]
        windows = [{"name": name, "remaining": 90 + index, "reset": 2000 + index * 60}
                   for index, name in enumerate(names)]
        original = json.dumps(windows)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.mod.render([{"kind": "gemini", "title": "Gemini", "windows": windows,
                              "error": "network_error", "stale": True, "fetched_at": 999}], now=1000)
        lines = output.getvalue().splitlines()
        compact = [line for line in lines if "5h " in line and "周 " in line]
        self.assertEqual(len(compact), 1)
        for index in range(len(names)):
            self.assertIn(str(90 + index) + "%", compact[0])
        self.assertFalse(any(" 剩余 |" in line for line in lines))
        self.assertEqual(json.dumps(windows), original)

    def test_unclassified_windows_and_expired_model_quota_remain_visible(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.mod.render([{"kind": "gemini", "title": "Gemini", "windows": [
                {"name": "Gemini Models · Weekly Limit Remaining", "remaining": 80, "reset": 999},
                {"name": "Gemini · New Experimental Window", "remaining": 50, "reset": 2000}]}], now=1000)
        menu = output.getvalue()
        self.assertIn("周 80%", menu)
        self.assertIn("Gemini · New Experimental Window 50%", menu)

    def test_menu_hierarchy_keeps_accounts_expanded_with_distinct_types(self):
        rows = [{"kind": "balance", "title": "Codex API", "remaining": 42, "unit": "USD"},
                {"kind": "codex", "title": "Codex 订阅", "account": "ab•••@example.test",
                 "account_group": "same", "workspace": "个人空间", "windows": [{"name": "每周", "remaining": 70, "reset": 2000}]},
                {"kind": "gemini", "title": "Gemini · Antigravity", "windows": [
                    {"name": "Gemini Models · Five Hour Limit Remaining", "remaining": 100, "reset": 2000}]},
                {"kind": "codex", "title": "Codex 订阅", "account": "ab•••@example.test",
                 "account_group": "same", "workspace": "reolink", "error": "token_expired"},
                {"kind": "kimi", "title": "Kimi Code 订阅", "windows": []}]
        for appearance in ("Light", "Dark"):
            output = io.StringIO()
            with patch.dict(os.environ, {"OS_APPEARANCE": appearance}), contextlib.redirect_stdout(output):
                self.mod.render(rows, now=1000)
            menu = output.getvalue()
            self.assertEqual(menu.count("全部额度"), 1)
            self.assertIn("全部额度 | size=14 font=HelveticaNeue-Bold sfimage=", menu)
            self.assertLess(menu.index("全部额度"), menu.index("Kimi Code 订阅"))
            self.assertIn("Codex 订阅 · ab•••@example.test | size=12 font=HelveticaNeue-Bold", menu)
            self.assertIn("\u3000个人空间 | size=11", menu)
            self.assertIn("\u3000\u3000每周\u300070%", menu)
            self.assertIn("\u3000\u3000登录已过期", menu)
            self.assertIn("Gemini · Antigravity | size=12 font=HelveticaNeue-Bold", menu)
            self.assertIn("\u30005h 100%", menu)
            self.assertNotIn("\n--", menu.replace("\n---", ""))

    def test_render_only_collect_skips_all_network(self):
        with tempfile.TemporaryDirectory() as td:
            self.mod.CACHE_FILE = Path(td) / 'cache.json'
            item = self.mod.source('balance', 'X', 'fixture', 'https://quota.example.test/v1')
            with patch.object(self.mod, 'discover_sources', return_value=[item]), \
                    patch.object(self.mod, 'fetch_source') as fetch:
                rows = self.mod.collect(manual=True, render_only=True)
            fetch.assert_not_called()
            self.assertEqual(len(rows), 1)

    def test_menu_action_click_renders_fast_and_spawns_background_refresh(self):
        with patch.dict(os.environ, {'SWIFTBAR_PLUGIN_REFRESH_REASON': 'MenuAction'}), \
                patch.object(self.mod, 'spawn_background_refresh') as spawn, \
                patch.object(self.mod, 'collect', return_value=[]) as collect, \
                patch.object(self.mod.sys, 'argv', ['cc-token.5m.py']), \
                contextlib.redirect_stdout(io.StringIO()):
            self.mod.main()
        spawn.assert_called_once()
        self.assertEqual(collect.call_args.kwargs, {'manual': False, 'render_only': True, 'refreshing': spawn.return_value})
        self.assertTrue(collect.call_args.kwargs['refreshing'])

    def test_url_scheme_refresh_never_spawns_another_background_fetch(self):
        with patch.dict(os.environ, {'SWIFTBAR_PLUGIN_REFRESH_REASON': 'RefreshAllURLScheme'}), \
                patch.object(self.mod, 'spawn_background_refresh') as spawn, \
                patch.object(self.mod, 'collect', return_value=[]) as collect, \
                patch.object(self.mod.sys, 'argv', ['cc-token.5m.py']), \
                contextlib.redirect_stdout(io.StringIO()):
            self.mod.main()
        spawn.assert_not_called()
        collect.assert_called_once_with(manual=False, render_only=True, refreshing=False)

    def test_background_refresh_coalesces_rapid_clicks_and_running_fetch(self):
        with tempfile.TemporaryDirectory() as td:
            self.mod.CACHE_FILE = Path(td) / 'cache.json'
            with patch.object(self.mod.subprocess, 'Popen') as popen:
                self.assertTrue(self.mod.spawn_background_refresh())
                self.assertFalse(self.mod.spawn_background_refresh())
            self.assertEqual(popen.call_count, 1)
        with tempfile.TemporaryDirectory() as td:
            self.mod.CACHE_FILE = Path(td) / 'cache.json'
            lock = Path(td) / 'refresh.lock'
            with lock.open('a') as handle:
                self.mod.fcntl.flock(handle.fileno(), self.mod.fcntl.LOCK_EX)
                with patch.object(self.mod.subprocess, 'Popen') as popen:
                    self.assertFalse(self.mod.spawn_background_refresh())
                popen.assert_not_called()

    def test_period_labels_shorten_known_provider_text_and_preserve_unknowns(self):
        cases = {"Gemini Models · Weekly Limit Remaining": "每周 · Gemini",
                 "Claude and GPT models · Five Hour Limit Remaining": "5 小时 · Claude / GPT",
                 "Gemini 4 Argon · Gemini 4 Argon Weekly Limit": "每周 · Gemini 4 Argon",
                 "Gemini · New Experimental Window": "Gemini · New Experimental Window",
                 "Gemini · Other Model Weekly Limit": "Gemini · Other Model Weekly Limit",
                 "代码评审 · 每周": "代码评审 · 每周", "月度总额": "月度总额"}
        for name, expected in cases.items():
            self.assertEqual(self.mod.quota_label(name), expected)

    def test_real_codex_weekly_only_does_not_invent_five_hour_window(self):
        result = self.mod.parse_codex({"plan_type": "prolite", "account_id": "A",
            "rate_limit": {"primary_window": {"used_percent": 39, "limit_window_seconds": 604800,
                                              "reset_at": 1793599737}, "secondary_window": None}}, "A")
        self.assertEqual([(w["name"], w["remaining"]) for w in result["windows"]], [("每周", 61)])

    def test_codex_rejects_other_workspace_even_if_payload_is_valid(self):
        with self.assertRaisesRegex(self.mod.QuotaError, "account_mismatch"):
            self.mod.parse_codex({"account_id": "B", "credits": {"balance": "100"}}, "A")

    def test_codex_review_quota_is_separate_from_general_quota(self):
        result = self.mod.parse_codex({"code_review_rate_limit": {
            "primary_window": {"used_percent": 25, "limit_window_seconds": 604800}}})
        self.assertEqual(result["windows"][0]["name"], "代码评审 · 每周")
        self.assertEqual(result["windows"][0]["remaining"], 75)

    def test_missing_quota_is_unavailable_not_zero_or_full(self):
        for parser in [self.mod.parse_codex, self.mod.parse_kimi, self.mod.parse_gemini]:
            with self.subTest(parser=parser.__name__), self.assertRaisesRegex(self.mod.QuotaError, "no_quota"):
                parser({})

    def test_nonfinite_boolean_and_out_of_range_values_do_not_create_windows(self):
        for value in [None, True, "nan", "Infinity", -1, 101]:
            self.assertIsNone(self.mod.window("weekly", value), value)
        self.assertIsNone(self.mod.timestamp(1e100))

    def test_kimi_month_total_is_not_double_counted_as_code_pool(self):
        result = self.mod.parse_kimi({"usages": {
            "limit_5h": {"used_ratio": .0058, "reset_time": "2026-10-27T12:42:51Z"},
            "limit_month_total": {"used_ratio": .0005, "reset_time": "2026-11-27T07:42:52Z"},
            "limit_month_code": {"used_ratio": .0005, "reset_time": "2026-11-27T07:42:52Z"}},
            "limits": [{"window": {"duration": 300, "timeUnit": "TIME_UNIT_MINUTE"},
                        "detail": {"limit": "100", "remaining": "99", "resetTime": "2026-10-27T12:42:52.104193Z"}}]})
        self.assertEqual(len(result["windows"]), 2)
        self.assertEqual(result["windows"][0]["remaining"], 99)
        self.assertEqual(result["windows"][1]["name"], "月度总额")
        self.assertAlmostEqual(result["windows"][1]["remaining"], 99.95)

    def test_kimi_counts_for_other_reset_cannot_replace_ratio(self):
        result = self.mod.parse_kimi({"usages": {"limit_5h": {"used_ratio": .25, "reset_time": "2026-11-01T00:00:00Z"}},
            "limits": [{"window": {"duration": 300, "timeUnit": "TIME_UNIT_MINUTE"},
                        "detail": {"limit": "100", "remaining": "50", "resetTime": "2026-11-02T00:00:00Z"}}]})
        self.assertEqual([w["remaining"] for w in result["windows"]], [75])

    def test_kimi_legacy_zero_remaining_is_valid(self):
        result = self.mod.parse_kimi({"usage": {"limit": "200", "remaining": "0"}})
        self.assertEqual(result["windows"][0]["remaining"], 0)

    def test_kimi_weekly_alias_does_not_duplicate_the_same_period(self):
        result = self.mod.parse_kimi({"usages": {
            "limit_7d": {"used_ratio": .2}, "limit_week": {"used_ratio": .2}}})
        self.assertEqual(len(result["windows"]), 1)

    def test_antigravity_reads_measured_groups_and_keeps_only_gemini(self):
        result = self.mod.parse_gemini({"summary": {"groups": [
            {"displayName": "Gemini Models", "buckets": [
                {"bucketId": "weekly", "displayName": "Weekly", "remainingFraction": .3},
                {"bucketId": "5h", "displayName": "5 hours", "remaining": {"case": "remainingFraction", "value": .8}},
                {"bucketId": "disabled", "disabled": True, "remainingFraction": 1}]},
            {"displayName": "Claude and GPT models", "buckets": [
                {"displayName": "Weekly Limit Remaining", "remainingFraction": .1},
                {"displayName": "Five Hour Limit Remaining", "remaining_fraction": .4}]}]}})
        self.assertEqual([w["remaining"] for w in result["windows"]], [30, 80])
        self.assertTrue(all("Gemini" in w["name"] for w in result["windows"]))

    def test_antigravity_profile_sources_get_distinct_cache_ids(self):
        first = self.mod.source('gemini', 'Gemini · Antigravity', cli='/usr/bin/agy',
                                url='antigravity:default', account='ab•••@example.test')
        second = self.mod.source('gemini', 'Gemini · Antigravity', cli='/usr/bin/agy',
                                 url='antigravity:/tmp/home-2', account='cd•••@example.test')
        self.assertNotEqual(first['cache_id'], second['cache_id'])

    def test_antigravity_model_availability_is_not_a_measured_quota(self):
        with self.assertRaisesRegex(self.mod.QuotaError, "no_quota"):
            self.mod.parse_gemini({"models": {"gemini": {"quotaInfo": {"remainingFraction": 1}}}})


class CredentialsAndTransport(unittest.TestCase):
    def setUp(self):
        self.mod = load_plugin()

    def test_auth_and_post_body_use_stdin_only_on_both_proxy_paths(self):
        calls = []
        def run(command, **kwargs):
            calls.append((command, kwargs))
            return subprocess.CompletedProcess(command, 0, '{}\n000' if len(calls) == 1 else '{"ok":true}\n200')
        with patch.object(self.mod.subprocess, "run", side_effect=run), patch.object(self.mod, "_detect_macos_proxy", return_value="http://127.0.0.1:8080"):
            self.assertEqual(self.mod.http_json("https://api.example.test/quota", "secret-value", {"project": "project-private"}), {"ok": True})
        self.assertEqual(len(calls), 2)
        for command, kwargs in calls:
            self.assertNotIn("secret-value", " ".join(command))
            self.assertNotIn("project-private", " ".join(command))
            self.assertIn("secret-value", kwargs["input"])
            self.assertEqual(command[:2], ["curl", "-q"])
            self.assertNotIn("-L", command)

    def test_insecure_urls_rejected_before_any_process_launch(self):
        for url in ["http://api.example.test", "https://user:password@api.example.test"]:
            with patch.object(self.mod.subprocess, "run") as run, self.assertRaises(self.mod.QuotaError):
                self.mod.http_json(url, "secret")
            run.assert_not_called()

    def test_auth_redirect_and_rate_limit_errors_are_not_retried(self):
        for status, hint in [(401, "auth_error"), (403, "access_denied"), (302, "redirect_refused"), (429, "rate_limited")]:
            with patch.object(self.mod.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, '{}\n' + str(status))) as run:
                with self.assertRaisesRegex(self.mod.QuotaError, hint):
                    self.mod.http_json("https://api.example.test", "secret")
            self.assertEqual(run.call_count, 1)

    def test_codex_same_workspace_deduplicates_but_other_workspaces_stay_separate(self):
        with tempfile.TemporaryDirectory() as home, patch.object(self.mod.Path, "home", return_value=Path(home)), patch.dict(os.environ, {}, clear=True):
            def save(relative, data):
                path = Path(home) / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(data))
            auth = lambda account, token: {"tokens": {"account_id": account, "access_token": token}}
            save(".codex/auth.json", auth("workspace1", "t1"))
            save(".codex-openai-account-1/auth.json", auth("workspace1", "t1"))
            save(".codex-openai-account-2/auth.json", auth("workspace2", "t2"))
            save(".codex-runway/accounts/index.json", {"accounts": [{"id": "../../../untrusted"}]})
            self.mod.CFG = dict(self.mod.DEFAULTS)
            rows = self.mod.codex_sources()
            self.assertEqual(len(rows), 2)
            self.assertEqual({r["account_id"]: r["title"] for r in rows}, {
                "workspace1": "Codex 订阅", "workspace2": "Codex-2 订阅"})

    def test_second_subscription_alias_survives_newer_duplicate_credentials(self):
        with tempfile.TemporaryDirectory() as home, patch.object(self.mod.Path, "home", return_value=Path(home)), patch.dict(os.environ, {}, clear=True):
            def token(expiry):
                payload = base64.urlsafe_b64encode(json.dumps({"exp": expiry}).encode()).decode().rstrip("=")
                return "header." + payload + ".signature"
            snapshots = {}
            for relative, expiry in [(".codex/auth.json", 2000), (".codex-openai-account-2/auth.json", 1000)]:
                path = Path(home) / relative
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps({"tokens": {"account_id": "workspace", "access_token": token(expiry)}}))
                snapshots[path] = path.read_bytes()
            self.mod.CFG = dict(self.mod.DEFAULTS)
            rows = self.mod.codex_sources()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["title"], "Codex-2 订阅")
            self.assertEqual(rows[0]["key"], token(2000))
            for path, original in snapshots.items():
                self.assertEqual(path.read_bytes(), original)

    def test_same_login_workspaces_render_together_including_expired_workspace(self):
        with tempfile.TemporaryDirectory() as home, patch.object(self.mod.Path, "home", return_value=Path(home)), patch.dict(os.environ, {}, clear=True):
            def save(relative, value):
                path = Path(home) / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(value))
                return path

            def auth(email, workspace, plan):
                payload = base64.urlsafe_b64encode(json.dumps({"email": email,
                    "https://api.openai.com/auth": {"chatgpt_plan_type": plan}}).encode()).decode().rstrip("=")
                return {"tokens": {"account_id": workspace, "access_token": "header." + payload + ".signature"}}

            paths = [save(".codex/auth.json", auth("same@example.test", "personal", "pro")),
                     save(".codex-openai-account-2/auth.json", auth("samantha@example.test", "other", "plus")),
                     save(".codex-runway/accounts/company/auth.json", auth("same@example.test", "company", "team"))]
            save(".codex-runway/accounts/index.json", {"accounts": [{"id": "company", "workspaceName": "reolink 的工作空间"}]})
            original = [path.read_bytes() for path in paths]
            self.mod.CFG = dict(self.mod.DEFAULTS)
            sources = self.mod.codex_sources()
            self.assertEqual(sources[0]["account"], sources[1]["account"])
            self.assertNotEqual(sources[0]["account_group"], sources[1]["account_group"])
            self.assertEqual(sources[0]["account_group"], sources[2]["account_group"])
            def fetch(item):
                if item["account_id"] == "company":
                    raise self.mod.QuotaError("token_expired")
                return {"plan": "pro", "windows": [{"name": "每周", "remaining": 72, "reset": 2000}]}
            with patch.object(self.mod, "discover_sources", return_value=sources), patch.object(self.mod, "fetch_source", side_effect=fetch), patch.object(self.mod, "CACHE_FILE", Path(home) / "cache.json"):
                rows = self.mod.collect()
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.mod.render(rows, now=1000)
            menu = output.getvalue()
            personal = menu.index("个人空间 · Pro")
            company = menu.index("reolink 的工作空间")
            other = menu.index("Codex-2 订阅")
            self.assertLess(personal, company)
            self.assertLess(company, other)
            self.assertNotIn("---", menu[personal:company])
            self.assertEqual(menu.count("Codex 订阅 · sa•••@example.test"), 1)
            self.assertIn("登录已过期 · 请在原 Agent 重新登录", menu[company:other])
            self.assertEqual(rows[2]["error"], "token_expired")
            self.assertNotIn("same@example.test", json.dumps(rows))
            self.assertEqual([path.read_bytes() for path in paths], original)

    def test_unknown_account_identity_does_not_group_by_masked_email(self):
        rows = [{"kind": "codex", "title": "Codex 订阅", "account": "sa•••@example.test", "windows": []},
                {"kind": "codex", "title": "Codex-2 订阅", "account": "sa•••@example.test", "windows": []}]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.mod.render(rows)
        self.assertIn("Codex 订阅 · sa•••@example.test", output.getvalue())
        self.assertIn("Codex-2 订阅 · sa•••@example.test", output.getvalue())

    def test_registry_workspace_name_survives_newer_unnamed_duplicate(self):
        for named_first in (True, False):
            with self.subTest(named_first=named_first), tempfile.TemporaryDirectory() as home, patch.object(self.mod.Path, "home", return_value=Path(home)), patch.dict(os.environ, {}, clear=True):
                registry = Path(home) / ".codex-runway/accounts"
                entries = []
                for name, expiry in [("named", 1000), ("unnamed", 2000)]:
                    payload = base64.urlsafe_b64encode(json.dumps({"exp": expiry}).encode()).decode().rstrip("=")
                    path = registry / name / "auth.json"
                    path.parent.mkdir(parents=True)
                    path.write_text(json.dumps({"tokens": {"account_id": "company", "access_token": "h." + payload + ".s"}}))
                    entries.append(dict(id=name, **({"workspaceName": "reolink 的工作空间"} if name == "named" else {})))
                (registry / "index.json").write_text(json.dumps({"accounts": entries if named_first else entries[::-1]}))
                self.mod.CFG = dict(self.mod.DEFAULTS)
                rows = self.mod.codex_sources()
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["workspace"], "reolink 的工作空间")
                self.assertEqual(rows[0]["expiry"], 2000)

    def test_unrelated_directory_with_same_basename_keeps_its_own_title(self):
        with tempfile.TemporaryDirectory() as home, patch.object(self.mod.Path, "home", return_value=Path(home)), patch.dict(os.environ, {}, clear=True):
            other = Path(home) / "elsewhere/.codex-openai-account-2"
            other.mkdir(parents=True)
            (other / "auth.json").write_text(json.dumps({"tokens": {
                "account_id": "other-workspace", "access_token": "other-token"}}))
            self.mod.CFG = dict(self.mod.DEFAULTS, codex_homes=[str(other)])
            rows = self.mod.codex_sources()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["title"], "Codex 订阅")

    def test_expired_token_makes_no_request_and_does_not_refresh_shared_credentials(self):
        item = self.mod.source("gemini", "Gemini", "expired", expiry=time.time() - 1)
        with patch.object(self.mod, "http_json") as http, self.assertRaisesRegex(self.mod.QuotaError, "token_expired"):
            self.mod.fetch_source(item)
        http.assert_not_called()

    def test_gemini_cli_credentials_are_not_discovered(self):
        with tempfile.TemporaryDirectory() as home, patch.object(self.mod.Path, "home", return_value=Path(home)), \
                patch.dict(os.environ, {"HOME": home}, clear=True):
            (Path(home) / ".gemini").mkdir()
            credentials = Path(home) / ".gemini/oauth_creds.json"
            credentials.write_text(json.dumps({
                "access_token": "legacy", "expiry_date": 9999999999000}))
            self.mod.CFG = dict(self.mod.DEFAULTS, gemini={"credentials_file": str(credentials)})
            with patch.object(self.mod.shutil, "which", return_value=None), \
                    patch.object(self.mod, "codex_sources", return_value=[]):
                items = [i for i in self.mod.discover_sources() if i["kind"] == "gemini"]
        self.assertEqual([i["title"] for i in items], ["Gemini · Antigravity"])
        self.assertEqual(items[0].get("error"), "not_logged_in")

    def test_gemini_requires_project_and_never_onboards_user(self):
        item = self.mod.source("gemini", "Gemini", "token", "https://cloudcode-pa.googleapis.com/v1internal:")
        with patch.object(self.mod, "http_json", return_value={}) as http, self.assertRaisesRegex(self.mod.QuotaError, "no_project"):
            self.mod.fetch_source(item)
        self.assertEqual(http.call_count, 1)

    def test_antigravity_request_uses_antigravity_metadata_and_summary_endpoint(self):
        item = self.mod.source("gemini", "Gemini · Antigravity", "token", "https://cloudcode-pa.googleapis.com/v1internal:")
        calls = []

        def http(url, key, body=None, headers=None):
            calls.append((url, body))
            if url.endswith("loadCodeAssist"):
                return {"currentTier": {"name": "Pro"}, "cloudaicompanionProject": "project-1"}
            return {"groups": [{"displayName": "Gemini", "buckets": [
                {"displayName": "Weekly", "remainingFraction": .5}]}]}

        with patch.object(self.mod, "http_json", side_effect=http):
            result = self.mod.fetch_source(item)
        self.assertEqual(calls[0][1]["metadata"]["ideType"], "ANTIGRAVITY")
        self.assertEqual(calls[1][0], "https://daily-cloudcode-pa.googleapis.com/v1internal:retrieveUserQuotaSummary")
        self.assertEqual(result["windows"][0]["remaining"], 50)

    def test_bad_key_file_encoding_does_not_hide_other_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad-key.txt"
            path.write_bytes(b"\xff\xfe\x80")
            self.mod.CFG = dict(self.mod.DEFAULTS, balance_endpoints=[
                {"url": "https://one.example.test", "label": "Codex", "api_key_file": str(path)},
                {"url": "https://two.example.test", "label": "DeepSeek", "api_key": "valid"}])
            with patch.object(self.mod, "codex_sources", return_value=[]):
                items = self.mod.discover_sources()
            self.assertEqual(next(i for i in items if i["title"] == "Codex API")["key"], "")
            self.assertEqual(next(i for i in items if i["title"] == "DeepSeek API")["key"], "valid")


class CacheAndMenu(unittest.TestCase):
    def setUp(self):
        self.mod = load_plugin()

    def test_stale_windows_cannot_cross_reset_or_account(self):
        now = time.time()
        item = self.mod.source("codex", "Codex", "token-a", account_id="A")
        cache = {item["cache_id"]: {"fetched_at": now - 60, "windows": [
            {"name": "expired", "remaining": 90, "reset": now - 1},
            {"name": "current", "remaining": 30, "reset": now + 30},
            {"name": "unknown-reset", "remaining": 99, "reset": None}]}}
        result = self.mod.cached_row(item, cache, "network_error", now)
        self.assertEqual([w["name"] for w in result["windows"]], ["current"])
        self.assertTrue(result["stale"])
        other = self.mod.source("codex", "Codex", "token-b", account_id="B")
        self.assertNotIn("stale", self.mod.cached_row(other, cache, "network_error", now))
        self.assertNotIn("stale", self.mod.cached_row(item, cache, "account_mismatch", now))

    def test_cached_review_quota_does_not_replace_general_headline(self):
        now = time.time()
        item = self.mod.source("codex", "Codex", "token")
        windows = self.mod.parse_codex({
            "rate_limit": {"primary_window": {"used_percent": 20,
                "limit_window_seconds": 604800, "reset_at": now + 1000}},
            "code_review_rate_limit": {"primary_window": {"used_percent": 100,
                "limit_window_seconds": 604800, "reset_at": now + 1000}}})["windows"]
        cache = {item["cache_id"]: {"fetched_at": now - 30, "windows": windows}}
        row = self.mod.cached_row(item, cache, "network_error", now)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.mod.render([row], now=now)
        self.assertTrue(out.getvalue().startswith("Codex 80%"))
        self.assertIn("代码评审 · 每周\u30000%", out.getvalue())

    def test_over_one_hour_old_balance_does_not_display(self):
        now = time.time()
        item = self.mod.source("balance", "API", "key")
        cache = {item["cache_id"]: {"fetched_at": now - 3601, "remaining": 100}}
        self.assertNotIn("remaining", self.mod.cached_row(item, cache, "network_error", now))

    def test_null_or_malformed_cache_windows_remain_local_to_that_source(self):
        now = time.time()
        item = self.mod.source("codex", "Codex", "token")
        for windows in [None, 1, "bad", [{"remaining": "nan", "reset": now + 100}], [None]]:
            cache = {item["cache_id"]: {"fetched_at": now, "windows": windows}}
            result = self.mod.cached_row(item, cache, "network_error", now)
            self.assertEqual(result["windows"], [])
            self.assertNotIn("stale", result)

    def test_cached_nan_field_does_not_break_collection_or_reenter_cache(self):
        now = time.time()
        item = self.mod.source("codex", "Codex", "token")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cache.json"
            path.write_text(json.dumps({"sources": {item["cache_id"]: {
                "fetched_at": now - 1800, "unrelated": float("nan"),
                "windows": [{"name": "weekly", "remaining": 70, "reset": now + 1000}]}}}))
            with patch.object(self.mod, "CACHE_FILE", path), patch.object(self.mod, "discover_sources", return_value=[item]), patch.object(self.mod, "fetch_source", side_effect=self.mod.QuotaError("network_error")):
                rows = self.mod.collect()
            self.assertTrue(rows[0]["stale"])
            self.assertNotIn("cache_error", rows[0])
            saved = json.loads(path.read_text())["sources"][item["cache_id"]]
            self.assertNotIn("unrelated", saved)
            self.assertEqual(saved["fetched_at"], now - 1800)

    def test_independent_review_exhaustion_does_not_change_general_codex_headline(self):
        raw = {"rate_limit": {"primary_window": {"used_percent": 20, "limit_window_seconds": 604800}},
               "code_review_rate_limit": {"primary_window": {"used_percent": 100, "limit_window_seconds": 604800}}}
        row = dict(kind="codex", title="Codex", **self.mod.parse_codex(raw))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.mod.render([row])
        self.assertTrue(out.getvalue().startswith("Codex 80%"))
        self.assertIn("代码评审 · 每周\u30000%", out.getvalue())

    def test_one_provider_failing_does_not_hide_others_or_leak_credentials(self):
        items = [self.mod.source("balance", "API", "secret-one"), self.mod.source("kimi", "Kimi", "secret-two")]
        def fetch(item):
            if item["kind"] == "kimi":
                raise self.mod.QuotaError("auth_error")
            return {"remaining": 5, "unit": "USD"}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cache.json"
            with patch.object(self.mod, "CACHE_FILE", path), patch.object(self.mod, "discover_sources", return_value=items), patch.object(self.mod, "fetch_source", side_effect=fetch):
                rows = self.mod.collect()
            self.assertEqual(rows[0]["remaining"], 5)
            self.assertEqual(rows[1]["error"], "auth_error")
            self.assertNotIn("secret-one", path.read_text())
            self.assertNotIn("secret-two", json.dumps(rows))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_menu_uses_short_term_cached_headline_and_only_quota_content(self):
        now = time.time()
        rows = [{"kind": "codex", "title": "Codex", "error": "network_error", "stale": True,
                 "fetched_at": now - 60, "windows": [{"name": "weekly", "remaining": 60, "reset": now + 100}]},
                {"kind": "kimi", "title": "Kimi", "error": "network_error", "stale": True,
                 "fetched_at": now - 60, "windows": [{"name": "weekly", "remaining": 80, "reset": now + 100}]},
                {"kind": "gemini", "title": "Gemini", "error": "token_expired", "windows": []}]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.mod.render(rows, now)
        menu = out.getvalue()
        self.assertTrue(menu.startswith("Codex 60% · Kimi 80%"))
        self.assertIn("旧数据", menu)
        self.assertIn("重新登录", menu)
        for retired in ["Claude Code", "等级", "节省", "项目排行", "活跃时段", "查看完整报告"]:
            self.assertNotIn(retired, menu)

    def test_menu_has_no_headline_without_usable_cache(self):
        now = time.time()
        rows = [{"kind": "codex", "title": "Codex", "error": "network_error", "windows": []},
                {"kind": "kimi", "title": "Kimi", "error": "network_error", "windows": []}]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.mod.render(rows, now)
        self.assertTrue(out.getvalue().startswith("AI 额度"))

    def test_unknown_or_nearly_full_usage_is_not_rounded_into_full_or_empty(self):
        self.assertEqual(self.mod.percent(.01), "<1%")
        self.assertEqual(self.mod.percent(99.95), "99+%")
        self.assertEqual(self.mod.percent(0), "0%")
        self.assertEqual(self.mod.percent(100), "100%")


class InstallerMigration(unittest.TestCase):
    def test_legacy_plugins_are_archived_without_deleting_history_or_other_plugins(self):
        installer = (PLUGIN.parent / "install.sh").read_text()
        function = "retire_legacy_plugins() {" + installer.split("retire_legacy_plugins() {", 1)[1].split("\n}\n", 1)[0] + "\n}\n"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plugins, archive = root / "plugins with spaces", root / "archive"
            plugins.mkdir()
            archive.mkdir()
            retired = ["cc-token-stats.5m.py", "cc-token-status.5m.py", "cc-token.5m.py.bak.123", "cc-token-stats.5m.py.bak.123"]
            retained = ["cc-token.5m.py", "other.5m.py", "cc-token-statuspage.5m.py", "cc-token-stats-extra.5m.py"]
            for name in retired + retained:
                (plugins / name).write_text(name)
            result = subprocess.run(["bash", "-s", "--", str(plugins), str(archive)],
                                    input="set -eu\n" + function + 'retire_legacy_plugins "$1" "$2"\n',
                                    text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(sorted(p.name for p in plugins.iterdir()), sorted(retained))
            for name in retired:
                saved = list(archive.glob("*/" + name))
                self.assertEqual(len(saved), 1)
                self.assertEqual(saved[0].read_text(), name)


class AppearanceAndOfficialCLI(unittest.TestCase):
    def setUp(self):
        self.mod = load_plugin()

    def test_all_menu_body_text_has_explicit_color_in_both_appearances(self):
        now = time.time()
        rows = [{"kind": "balance", "title": "DeepSeek API", "remaining": 5, "unit": "CNY"},
                {"kind": "codex", "title": "Codex", "credits": 2, "windows": [
                    {"name": "weekly", "remaining": 75, "reset": now + 1000}]},
                {"kind": "gemini", "title": "Gemini", "error": "auth_error", "windows": []}]
        for appearance in ["Dark", "Light"]:
            out = io.StringIO()
            with patch.dict(os.environ, {"OS_APPEARANCE": appearance}), contextlib.redirect_stdout(out):
                self.mod.render(rows, now)
            body = out.getvalue().splitlines()[1:]
            for line in body:
                if line != "---":
                    self.assertIn("color=#", line, line)

    def test_text_colors_have_high_contrast_against_both_menu_backgrounds(self):
        def luminance(value):
            channels = [int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            channels = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
            return sum(v * weight for v, weight in zip(channels, [.2126, .7152, .0722]))
        for appearance, background in [("Dark", "#1F1F1F"), ("Light", "#FFFFFF")]:
            with patch.dict(os.environ, {"OS_APPEARANCE": appearance}):
                colors = self.mod.palette()
            for key, foreground in colors.items():
                values = sorted([luminance(foreground), luminance(background)])
                self.assertGreaterEqual((values[1] + .05) / (values[0] + .05), 4.5, (appearance, key))

    def test_native_cli_snake_case_quota_and_zero_remaining_are_preserved(self):
        payload = {"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": [
            {"name": "Gemini", "buckets": [{"name": "Weekly", "remaining_fraction": 0,
                                               "reset_time": "2026-11-01T00:00:00Z"}]}]}}}
        process = Mock(pid=99999999, returncode=0)
        process.communicate.return_value = (json.dumps(payload), "")
        with patch.object(self.mod.subprocess, "Popen", return_value=process) as run, patch.object(self.mod.os, "killpg") as kill:
            result = self.mod.fetch_antigravity_cli("/path/to/agy")
        self.assertEqual(result["windows"][0]["remaining"], 0)
        self.assertIsNotNone(result["windows"][0]["reset"])
        call = run.call_args
        self.assertEqual(call.args[0][1:4], ["--print", "/usage", "--output-format"])
        self.assertTrue(call.kwargs["start_new_session"])
        self.assertEqual(process.communicate.call_args_list[0].kwargs["timeout"], 25)
        kill.assert_called_once_with(process.pid, self.mod.signal.SIGKILL)
        self.assertTrue(call.kwargs["env"]["BROWSER"].endswith("/open"))
        self.assertTrue(call.kwargs["env"]["PATH"].startswith(call.kwargs["cwd"].as_posix()))

    def test_cli_signed_out_or_invalid_json_cannot_become_a_full_quota(self):
        for result in [subprocess.CompletedProcess([], 1, "login required"),
                       subprocess.CompletedProcess([], 0, "not json"),
                       subprocess.CompletedProcess([], 0, '{"status":"ERROR"}')]:
            process = Mock(pid=99999999, returncode=result.returncode)
            process.communicate.return_value = (result.stdout, "")
            with patch.object(self.mod.subprocess, "Popen", return_value=process), patch.object(self.mod.os, "killpg"), self.assertRaises(self.mod.QuotaError):
                self.mod.fetch_antigravity_cli("/path/to/agy")

    def test_failure_menu_uses_readable_theme_colors(self):
        for appearance in ["Dark", "Light"]:
            out = io.StringIO()
            with patch.dict(os.environ, {"OS_APPEARANCE": appearance}), contextlib.redirect_stdout(out):
                self.mod.render_error()
            for line in out.getvalue().splitlines()[2:]:
                self.assertIn("color=#", line)
            self.assertNotIn("#DCA537", out.getvalue())

    def test_cli_helpers_are_terminated_after_success_and_timeout(self):
        for hang in [False, True]:
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                pid_file = root / "child.pid"
                executable = root / "agy"
                payload = {"status": "SUCCESS", "command": {"name": "usage", "data": {
                    "groups": [{"name": "Gemini", "buckets": [{"name": "Weekly", "remaining_fraction": .5}]}]}}}
                executable.write_text('#!/usr/bin/python3\nimport json, subprocess, time\n'
                    'child=subprocess.Popen(["/bin/sleep","60"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n'
                    'open(' + repr(str(pid_file)) + ',"w").write(str(child.pid))\n'
                    + ('time.sleep(60)\n' if hang else 'print(' + repr(json.dumps(payload)) + ')\n'))
                executable.chmod(0o700)
                started = time.monotonic()
                with patch.object(self.mod, "CLI_TIMEOUT", .3):
                    if hang:
                        with self.assertRaisesRegex(self.mod.QuotaError, "network_error"):
                            self.mod.fetch_antigravity_cli(str(executable))
                    else:
                        self.assertEqual(self.mod.fetch_antigravity_cli(str(executable))["windows"][0]["remaining"], 50)
                self.assertLess(time.monotonic() - started, 3)
                child = pid_file.read_text()
                state = subprocess.run(["ps", "-o", "stat=", "-p", child], capture_output=True, text=True).stdout.strip()
                self.assertTrue(not state or state.startswith("Z"), state)

    def test_cli_without_account_identity_cannot_reuse_another_accounts_cache(self):
        now = time.time()
        item = self.mod.source("gemini", "Gemini", cli="/path/to/agy", no_cache=True)
        cache = {item["cache_id"]: {"fetched_at": now - 60, "windows": [
            {"name": "weekly", "remaining": 99, "reset": now + 1000}]}}
        self.assertNotIn("stale", self.mod.cached_row(item, cache, "not_logged_in", now))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cache.json"
            with patch.object(self.mod, "CACHE_FILE", path), patch.object(self.mod, "discover_sources", return_value=[item]), patch.object(self.mod, "fetch_source", return_value={"windows": [{"name": "weekly", "remaining": 80, "reset": now + 1000}]}):
                self.mod.collect()
            self.assertEqual(json.loads(path.read_text())["sources"], {})


if __name__ == "__main__":
    unittest.main()
