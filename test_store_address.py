"""The Starter reads the store through its cached custom domain and falls back to r2.dev (T3BackEndServer#277)."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import sys
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / 'experimental' / 'direct-hosting' / 'src'))
import store_address as sa  # noqa: E402

FILE = '/files/' + 'a' * 64


class StoreAddressTest(unittest.TestCase):
    def test_the_bucket_address_prefers_the_custom_domain(self):
        self.assertEqual(sa.preferred(sa.LEGACY + FILE), sa.PRIMARY + FILE)
        self.assertEqual(sa.candidates(sa.LEGACY + FILE), [sa.PRIMARY + FILE, sa.LEGACY + FILE])
        self.assertEqual(sa.candidates(sa.PRIMARY + FILE), [sa.PRIMARY + FILE, sa.LEGACY + FILE])

    def test_other_stores_are_used_as_given(self):
        for url in ('https://store.example' + FILE, 'https://pub-other.r2.dev' + FILE, sa.LEGACY + ':8443' + FILE):
            with self.subTest(url=url):
                self.assertEqual(sa.candidates(url), [url])

    def test_a_failed_request_is_sent_once_more_to_r2_dev_with_its_headers(self):
        seen = []

        def opener(request, timeout=None):
            seen.append((request.full_url, request.get_header('Range'), timeout))
            if request.full_url.startswith(sa.PRIMARY):
                raise urllib.error.URLError('unreachable')
            return 'answer'

        request = urllib.request.Request(sa.LEGACY + FILE, headers={'Range': 'bytes=10-'})
        self.assertEqual(sa.fallback_open(opener)(request, timeout=5), 'answer')
        self.assertEqual(seen, [(sa.PRIMARY + FILE, 'bytes=10-', 5), (sa.LEGACY + FILE, 'bytes=10-', 5)])

    def test_the_custom_domain_answer_is_used_and_r2_dev_errors_reach_the_caller(self):
        calls = []

        def ok(request, **_):
            calls.append(request.full_url)
            return 'answer'
        self.assertEqual(sa.fallback_open(ok)(urllib.request.Request(sa.LEGACY + FILE)), 'answer')
        self.assertEqual(calls, [sa.PRIMARY + FILE])

        def busy(request, **_):
            raise urllib.error.HTTPError(request.full_url, 429, 'busy', {}, None)
        with self.assertRaises(urllib.error.HTTPError) as caught:
            sa.fallback_open(busy)(urllib.request.Request(sa.PRIMARY + FILE))
        self.assertEqual(caught.exception.url, sa.LEGACY + FILE)

    def test_the_server_list_falls_back_to_r2_dev(self):
        import group_connect
        import server_group
        tried = []

        def fetch(url, limit):
            tried.append(url)
            raise OSError('offline')
        with self.assertRaises(OSError):
            from tempfile import TemporaryDirectory
            with TemporaryDirectory() as root, TemporaryDirectory() as cache:
                group_connect.load_group(root, cache, fetch=fetch)
        self.assertEqual(tried, [group_connect.FALLBACK_REFRESH, sa.LEGACY + '/' + server_group.PATH])

    def test_release_installs_fall_back_to_r2_dev(self):
        import release_installs as ri
        tried = []

        def get(url, limit, *, github):
            tried.append(url)
            if url.startswith(sa.PRIMARY):
                raise OSError('unreachable')
            return b'data'
        original, ri._get = ri._get, get
        try:
            self.assertEqual(ri.store_fetch(sa.LEGACY + FILE, 10), b'data')
        finally:
            ri._get = original
        self.assertEqual(tried, [sa.PRIMARY + FILE, sa.LEGACY + FILE])


if __name__ == '__main__':
    unittest.main()
