"""Exercise certificate retry on real HTTPS handshakes before any application request."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import ssl
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.error import URLError
from urllib.request import Request, build_opener

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from community_transport import PinnedHTTPSConnection
from release_installs import InstallError, store_fetch
from starter_tls import StarterHTTPSHandler, default_context


def certificate(subject, key, issuer, signer, *, start, stop, ca):
    builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer)
               .public_key(key.public_key()).serial_number(x509.random_serial_number())
               .not_valid_before(start).not_valid_after(stop)
               .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
               .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
               .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signer.public_key()), critical=False)
               .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
                                            key_encipherment=not ca, data_encipherment=False,
                                            key_agreement=False, key_cert_sign=ca, crl_sign=ca,
                                            encipher_only=False, decipher_only=False), critical=True))
    if not ca:
        builder = builder.add_extension(x509.SubjectAlternativeName([x509.DNSName('localhost')]), critical=False)
    return builder.sign(signer, hashes.SHA256()).public_bytes(serialization.Encoding.PEM)


class StarterTLSTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        root = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Starter test root')])
        leaf_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        leaf = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'localhost')])
        now = datetime.now(timezone.utc)
        cls.public_root = certificate(root, root_key, root, root_key,
                                      start=now-timedelta(days=30), stop=now+timedelta(days=30), ca=True)
        cls.expired_root = certificate(root, root_key, root, root_key,
                                       start=now-timedelta(days=30), stop=now-timedelta(days=1), ca=True)
        leaf_pem = certificate(leaf, leaf_key, root, root_key,
                               start=now-timedelta(days=1), stop=now+timedelta(days=30), ca=False)
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        chain, key = Path(folder.name) / 'chain.crt', Path(folder.name) / 'fixture-key.pem'
        chain.write_bytes(leaf_pem)
        key.write_bytes(leaf_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption()))
        cls.server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        cls.server_context.load_cert_chain(chain, key)

    def setUp(self):
        requests = self.requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                requests.append(self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'content store object')

            def do_POST(self):
                requests.append(self.rfile.read(int(self.headers['Content-Length'])))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'accepted')

        self.server = HTTPServer(('127.0.0.1', 0), Handler)
        self.server.socket = self.server_context.wrap_socket(self.server.socket, server_side=True)
        worker = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(worker.join, 3)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_port

    def context(self, roots):
        return ssl.create_default_context(cadata=roots.decode('ascii'))

    def fetch(self, context, host='localhost'):
        req = Request(f'https://{host}:{self.port}/', data=b'one operation')
        with build_opener(StarterHTTPSHandler(context=context)).open(req, timeout=2) as response:
            return response.read()

    def test_expired_os_root_fails_before_application_traffic(self):
        with self.assertRaises(URLError) as error:
            self.fetch(self.context(self.expired_root))
        self.assertIsInstance(error.exception.reason, ssl.SSLCertVerificationError)
        self.assertIn('expired', str(error.exception.reason).lower())
        self.assertEqual(self.requests, [])

    def test_https_fallback_can_recover_but_sends_http_only_once(self):
        primary, public = self.context(self.expired_root), self.context(self.public_root)
        with patch('starter_tls.ssl.create_default_context', return_value=primary), \
                patch('starter_tls.public_context', return_value=public):
            context = default_context()
            self.assertEqual(self.fetch(context), b'accepted')
        self.assertEqual(self.requests, [b'one operation'])

    def test_release_store_retries_and_keeps_certificate_guidance(self):
        primary, public = self.context(self.expired_root), self.context(self.public_root)
        with patch('starter_tls.ssl.create_default_context', return_value=primary), \
                patch('starter_tls.public_context', return_value=public):
            self.assertEqual(store_fetch(f'https://localhost:{self.port}/asset', 64), b'content store object')
            with self.assertRaisesRegex(InstallError, 'ISRG Root X1'):
                store_fetch(f'https://127.0.0.1:{self.port}/asset', 64)
        self.assertEqual(self.requests, ['/asset'])

    def test_pinned_https_fallback_still_checks_hostname(self):
        primary = self.context(self.expired_root)
        public = self.context(self.public_root)
        primary.starter_public_fallback = lambda: public
        with closing(PinnedHTTPSConnection('localhost', self.port, '127.0.0.1', context=primary, timeout=2)) as conn:
            conn.request('POST', '/', body=b'pinned')
            self.assertEqual(conn.getresponse().read(), b'accepted')
        with closing(PinnedHTTPSConnection('wrong.invalid', self.port, '127.0.0.1', context=primary, timeout=2)) as conn:
            with self.assertRaises(ssl.SSLCertVerificationError):
                conn.request('POST', '/', body=b'would be unsafe')
        self.assertEqual(self.requests, [b'pinned'])

    def test_healthy_platform_root_wins_and_wrong_names_still_fail(self):
        primary = self.context(self.public_root)
        primary.starter_public_fallback = lambda: self.fail('Healthy platform trust must work alone.')
        self.assertEqual(self.fetch(primary), b'accepted')
        public = self.context(self.public_root)
        primary.starter_public_fallback = lambda: public
        with self.assertRaises(URLError) as error:
            self.fetch(primary, host='127.0.0.1')
        self.assertIsInstance(error.exception.reason, ssl.SSLCertVerificationError)
        self.assertEqual(self.requests, [b'one operation'])