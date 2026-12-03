"""Request budgeting, calendar boundaries, and cached data contracts."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch


def load_plugin():
    path = Path(__file__).resolve().parents[1] / 'cc-token.5m.py'
    spec = importlib.util.spec_from_file_location('polling_plugin', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class PollingContracts(unittest.TestCase):
    def setUp(self):
        self.mod = load_plugin()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.mod.CACHE_FILE = Path(directory.name) / 'quota.json'
        self.item = self.mod.source('balance', 'Test API', 'fixture-key')
        self.now = datetime(2026, 11, 9, 10).timestamp()

    def collect(self, now, manual=False):
        with patch.object(self.mod.time, 'time', return_value=now):
            return self.mod.collect(manual=manual)

    def test_calendar_boundaries(self):
        for day, hour, minute, expected in [(9, 8, 59, False), (9, 9, 0, True),
                (9, 21, 59, True), (9, 22, 0, False), (13, 21, 59, True),
                (14, 12, 0, False), (15, 12, 0, False), (16, 9, 0, True)]:
            with self.subTest(day=day, hour=hour, minute=minute):
                self.assertEqual(self.mod.polling_active(datetime(2026, 11, day, hour, minute).timestamp()), expected)

    def test_scheduled_refresh_and_restart_share_thirty_minute_budget(self):
        with patch.object(self.mod, 'discover_sources', return_value=[self.item]), patch.object(
                self.mod, 'fetch_source', return_value={'remaining': 42, 'unit': 'USD'}) as fetch:
            self.collect(self.now)
            row = self.collect(self.now + 1799)[0]
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(row['remaining'], 42)
            self.assertEqual(row['fetched_at'], self.now)
            self.collect(self.now + 1800)
            self.assertEqual(fetch.call_count, 2)
        # The budget is in the private cache, independent of module lifetime.
        other = load_plugin()
        other.CACHE_FILE = self.mod.CACHE_FILE
        with patch.object(other, 'discover_sources', return_value=[self.item]), patch.object(other, 'fetch_source') as fetch, patch.object(other.time, 'time', return_value=self.now + 1801):
            other.collect()
            fetch.assert_not_called()

    def test_other_refresh_reasons_keep_the_automatic_budget(self):
        with patch.object(self.mod, 'discover_sources', return_value=[self.item]), patch.object(
                self.mod, 'fetch_source', return_value={'remaining': 42, 'unit': 'USD'}) as fetch:
            self.collect(self.now)
            for reason in ['', 'Schedule', 'FirstLaunch', 'MenuOpen', 'URLScheme', 'WakeFromSleep', 'unknown']:
                with self.subTest(reason=reason), patch.dict(self.mod.os.environ, {
                        'SWIFTBAR_PLUGIN_REFRESH_REASON': reason}), patch.object(
                        self.mod.sys, 'argv', ['cc-token.5m.py', '--json']), patch.object(
                        self.mod.time, 'time', return_value=self.now + 60), contextlib.redirect_stdout(io.StringIO()):
                    self.mod.main()
                    self.assertEqual(fetch.call_count, 1)

    def test_cli_refresh_queries_again_before_thirty_minutes(self):
        with patch.object(self.mod, 'discover_sources', return_value=[self.item]), patch.object(
                self.mod, 'fetch_source', return_value={'remaining': 42, 'unit': 'USD'}) as fetch:
            self.collect(self.now)
            output = io.StringIO()
            with patch.dict(self.mod.os.environ, {'SWIFTBAR_PLUGIN_REFRESH_REASON': 'Schedule'}), patch.object(
                    self.mod.sys, 'argv', ['cc-token.5m.py', '--refresh', '--json']), patch.object(
                    self.mod.time, 'time', return_value=self.now + 60), contextlib.redirect_stdout(output):
                self.mod.main()
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual(json.loads(output.getvalue())['sources'][0]['fetched_at'], self.now + 60)

    def test_manual_refresh_queries_outside_automatic_hours(self):
        for index, moment in enumerate([datetime(2026, 11, 9, 8, 59).timestamp(),
                datetime(2026, 11, 9, 22).timestamp(), datetime(2026, 11, 14, 12).timestamp()]):
            self.mod.CACHE_FILE = self.mod.CACHE_FILE.with_name('outside-%s.json' % index)
            with self.subTest(moment=moment), patch.object(self.mod, 'discover_sources', return_value=[self.item]), patch.object(
                    self.mod, 'fetch_source', return_value={'remaining': 42, 'unit': 'USD'}) as fetch:
                self.assertEqual(self.collect(moment)[0]['error'], 'polling_paused')
                fetch.assert_not_called()
                row = self.collect(moment, manual=True)[0]
                self.assertEqual(row['fetched_at'], moment)
                self.assertNotIn('error', row)
                self.collect(moment + 1)
                self.assertEqual(fetch.call_count, 1)

    def test_manual_refresh_resets_the_next_automatic_query(self):
        with patch.object(self.mod, 'discover_sources', return_value=[self.item]), patch.object(
                self.mod, 'fetch_source', return_value={'remaining': 42, 'unit': 'USD'}) as fetch:
            self.collect(self.now)
            self.collect(self.now + 60, manual=True)
            self.collect(self.now + 1800)
            self.assertEqual(fetch.call_count, 2)
            self.collect(self.now + 1860)
            self.assertEqual(fetch.call_count, 3)

    def test_manual_refresh_keeps_each_sources_rate_limit_cooldown(self):
        other = self.mod.source('balance', 'Other API', 'other-fixture-key')
        outside = datetime(2026, 11, 14, 12).timestamp()
        def request(item):
            if item['cache_id'] == self.item['cache_id']:
                raise self.mod.QuotaError('rate_limited')
            return {'remaining': 42, 'unit': 'USD'}
        with patch.object(self.mod, 'discover_sources', return_value=[self.item, other]), patch.object(
                self.mod, 'fetch_source', side_effect=request) as fetch:
            self.collect(outside, manual=True)
            rows = self.collect(outside + 3599, manual=True)
            self.assertEqual(fetch.call_count, 3)
            self.assertEqual(rows[0]['error'], 'rate_limited')
            self.assertNotIn('paused', rows[0])
            self.assertEqual(rows[1]['fetched_at'], outside + 3599)
            self.collect(outside + 3600, manual=True)
            self.assertEqual(fetch.call_count, 5)

    def test_menu_refresh_spawns_background_query_before_thirty_minutes(self):
        with patch.object(self.mod, 'discover_sources', return_value=[self.item]), patch.object(
                self.mod, 'fetch_source', return_value={'remaining': 42, 'unit': 'USD'}) as fetch:
            self.collect(self.now)
            with patch.dict(self.mod.os.environ, {'SWIFTBAR_PLUGIN_REFRESH_REASON': 'MenuAction'}), patch.object(
                    self.mod.sys, 'argv', ['cc-token.5m.py', '--json']), patch.object(
                    self.mod.time, 'time', return_value=self.now + 60), \
                    patch.object(self.mod, 'spawn_background_refresh') as spawn, \
                    contextlib.redirect_stdout(io.StringIO()):
                self.mod.main()
            # 点击立即返回，不在菜单渲染里阻塞查询
            spawn.assert_called_once()
            self.assertEqual(fetch.call_count, 1)
            # 后台刷新在新一轮里真正查询，不受 30 分钟间隔限制
            self.collect(self.now + 61, manual=True)
            self.assertEqual(fetch.call_count, 2)

    def test_rate_limit_is_persisted_without_success_and_has_one_hour_cooldown(self):
        with patch.object(self.mod, 'discover_sources', return_value=[self.item]), patch.object(
                self.mod, 'fetch_source', side_effect=self.mod.QuotaError('rate_limited')) as fetch:
            self.assertEqual(self.collect(self.now)[0]['error'], 'rate_limited')
            self.collect(self.now + 1800)
            self.assertEqual(self.collect(self.now + 3599)[0]['error'], 'rate_limited')
            self.assertEqual(fetch.call_count, 1)
            self.collect(self.now + 3600)
            self.assertEqual(fetch.call_count, 2)
        self.assertNotIn('fixture-key', self.mod.CACHE_FILE.read_text())

    def test_weekend_never_fetches_and_preserves_friday_balance_until_monday(self):
        friday = datetime(2026, 11, 13, 21, 55).timestamp()
        monday = datetime(2026, 11, 16, 9).timestamp()
        with patch.object(self.mod, 'discover_sources', return_value=[self.item]), patch.object(
                self.mod, 'fetch_source', return_value={'remaining': 42, 'unit': 'USD'}) as fetch:
            self.collect(friday)
            for moment in [friday + 300, friday + 86400, monday - 60]:
                row = self.collect(moment)[0]
                self.assertEqual(row['remaining'], 42)
                self.assertEqual(row['error'], 'polling_paused')
                self.assertEqual(row['fetched_at'], friday)
            self.assertEqual(fetch.call_count, 1)
            self.collect(monday)
            self.assertEqual(fetch.call_count, 2)

    def test_simultaneous_runs_do_not_duplicate_requests(self):
        def request(item):
            time.sleep(.05)
            return {'remaining': 42, 'unit': 'USD'}
        with patch.object(self.mod, 'discover_sources', return_value=[self.item]), patch.object(
                self.mod, 'fetch_source', side_effect=request) as fetch, patch.object(self.mod.time, 'time', return_value=self.now):
            with ThreadPoolExecutor(max_workers=2) as pool:
                rows = list(pool.map(lambda _: self.mod.collect(), [0, 1]))
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual([r[0]['remaining'] for r in rows], [42, 42])

    def test_cached_quotas_keep_counts_and_credits_but_drop_reset_windows(self):
        self.item = self.mod.source('codex', 'Codex', 'fixture-key')
        payload = {'credits': 8, 'windows': [
            {'name': 'weekly', 'remaining': 75, 'reset': self.now + 3600, 'count': 3, 'limit': 4},
            {'name': 'five hour', 'remaining': 10, 'reset': self.now + 30}]}
        with patch.object(self.mod, 'discover_sources', return_value=[self.item]), patch.object(self.mod, 'fetch_source', return_value=payload):
            self.collect(self.now)
            row = self.collect(self.now + 60)[0]
        self.assertEqual(row['credits'], 8)
        self.assertEqual(len(row['windows']), 1)
        self.assertEqual(row['windows'][0]['count'], 3)
        self.assertEqual(row['windows'][0]['limit'], 4)

    def test_changed_credentials_do_not_reuse_data_and_errors_have_independent_budgets(self):
        changed = self.mod.source('balance', 'Other API', 'changed-key')
        with patch.object(self.mod, 'discover_sources', return_value=[self.item]), patch.object(self.mod, 'fetch_source', return_value={'remaining': 42, 'unit': 'USD'}):
            self.collect(self.now)
        with patch.object(self.mod, 'discover_sources', return_value=[changed]), patch.object(self.mod, 'fetch_source', side_effect=self.mod.QuotaError('network_error')) as fetch:
            row = self.collect(self.now + 60)[0]
            self.assertNotIn('remaining', row)
            self.collect(self.now + 120)
            self.assertEqual(fetch.call_count, 1)
            self.collect(self.now + 1860)
            self.assertEqual(fetch.call_count, 2)

    def test_failure_cache_does_not_reappear_after_one_hour_during_cooldown(self):
        with patch.object(self.mod, 'discover_sources', return_value=[self.item]), patch.object(self.mod, 'fetch_source', return_value={'remaining': 42, 'unit': 'USD'}):
            self.collect(self.now)
        with patch.object(self.mod, 'discover_sources', return_value=[self.item]), patch.object(self.mod, 'fetch_source', side_effect=self.mod.QuotaError('rate_limited')) as fetch:
            self.assertEqual(self.collect(self.now + 1800)[0]['remaining'], 42)
            row = self.collect(self.now + 3601)[0]
            self.assertNotIn('remaining', row)
            self.assertEqual(row['error'], 'rate_limited')
            self.assertEqual(fetch.call_count, 1)

    def test_cached_unlimited_credit_note_is_preserved_without_windows(self):
        self.item = self.mod.source('codex', 'Codex', 'fixture-key')
        with patch.object(self.mod, 'discover_sources', return_value=[self.item]), patch.object(self.mod, 'fetch_source', return_value={'credit_note': '额度未设上限'}):
            self.collect(self.now)
            row = self.collect(self.now + 60)[0]
        self.assertEqual(row['credit_note'], '额度未设上限')
        self.assertEqual(row['fetched_at'], self.now)
        self.assertNotIn('error', row)

    def test_menu_distinguishes_data_time_from_menu_time(self):
        output = io.StringIO()
        with patch.object(self.mod, 'palette', return_value={k: '#000000' for k in ['primary', 'secondary', 'good', 'warning', 'danger', 'accent']}), contextlib.redirect_stdout(output):
            self.mod.render([dict(kind='balance', title='API', remaining=42, unit='USD', cached=True, fetched_at=self.now)], self.now + 300)
        menu = output.getvalue()
        self.assertIn('11-09 10:00 数据', menu)
        self.assertIn('每 30 分钟查询', menu)
        self.assertIn('工作日 09:00–22:00', menu)
        self.assertNotIn('每 5 分钟刷新', menu)


if __name__ == '__main__':
    unittest.main()
