"""The content store's public addresses (T3BackEndServer#277).

The store is one Cloudflare R2 bucket. Its custom domain is cached at Cloudflare's edge near each player, so the
Starter reads through it first. The bucket's original ``r2.dev`` address stays on, so older Starters and hosts that
still advertise it keep working, and the Starter falls back to it if the custom domain cannot be reached.
"""
import urllib.request
from urllib.parse import urlsplit

PRIMARY = 'https://store.phoenixrises.gg'
LEGACY = 'https://pub-f5d447e676c24ecbaec39503979ceabe.r2.dev'
_ORIGINS = {PRIMARY: LEGACY, LEGACY: PRIMARY}


def _origin(url):
    parts = urlsplit(url)
    return f'{parts.scheme}://{(parts.hostname or "").lower()}' if parts.port in (None, 443) else None


def preferred(url):
    """url with the bucket's r2.dev origin replaced by the cached custom domain; any other url is unchanged."""
    origin = _origin(url)
    return PRIMARY + url[len(origin):] if origin == LEGACY else url


def candidates(url):
    """The addresses to try for url, in order: the custom domain, then r2.dev. Other stores are tried as given."""
    first = preferred(url)
    origin = _origin(first)
    return [first, LEGACY + first[len(origin):]] if origin == PRIMARY else [first]


def fallback_open(open_request):
    """Wrap a urllib-style opener: a request to the custom domain that fails is sent once more to r2.dev.

    The answer from r2.dev, or its error, is what the caller sees, so its own retry and busy handling still apply."""
    def opener(request, *args, **kwargs):
        url = request.full_url if isinstance(request, urllib.request.Request) else request
        urls = candidates(url)
        if len(urls) == 1:
            return open_request(request, *args, **kwargs)
        first = _with_url(request, urls[0])
        try:
            return open_request(first, *args, **kwargs)
        except OSError:  # URLError, HTTPError and timeouts are all OSError
            return open_request(_with_url(request, urls[1]), *args, **kwargs)
    return opener


def _with_url(request, url):
    if not isinstance(request, urllib.request.Request):
        return url
    if request.full_url == url:
        return request
    return urllib.request.Request(url, data=request.data, headers=dict(request.header_items()),
                                  method=request.get_method())
