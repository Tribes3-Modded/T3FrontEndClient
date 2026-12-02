"""Player identity by key pair, shared by host and client (T3BackEndServer#205, #204).

Each player has one Ed25519 key pair, made once by the Starter and kept in the player's profile. Their
player id is the fingerprint of the public key, the same on every server, so stats, ranked play and bans
carry across the server group without a master server.

Login: the server issues a random single-use challenge; the Starter signs a message that names that server
and the challenge, so a signature cannot be replayed on another server or reused later. Servers keep only
public keys.

Ed25519 is the RFC 8032 reference algorithm in pure Python, so it runs unchanged on Windows and Linux
clients and hosts with no extra package. One signature per login keeps its speed irrelevant.
"""
import hashlib
import json
import os
import re
import secrets
from pathlib import Path

FORMAT = 1
LOGIN_CONTEXT = b'phoenix-player-login-v1\n'
CHALLENGE = re.compile(r'[0-9a-f]{64}')
PLAYER_ID = re.compile(r'[0-9a-f]{32}')
AUTHORITY = re.compile(r'[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?:[0-9]{1,5}')
IDENTITY_FILE = 'player-identity.json'

# --- Ed25519 (RFC 8032, section 6 reference) --------------------------------------------------------------

_P = 2 ** 255 - 19
_Q = 2 ** 252 + 27742317777372353535851937790883648493


def _inv(x):
    return pow(x, _P - 2, _P)


_D = -121665 * _inv(121666) % _P
_SQRT_M1 = pow(2, (_P - 1) // 4, _P)


def _sha512_modq(data):
    return int.from_bytes(hashlib.sha512(data).digest(), 'little') % _Q


def _add(a, b):
    x = (a[1] - a[0]) * (b[1] - b[0]) % _P
    y = (a[1] + a[0]) * (b[1] + b[0]) % _P
    c = 2 * a[3] * b[3] * _D % _P
    z = 2 * a[2] * b[2] % _P
    e, f, g, h = y - x, z - c, z + c, y + x
    return e * f % _P, g * h % _P, f * g % _P, e * h % _P


def _mul(scalar, point):
    result = (0, 1, 1, 0)
    while scalar > 0:
        if scalar & 1:
            result = _add(result, point)
        point = _add(point, point)
        scalar >>= 1
    return result


def _equal(a, b):
    return (a[0] * b[2] - b[0] * a[2]) % _P == 0 and (a[1] * b[2] - b[1] * a[2]) % _P == 0


def _recover_x(y, sign):
    if y >= _P:
        return None
    x2 = (y * y - 1) * _inv(_D * y * y + 1)
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P:
        x = x * _SQRT_M1 % _P
    if (x * x - x2) % _P:
        return None
    if (x & 1) != sign:
        x = _P - x
    return x


_GY = 4 * _inv(5) % _P
_GX = _recover_x(_GY, 0)
_G = (_GX, _GY, 1, _GX * _GY % _P)


def _compress(point):
    zinv = _inv(point[2])
    x, y = point[0] * zinv % _P, point[1] * zinv % _P
    return (y | ((x & 1) << 255)).to_bytes(32, 'little')


def _decompress(data):
    if len(data) != 32:
        return None
    y = int.from_bytes(data, 'little')
    sign, y = y >> 255, y & ((1 << 255) - 1)
    x = _recover_x(y, sign)
    return None if x is None else (x, y, 1, x * y % _P)


def _expand(seed):
    if len(seed) != 32:
        raise ValueError('An Ed25519 private key seed is 32 bytes.')
    digest = hashlib.sha512(seed).digest()
    scalar = int.from_bytes(digest[:32], 'little')
    scalar &= (1 << 254) - 8
    scalar |= 1 << 254
    return scalar, digest[32:]


def public_key(seed):
    return _compress(_mul(_expand(seed)[0], _G))


def sign(seed, message):
    scalar, prefix = _expand(seed)
    public = _compress(_mul(scalar, _G))
    r = _sha512_modq(prefix + message)
    encoded_r = _compress(_mul(r, _G))
    s = (r + _sha512_modq(encoded_r + public + message) * scalar) % _Q
    return encoded_r + s.to_bytes(32, 'little')


def verify(public, message, signature):
    if not isinstance(public, bytes) or not isinstance(signature, bytes) or len(public) != 32 or len(signature) != 64:
        return False
    point_a, point_r = _decompress(public), _decompress(signature[:32])
    if point_a is None or point_r is None:
        return False
    s = int.from_bytes(signature[32:], 'little')
    if s >= _Q:
        return False
    h = _sha512_modq(signature[:32] + public + message)
    return _equal(_mul(s, _G), _add(point_r, _mul(h, point_a)))


# --- Player identity ----------------------------------------------------------------------------------------

def player_id(public):
    """A player's id on every server: the first 128 bits of the public key's SHA-256, as hex."""
    return hashlib.sha256(public).hexdigest()[:32]


def new_challenge():
    return secrets.token_hex(32)


def login_message(authority, challenge):
    """What the Starter signs: it names this server and the challenge, so it is useless anywhere else."""
    if not isinstance(authority, str) or not AUTHORITY.fullmatch(authority):
        raise ValueError('Invalid server address for login.')
    if not isinstance(challenge, str) or not CHALLENGE.fullmatch(challenge):
        raise ValueError('Invalid login challenge.')
    return LOGIN_CONTEXT + authority.encode('ascii') + b'\n' + challenge.encode('ascii')


def login_request(seed, authority, challenge):
    """The JSON body a Starter posts to log in."""
    public = public_key(seed)
    return {'format': FORMAT, 'publicKey': public.hex(), 'challenge': challenge,
            'signature': sign(seed, login_message(authority, challenge)).hex()}


def check_login(request, authority, challenge):
    """The player id of a valid login for this server and challenge; ValueError otherwise."""
    if (not isinstance(request, dict) or set(request) != {'format', 'publicKey', 'challenge', 'signature'}
            or request['format'] != FORMAT or request['challenge'] != challenge):
        raise ValueError('Invalid login request.')
    try:
        public, signature = bytes.fromhex(request['publicKey']), bytes.fromhex(request['signature'])
    except (TypeError, ValueError) as exc:
        raise ValueError('Invalid login request.') from exc
    if not verify(public, login_message(authority, challenge), signature):
        raise ValueError('The login signature does not match.')
    return player_id(public)


def load_or_create(folder):
    """This player's key seed from their profile folder, made on first use. Never sent anywhere."""
    path = Path(folder) / IDENTITY_FILE
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        seed = bytes.fromhex(data['seed'])
        if data.get('format') == FORMAT and len(seed) == 32:
            return seed
        raise ValueError
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError(f'{path} is damaged; restore it from a backup to keep this player identity.') from exc
    Path(folder).mkdir(parents=True, exist_ok=True)
    seed = secrets.token_bytes(32)
    temporary = path.with_name(path.name + '.' + secrets.token_hex(6) + '.tmp')
    temporary.write_text(json.dumps({'format': FORMAT, 'seed': seed.hex()}) + '\n', encoding='utf-8')
    os.replace(temporary, path)
    return seed
