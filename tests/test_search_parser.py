from __future__ import annotations

import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from avito_parsers import search as service


class AvitoMarketParserProxyAuditTests(unittest.TestCase):
    def test_avito_proxy_pool_is_isolated_from_shared_parser_pool(self):
        self.assertEqual(service.PROXY_LIST_PATH, service.DATA_DIR / 'proxies.txt')
        self.assertNotEqual(service.PROXY_LIST_PATH, Path('proxies.txt'))


    def test_avito_http_get_forces_http_1_1(self):
        calls = []

        class Response:
            status_code = 200

        class FakeRequests:
            @staticmethod
            def get(*args, **kwargs):
                calls.append(kwargs)
                return Response()

        class FakeHttpVersion:
            V1_1 = 'http-1.1'

        with (
            patch.object(service.raw_http, 'http_requests', FakeRequests()),
            patch.object(service.raw_http, 'CurlHttpVersion', FakeHttpVersion),
        ):
            response = service._avito_http_get(
                'https://www.avito.ru/',
                headers={'user-agent': 'test'},
                timeout=5,
                proxies={'https': 'http://proxy:8080'},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(calls[0]['http_version'], 'http-1.1')
        self.assertEqual(calls[0]['impersonate'], 'chrome136')

    def test_avito_http_get_falls_back_for_plain_requests(self):
        calls = []

        class Response:
            status_code = 200

        class FakeRequests:
            @staticmethod
            def get(*args, **kwargs):
                calls.append(kwargs.copy())
                if 'http_version' in kwargs:
                    raise TypeError('unsupported keyword')
                return Response()

        class FakeHttpVersion:
            V1_1 = 'http-1.1'

        with (
            patch.object(service.raw_http, 'http_requests', FakeRequests()),
            patch.object(service.raw_http, 'CurlHttpVersion', FakeHttpVersion),
        ):
            response = service._avito_http_get(
                'https://www.avito.ru/',
                headers={},
                timeout=5,
                proxies=None,
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(calls), 2)
        self.assertNotIn('http_version', calls[1])
        self.assertNotIn('impersonate', calls[1])

    def test_audit_batch_rotates_and_wraps(self):
        proxies = [f'http://proxy-{index}:8080' for index in range(5)]
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / 'audit.json'
            with patch.object(service.constants, 'PROXY_AUDIT_STATE_PATH', state_path):
                first, start, cursor, completed = service._select_proxy_audit_batch(proxies, 3)
                self.assertEqual(first, proxies[:3])
                self.assertEqual((start, cursor, completed), (0, 3, False))
                service._save_proxy_audit_cursor(proxies, cursor)

                second, start, cursor, completed = service._select_proxy_audit_batch(proxies, 3)
                self.assertEqual(second, proxies[3:] + proxies[:1])
                self.assertEqual((start, cursor, completed), (3, 1, True))

    def test_success_releases_quarantine_and_resets_strikes(self):
        with tempfile.TemporaryDirectory() as tmp:
            quarantine_path = Path(tmp) / 'quarantine.json'
            quarantine_path.write_text(json.dumps({
                'proxy.example:8080': {
                    'reason': 'HTTP 429',
                    'until': time.time() + 3600,
                    'strikes': 3,
                },
            }), encoding='utf-8')
            with patch.object(service.constants, 'PROXY_QUARANTINE_PATH', quarantine_path):
                released = service._release_proxy_quarantine('http://user:pass@proxy.example:8080')
                self.assertTrue(released)
                self.assertEqual(json.loads(quarantine_path.read_text(encoding='utf-8')), {})

    def test_batch_refresh_keeps_untested_working_proxies_and_recovers_quarantine(self):
        class Response:
            status_code = 200
            text = '<div data-marker="item"></div>'

        class FakeRequests:
            @staticmethod
            def get(*args, **kwargs):
                return Response()

        proxies = [f'http://proxy-{index}:8080' for index in range(3)]
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            proxy_list_path = base / 'proxies.txt'
            working_path = base / 'working.txt'
            quarantine_path = base / 'quarantine.json'
            state_path = base / 'audit.json'
            proxy_list_path.write_text('\n'.join(proxies), encoding='utf-8')
            working_path.write_text('\n'.join(proxies), encoding='utf-8')
            quarantine_path.write_text(json.dumps({
                'proxy-0:8080': {'reason': 'HTTP 429', 'until': time.time() + 3600, 'strikes': 2},
            }), encoding='utf-8')
            patches = (
                patch.object(service.constants, 'PROXY_LIST_PATH', proxy_list_path),
                patch.object(service.constants, 'WORKING_PROXY_LIST_PATH', working_path),
                patch.object(service.constants, 'PROXY_QUARANTINE_PATH', quarantine_path),
                patch.object(service.constants, 'PROXY_AUDIT_STATE_PATH', state_path),
                patch.object(service.raw_http, 'http_requests', FakeRequests()),
            )
            with patches[0], patches[1], patches[2], patches[3], patches[4]:
                result = asyncio.run(service._refresh_working_proxy_pool({
                    'use_proxy_pool': True,
                    'proxy_audit_batch_size': 1,
                    'timeout_sec': 5,
                }))
            self.assertEqual(service._load_proxy_pool_from(working_path), proxies)
            self.assertEqual(result['audited_count'], 1)
            self.assertEqual(result['recovered_count'], 1)
            self.assertEqual(json.loads(quarantine_path.read_text(encoding='utf-8')), {})

    def test_source_partition_keeps_article_variants_on_same_worker(self):
        sources = [
            ('AAA111', 'https://example/aaa'),
            ('AAA111', 'https://example/aaa-hyphen'),
            ('BBB222', 'https://example/bbb'),
            ('CCC333', 'https://example/ccc'),
        ]
        partitions = service._partition_sources(sources, 2)
        owners = {}
        for worker_index, partition in enumerate(partitions):
            for article, _url in partition:
                owners.setdefault(article, set()).add(worker_index)
        self.assertEqual(owners['AAA111'], {next(iter(owners['AAA111']))})
        self.assertTrue(all(len(worker_ids) == 1 for worker_ids in owners.values()))

    def test_output_dedupe_preserves_same_ad_for_different_articles(self):
        rows = [
            {'source_article': 'AAA111', 'avito_id': '42', 'title': 'one'},
            {'source_article': 'BBB222', 'avito_id': '42', 'title': 'one'},
            {'source_article': 'AAA111', 'avito_id': '42', 'title': 'duplicate'},
        ]
        prepared = service._prepare_output_rows(rows)
        self.assertEqual(len(prepared), 2)
        self.assertEqual({row['source_article'] for row in prepared}, {'AAA111', 'BBB222'})

    def test_article_query_variants_add_or_remove_hyphen(self):
        self.assertEqual(service._article_query_variants('190L12FU00'), ['190L12FU00', '190L1-2FU00'])
        self.assertEqual(service._article_query_variants('190L1-2FU00'), ['190L1-2FU00', '190L12FU00'])
        self.assertEqual(service._article_query_variants('SHORT'), ['SHORT'])

    def test_alternate_source_runs_only_below_three_results(self):
        sources = [
            ('190L12FU00', 'https://example.test/primary'),
            ('190L12FU00', 'https://example.test/alternate'),
            ('211502U000', 'https://example.test/next'),
        ]
        self.assertFalse(service._should_skip_alternate_source(sources, 1, 1, {'190L12FU00': 2}))
        self.assertTrue(service._should_skip_alternate_source(sources, 1, 1, {'190L12FU00': 3}))
        self.assertFalse(service._should_skip_alternate_source(sources, 1, 2, {'190L12FU00': 3}))
        self.assertFalse(service._should_skip_alternate_source(sources, 2, 1, {'211502U000': 5}))

    def test_source_progress_counts_article_groups_not_variants(self):
        sources = [
            ('190L12FU00', 'https://example.test/primary'),
            ('190L12FU00', 'https://example.test/alternate'),
            ('211502U000', 'https://example.test/next'),
        ]
        self.assertEqual(service._source_group_progress(sources, 0), (0, 2))
        self.assertEqual(service._source_group_progress(sources, 1), (0, 2))
        self.assertEqual(service._source_group_progress(sources, 2), (1, 2))
        self.assertEqual(service._source_group_progress(sources, 3), (2, 2))

    def test_search_card_declared_part_number_overrides_noisy_title(self):
        html = '''
        <div data-marker="item" data-item-id="8080537854">
          <a data-marker="item-title" title="Форсунка Hyundai Kia 338003A100"
             href="/moskva/item_8080537854">Форсунка Hyundai Kia 338003A100</a>
          <meta itemProp="price" content="28000" />
          <p data-marker="item-sp-params">Оригинал &bull; 0445116048</p>
          <p>Описание содержит 33800-3A100</p>
        </div>
        '''
        row = service._extract_from_html(html, 'https://example.test/search', 1)[0]
        row['source_article'] = '338003A100'
        settings = {'region': 'all', 'strict_article_match': True}

        self.assertEqual(row['declared_part_numbers'], ['0445116048'])
        self.assertFalse(service._row_matches_filters(row, settings))
        self.assertEqual(settings['_runtime_declared_part_number_filtered'], 1)

    def test_search_card_declared_part_number_accepts_normalized_match(self):
        row = {
            'source_article': '338003A100',
            'title': 'Форсунка Hyundai Kia',
            'search_text': 'Оригинал 33800-3A100',
            'declared_part_numbers': ['33800-3A100'],
            'url': 'https://www.avito.ru/moskva/item_1',
            'price': 28000,
        }

        self.assertTrue(service._row_matches_filters(row, {'region': 'all', 'strict_article_match': True}))

    def test_missing_declared_part_number_keeps_text_fallback(self):
        row = {
            'source_article': '338003A100',
            'title': 'Форсунка 338003A100',
            'search_text': '',
            'url': 'https://www.avito.ru/moskva/item_1',
            'price': 28000,
        }

        self.assertTrue(service._row_matches_filters(row, {'region': 'all', 'strict_article_match': True}))

    def test_proxy_stays_selected_for_ten_requests_then_rotates(self):
        proxies = ['http://proxy-one:8080', 'http://proxy-two:8080']
        settings = {
            'use_proxy_pool': True,
            'proxy_max_requests_per_run': 10,
            'proxy_cooldown_sec': 3600,
        }
        with patch.object(service.proxy, '_load_working_proxy_pool', return_value=proxies):
            first = service._pick_proxy(settings)
            for _ in range(9):
                service._record_runtime_proxy_result(settings, first, True)
                self.assertEqual(service._pick_proxy(settings), first)
            service._record_runtime_proxy_result(settings, first, True)
            second = service._pick_proxy(settings)

        self.assertNotEqual(second, first)
        self.assertEqual(settings['_runtime_current_proxy_requests'], 0)
        self.assertEqual(service._runtime_proxy_snapshot(settings)['rotation_count'], 1)

    def test_proxy_error_rotates_immediately(self):
        proxies = ['http://proxy-one:8080', 'http://proxy-two:8080']
        settings = {
            'use_proxy_pool': True,
            'proxy_max_requests_per_run': 10,
            'proxy_cooldown_sec': 3600,
        }
        with (
            patch.object(service.proxy, '_load_working_proxy_pool', return_value=proxies),
            patch.object(service.proxy, '_quarantine_proxy'),
        ):
            first = service._pick_proxy(settings)
            service._mark_runtime_proxy_bad(settings, first, 'HTTP 403 Avito access limited')
            second = service._pick_proxy(settings)

        self.assertNotEqual(second, first)
        self.assertEqual(settings['_runtime_current_proxy_requests'], 0)

    def test_empty_reply_is_treated_as_transient_proxy_error(self):
        error = RuntimeError('Failed to perform, curl: (52) Empty reply from server')
        self.assertTrue(service._is_transient_proxy_error(error))

    def test_worker_paths_are_isolated_and_account_one_is_backward_compatible(self):
        first = service._worker_paths('account_1')
        second = service._worker_paths('account_2')
        third = service._worker_paths('account_3')
        self.assertEqual(first['_proxy_list_path'], service.PROXY_LIST_PATH)
        self.assertNotEqual(first['_proxy_list_path'], second['_proxy_list_path'])
        self.assertNotEqual(second['_proxy_list_path'], third['_proxy_list_path'])
        self.assertNotEqual(first['_checkpoint_path'], second['_checkpoint_path'])
        self.assertNotEqual(second['_checkpoint_path'], third['_checkpoint_path'])

    def test_worker_profiles_accept_new_isolated_accounts(self):
        profiles = service._normalize_worker_profiles([
            {'id': 'account_3', 'enabled': True, 'user_agent': 'test-agent'},
            {'id': '../account_4', 'enabled': True},
        ])
        self.assertEqual([item['id'] for item in profiles], ['account_1', 'account_2', 'account_3'])
        self.assertEqual(len({item['proxy_pool_id'] for item in profiles}), 3)
        self.assertTrue(profiles[2]['enabled'])
        self.assertEqual(profiles[2]['user_agent'], 'test-agent')

    def test_worker_paths_reject_unsafe_dynamic_id(self):
        with self.assertRaises(ValueError):
            service._worker_paths('../account_3')

    def test_public_settings_never_return_cookie_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            secret_path = Path(tmp) / 'secrets.json'
            secret_path.write_text(json.dumps({'account_1': 'private-cookie', 'account_3': 'third-private-cookie'}), encoding='utf-8')
            settings = service._normalize_read_settings({
                'cookies': 'legacy-private-cookie',
                'worker_profiles': [*service.DEFAULT_WORKER_PROFILES, {'id': 'account_3'}],
            })
            with patch.object(service.constants, 'ACCOUNT_SECRETS_PATH', secret_path):
                public = service._public_settings(settings)
            self.assertEqual(public['cookies'], '')
            self.assertNotIn('private-cookie', json.dumps(public))
            self.assertTrue(public['worker_profiles'][0]['cookies_configured'])
            self.assertTrue(public['worker_profiles'][2]['cookies_configured'])


if __name__ == '__main__':
    unittest.main()
