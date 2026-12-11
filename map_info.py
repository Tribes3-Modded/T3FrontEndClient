"""Map info: lua/<id>/map-info.json beside a map's map.json (T3FrontEndClient#273).

Everything the source map says about itself, as the Map Tool parsed it: the credit to its original author, display
name, description, quote, game types, planet, terrain, sky, source, permission notice, the raw comment header and
briefing, game-specific extras and ``source_version``, the source map's own edition (T2 author or pack edition such
as Stock, TWL or nef; TA patch or release such as June 2012). ``format`` is required; every other field is optional.

Each listed map's name, game and source version also go to capabilities ``mapListing`` (``listing_block``), so the
Starter can list every map the same way without fetching each file. It is a key of its own: released Starters drop a
``mapInfo`` entry that carries any key they do not know.

Release order for a new field: hosts first. ``validate`` rejects unknown fields, and a host that rejects a file logs
it and serves the map without its map info (the map still lists and launches), so the Map Tool writes a new field
only once every host runs the contract that accepts it.

Shared by the host and the client (shared-contracts.json); the Map Tool keeps its own copy of the same rules.
map.json itself never changes: current hosts reject unknown map.json keys.
"""
import hashlib
import json
import re
from collections import namedtuple

FORMAT = 1
FILE_NAME = 'map-info.json'
MAX_BYTES = 64 * 1024  # the file is served as is, within the Starter's 65,536-byte response limit
REQUEST_VERSION = 1  # capabilities mapInfoRequest: POST /api/map-info {"map": id} returns the file's bytes
LISTING_VERSION = 1  # capabilities mapListingVersion: the shape of a mapListing entry
KINDS = ('community', 'stock', 'studio', 'unknown')
GAMES = ('T1', 'T2', 'TA', 'TV', 'T3')  # T3: original maps made for TRIBES 3
NOTICE_CLASSES = ('explicit_permission_granted', 'no_notice')
CREDIT_UNKNOWN = 'Author unknown, contact us to claim credit.'
STOCK_AUTHORS = {'T1': 'Dynamix (Starsiege: Tribes)', 'T2': 'Dynamix (Tribes 2)'}
STUDIO_AUTHORS = {'TA': 'Hi-Rez Studios (Tribes: Ascend)', 'TV': 'Hi-Rez Studios (Tribes: Vengeance)'}
COMMUNITY_ONLY = {'T3'}  # original T3 maps credit their own author: no stock or studio original exists
SHORT = 160
SUMMARY_BYTES = 24 * 1024  # capabilities budget: released Starters reject any response over 64 KiB
LISTING_BYTES = 16 * 1024  # mapListing's share of the same 64 KiB

TEXT_CAPS = {'display_name': 80, 'source_version': 40, 'description': 2000, 'quote': 2000, 'quote_by': 160,
             'planet': 120, 'terrain': 120, 'sky': 120, 'source_file': 240, 'comment_header': 16000, 'briefing': 16000}
FIELDS = {'format', 'credit', 'game_types', 'source_game', 'notice', 'extra', 'truncated', *TEXT_CAPS}
CREDIT_KEYS = {'kind', 'author', 'credit', 'source'}
GAME_TYPE = re.compile(r'[A-Za-z0-9 _-]{1,32}')
EXTRA_KEY = re.compile(r'(t1|t2|ta|tv|t3)\.[A-Za-z0-9_.-]{1,61}')
PATH = re.compile(r'[A-Za-z0-9_.-]{1,80}')
CONTROL = re.compile(r'[\x00-\x08\x0b-\x1f\x7f]')
STORE_VERSION = re.compile(r'\d{4}\.\d{2}\.\d{2}\.\d{3}')  # content store version: YYYY.MM.DD.NNN
TORQUE_TAG = re.compile(r'<(?:/?[a-zA-Z]+(?::[^<>]*)?|spush|spop)>')


class MapInfoError(ValueError):
    pass


# A loaded file: the validated document, the exact bytes a host serves and their SHA-256.
Loaded = namedtuple('Loaded', 'doc raw sha256')


def strip_torque(text):
    """Torque markup (<color:..>, <just:center>, <spush>...) and stray control characters removed."""
    return CONTROL.sub('', TORQUE_TAG.sub('', text)).strip()


def credit_text(kind, author, game=None):
    """The in-game credit line for a kind and author (stock and studio name the original studio)."""
    if kind == 'unknown':
        return CREDIT_UNKNOWN
    if game in COMMUNITY_ONLY and kind in ('stock', 'studio'):
        raise MapInfoError(f'A {game} map credits its community author: it has no {kind} original.')
    if kind == 'stock':
        author = STOCK_AUTHORS.get(game, author)
    elif kind == 'studio':
        author = STUDIO_AUTHORS.get(game, author)
    if kind not in KINDS or not isinstance(author, str) or not author.strip():
        raise MapInfoError('A credit needs a kind and, unless unknown, an author.')
    return f'Original map by {author.strip()}'


def _text(value, cap, *, required=False):
    return (isinstance(value, str) and len(value) <= cap and not CONTROL.search(value)
            and (bool(value.strip()) if required else True))


def validate(doc):
    """Return doc after checking every rule; raise MapInfoError otherwise."""
    if not isinstance(doc, dict) or doc.get('format') != FORMAT or type(doc['format']) is not int:
        raise MapInfoError('Map info needs "format": 1.')
    unknown = set(doc) - FIELDS
    if unknown:
        raise MapInfoError(f'Unknown map info fields: {", ".join(sorted(unknown))}')
    for field, cap in TEXT_CAPS.items():
        if field in doc and not _text(doc[field], cap, required=field in ('display_name', 'source_version')):
            raise MapInfoError(f'Invalid map info {field}.')
    credit = doc.get('credit')
    if credit is not None:
        if (not isinstance(credit, dict) or set(credit) != CREDIT_KEYS or credit['kind'] not in KINDS
                or not _text(credit['credit'], SHORT, required=True) or not _text(credit['source'], 160)):
            raise MapInfoError('Invalid map info credit.')
        author = credit['author']
        if credit['kind'] == 'unknown':
            if author is not None or credit['credit'] != CREDIT_UNKNOWN:
                raise MapInfoError('An unknown author has a null author and the claim-credit line.')
        elif not _text(author, 80, required=True):
            raise MapInfoError('Invalid map info credit author.')
    if 'source_game' in doc and doc['source_game'] not in GAMES:
        raise MapInfoError('Invalid map info source_game.')
    if doc.get('source_game') in COMMUNITY_ONLY and (credit or {}).get('kind') in ('stock', 'studio'):
        raise MapInfoError(f'A {doc["source_game"]} map credits its community author: it has no stock or studio original.')
    types = doc.get('game_types', [])
    if (not isinstance(types, list) or len(types) > 16
            or any(not isinstance(item, str) or not GAME_TYPE.fullmatch(item) for item in types)):
        raise MapInfoError('Invalid map info game_types.')
    notice = doc.get('notice')
    if notice is not None and (not isinstance(notice, dict) or not notice.keys() <= {'class', 'year'}
                               or notice.get('class', 'no_notice') not in NOTICE_CLASSES
                               or ('year' in notice and not _text(notice['year'], 40))):
        raise MapInfoError('Invalid map info notice.')
    extra = doc.get('extra', {})
    if (not isinstance(extra, dict) or len(extra) > 128
            or any(not EXTRA_KEY.fullmatch(key) or not _text(value, 4000) for key, value in extra.items())):
        raise MapInfoError('Invalid map info extra.')
    truncated = doc.get('truncated', [])
    if (not isinstance(truncated, list) or len(truncated) > 256
            or any(not isinstance(path, str) or len(path) > 80
                   or not all(PATH.fullmatch(part) for part in path.split('.')) for path in truncated)):
        raise MapInfoError('Invalid map info truncated list.')
    return doc


def load(raw):
    """Parse and validate the bytes of a map-info.json."""
    if not isinstance(raw, (bytes, bytearray)) or len(raw) > MAX_BYTES:
        raise MapInfoError('Map info is missing or larger than 64 KiB.')

    def pairs(items):
        result = dict(items)
        if len(result) != len(items):
            raise MapInfoError('Duplicate key in map info.')
        return result
    try:
        doc = json.loads(raw.decode('utf-8'), object_pairs_hook=pairs)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MapInfoError('Map info is not valid UTF-8 JSON.') from exc
    return validate(doc)


def load_entry(raw):
    """Validate a file's bytes and keep them with their SHA-256 (what the host serves and summarises)."""
    raw = bytes(raw)
    return Loaded(load(raw), raw, hashlib.sha256(raw).hexdigest())


def summary(doc, sha256=None, *, short=True):
    """The small capabilities entry: kind, author, credit, sha256 of the file and (optionally) description_short."""
    credit = doc.get('credit') or {}
    entry = {'kind': credit.get('kind'), 'author': credit.get('author'), 'credit': credit.get('credit')}
    if sha256 is not None:
        entry['sha256'] = sha256
    if short and doc.get('description'):
        text = ' '.join(doc['description'].split())
        entry['description_short'] = text if len(text) <= SHORT else text[:SHORT - 1].rstrip() + '…'
    return entry


def capabilities_block(infos, log=None):
    """{id: summary} for {id: Loaded} within SUMMARY_BYTES: drops description_short first, then whole maps."""
    def size(block):
        return len(json.dumps(block, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
    ordered = sorted(infos, key=str.casefold)
    block = {ident: summary(infos[ident].doc, infos[ident].sha256) for ident in ordered}
    if size(block) <= SUMMARY_BYTES:
        return block
    block = {ident: summary(infos[ident].doc, infos[ident].sha256, short=False) for ident in ordered}
    dropped = []
    while block and size(block) > SUMMARY_BYTES:
        dropped.append(ordered.pop())
        block.pop(dropped[-1])
    if log is not None:
        log(f'Map info summaries trimmed to fit the capabilities budget: descriptions dropped'
            + (f', {len(dropped)} maps left out' if dropped else ''))
    return block


def listing(doc, version=None):
    """The capabilities mapListing entry: whichever of name, game and source_version the file gives, and the store
    version (YYYY.MM.DD.NNN) of a map installed from the content store. Retail, local and side-loaded maps have none."""
    entry = {'name': doc.get('display_name'), 'game': doc.get('source_game'),
             'source_version': doc.get('source_version'),
             'version': version if isinstance(version, str) and STORE_VERSION.fullmatch(version) else None}
    return {key: value for key, value in entry.items() if value is not None}


def listing_block(infos, log=None, versions=None):
    """{id: listing} for {id: Loaded} and {id: store version} within LISTING_BYTES; maps without any listing field
    are left out."""
    def size(block):
        return len(json.dumps(block, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))
    versions = versions or {}
    entries = {ident: listing(infos[ident].doc if ident in infos else {}, versions.get(ident))
               for ident in {*infos, *versions}}
    ordered = [ident for ident in sorted(entries, key=str.casefold) if entries[ident]]
    block = {ident: entries[ident] for ident in ordered}
    dropped = 0
    while block and size(block) > LISTING_BYTES:
        block.pop(ordered.pop())
        dropped += 1
    if dropped and log is not None:
        log(f'Map listing trimmed to fit the capabilities budget: {dropped} maps left out')
    return block
