"""The lobby bar while a match starts: one line from the current state alone (#934, T3BackEndServer#1324).

From Start until you play, the line names the step that is running now, with one elapsed clock. It is worked out
from the room, this Starter's own game, a refused start and the time, never from what was shown before, so an old
message can't stay standing. Restart, final score and the room-only cases stay with match_phase_text.
"""
import re

from startup_progress import PHASES

# The host ends its own step text with "(31s elapsed)", counted from when it created the match (before Start for a
# match prepared in advance). This line shows one clock of its own, so exactly that ending comes off first.
HOST_ELAPSED = re.compile(r' \((\d{1,6})s elapsed\)$')
JOINING = frozenset(PHASES[name] for name in ('connecting', 'loading_match', 'loading_player'))
# Codes a host sends with a failed match (T3BackEndServer match_failure.py). After the match was ready it "stopped";
# before, it "could not start". A code this Starter doesn't know still shows the host's sentence.
STOPPED_CODES = frozenset({'match_stopped'})
ACTIVE_RESTART = frozenset({'countdown', 'draining', 'starting', 'failed'})


def host_step(progress):
    """The host's step text without its own elapsed ending, or None."""
    if not isinstance(progress, str) or not progress.strip():
        return None
    return HOST_ELAPSED.sub('', progress.strip()) or None


def clock(origin, now):
    return f' ({max(0, int(now - origin))}s)' if origin is not None else ''


def players_text(loading):
    """Words for the host's loading state, or None."""
    if not isinstance(loading, dict):
        return None
    state = loading.get('state')
    ready, expected = loading.get('ready'), loading.get('expected')
    count = f'{ready}/{expected} loaded' if isinstance(ready, int) and isinstance(expected, int) else None
    if state == 'playing':
        return 'Match in progress'
    if state == 'countdown' and isinstance(loading.get('countdownSeconds'), int):
        return f"Match starts in {loading['countdownSeconds']} seconds" + (f' — {count}' if count else '')
    if state == 'transitioning':
        return 'Starting the match' + (f' — {count}' if count else '')
    if state == 'loading':
        return 'Waiting for other players' + (f' — {count}' if count else '')
    return None


def own_game(room, game):
    """This Starter's game for this room's match, as a player, or None."""
    match = room.get('match') if isinstance(room, dict) else None
    if (not isinstance(game, dict) or not isinstance(match, dict) or match.get('id') is None
            or game.get('matchId') != match.get('id') or game.get('role', 'player') != 'player'):
        return None
    return game


# FIX(lobby-start-line) #934: the lobby bar names the running start step from the current state alone.
# Depends on: desktop_launcher passing its latest game snapshot, its refusal and each match's clock origin, and
# the host's step text ending in exactly "(Ns elapsed)" (T3BackEndServer match_allocator).
def start_line(room, game=None, *, refusal=None, origin=None, now=0.0, has_team=True, join_pending=False,
               join_error=None):
    """The lobby-bar text for a match that is starting, failed to start or stopped; None leaves it to
    match_phase_text (setup, restart, final score, an older host's failure without a code).

    has_team: this player is on a team (the automatic join waits for one). join_pending: the automatic join for this
    match is still to come or its check is running, so the game is idle only for a moment. join_error: this
    Starter's own join of this match failed with that player-safe text."""
    if not isinstance(room, dict):
        return None
    match = room.get('match') if isinstance(room.get('match'), dict) else {}
    # Restart and final score keep the bar while they are about this match. The host keeps the last result and a
    # finished restart in the room for the whole next match, so only an active restart or this match's result counts.
    restart, result = room.get('restart'), room.get('lastResult')
    if isinstance(restart, dict) and restart.get('stage') in ACTIVE_RESTART:
        return None
    if isinstance(result, dict) and match.get('id') is not None and result.get('matchId') == match.get('id'):
        return None
    phase = room.get('phase')
    if phase == 'setup':
        if (isinstance(refusal, dict) and refusal.get('room') == room.get('code')
                and refusal.get('map') == room.get('map') and refusal.get('text')):
            return 'Match could not start — ' + refusal['text']
        return None
    if phase == 'starting':
        step = host_step(match.get('progress')) or 'Preparing the match'
        return f'Starting — server: {step}{clock(origin, now)}'
    if phase == 'ready':
        mine = own_game(room, game)
        status = mine.get('status') if mine else None
        if status == 'starting':
            progress = mine.get('progress') or 'Opening game…'
            stage = 'joining' if progress in JOINING else 'preparing your game'
            return f'Starting — {stage}: {progress}{clock(origin, now)}'
        players = players_text(match.get('loading'))
        if status == 'playing':
            # You're in: the host's player count or countdown, without a clock.
            return players or 'Match in progress'
        if mine and mine.get('error'):
            return f"Match is running — your game stopped: {mine['error']} Select Join game to retry."
        if join_error:
            return f'Match is running — your game could not join: {join_error} Select Join game to retry.'
        if not has_team:
            return 'Match is running. Choose a team to join.' + (f' ({players})' if players else '')
        if join_pending:
            return f'Starting — joining: Opening game…{clock(origin, now)}'
        return 'Match is running. Select Join game.' + (f' ({players})' if players else '')
    if phase in ('failed', 'quarantined'):
        error = room.get('error')
        code = room.get('errorCode')
        if not isinstance(error, str) or not error.strip() or not isinstance(code, str):
            return None
        error, low = error.strip(), error.lower()
        # The host's sentence often says it already ("The match stopped…", "The server could not start…").
        if code in STOPPED_CODES:
            return error if 'stopped' in low else 'Match stopped — ' + error
        said = any(words in low for words in ('could not start', "couldn't start", 'cannot start', "can't start"))
        return error if said else 'Match could not start — ' + error
    return None
