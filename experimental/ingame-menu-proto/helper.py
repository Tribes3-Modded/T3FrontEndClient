"""TEST-ONLY: Starter-side helper loops for the in-game menu prototype (file exchange only)."""
import os
from pathlib import Path
import time


def write_atomic(path, text):
    path = Path(path)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(text, encoding='utf-8', newline='\n')
    os.replace(tmp, path)


class StaticHelper:
    """Step 1: fixed lobby list, no backend."""

    def __init__(self, exchange, out=None, **_):
        self.exchange = Path(exchange)
        self.cancel = Path(out) / 'cancel.json' if out else None
        self.refreshes = 0
        self.publish('TEST DATA: these lobbies are fake. Joining is not wired up in this build.')
        self.last_request = None

    def lobbies(self):
        return [('a1', '[FAKE] Test lobby', 'Quagmire', '3/14'), ('b2', '[FAKE] Pickup CTF', 'Arx Novena', '8/14'),
                ('c3', '[FAKE] Practice', 'Rollercoaster', '1/14')]

    def publish(self, status):
        rows = [f'STATUS|{status}'] + [f'LOBBY|{i}|{n}|{m}|{p}' for i, n, m, p in self.lobbies()]
        write_atomic(self.exchange / 'menu-state.txt', '\n'.join(rows) + '\n')

    def on_event(self, line):
        pass

    def tick(self):
        path = self.exchange / 'request.txt'
        if not path.is_file():
            return
        raw = path.read_text(encoding='utf-8', errors='replace').strip()
        if raw == self.last_request:
            return
        self.last_request = raw
        kind, arg, nonce = (raw.split('|') + ['', '', ''])[:3]
        print(f'HELPER|request {kind} {arg}', flush=True)
        if kind == 'QUIT' and self.cancel is not None:
            write_atomic(self.cancel, '{"cancel": true, "reason": "Player chose Quit in the in-game menu"}')
        elif kind == 'REFRESH':
            self.refreshes += 1
            self.publish(f'TEST DATA (fake lobbies). Refreshed {self.refreshes} time(s) at {time.strftime("%H:%M:%S")}.')
        elif kind == 'JOIN':
            write_atomic(self.exchange / 'join-ready.txt', f'FAILED|{nonce}|Expected in this test build: the lobbies are fake and joining is not wired up yet.\n')


class GroupHelper(StaticHelper):
    """Step 2: the installed test Starter's own player-key login and join calls, unchanged.

    Network work stays here. The UDP admission proxy that DirectClient opens on 127.0.0.1
    lives in this process, so the helper must outlive the match.
    """

    RELEASE = Path(os.environ.get('PROTO_STARTER_RELEASE', r'D:\PhoenixRising\releases\test-v2026.12.09.006'))

    def __init__(self, exchange, out=None, game=None, **_):
        import sys
        import threading
        for path in (self.RELEASE, self.RELEASE / 'lib'):
            if str(path) not in sys.path:
                sys.path.insert(0, str(path))
        self.game = Path(game) if game else None
        self.lock = threading.Lock()
        self.rows = []
        self.status = 'Signing in with your player key...'
        self.lobby = None
        self.label = None
        self.target = None
        self.watch = 0
        self.threading = threading
        super().__init__(exchange, out=out)
        threading.Thread(target=self.connect, daemon=True).start()

    def lobbies(self):
        with self.lock:
            return list(self.rows)

    def publish(self, status=None):
        if status is not None:
            self.status = status
        super().publish(self.status)

    def name(self):
        from startup_paths import local_directory
        from steam_identity import read_local_name
        for file in ('warrior-name.json', 'steam-persona.json'):
            try:
                value = read_local_name(local_directory() / file)
            except Exception:
                value = ''
            if value:
                return value
        return 'Phoenix Proto'

    def connect(self):
        try:
            import direct_client
            started = time.monotonic()
            self.lobby, (server_id, self.label) = direct_client.preferred_group_lobby(self.RELEASE)
            print(f'HELPER|signed in to {server_id} in {time.monotonic() - started:.1f}s', flush=True)
            self.refresh()
        except Exception as exc:  # report every failure to the menu
            print(f'HELPER|sign-in failed: {exc!r}', flush=True)
            self.publish(f'Sign-in failed: {exc}')

    def refresh(self):
        rows = []
        if getattr(self.lobby, 'public_supported', False):
            rows.append(('public', 'Public CTF', 'rotating', '-'))
        for item in self.lobby.live_matches():
            if item.get('setup'):
                continue
            state = 'open' if item.get('canJoin', True) else (item.get('joinReason') or 'closed')
            rows.append((item['id'], f'Live match ({state})', item['label'],
                         f'{item["playerCount"]}/{item["playerCapacity"]}'))
        with self.lock:
            self.rows = rows
        self.publish(f'{self.label}: {len(rows)} joinable row(s). Updated {time.strftime("%H:%M:%S")}.')

    def refresh_safely(self):
        """REFRESH from the menu: on any error keep the last rows and say why; on success refresh() stamps the time."""
        try:
            self.refresh()
        except Exception as exc:  # network, sign-in or parsing: the menu must hear about it
            reason = f'{type(exc).__name__}: {exc}'.replace('|', '/').replace('\n', ' ')[:160]
            print(f'HELPER|refresh failed {reason}', flush=True)
            self.publish(f'Refresh failed: {reason}. Showing the list from before ({time.strftime("%H:%M:%S")}).')

    def map_present(self, map_id):
        from community_maps import BY_ID
        definition = BY_ID.get(map_id)
        if definition is None or self.game is None:
            return None
        relative = definition.package.removeprefix('/Game/')
        return (self.game / 'Topaz/Content' / (relative + '.umap')).is_file() or definition.native

    def ready(self, kind, nonce, text):
        write_atomic(self.exchange / 'join-ready.txt', f'{kind}|{nonce}|{text}\n')

    def join(self, match_id, nonce):
        try:
            started = time.monotonic()
            name = self.name()
            self.ready('PROGRESS', nonce, 'Joining on the server...')
            self.lobby.begin_game_attempt()
            if match_id == 'public':
                self.lobby.public_map()
                self.lobby.public_join(name)
                # A cold Public CTF round can take over 3 minutes; keep the seat and keep waiting (run 4).
                for attempt in range(3):
                    self.ready('PROGRESS', nonce, 'Public CTF is starting a round on the server (can take 3-4 minutes)...')
                    try:
                        target = self.lobby.public_target()
                        break
                    except Exception as exc:
                        if attempt == 2 or 'seat was not ready' not in str(exc):
                            raise
            else:
                self.lobby.join_match(match_id, name)
                deadline = time.monotonic() + 60
                while True:
                    try:
                        target = self.lobby.match_target()
                        break
                    except Exception as exc:
                        if time.monotonic() > deadline:
                            raise
                        self.ready('PROGRESS', nonce, f'Waiting: {exc}')
                        time.sleep(2)
            present = self.map_present(target['map'])
            print(f'HELPER|target map={target["map"]} present={present} after {time.monotonic() - started:.1f}s',
                  flush=True)
            if present is False:
                self.ready('FAILED', nonce, f'Map {target["map"]} is not installed (step 3 adds downloads).')
                return
            self.target = target
            self.ready('READY', nonce, target['endpoint'])
        except Exception as exc:
            print(f'HELPER|join failed: {exc!r}', flush=True)
            if match_id == 'public':
                try:
                    self.lobby.public_leave()
                except Exception:
                    pass
            self.ready('FAILED', nonce, str(exc)[:200])

    def leave(self):
        target, self.target = self.target, None
        if target is None:
            return
        try:
            if 'publicRound' in target:
                self.lobby.public_leave()
            else:
                self.lobby.action('leave')
            print('HELPER|left the server seat', flush=True)
        except Exception as exc:
            print(f'HELPER|leave failed: {exc!r}', flush=True)
        self.lobby.close()

    def close(self):
        self.leave()

    def tick(self):
        path = self.exchange / 'request.txt'
        if path.is_file():
            raw = path.read_text(encoding='utf-8', errors='replace').strip()
            if raw != self.last_request:
                self.last_request = raw
                kind, arg, nonce = (raw.split('|') + ['', '', ''])[:3]
                print(f'HELPER|request {kind} {arg}', flush=True)
                if kind == 'QUIT' and self.cancel is not None:
                    write_atomic(self.cancel, '{"cancel": true, "reason": "Player chose Quit in the in-game menu"}')
                elif kind == 'REFRESH' and self.lobby is None:
                    self.publish(f'Refresh failed: not signed in to the lobby service ({time.strftime("%H:%M:%S")}).')
                elif kind == 'REFRESH':
                    self.threading.Thread(target=self.refresh_safely, daemon=True).start()
                elif kind == 'LEAVE' and self.lobby is not None:
                    self.threading.Thread(target=self.leave, daemon=True).start()
                elif kind == 'JOIN' and self.lobby is not None:
                    self.threading.Thread(target=self.join, args=(arg, nonce), daemon=True).start()
