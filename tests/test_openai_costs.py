import contextlib
from datetime import datetime
import importlib.util
import io
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

PLUGIN = Path(__file__).resolve().parents[1] / 'cc-token.5m.py'


class OpenAICostTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('openai_costs', PLUGIN)
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)
        self.mod.CFG = {'openai': {}}
        self.item = self.mod.source('openai_costs', 'OpenAI API（个人）', 'fixture-admin',
            'https://api.openai.com/v1/organization/costs?start_time=1000&limit=180', account_id='org-fixture', period='2026-11')

    def page(self, value, currency='usd', **extra):
        return dict({'data': [{'start_time': 1000,
                               'results': [{'amount': {'value': value, 'currency': currency}}]}],
                     'has_more': False}, **extra)

    def test_pagination_is_summed_and_uses_only_fixed_official_origin(self):
        pages = [self.page(.1, has_more=True, next_page='next +/&'), self.page(.2)]
        with patch.object(self.mod, 'http_json', side_effect=pages) as http:
            row = self.mod.fetch_openai_costs(self.item)
        self.assertEqual(row['spent'], .3)
        self.assertEqual(row['unit'], 'USD')
        self.assertNotIn('remaining', row)
        self.assertIn('page=next+%2B%2F%26', http.call_args.args[0])
        for call in http.call_args_list:
            self.assertTrue(call.args[0].startswith('https://api.openai.com/v1/organization/costs?'))
            self.assertEqual(call.kwargs['headers'], {'OpenAI-Organization': 'org-fixture'})

    def test_empty_data_is_zero_but_missing_or_mixed_currency_is_an_error(self):
        with patch.object(self.mod, 'http_json', return_value={'data': [], 'has_more': False}):
            self.assertEqual(self.mod.fetch_openai_costs(self.item)['spent'], 0)
        invalid = [{}, {'data': [], 'has_more': None}, self.page('NaN'), self.page(True),
                   {'data': [{'results': None}], 'has_more': False}, self.page(1, currency=''),
                   {'data': [self.page(1)['data'][0], self.page(2, 'eur')['data'][0]], 'has_more': False}]
        for data in invalid:
            with self.subTest(data=data), patch.object(self.mod, 'http_json', return_value=data), self.assertRaises(self.mod.QuotaError):
                self.mod.fetch_openai_costs(self.item)

    def test_incomplete_or_repeated_pagination_never_publishes_partial_total(self):
        for cursor in ('repeat', None):
            with patch.object(self.mod, 'http_json', return_value=self.page(1, has_more=True, next_page=cursor)), self.assertRaises(self.mod.QuotaError):
                self.mod.fetch_openai_costs(self.item)

    def test_missing_admin_key_does_not_reuse_normal_codex_key_or_query(self):
        with tempfile.TemporaryDirectory() as td:
            self.mod.CONFIG_FILE = Path(td) / 'config.json'
            item = self.mod.openai_cost_source()
            self.assertEqual(item['error'], 'openai_admin_key_required')
            with patch.object(self.mod, 'http_json') as http, self.assertRaises(self.mod.QuotaError):
                self.mod.fetch_source(item)
            http.assert_not_called()

    def test_failed_validation_preserves_the_existing_admin_key_file(self):
        with tempfile.TemporaryDirectory() as td:
            self.mod.CONFIG_FILE = Path(td) / 'config.json'
            key = Path(td) / 'openai-admin-key.txt'; key.write_text('old-fixture')
            with patch.object(self.mod.sys.stdin, 'isatty', return_value=True), \
                    patch.object(self.mod.getpass, 'getpass', return_value='new-fixture'), \
                    patch.object(self.mod, 'fetch_openai_costs', side_effect=self.mod.QuotaError('access_denied')), self.assertRaises(self.mod.QuotaError):
                self.mod.configure_openai_admin_key()
            self.assertEqual(key.read_text(), 'old-fixture')

    def test_hidden_input_validation_then_private_save_does_not_print_key(self):
        with tempfile.TemporaryDirectory() as td:
            self.mod.CONFIG_FILE = Path(td) / 'config.json'
            output = io.StringIO()
            with patch.object(self.mod.sys.stdin, 'isatty', return_value=True), \
                    patch.object(self.mod.getpass, 'getpass', return_value='fixture-admin-secret'), \
                    patch.object(self.mod, 'fetch_openai_costs', return_value={'spent': 1}), contextlib.redirect_stdout(output):
                self.mod.configure_openai_admin_key()
            key = Path(td) / 'openai-admin-key.txt'
            self.assertEqual(key.read_text(), 'fixture-admin-secret')
            self.assertEqual(key.stat().st_mode & 0o777, 0o600)
            self.assertNotIn('fixture-admin-secret', output.getvalue())

    def test_cost_cache_does_not_cross_month_key_or_organization(self):
        now = 1000
        cache = {self.item['cache_id']: {'spent': 10, 'unit': 'USD', 'period': '2026-11', 'fetched_at': 999}}
        row = self.mod.cached_row(self.item, cache, 'network_error', now)
        self.assertEqual(row['spent'], 10)
        self.assertTrue(row['stale'])
        for extra in ({'period': '2026-12'}, {'key': 'other-admin'}, {'account_id': 'org-other'}):
            changed = dict(self.item, **extra)
            if 'period' not in extra:
                changed = self.mod.source('openai_costs', 'OpenAI API（个人）', changed['key'], changed['url'], account_id=changed['account_id'], period=changed['period'])
            self.assertNotIn('spent', self.mod.cached_row(changed, cache, 'network_error', now))

    def test_menu_shows_cumulative_spending_and_has_no_browser_action(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.mod.render([{'kind': 'openai_costs', 'title': 'OpenAI API（个人）', 'spent': 23, 'unit': 'USD'}], now=1000)
        text = output.getvalue()
        self.assertIn('累计已花费  $23.00', text)
        self.assertNotIn('href=', text)
        self.assertNotIn('重新绑定', text)

    def test_grants_follow_monthly_schedule_with_next_month_end_expiry(self):
        options = {'grant_day': 23, 'monthly_credit_usd': 100, 'first_grant_date': '2026-10-23',
                   'first_grant_usd': 77, 'stop_at_remaining_usd': 1}
        now = datetime(2026, 11, 30, 18).timestamp()
        grants = self.mod.openai_grants(options, now=now)
        self.assertEqual([round(g['amount'], 2) for g in grants], [77, 100])
        self.assertEqual(datetime.fromtimestamp(grants[0]['at']).strftime('%Y-%m-%d'), '2026-10-23')
        self.assertEqual(datetime.fromtimestamp(grants[0]['expires']).strftime('%Y-%m-%d'), '2026-11-30')
        self.assertEqual(datetime.fromtimestamp(grants[1]['expires']).strftime('%Y-%m-%d'), '2026-12-31')
        later = datetime(2026, 12, 23, 12).timestamp()
        self.assertEqual([round(g['amount'], 2) for g in self.mod.openai_grants(options, now=later)], [77, 100, 100])

    def test_cumulative_balance_survives_month_rollover_and_forfeits_expired_leftovers(self):
        options = {'grant_day': 23, 'monthly_credit_usd': 100, 'first_grant_date': '2026-10-23',
                   'first_grant_usd': 77, 'stop_at_remaining_usd': 1}
        tz = datetime.now().astimezone().tzinfo
        daily = [[datetime(2026, 11, 9, tzinfo=tz).timestamp(), 78.41]]
        now = datetime(2026, 11, 30, 18, tzinfo=tz).timestamp()
        remaining, granted, expiry = self.mod.openai_credit_state(
            self.mod.openai_grants(options, now=now), daily, now)
        self.assertAlmostEqual(remaining, 98.59, places=2)
        self.assertEqual(granted, 177)
        self.assertEqual(datetime.fromtimestamp(expiry).strftime('%Y-%m-%d'), '2026-12-31')
        rollover = datetime(2026, 12, 1, 10, tzinfo=tz).timestamp()
        remaining, granted, _ = self.mod.openai_credit_state(
            self.mod.openai_grants(options, now=rollover), daily, rollover)
        self.assertAlmostEqual(remaining, 98.59, places=2)
        self.assertEqual(granted, 100)
        # 未用完的旧额度月底作废，不滚入下月
        spend = [[datetime(2026, 11, 9, tzinfo=tz).timestamp(), 50.0]]
        remaining, granted, _ = self.mod.openai_credit_state(
            self.mod.openai_grants(options, now=rollover), spend, rollover)
        self.assertAlmostEqual(remaining, 100.0, places=2)

    def test_expired_credit_never_covers_later_spend(self):
        options = {'grant_day': 23, 'monthly_credit_usd': 100, 'first_grant_date': '2026-10-23',
                   'first_grant_usd': 77, 'stop_at_remaining_usd': 1}
        tz = datetime.now().astimezone().tzinfo
        daily = [[datetime(2026, 11, 9, tzinfo=tz).timestamp(), 50.0],
                 [datetime(2026, 12, 5, tzinfo=tz).timestamp(), 30.0]]
        now = datetime(2026, 12, 10, tzinfo=tz).timestamp()
        remaining, granted, expiry = self.mod.openai_credit_state(
            self.mod.openai_grants(options, now=now), daily, now)
        # 10 月额度剩 27 在 11-30 作废，12 月的 30 只扣 11 月额度
        self.assertAlmostEqual(remaining, 70.0, places=2)
        self.assertEqual(granted, 100)
        self.assertEqual(datetime.fromtimestamp(expiry).strftime('%Y-%m-%d'), '2026-12-31')

    def test_first_grant_day_31_does_not_break_month_advance(self):
        options = {'grant_day': 23, 'monthly_credit_usd': 100, 'first_grant_date': '2026-01-31',
                   'first_grant_usd': 70, 'stop_at_remaining_usd': 1}
        now = datetime(2026, 4, 1).timestamp()
        grants = self.mod.openai_grants(options, now=now)
        self.assertGreaterEqual(len(grants), 3)
        self.assertEqual(datetime.fromtimestamp(grants[1]['at']).strftime('%m-%d'), '02-23')
        self.assertEqual(datetime.fromtimestamp(grants[2]['at']).strftime('%m-%d'), '03-23')

    def test_corrupt_cache_without_fetched_at_does_not_crash(self):
        cache = {self.item['cache_id']: {'spent': 176.5, 'unit': 'USD', 'period': self.item['period'],
                                         'remaining': 0.5, 'daily': [[1000, 176.5]]}}
        row = self.mod.cached_row(self.item, cache, 'network_error', 2000, max_age=math.inf, allow_future=True)
        self.assertEqual(row['remaining'], 0.5)
        self.assertIsNone(row.get('fetched_at'))

    def test_bucket_with_amount_but_no_start_time_is_rejected(self):
        bad = {'data': [{'results': [{'amount': {'value': 5, 'currency': 'usd'}}]}], 'has_more': False}
        with patch.object(self.mod, 'http_json', return_value=bad), self.assertRaises(self.mod.QuotaError):
            self.mod.fetch_openai_costs(self.item)

    def test_daily_buckets_are_published_for_credit_accounting(self):
        with patch.object(self.mod, 'http_json', return_value=self.page(5)):
            row = self.mod.fetch_openai_costs(self.item)
        self.assertEqual(row['spent'], 5)
        self.assertEqual(row['daily'], [[1000, 5.0]])

    def test_stop_threshold_uses_remaining_balance_and_usd_only(self):
        item = self.mod.source('openai_costs', 'OpenAI API（个人）', 'fixture-admin', 'https://api.openai.com/v1/organization/costs?start_time=1000',
                               account_id='org-fixture', period='2026-10-23', stop_at_remaining_usd=1, credit_epoch_latest=None)
        for remaining, unit, stopped in [(1.01, 'USD', False), (1, 'USD', True), (0, 'USD', True),
                                         (0.4, 'USD', True), (100, 'EUR', False)]:
            with self.subTest(remaining=remaining, unit=unit):
                row = {'remaining': remaining, 'unit': unit, 'fetched_at': 100}
                self.assertEqual(self.mod.openai_stop_reason(item, row), 'balance' if stopped else None)

    def test_balance_stop_persists_until_a_new_grant_arrives(self):
        with tempfile.TemporaryDirectory() as td:
            self.mod.CONFIG_FILE = Path(td) / 'config.json'
            self.mod.CACHE_FILE = Path(td) / 'cache.json'
            self.mod.CFG = {'openai': {'grant_day': 23, 'monthly_credit_usd': 100,
                                       'first_grant_date': '2026-10-23', 'first_grant_usd': 77,
                                       'stop_at_remaining_usd': 1}}
            now = datetime(2026, 11, 24, 10).timestamp()
            with patch.object(self.mod.time, 'time', return_value=now):
                item = self.mod.openai_cost_source('fixture-admin')
            self.mod.write_json(self.mod.CACHE_FILE, {'sources': {item['cache_id']: {
                'spent': 176.5, 'unit': 'USD', 'period': item['period'],
                'daily': [[now - 5 * 86400, 176.5]], 'remaining': 0.5, 'limit': 177,
                'expires': item['grants'][-1]['expires'], 'fetched_at': now - 100}}})
            with patch.object(self.mod, 'discover_sources', return_value=[item]), patch.object(
                    self.mod, 'fetch_source') as fetch:
                with patch.object(self.mod.time, 'time', return_value=now):
                    row = self.mod.collect(manual=True)[0]
                self.assertEqual(row.get('query_stopped'), 'balance')
                fetch.assert_not_called()
                # 新一笔发放之前，重启也不恢复查询
                with patch.object(self.mod.time, 'time', return_value=datetime(2026, 12, 1, 10).timestamp()):
                    row = self.mod.collect(manual=True)[0]
                self.assertEqual(row.get('query_stopped'), 'balance')
                fetch.assert_not_called()
                # 新发放日（12-23）后恢复一次查询
                later = datetime(2026, 12, 23, 10).timestamp()
                with patch.object(self.mod.time, 'time', return_value=later):
                    newer = self.mod.openai_cost_source('fixture-admin')
                with patch.object(self.mod, 'discover_sources', return_value=[newer]), patch.object(
                        self.mod, 'fetch_source', return_value={'spent': 176.5, 'unit': 'USD',
                                                                'period': newer['period'],
                                                                'daily': [[now - 5 * 86400, 176.5]]}) as fetch:
                    with patch.object(self.mod.time, 'time', return_value=later):
                        row = self.mod.collect(manual=True)[0]
                fetch.assert_called_once()
                self.assertNotIn('query_stopped', row)
                self.assertAlmostEqual(row['remaining'], 100.5, places=2)

    def test_stopped_menu_labels_previous_bill_and_keeps_rule_line(self):
        output = io.StringIO()
        row = dict(kind='openai_costs', title='OpenAI API（个人）', spent=77.82, unit='USD',
                   query_stopped='balance', remaining=0.5, limit=177, grant_day=23,
                   monthly_credit_usd=100, stop_at_remaining_usd=1, fetched_at=1000, cached=True,
                   expires=datetime(2026, 12, 31, 23, 59, 59).timestamp())
        with contextlib.redirect_stdout(output):
            self.mod.render([row], now=2000)
        menu = output.getvalue()
        self.assertIn('余额不足 · 已停止查询', menu)
        self.assertIn('上次账单  $77.82', menu)
        self.assertIn('每月23日发 $100', menu)
        self.assertIn('12/31 到期', menu)
        self.assertIn('剩余 ≤$1 停查', menu)
        self.assertIn('新额度到账后自动恢复', menu)
        self.assertNotIn('等待下次查询', menu)


if __name__ == '__main__':
    unittest.main()
