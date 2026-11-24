"""Owned Unreal client for an authenticated private Rust lobby seat."""
import hashlib
import json
import os
from pathlib import Path
import threading
import uuid

from client_preparation import empty_client_job
from community_transport import CommunityError
from owned_native_session import run_owned_job


class RustCommunityGame:
    def __init__(self, lobby, editor, project, maps, artifacts):
        self.lobby = lobby
        self.editor = Path(editor).resolve(strict=True)
        self.project = Path(project).resolve(strict=True)
        self.maps = Path(maps).resolve(strict=True)
        self.artifacts = Path(artifacts).resolve()
        self.artifacts.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.status, self.error, self.run = 'idle', None, None

    def start(self, *, expected_map=None, expected_match_id=None):
        with self.lock:
            if self.status not in ('idle', 'stopped', 'finished', 'failed'):
                raise CommunityError('A game session is already active.')
            target = self.lobby.match_target()
            if (target.get('engine') != 'rust' or (expected_map is not None and target['map'] != expected_map)
                    or (expected_match_id is not None and target['matchId'] != expected_match_id)):
                raise CommunityError('The Rust match changed. Refresh the lobby before joining.')
            map_id = target['map']
            entry = '/Engine/Maps/Entry?game=/Script/TribesRustClient.TribesRustClientMode'
            args = [str(self.editor), str(self.project), entry, '-game', '-windowed', '-d3d12', '-sm6',
                    '-stdout', '-FullStdOutLogOutput', '-NoSteam', '-nop4',
                    '-T3RustEndpoint=' + target['endpoint'], '-T3RustTeam=' + target['team']]
            if map_id != 'drift-yard':
                folder = self.maps / map_id
                digest = hashlib.sha256((folder / 'manifest.json').read_bytes()).hexdigest()
                if digest != target['contentHash']:
                    raise CommunityError('Your Rust map differs from the lobby map.')
                args.append('-T3RustMap=' + str(folder))
            env = dict(os.environ, T3RUST_ADMISSION=target['ticket'])
            run = self.artifacts / uuid.uuid4().hex
            run.mkdir()
            self.status, self.error, self.run = 'starting', None, run
            threading.Thread(target=self._run, args=(args, env, run), name='rust-community-client', daemon=False).start()
            return self.status

    def _run(self, args, env, run):
        outcome, error = 'quarantined', 'Client process cleanup could not be confirmed.'
        try:
            result = run_owned_job(args, self.project.parent, env, run/'owner', budget=None,
                                   cancellation_path=run/'stop.json')
            if empty_client_job(result):
                if result['status'] == 'cancelled_by_owner_request':
                    outcome, error = 'stopped', None
                elif result['status'] == 'terminal' and result.get('exit_code') == 0:
                    outcome, error = 'finished', None
                else:
                    outcome, error = 'failed', 'The Rust game client did not close normally.'
        except Exception:
            pass
        finally:
            with self.lock:
                if self.error and outcome == 'stopped':
                    outcome, error = 'failed', self.error
                self.status, self.error = outcome, error

    def snapshot(self):
        with self.lock:
            if self.status == 'starting':
                log = self.run/'owner/stdout.log'
                if log.is_file():
                    with log.open('rb') as source:
                        source.seek(max(0, log.stat().st_size - 262144))
                        recent = source.read()
                    if b'T3_RUST_ERROR' in recent:
                        self.error = 'The Rust client could not load this match.'
                        self.stop()
                    elif b'T3_RUST_SCENE_READY' in recent:
                        self.status = 'playing'
            return {'status': self.status, 'error': self.error}

    def stop(self):
        with self.lock:
            if self.status in ('starting', 'playing'):
                pending = self.run/'stop.tmp'
                pending.write_text(json.dumps({'cancel': True, 'reason': 'The local player closed the match.'}), encoding='utf-8')
                pending.replace(self.run/'stop.json')
                self.status = 'stopping'
