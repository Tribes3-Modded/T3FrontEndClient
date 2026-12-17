"""Map credits and details in the Starter (T3FrontEndClient#273).

The host lists each map's credit and a short description under the capabilities key ``mapInfo``
({id: {kind, author, credit, sha256, description_short}}, built by the shared map_info.summary). When it also
advertises ``mapInfoRequest``, the full map-info.json (POST /api/map-info {"map": id}) fills the details view.

Nothing here can stop a map from listing or launching: a missing or invalid entry is simply not shown, and the
Starter never makes up a studio name. A custom map without a credit says it has an unknown author.
"""
from collections import Counter
import re

from community_maps import BY_ID, CAPTURE_THE_FLAG, MATCH_MODE_LABELS

import map_info

SHORT_CAP = 200  # description_short is cut to map_info.SHORT by the host; allow a little slack
CONTROL = re.compile(r'[\x00-\x08\x0b-\x1f\x7f]')
SUMMARY_KEYS = {'kind', 'author', 'credit', 'sha256', 'description_short'}
SHA = re.compile(r'[0-9a-f]{64}')


def _text(value, cap):
    return isinstance(value, str) and 0 < len(value) <= cap and not CONTROL.search(value)


def summary_entry(entry):
    """One checked mapInfo entry, or None. Unknown keys and bad values drop the entry, never the map."""
    if not isinstance(entry, dict) or not entry.keys() <= SUMMARY_KEYS:
        return None
    kind, author, credit = entry.get('kind'), entry.get('author'), entry.get('credit')
    if kind is None and author is None and credit is None:
        result = {}  # the map has info but no credit yet
    elif kind not in map_info.KINDS or not _text(credit, map_info.SHORT):
        return None
    elif kind == 'unknown':
        if author is not None or credit != map_info.CREDIT_UNKNOWN:
            return None
        result = {'kind': kind, 'author': None, 'credit': credit}
    elif not _text(author, 80):
        return None
    else:
        result = {'kind': kind, 'author': author, 'credit': credit}
    if 'sha256' in entry:
        if not isinstance(entry['sha256'], str) or not SHA.fullmatch(entry['sha256']):
            return None
        result['sha256'] = entry['sha256']
    short = entry.get('description_short')
    if short is not None:
        if not _text(short, SHORT_CAP):
            return None
        result['description_short'] = short
    return result


def summaries(caps):
    """{map id casefolded: checked entry} from the capabilities' mapInfo; {} when absent or malformed."""
    block = caps.get('mapInfo') if isinstance(caps, dict) else None
    if not isinstance(block, dict):
        return {}
    result = {}
    for ident, entry in block.items():
        checked = summary_entry(entry)
        if isinstance(ident, str) and checked is not None:
            result[ident.casefold()] = checked
    return result


def hover_text(entry):
    """The tooltip for a map row: its credit, then the short description. '' when there is nothing to say."""
    if not entry:
        return ''
    lines = [entry['credit']] if entry.get('credit') else []
    if entry.get('description_short'):
        lines.append(entry['description_short'])
    return '\n'.join(lines)


def can_request(caps):
    return isinstance(caps, dict) and caps.get('mapInfoRequest') == map_info.REQUEST_VERSION


def fetch(lobby, map_id):
    """The full, validated map-info.json of a listed map from the host (raises on any problem)."""
    return map_info.validate(lobby._request('map-info', {'map': map_id}))


GAME_NAMES = {'T1': 'Starsiege: Tribes', 'T2': 'Tribes 2', 'TA': 'Tribes: Ascend', 'TV': 'Tribes: Vengeance'}


def extra_label(key):
    """'t2.musicTrack' -> 'Music track'; 't1.CTFNotes' -> 'CTF notes'; 't1.mission_info' -> 'Mission info'."""
    text = re.sub(r'(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])', ' ', key.split('.', 1)[-1])
    words = [word if len(word) > 1 and word.isupper() else word.lower()
             for word in re.split(r'[._\s-]+', text) if word]
    if not words:
        return key
    return ' '.join([words[0][:1].upper() + words[0][1:], *words[1:]])


def details_sections(label, entry=None, doc=None):
    """[(heading, text)] for the details view: the full document when there is one, else the summary.

    ``doc`` must already have passed map_info.validate; ``entry`` is a summaries() value."""
    sections = []
    doc = doc or {}
    credit = (doc.get('credit') or {}).get('credit') or (entry or {}).get('credit')
    sections.append(('Credit', credit or 'No credit has been published for this map yet.'))
    source = (doc.get('credit') or {}).get('source')
    facts = [('Original name', doc.get('display_name')),
             ('Game', GAME_NAMES.get(doc.get('source_game'), doc.get('source_game'))),
             ('Source', source),
             ('Game types', ', '.join(doc.get('game_types', [])) or None),
             ('Planet', doc.get('planet')), ('Terrain', doc.get('terrain')), ('Sky', doc.get('sky'))]
    facts = '\n'.join(f'{name}: {value}' for name, value in facts if value and value != label)
    if facts:
        sections.append(('About', facts))
    description = doc.get('description') or (entry or {}).get('description_short')
    if description:
        sections.append(('Description', description))
    if doc.get('quote'):
        quote = doc['quote'] + (f"\n{doc['quote_by']}" if doc.get('quote_by') else '')
        sections.append(('Quote', quote))
    if doc.get('briefing'):
        sections.append(('Briefing', doc['briefing']))
    if doc.get('comment_header'):
        sections.append(('Original map notes', doc['comment_header']))
    for key, value in sorted((doc.get('extra') or {}).items()):
        if value.strip():
            sections.append((extra_label(key), value))
    if doc.get('truncated'):
        sections.append(('Note', 'Some original text was too long and has been shortened.'))
    return sections


AUTHOR_KEY = re.compile(r'^[A-Z]{1,3}_(?=.)')
GAME_SUFFIX = re.compile(r'[\s_-]*\(?(?<![A-Za-z0-9])T[123AV]\)?$')
VERSION_SUFFIX = re.compile(r'[\s._-]+v?\d{3}$', re.IGNORECASE)
CAMEL = re.compile(r'(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])')


def plain_name(text):
    """'DMW_TWLKatabatic_T2' -> 'TWL Katabatic'; 'Arx Novena (TA)' -> 'Arx Novena'. The id when nothing is left."""
    name = AUTHOR_KEY.sub('', text)
    for _ in range(2):  # the version and the game tag come in either order
        name = VERSION_SUFFIX.sub('', GAME_SUFFIX.sub('', name))
    name = name.replace('_', ' ').strip()
    if name and ' ' not in name:
        name = CAMEL.sub(' ', name)
    return name or text


LISTING_CHECKS = {
    'name': lambda value: _text(value, map_info.TEXT_CAPS['display_name']),
    'game': lambda value: value in map_info.GAMES,
    'source_version': lambda value: _text(value, map_info.TEXT_CAPS['source_version']),
    'version': lambda value: isinstance(value, str) and bool(map_info.STORE_VERSION.fullmatch(value)),
}


def listing_entry(entry):
    """The valid fields of one mapListing entry ({name, game, source_version, version}, each optional), or None.

    Unknown keys (fields a later host adds) and invalid values are skipped one by one, never the whole entry:
    the column simply falls back for that map."""
    if not isinstance(entry, dict):
        return None
    result = {key: entry[key] for key, check in LISTING_CHECKS.items() if key in entry and check(entry[key])}
    return result or None


def listings(caps):
    """{map id casefolded: checked entry} from capabilities mapListing; {} when absent, malformed or a newer shape."""
    if not isinstance(caps, dict) or caps.get('mapListingVersion') != map_info.LISTING_VERSION:
        return {}
    block = caps.get('mapListing')
    if not isinstance(block, dict):
        return {}
    result = {}
    for ident, entry in block.items():
        checked = listing_entry(entry)
        if isinstance(ident, str) and checked is not None:
            result[ident.casefold()] = checked
    return result


def is_store_version(text):
    return bool(map_info.STORE_VERSION.fullmatch(text))


STORE_HOST_STATUS = {'unreleased': 'Not released', 'unsupported': 'Host cannot install',
                     'waiting': 'Map in use', 'synced': 'Awaiting verified catalog', 'pending': 'Awaiting sync'}
STORE_REFUSAL_STATUS = {'storage': 'Refused · storage error', 'invalid': 'Refused · invalid release',
                        'install': 'Refused · install failed'}


def store_map_rows(rows, catalog):
    """Add display rows without changing the verified download or lobby catalog."""
    verified_rows = [row for row in rows if not row.get('store_only')]
    if catalog is None:
        return verified_rows
    present = {row['id'].casefold() for row in verified_rows}
    for identity, entry in catalog['entries'].items():
        if identity not in present:
            verified_rows.append({'id': entry['id'], 'label': entry['id'], 'store_only': True,
                                  'state': 'Unavailable from host', 'removable': False})
    return verified_rows


def store_map_columns(row, server_version, catalog):
    installed = 'Installed' if row.get('manifestHash') else ''
    if catalog is None:
        return '', installed
    entry = catalog['entries'].get(row['id'].casefold())
    if entry is None:
        return ('Local only' if installed and not catalog['stale'] else ''), installed
    version = entry['version']
    if catalog['stale']:
        return f'{version} · last seen', installed or 'Unknown'
    status = entry['status']
    if status == 'unreleased':
        return f'{version} · listed only', installed or STORE_HOST_STATUS[status]
    released = f'{version} · released'
    if status == 'refused':
        return released, STORE_REFUSAL_STATUS[entry['reason']]
    if installed and version == server_version and status in ('synced', 'pending'):
        return released, installed
    return released, STORE_HOST_STATUS[status]


def map_columns(row, listing=None):
    """The Maps panel's columns for one map row: {name, game, source_version, version}.

    They come from the host's mapListing entry when it has one. Older hosts and older maps fall back to the row
    label with the author key, game tag and version stripped, and to the row's game tag. The version is the store
    listing version (YYYY.MM.DD.NNN) when the host sends it, else the short manifest hash."""
    entry = listing or {}
    label = row.get('label') or row.get('id', '')
    return {
        'name': entry.get('name') or plain_name(label),
        'game': entry.get('game') or row.get('gameTag', ''),
        'source_version': entry.get('source_version', ''),
        'version': entry.get('version') or row.get('manifestHash', '')[:8],
    }


PICKER_GAME_VERSION = re.compile(r'(?:[\s_-]+|\s*\()(T[123AV]|CW)(?:\s+(v?\d{3,4}))?\)?$', re.IGNORECASE)
PICKER_EDITION = re.compile(r'(?:\s+|\s*\()(v?\d{3,4})\)?$', re.IGNORECASE)


def create_mode_labels(modes):
    """Offer modes with maps and keep the CTF default for older hosts."""
    modes = modes if isinstance(modes, dict) else {}
    advertised = {mode for mode, maps in modes.items() if isinstance(maps, list) and maps}
    if not isinstance(modes.get(CAPTURE_THE_FLAG), list):
        advertised.add(CAPTURE_THE_FLAG)
    return [label for mode, label in MATCH_MODE_LABELS.items() if mode in advertised]


def for_mode(available, modes, code):
    """The create-lobby maps for one match mode: only maps the server lists for it (capabilities lobbyModes).
    A server that lists no maps for the mode (older hosts) leaves the catalog as it is."""
    allowed = modes.get(code) if isinstance(modes, dict) else None
    if not isinstance(allowed, list):
        return available
    return [item for item in available if isinstance(item, dict) and item.get('id') in allowed]


def picker_labels(labels, caps):
    """Use checked Maps listing fields, with catalog labels as a fallback."""
    entries = listings(caps)
    columns = {}
    for identity, label in labels.items():
        definition = BY_ID.get(identity)
        retail = definition is not None and definition.native
        suffix = PICKER_GAME_VERSION.search(label)
        edition = suffix or PICKER_EDITION.search(label)
        game = suffix[1].upper() if suffix else ('T3' if retail else '')
        raw_name = label[:edition.start()].rstrip() if edition else label
        row = map_columns({'id': identity, 'label': raw_name or label, 'gameTag': game}, entries.get(identity.casefold()))
        version = suffix[2] if suffix else edition[1] if edition else None
        store = (entries.get(identity.casefold()) or {}).get('version') or ''
        export = 'v' + store.rsplit('.', 1)[1] if is_store_version(store) else None
        source = row['source_version'] or export or version or ('Retail' if retail else '—')
        columns[identity] = row['name'], row['game'] or '—', source

    choices = {identity: ' : '.join(fields) for identity, fields in columns.items()}
    counts = Counter(label.casefold() for label in choices.values())
    for identity, label in choices.items():
        if counts[label.casefold()] > 1:
            name, game, source = columns[identity]
            choices[identity] = f'{name} ({identity}) : {game} : {source}'
    if len(choices) != len({label.casefold() for label in choices.values()}):
        # Authored names can imitate the disambiguated names. The validated IDs are always unique.
        return {identity: f'{identity} : {game} : {source}' for identity, (_, game, source) in columns.items()}
    return choices


def matches(query, row, columns):
    """Search by friendly name, the raw id or the row label, ignoring case."""
    query = query.strip().casefold()
    if not query:
        return True
    return any(query in text.casefold() for text in (columns['name'], row.get('id', ''), row.get('label', '')))


SORT_FIELDS = {'name': 'name', 'game': 'game', 'source': 'source_version',
               'version': 'version', 'store': 'store', 'server': 'server'}


def sort_key(column, row, columns, descending=False):
    """The Maps table's sort key for one row. Blank source versions and hash-only versions go last either way."""
    if column == 'size':
        return row.get('bytes', -1), row.get('id', '')
    text = columns[SORT_FIELDS[column]] if column in SORT_FIELDS else row.get('state', '')
    missing = not text or (column == 'version' and not is_store_version(text))
    return missing != descending, text.casefold(), columns['name'].casefold(), row.get('id', '')
