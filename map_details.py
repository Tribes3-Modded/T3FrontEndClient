"""Map credits and details in the Starter (T3FrontEndClient#273).

The host lists each map's credit and a short description under the capabilities key ``mapInfo``
({id: {kind, author, credit, sha256, description_short}}, built by the shared map_info.summary). When it also
advertises ``mapInfoRequest``, the full map-info.json (POST /api/map-info {"map": id}) fills the details view.

Nothing here can stop a map from listing or launching: a missing or invalid entry is simply not shown, and the
Starter never makes up a studio name. A custom map without a credit says it has an unknown author.
"""
import re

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
