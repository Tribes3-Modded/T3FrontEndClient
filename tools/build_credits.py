"""Write CREDITS.md from the custom map notice scan (a CSV kept outside Git).

Usage: python tools/build_credits.py <custom-map-notices.csv> [--out CREDITS.md]

Each custom T1/T2 map is listed once with its original author and source pack. Rows marked as a duplicate of
another scanned copy are skipped. A map with no named author says so; it is never credited to a studio here.
Only the pack's file name is published, never the scan's local paths.
"""
import argparse
import csv
from pathlib import Path, PurePosixPath
import re

ROOT = Path(__file__).resolve().parents[1]
GAMES = {'T1': 'Tribes', 'T2': 'Tribes 2'}
UNKNOWN = 'Author unknown, contact us to claim credit.'
STATEMENT = ROOT / 'tools' / 'credits_statement.md'


def pack_name(source):
    """'t2-mapper/z_mappacks/CTF/S5maps.vl2' -> 'S5maps'; 'extracted:/x/downloads/necroctf-2020.vl2' -> ..."""
    name = PurePosixPath(source.split(':', 1)[-1].replace('\\', '/')).name
    return re.sub(r'\.vl2$', '', name, flags=re.IGNORECASE) or 'unknown pack'


EDITED = re.compile(r'(?:^|,\s*)(?:editing|edited by|edited)\s*:?\s*(?P<who>[^:()]+)$', re.IGNORECASE)
DATE = re.compile(r'\s*-\s*\d{1,2}/\d{1,2}/\d{2,4}\s*$')
EMAIL = re.compile(r'[\w.+-]+@[\w-]+(?:\.[\w-]+)+')
FIXES = {'Machinehead Stop by the junkshop to download': 'Machinehead'}  # a readme sentence, not a credit


def _names(text):
    """'Pretend, Celios' -> 'Pretend and Celios'."""
    parts = [part.strip() for part in text.split(',') if part.strip()]
    if len(parts) == 1 or ' and ' in text or '&' in text:
        return ', '.join(parts)
    return ', '.join(parts[:-1]) + ' and ' + parts[-1]


def _one_author(text):
    text = DATE.sub('', FIXES.get(text, text)).strip()
    text = re.sub(r'\s*\(\s*' + EMAIL.pattern + r'\s*\)', '', text)  # no e-mail addresses in a public file
    text = EMAIL.sub(lambda match: match.group(0).split('@')[0], text).strip()
    match = re.fullmatch(r'(?P<who>.*?)\s*\((?P<notes>[^()]*)\)', text)
    if match:
        notes = match['notes'].strip()
        edited = EDITED.search(notes)
        if edited:
            rest = notes[:edited.start()].strip(' ,')
            text = match['who'] + (f' ({rest})' if rest else '') + ', edited by ' + _names(edited['who'])
    return text


def clean_author(text):
    """Readable credit: keeps clan tags, drops dates and e-mail addresses, 'X (Editing: Y)' -> 'X, edited by Y'.

    The scan joins credits from several sources with ' | '; they are listed with '; '."""
    text = text.replace('\\"', '"').strip()
    return '; '.join(part for part in (_one_author(item) for item in text.split(' | ')) if part)


def cell(text):
    """One Markdown table cell: no line breaks, no table pipes."""
    return ' '.join(str(text).split()).replace('|', '\\|')


def rows(path):
    with open(path, encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            if row.get('duplicate_of', '').strip() or row.get('game') not in GAMES:
                continue
            yield {'map': row['map_name'].strip(), 'game': row['game'], 'pack': pack_name(row['pack_or_source']),
                   'author': clean_author(row.get('author', ''))}


def render(maps, statement):
    lines = [statement.rstrip(), '']
    for game, title in GAMES.items():
        listed = sorted((row for row in maps if row['game'] == game),
                        key=lambda row: (row['map'].casefold(), row['pack'].casefold()))
        if not listed:
            continue
        lines += [f'## {title} community maps ({len(listed)})', '',
                  '| Map | Original author | Source pack |', '|---|---|---|']
        for row in listed:
            lines.append(f"| {cell(row['map'])} | {cell(row['author'] or UNKNOWN)} | {cell(row['pack'])} |")
        lines.append('')
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('csv', type=Path)
    parser.add_argument('--out', type=Path, default=ROOT / 'CREDITS.md')
    args = parser.parse_args(argv)
    maps = list(rows(args.csv))
    args.out.write_text(render(maps, STATEMENT.read_text(encoding='utf-8')), encoding='utf-8', newline='\n')
    print(f'{args.out.name}: {len(maps)} maps, {sum(not row["author"] for row in maps)} without a named author')


if __name__ == '__main__':
    main()
