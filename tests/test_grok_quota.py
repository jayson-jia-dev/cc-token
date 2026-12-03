"""Tests for read-only Grok / GrokBot quota discovery, parsing, caching, and rendering."""
import base64
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

PLUGIN = Path(__file__).resolve().parents[1] / "cc-token.5m.py"


def load_plugin():
    spec = importlib.util.spec_from_file_location("quota_monitor_grok", PLUGIN)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_jwt(payload):
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJub25lIn0.{body}.sig"


class GrokQuotaTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_plugin()

    def test_parse_grok_weekly_credits_and_product_usage(self):
        payload = {
            "config": {
                "creditUsagePercent": 20.0,
                "currentPeriod": {
                    "type": "USAGE_PERIOD_TYPE_WEEKLY",
                    "start": "2026-12-02T17:18:57.613+00:00",
                    "end": "2026-12-09T17:18:57.613+00:00",
                },
                "productUsage": [
                    {"product": "GrokChat", "usagePercent": 3.5},
                    {"product": "GrokBot", "usagePercent": 16.5},
                ],
            }
        }
        result = self.mod.parse_grok(payload, default_plan="SuperGrok")
        self.assertEqual(result["plan"], "SuperGrok")
        self.assertEqual(len(result["windows"]), 1)
        self.assertEqual(result["windows"][0]["name"], "每周")
        self.assertAlmostEqual(result["windows"][0]["remaining"], 80.0)
        self.assertIsNotNone(result["windows"][0]["reset"])
        self.assertEqual(
            result["products"],
            [{"name": "GrokBot", "used_percent": 16.5}, {"name": "GrokChat", "used_percent": 3.5}],
        )

    def test_parse_grok_reset_omits_percent_defaults_to_full_remaining(self):
        payload = {
            "subscriptionTier": "SUBSCRIPTION_TIER_SUPER_GROK_PRO",
            "config": {
                "currentPeriod": {
                    "type": "USAGE_PERIOD_TYPE_WEEKLY",
                    "end": "2026-12-09T17:18:57Z",
                }
            },
        }
        result = self.mod.parse_grok(payload)
        self.assertEqual(result["plan"], "SuperGrok Heavy")
        self.assertAlmostEqual(result["windows"][0]["remaining"], 100.0)
        self.assertNotIn("products", result)

    def test_parse_grok_rejects_empty_or_non_quota_payload(self):
        with self.assertRaises(self.mod.QuotaError):
            self.mod.parse_grok({"config": {}})

    def test_parse_grok_rejects_out_of_range_percentages(self):
        for bad in (-1.0, 100.1, float("nan"), float("inf"), True):
            with self.assertRaises(self.mod.QuotaError):
                self.mod.parse_grok({
                    "config": {
                        "creditUsagePercent": bad,
                        "currentPeriod": {"type": "USAGE_PERIOD_TYPE_WEEKLY", "end": "2026-12-09T17:18:57Z"},
                    }
                })
        result = self.mod.parse_grok({
            "config": {
                "creditUsagePercent": 20.0,
                "currentPeriod": {"type": "USAGE_PERIOD_TYPE_WEEKLY", "end": "2026-12-09T17:18:57Z"},
                "productUsage": [
                    {"product": "GrokBot", "usagePercent": 20.0},
                    {"product": "BogusHigh", "usagePercent": 150.0},
                    {"product": "BogusLow", "usagePercent": -5.0},
                ],
            }
        })
        self.assertEqual(result["products"], [{"name": "GrokBot", "used_percent": 20.0}])

    def test_grok_tier_name_maps_jwt_and_rejects_secret_like_strings(self):
        self.assertEqual(self.mod.grok_tier_name(1), "SuperGrok")
        self.assertEqual(self.mod.grok_tier_name(5), "SuperGrok Heavy")
        self.assertEqual(self.mod.grok_tier_name("sk-secret-123"), "")
        self.assertEqual(self.mod.grok_tier_name("Bearer abc"), "")

    def test_grok_sources_reads_and_deduplicates_cli_and_codex_runway(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            tok_old = make_jwt({"tier": 1, "exp": 1_800_000_000})
            tok_new = make_jwt({"tier": 1, "exp": 1_900_000_000})

            grok_dir = home / ".grok"
            grok_dir.mkdir(parents=True)
            (grok_dir / "auth.json").write_text(json.dumps({
                "https://auth.x.ai::client-1": {
                    "key": tok_old,
                    "email": "15913198824j@gmail.com",
                    "user_id": "u-1",
                    "expires_at": "2026-12-03T08:00:00Z",
                }
            }))

            reg = home / ".codex-runway/accounts"
            (reg / "grok-acc1").mkdir(parents=True)
            (reg / "grok-index.json").write_text(json.dumps({
                "accounts": [
                    {"id": "grok-acc1"},
                    {"id": "../escape"},
                ]
            }))
            (reg / "grok-acc1/auth.json").write_text(json.dumps({
                "https://auth.x.ai::client-1": {
                    "key": tok_new,
                    "email": "15913198824j@gmail.com",
                    "user_id": "u-1",
                    "expires_at": "2026-12-03T12:00:00Z",
                }
            }))

            with patch.object(Path, "home", return_value=home):
                self.mod.CFG = dict(self.mod.DEFAULTS)
                items = self.mod.grok_sources()
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["key"], tok_new)
            self.assertEqual(items[0]["account"], "15•••@gmail.com")
            self.assertEqual(items[0]["default_plan"], "SuperGrok")

    def test_grok_sources_returns_empty_when_uninstalled(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(Path, "home", return_value=Path(tmp)):
                self.mod.CFG = dict(self.mod.DEFAULTS)
                self.assertEqual(self.mod.grok_sources(), [])

    def test_grok_cache_and_render_preserve_product_usage(self):
        now = time.time()
        item = self.mod.source("grok", "Grok 订阅", "tok", self.mod.GROK_BILLING_URL, account="15•••@gmail.com")
        cache = {
            item["cache_id"]: {
                "fetched_at": now - 60,
                "plan": "SuperGrok",
                "windows": [{"name": "每周", "remaining": 80.0, "reset": now + 3600}],
                "products": [{"name": "GrokBot", "used_percent": 20.0}],
            }
        }
        row = self.mod.cached_row(item, cache, "network_error", now)
        self.assertEqual(row["products"], [{"name": "GrokBot", "used_percent": 20.0}])
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.mod.render([row], now=now)
        menu = output.getvalue()
        self.assertIn("Grok 订阅 · SuperGrok · 15•••@gmail.com", menu)
        self.assertIn("GrokBot 20% 已用", menu)

    def test_http_json_tls13_enforces_https_and_rejects_redirects(self):
        with self.assertRaises(self.mod.QuotaError) as ctx:
            self.mod.http_json_tls13("http://cli-chat-proxy.grok.com/v1/billing", "tok")
        self.assertEqual(str(ctx.exception), "https_required")

        with self.assertRaises(self.mod.QuotaError) as ctx:
            self.mod.http_json_tls13("https://cli-chat-proxy.grok.com/v1/billing", "tok\r\nX-Injected: 1")
        self.assertEqual(str(ctx.exception), "invalid_credentials")

        handler = self.mod._NoRedirectHandler()
        with self.assertRaises(self.mod.QuotaError) as ctx:
            handler.redirect_request(None, None, 302, "Found", {}, "https://evil.example")
        self.assertEqual(str(ctx.exception), "redirect_refused")


if __name__ == "__main__":
    unittest.main()
