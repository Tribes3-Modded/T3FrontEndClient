"""Windows Starter TLS. Keep platform trust first and fall back during the handshake only."""
from functools import lru_cache
import http.client
import os
from pathlib import Path
import ssl
from urllib.request import HTTPSHandler

EMBEDDED_ROOTS = None  # The signed legacy bridge can carry the same reviewed roots inline.
BUNDLE = Path(__file__).resolve().parent / 'third_party' / 'certifi' / 'ca-bundle.crt'


@lru_cache(maxsize=1)
def public_context():
    if os.name != 'nt':
        return None
    if EMBEDDED_ROOTS is not None:
        return ssl.create_default_context(cadata=EMBEDDED_ROOTS)
    if BUNDLE.is_file():
        return ssl.create_default_context(cafile=str(BUNDLE))
    return None


def default_context():
    context = ssl.create_default_context()
    context.starter_public_fallback = public_context
    return context


class StarterHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        primary = self._context
        try:
            super().connect()
        except ssl.SSLCertVerificationError:
            factory = getattr(primary, 'starter_public_fallback', None)
            fallback = factory() if factory is not None else None
            if fallback is None:
                raise
            # close() would also reset http.client's unsent request state.
            if self.sock is not None:
                self.sock.close()
                self.sock = None
            self._context = fallback
            try:
                super().connect()
            finally:
                self._context = primary


class StarterHTTPSHandler(HTTPSHandler):
    def __init__(self, *, context=None):
        super().__init__(context=context if context is not None else default_context())

    def https_open(self, request):
        return self.do_open(StarterHTTPSConnection, request, context=self._context)
