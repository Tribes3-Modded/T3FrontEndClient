"""Skin Studio v1. Only bounded values, no names, paths, images or executable assets."""
import re

WEAPON_IDS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 26, 370, 378, 380, 421, 427, 446, 448, 449)
TARGETS = frozenset([f'weapon:{item}' for item in WEAPON_IDS] +
                    ['armor:light', 'armor:medium', 'armor:heavy'])
DECALS = ('none', 'stripe', 'chevron', 'star')
OFFICIAL_ID = re.compile(r'[a-z][a-z0-9_-]{0,47}')
COLOR = re.compile(r'#[0-9a-fA-F]{6}')


def validate_designs(value):
    """Validate the whole selection before replacing any existing state."""
    if not isinstance(value, list) or len(value) > len(TARGETS):
        raise ValueError('Invalid skin selection.')
    seen = set()
    result = []
    for row in value:
        target = row.get('target') if isinstance(row, dict) else None
        if not isinstance(target, str) or target not in TARGETS or target in seen:
            raise ValueError('Invalid or duplicate skin target.')
        seen.add(target)
        if set(row) == {'target', 'official'}:
            if not isinstance(row['official'], str) or not OFFICIAL_ID.fullmatch(row['official']):
                raise ValueError('Invalid official skin ID.')
            result.append(dict(row))
        elif (set(row) == {'target', 'base', 'accent', 'metallic', 'glow', 'decal'}
              and all(isinstance(row[k], str) and COLOR.fullmatch(row[k]) for k in ('base', 'accent'))
              and all(type(row[k]) is int and 0 <= row[k] <= 100 for k in ('metallic', 'glow'))
              and row['decal'] in DECALS):
            result.append(dict(row))
        else:
            raise ValueError('Invalid skin design.')
    return result
