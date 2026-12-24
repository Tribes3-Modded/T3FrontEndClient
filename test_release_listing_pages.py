"""The release lookup reads past GitHub's first page until both channels are found (T3FrontEndClient#782)."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
from datetime import date, timedelta
import json
import unittest
import unittest.mock
from urllib.error import HTTPError

import linux_release as linux
import release_channel as rc
import release_installs as ri

STABLE = 'v2026.12.16.008'


def release(tag, *, linux_record=False):
    assets = [{'name': linux.INSTALL_RECORD, 'state': 'uploaded'}] if linux_record else []
    return {'tag_name': tag, 'prerelease': tag.startswith('test-'), 'draft': False, 'assets': assets}


def beta_releases(count, *, linux_record=False):
    """``count`` test releases, newest first, all newer than STABLE."""
    first = date(2027, 1, 1)
    return [release(f'test-v{first + timedelta(days=n):%Y.%m.%d}.001', linux_record=linux_record)
            for n in range(count)][::-1]


class Pages:
    """GitHub's release listing in pages of rc.PAGE_SIZE, newest first, with the pages asked for."""

    def __init__(self, releases, *, fail_from=None, error=None):
        self.releases, self.fail_from, self.error, self.asked = releases, fail_from, error, []

    def __call__(self, page):
        self.asked.append(page)
        if self.fail_from is not None and page >= self.fail_from:
            raise self.error
        start = (page - 1) * rc.PAGE_SIZE
        return json.dumps(self.releases[start:start + rc.PAGE_SIZE]).encode()


def rate_limited():
    return HTTPError(rc.RELEASES_API, 403, 'rate limit exceeded', {}, None)


class ReleaseListingPages(unittest.TestCase):
    def test_stable_beyond_the_first_page_is_found(self):
        tests = beta_releases(130)
        pages = Pages(tests + [release(STABLE)])
        listing = lambda: rc.github_listing(fetch_page=pages)  # noqa: E731
        self.assertEqual(rc.needed_release('stable', listing=listing), STABLE)
        self.assertEqual(rc.needed_release('test', listing=listing), tests[0]['tag_name'])
        self.assertEqual(pages.asked[:2], [1, 2])

    def test_one_request_when_both_channels_are_on_the_first_page(self):
        pages = Pages(beta_releases(30) + [release(STABLE)] + beta_releases(200))
        self.assertEqual(rc.newest_tag('stable', rc.github_listing(fetch_page=pages)), STABLE)
        self.assertEqual(pages.asked, [1])

    def test_the_lookup_stops_at_the_page_limit(self):
        pages = Pages(beta_releases(rc.PAGE_SIZE * (rc.MAX_PAGES + 2)))
        self.assertIsNone(rc.newest_tag('stable', rc.github_listing(fetch_page=pages)))
        self.assertEqual(pages.asked, list(range(1, rc.MAX_PAGES + 1)))
        self.assertEqual(rc.needed_release('stable', listing=lambda: rc.github_listing(fetch_page=pages)), ri.STABLE)

    def test_a_rate_limit_on_a_later_page_keeps_what_was_read(self):
        tests = beta_releases(130)
        pages = Pages(tests + [release(STABLE)], fail_from=2, error=rate_limited())
        listing = rc.github_listing(fetch_page=pages)
        self.assertEqual(rc.newest_tag('test', listing), tests[0]['tag_name'])
        self.assertIsNone(rc.newest_tag('stable', listing))  # needed_release then asks for GitHub's newest stable
        self.assertEqual(pages.asked, [1, 2])

    def test_a_rate_limit_on_the_first_page_is_an_error_the_switch_handles(self):
        pages = Pages([release(STABLE)], fail_from=1, error=rate_limited())
        with self.assertRaises(OSError):
            rc.needed_release('stable', listing=lambda: rc.github_listing(fetch_page=pages))

    def test_no_network_is_an_error_the_switch_handles(self):
        pages = Pages([], fail_from=1, error=OSError('GitHub is unreachable.'))
        with self.assertRaises(OSError):
            rc.github_listing(fetch_page=pages)
        self.assertEqual(pages.asked, [1])

    def test_the_default_lookup_reads_pages_through_the_release_page_fetcher(self):
        pages = Pages(beta_releases(130) + [release(STABLE)])
        with unittest.mock.patch.object(rc, '_release_page', pages):
            self.assertEqual(rc.needed_release('stable'), STABLE)
        self.assertEqual(pages.asked[:2], [1, 2])


class LinuxListingPages(unittest.TestCase):
    def test_a_stable_release_without_a_linux_record_does_not_end_the_lookup(self):
        newer = [release(STABLE.replace('008', '009'))]  # no Linux install record
        pages = Pages(newer + beta_releases(rc.PAGE_SIZE - 1, linux_record=True)
                      + [release(STABLE, linux_record=True)])
        with unittest.mock.patch.object(rc, '_release_page', pages):
            listing = linux.linux_listing()
        self.assertEqual(pages.asked, [1, 2])
        self.assertEqual(linux.newest_linux_tag('stable', listing), STABLE)

    def test_linux_switch_reads_the_paged_listing_by_default(self):
        self.assertIs(linux.switch_channel.__kwdefaults__['listing'], linux.linux_listing)


if __name__ == '__main__':
    unittest.main()
