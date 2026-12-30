"""How long a file's path under the game's Content folder may be (T3BackEndServer#1424).

Windows refuses a path over 259 characters, and the Starter places every pack and map file under its own game
folder. On a default install (the game on C:) that folder is

    C:\\Users\\<name>\\AppData\\Local\\Tribes3CommunityStarter\\sessions\\game-install-<24 hex>\\game\\Topaz\\Content\\

114 characters plus the user name, allowed up to 20 (the Windows account name limit). What is left, 125
characters, is the budget for a path under Content: the store path without its leading ``content/``. A file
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


def placed_length(path):
    """The longest path a file takes while it is placed: its own, or its folder with the temporary name.

    ``path`` is a full path or one under Content, with either separator."""
    text = str(path).replace('\\', '/')
    folder = text.rpartition('/')[0]
    return max(len(text), len(folder) + 1 + REPLACE_NAME if folder else REPLACE_NAME)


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
