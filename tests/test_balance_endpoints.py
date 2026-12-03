#!/usr/bin/env python3
"""Regression tests for the multi-provider balance feature.

Three separate things can silently break the 💳 rows and each has bitten a
different way, so all three are pinned here:

1. Config normalization — the legacy single "balance_endpoint" object must keep
   working after the list-shaped "balance_endpoints" was introduced. Dropping
   it would silently hide an existing user's only relay row.
2. Payload parsing — two live response shapes with NOTHING in common:
   relays return {"remaining": <number>}, DeepSeek returns
   {"balance_infos": [{"total_balance": "<string>"}]}. The string form must be
   coerced, otherwise the renderer's f"{rem:.2f}" raises and the whole plugin
   prints a traceback into the menu bar.
3. api_key_from indirection — reads the key out of another tool's JSON so it
   lives in exactly one place. Every failure path must degrade to "" (treated
   as unconfigured → silent) rather than raise.

Run with:  python3 tests/test_balance_endpoints.py
"""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "cc-token.5m.py"


def load_plugin():
    spec = importlib.util.spec_from_file_location("cc_token_stats", PLUGIN)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["cc_token_stats"] = mod
    spec.loader.exec_module(mod)
    return mod


class BalanceEndpointNormalizeTest(unittest.TestCase):
    def setUp(self):
        self.mod = load_plugin()

    def _with_cfg(self, **kw):
        self.mod.CFG = dict(self.mod.CFG)
        self.mod.CFG.update(kw)
        return self.mod._balance_endpoints()

    def test_legacy_single_object_still_returned(self):
        # A pre-upgrade config has only the object form; it must survive.
        rows = self._with_cfg(balance_endpoint={"url": "https://r.example/v1",
                                                "api_key": "sk-a", "label": "Codex"},
                              balance_endpoints=[])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["label"], "Codex")

    def test_list_form_returned_in_order(self):
        rows = self._with_cfg(balance_endpoint={},
                              balance_endpoints=[{"url": "u1", "label": "A"},
                                                 {"url": "u2", "label": "B"}])
        self.assertEqual([r["label"] for r in rows], ["A", "B"])

    def test_both_forms_coexist_legacy_first(self):
        # Order matters: the legacy entry is the one the user already had, so
        # it stays on top where they're used to seeing it.
        rows = self._with_cfg(balance_endpoint={"url": "u0", "label": "Codex"},
                              balance_endpoints=[{"url": "u1", "label": "DeepSeek"}])
        self.assertEqual([r["label"] for r in rows], ["Codex", "DeepSeek"])

    def test_unconfigured_yields_empty_list(self):
        self.assertEqual(self._with_cfg(balance_endpoint={}, balance_endpoints=[]), [])

    def test_malformed_entries_are_skipped_not_raised(self):
        # Hand-edited config with a stray string in the list must not crash.
        rows = self._with_cfg(balance_endpoint={},
                              balance_endpoints=["oops", {"url": "u", "label": "OK"}, 7])
        self.assertEqual([r["label"] for r in rows], ["OK"])

    def test_list_under_legacy_key_is_tolerated(self):
        # Someone may paste a list into the singular key; accept it.
        rows = self._with_cfg(balance_endpoint=[{"url": "u", "label": "X"}],
                              balance_endpoints=[])
        self.assertEqual([r["label"] for r in rows], ["X"])


class BalancePayloadParseTest(unittest.TestCase):
    def setUp(self):
        self.mod = load_plugin()

    def test_relay_flat_shape(self):
        rem, lim, unit = self.mod._parse_balance_payload(
            {"remaining": 12.5, "limit": 20, "unit": "USD"})
        self.assertEqual((rem, lim, unit), (12.5, 20.0, "USD"))

    def test_relay_nested_quota_shape(self):
        rem, lim, unit = self.mod._parse_balance_payload(
            {"quota": {"remaining": 3, "limit": 10, "unit": "USD"}})
        self.assertEqual((rem, lim, unit), (3.0, 10.0, "USD"))

    def test_relay_unit_defaults_to_usd(self):
        rem, _lim, unit = self.mod._parse_balance_payload({"remaining": 1})
        self.assertEqual((rem, unit), (1.0, "USD"))

    def test_deepseek_shape_coerces_string_balance(self):
        # Live payload as of 2026-08: total_balance is a STRING.
        rem, lim, unit = self.mod._parse_balance_payload(
            {"is_available": True,
             "balance_infos": [{"currency": "CNY", "total_balance": "3714.63",
                                "granted_balance": "0.00",
                                "topped_up_balance": "3714.63"}]})
        self.assertEqual(rem, 3714.63)
        self.assertIsInstance(rem, float)
        self.assertIsNone(lim)          # this API exposes no cap
        self.assertEqual(unit, "CNY")

    def test_deepseek_skips_entry_without_total_balance(self):
        rem, _l, unit = self.mod._parse_balance_payload(
            {"balance_infos": [{"currency": "USD"},
                               {"currency": "CNY", "total_balance": "5"}]})
        self.assertEqual((rem, unit), (5.0, "CNY"))

    def test_relay_shape_wins_when_both_present(self):
        # Defensive: a gateway that proxies DeepSeek may echo both. The
        # explicit "remaining" is the more precise contract.
        rem, _l, unit = self.mod._parse_balance_payload(
            {"remaining": 9, "unit": "USD",
             "balance_infos": [{"currency": "CNY", "total_balance": "1"}]})
        self.assertEqual((rem, unit), (9.0, "USD"))

    def test_no_balance_field_returns_none(self):
        for payload in ({}, {"is_available": True}, {"balance_infos": []},
                        {"quota": {}}, {"balance_infos": "nope"}):
            self.assertEqual(self.mod._parse_balance_payload(payload),
                             (None, None, None), payload)

    def test_non_dict_payload_returns_none(self):
        # A relay returning a bare list/string must not raise.
        for payload in ([], "text", 42, None):
            self.assertEqual(self.mod._parse_balance_payload(payload),
                             (None, None, None), payload)

    def test_unparsable_number_returns_none(self):
        self.assertEqual(
            self.mod._parse_balance_payload({"remaining": "not-a-number"}),
            (None, None, None))

    def test_unparsable_remaining_falls_through_to_deepseek_shape(self):
        # A gateway answering {"remaining": "N/A"} must not mask a perfectly
        # good balance_infos payload sitting right next to it.
        rem, _l, unit = self.mod._parse_balance_payload(
            {"remaining": "N/A",
             "balance_infos": [{"currency": "CNY", "total_balance": "42.50"}]})
        self.assertEqual((rem, unit), (42.5, "CNY"))


class ApiKeyResolveTest(unittest.TestCase):
    def setUp(self):
        self.mod = load_plugin()

    def test_inline_key_wins_over_reference(self):
        key = self.mod._resolve_api_key({"api_key": "sk-inline",
                                         "api_key_from": "/nope.json:a.b"})
        self.assertEqual(key, "sk-inline")

    def test_reads_nested_key_from_other_config(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "settings.json"
            p.write_text(json.dumps({"env": {"API_KEY": "sk-from-file"},
                                     "model": "x"}))
            key = self.mod._resolve_api_key({"api_key_from": f"{p}:env.API_KEY"})
            self.assertEqual(key, "sk-from-file")

    def test_missing_file_yields_empty_not_raise(self):
        self.assertEqual(
            self.mod._resolve_api_key({"api_key_from": "/definitely/missing.json:env.API_KEY"}),
            "")

    def test_missing_dotted_path_yields_empty(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            p.write_text(json.dumps({"env": {}}))
            self.assertEqual(
                self.mod._resolve_api_key({"api_key_from": f"{p}:env.API_KEY"}), "")

    def test_malformed_json_yields_empty(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            p.write_text("{not json")
            self.assertEqual(
                self.mod._resolve_api_key({"api_key_from": f"{p}:env.API_KEY"}), "")

    def test_reference_without_separator_yields_empty(self):
        self.assertEqual(self.mod._resolve_api_key({"api_key_from": "just-a-path"}), "")

    def test_non_scalar_target_yields_empty(self):
        # Pointing at a dict/list is a config mistake, not a key.
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "s.json"
            p.write_text(json.dumps({"env": {"API_KEY": {"nested": 1}}}))
            self.assertEqual(
                self.mod._resolve_api_key({"api_key_from": f"{p}:env.API_KEY"}), "")

    def test_no_key_at_all_yields_empty(self):
        self.assertEqual(self.mod._resolve_api_key({}), "")


class FetchSkipsUnconfiguredTest(unittest.TestCase):
    """An entry with no resolvable key must be dropped silently — never
    rendered as an error row, which would nag on every refresh."""

    def setUp(self):
        self.mod = load_plugin()

    def test_entry_without_key_is_dropped(self):
        self.mod.CFG = dict(self.mod.CFG)
        self.mod.CFG.update(balance_endpoint={},
                            balance_endpoints=[{"url": "https://x.example", "label": "NoKey"}])
        self.assertEqual(self.mod.fetch_balances(), [])

    def test_entry_without_url_is_dropped(self):
        self.mod.CFG = dict(self.mod.CFG)
        self.mod.CFG.update(balance_endpoint={},
                            balance_endpoints=[{"api_key": "sk-x", "label": "NoURL"}])
        self.assertEqual(self.mod.fetch_balances(), [])

    def test_fetch_one_reports_label_even_when_unconfigured(self):
        info, err, label = self.mod._fetch_one_balance({"label": "L"})
        self.assertEqual((info, err, label), (None, None, "L"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
