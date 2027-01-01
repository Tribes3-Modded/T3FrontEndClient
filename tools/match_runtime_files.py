"""The runtime-fixes files the client's match Lua loads, derived from the Lua itself (#660).

Release builders copy runtime files from lists kept by hand; turret_anim.lua was missing from them, and players
were sent home from TA base maps on .009. required() follows every runtime-fixes file lua/client.lua (and
client_entry.py) loads, and what those files load in turn, so a guard can compare it with each builder's list.
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Files only the release builders carry: a new path in the signed update index makes older Starters refuse the
# whole index (starter_update.decode_index), so lua/client.lua degrades when one of these is absent.
# FIX(t2-lightning-client) T3BackEndServer#1283: carry runtime-fixes/lightning_client.lua in release kits.
# Depends on: lua/client.lua degrading cleanly when the optional lightning module is absent on older Starters.
RELEASE_ONLY = ('runtime-fixes/turret_anim.lua', 'runtime-fixes/objective_anim.lua',
                'runtime-fixes/objective_bars.lua', 'runtime-fixes/lightning_client.lua',
                'runtime-fixes/vehicle_blast.lua', 'runtime-fixes/vehicle_blast.png', 'runtime-fixes/vehicle_plume.png',
                *(f'runtime-fixes/vehicle_blast_{i}.wav' for i in (1, 2, 3)),
                # Test-channel shot lines (T3BackEndServer#1535): optional, so never a new path in the update index.
                'runtime-fixes/vehicle_shot_log.lua')
DIRECT = re.compile(r"(?:directory\(\)|env\.directory)\.\.'([A-Za-z0-9_]+\.lua)'")
DYNAMIC = re.compile(r"env\.directory\.\.'([a-z]+_)'\.\.name\.\.'\.lua'")
ENTRY = re.compile(r"'runtime-fixes/([A-Za-z0-9_]+\.lua)'")


def required(root=ROOT):
    """Every runtime-fixes/<name>.lua the client match runtime can load, as repository paths."""
    root = Path(root)
    found = set(ENTRY.findall((root / 'client_entry.py').read_text(encoding='utf-8')))
    queue, seen = [root / 'lua/client.lua'], set()
    while queue:
        path = queue.pop()
        if path in seen:
            continue
        seen.add(path)
        text = path.read_text(encoding='utf-8')
        names = set(DIRECT.findall(text))
        for prefix in DYNAMIC.findall(text):
            names.update(item.name for item in (root / 'runtime-fixes').glob(prefix + '*.lua'))
        for name in names:
            found.add(name)
            queue.append(root / 'runtime-fixes' / name)
    return {f'runtime-fixes/{name}' for name in found}


def missing(names, root=ROOT):
    """The required runtime files a package's member names lack."""
    return sorted(required(root) - set(names))
