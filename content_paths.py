"""How long a file's path under the game's Content folder may be (T3BackEndServer#1424).

The Starter allows 259 UTF-16 code units on Windows. It places every pack and map file under its own game
folder. On a default install (the game on C:) that folder is

    C:\\Users\\<name>\\AppData\\Local\\Tribes3CommunityStarter\\sessions\\game-install-<24 hex>\\game\\Topaz\\Content\\

114 units plus a user name allowance of 20 units. The remaining 125 units are the budget for a path
under Content: the store path without its leading ``content/``. A file
replaced in place first takes the temporary name ``.staging-<32 hex>`` (41 characters) in the same folder, so the
folder plus 41 must fit as well.

The upload check (backend r2_upload), the Starter and the Map Tool all use this one budget. This file is shared
byte for byte by the backend and the client.
"""
from __future__ import annotations

WINDOWS_PATH_LIMIT = 259
DEFAULT_CONTENT_PREFIX = 114  # the folder above, without the user name
USER_NAME_ALLOWANCE = 20
REPLACE_NAME = 41  # '.staging-' + 32 hex digits
CONTENT_PATH_BUDGET = WINDOWS_PATH_LIMIT - DEFAULT_CONTENT_PREFIX - USER_NAME_ALLOWANCE  # 125


# FIX(windows-content-path-units) T3BackEndServer#1424: Windows counts UTF-16 units even in the user's folder.
# Depends on: the Starter replacing the last component with a fixed-length ASCII staging name.
def _windows_units(text):
    # Keep the common ASCII path allocation-free. A lone Windows surrogate still occupies one unit.
    return len(text) if text.isascii() else len(text.encode('utf-16-le', 'surrogatepass')) // 2


def placed_length(path):
    """The longest path a file takes while it is placed: its own, or its folder with the temporary name.

    ``path`` is a full path or one under Content, with either separator."""
    text = str(path).replace('\\', '/')
    folder, separator, name = text.rpartition('/')
    return _windows_units(folder) + len(separator) + max(_windows_units(name), REPLACE_NAME)


def content_relative(store_path):
    """A store path (``content/...``) as the path under the game's Content folder."""
    return store_path[len('content/'):] if store_path.startswith('content/') else store_path


def longest(store_paths):
    """(length, store path) of the longest placed path under Content, or (0, None) for none."""
    best = (0, None)
    for path in store_paths:
        length = placed_length(content_relative(path))
        if length > best[0]:
            best = (length, path)
    return best


def over_budget(store_paths, budget=CONTENT_PATH_BUDGET):
    """The store paths whose placed path under Content is longer than the budget, longest first."""
    found = [(placed_length(content_relative(path)), path) for path in store_paths]
    return [path for length, path in sorted(found, key=lambda pair: (-pair[0], pair[1])) if length > budget]
