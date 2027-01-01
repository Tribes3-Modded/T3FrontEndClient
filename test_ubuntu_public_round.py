"""#981. Exercise both sides of the Ubuntu bridge without Steam or a running game."""
import importlib.util
import json
from pathlib import Path
import queue
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import ubuntu_join_worker as worker


class UbuntuPublicRoundTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        root = Path(__file__).resolve().parent
        paths = list(sys.path)
        self.addCleanup(lambda: sys.path.__setitem__(slice(None), paths))
        # Import the actual handoff without requiring Linux file locks on Windows.
        spec = importlib.util.spec_from_file_location('isolated_ubuntu', root / 'ubuntu_starter.py')
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, linux_launcher=Mock(), ubuntu_startup=Mock()):
            spec.loader.exec_module(module)
        self.handoff = module.GameHandoff(Mock(), self.path)
        self.handoff.directory = self.path
        self.handoff.role = 'public'
        self.server = 'a' * 32

    def test_worker_replaces_playing_round_without_trusting_poll(self):
        (self.path / 'claimed.json').write_text(json.dumps(dict(role='public', name='Pilot', connection={},
                                                               code='test', token='test', player='test')))
        game = SimpleNamespace(thread=None, start_public=Mock(), stop=Mock(), public_round=None)
        poll = Mock(return_value={'id': self.server, 'phase': 'playing', 'round': 9})
        lobby = SimpleNamespace(public_state=poll, capabilities=lambda: {}, close=Mock())
        direct = SimpleNamespace(DirectClient=Mock(return_value=lobby), DirectGame=Mock(return_value=game))
        game.continue_public = Mock()
        observed = []
        stages = iter((1, 2, None))

        def snapshot():
            number = next(stages, None)
            game.public_round = (self.server, number) if number else None
            return {'status': 'playing' if number else 'finished'}

        def record(*args, **kwargs):
            status(*args, **kwargs)
            self.handoff.snapshot()
            observed.append(self.handoff.public_round)

        status = worker.status
        game.snapshot = snapshot
        # An older poll and a foreign server's newer round do not establish local admission.
        poll.return_value.update(id='b' * 32)
        with (patch.dict(sys.modules, direct_client=direct, map_sync=SimpleNamespace(MapSync=Mock())),
              patch.object(worker, 'status', record)):
            self.assertEqual(worker.serve(self.path, self.path, self.path, self.path, None), 0)
        self.assertEqual(observed, [(self.server, 1), (self.server, 2), None])
        game.continue_public.assert_not_called()

    def test_public_rotation_publishes_before_waiting_and_preserves_failure(self):
        for final, error in (('finished', None), ('failed', 'Next map unavailable')):
            with self.subTest(final=final):
                (self.path / 'claimed.json').write_text(json.dumps(dict(role='public', name='Pilot', connection={},
                                                                       code='test', token='test', player='test')))
                old = (self.server, 1)
                worker.status(self.path, 'playing', public_round=old)
                game = SimpleNamespace(thread=None, start_public=Mock(), stop=Mock(), public_round=old)
                stages = iter([dict(status='playing')])
                game.snapshot = lambda: next(stages, dict(status=final, error=error))
                closing = 'Round ended. The Starter is closing TRIBES 3 to start the next round.'

                def advance(next_round, *, on_stopping=None, cancel=None):
                    self.assertEqual(next_round, (self.server, 2))
                    self.assertFalse(cancel.is_set())
                    if on_stopping:
                        on_stopping(closing)
                    seen = self.handoff.snapshot()
                    self.assertEqual((seen['status'], seen['progress']), ('stopping', closing))
                    self.assertIsNone(self.handoff.public_round)
                    if error:
                        raise RuntimeError(error)  # The next snapshot carries the same failure.

                game.continue_public = advance
                poll = Mock(return_value=dict(id=self.server, phase='playing', round=2))
                lobby = SimpleNamespace(public_state=poll, capabilities=lambda: {}, close=Mock())
                direct = SimpleNamespace(DirectClient=Mock(return_value=lobby), DirectGame=Mock(return_value=game))
                with (patch.dict(sys.modules, direct_client=direct, map_sync=SimpleNamespace(MapSync=Mock())),
                      patch.object(worker, 'status', wraps=worker.status) as publish):
                    self.assertEqual(worker.serve(self.path, self.path, self.path, self.path, None), int(bool(error)))
                self.assertEqual([call.args[1] for call in publish.call_args_list], ['stopping', final])
                seen = self.handoff.snapshot()
                self.assertEqual((seen['status'], seen['error'], seen['progress']), (final, error, None))

    def test_player_return_keeps_the_final_notice_even_if_the_gui_misses_stopping(self):
        self.handoff.role = 'player'
        request = dict(role='player', map='Katabatic', match='fixture', connection={},
                       code='test', token='test', player='test')
        closing = 'Match ended. The Starter is closing TRIBES 3 to return you to the lobby.'
        finished = 'Match ended. The Starter closed TRIBES 3 automatically. Back in the lobby.'
        for phase, error in (('finished', None), ('failed', 'Unexpected exit')):
            with self.subTest(phase=phase):
                (self.path / 'claimed.json').write_text(json.dumps(request))
                snapshots = [dict(status='stopping', progress=closing),
                             dict(status=phase, progress=finished if not error else None, error=error)]
                stages = iter(snapshots)
                game = SimpleNamespace(thread=None, start=Mock(), stop=Mock(),
                                       snapshot=lambda: next(stages, snapshots[-1]))
                lobby = SimpleNamespace(capabilities=lambda: {}, close=Mock())
                direct = SimpleNamespace(DirectClient=Mock(return_value=lobby), DirectGame=Mock(return_value=game))
                with (patch.dict(sys.modules, direct_client=direct, map_sync=SimpleNamespace(MapSync=Mock())),
                      patch.object(worker, 'status', wraps=worker.status) as publish):
                    self.assertEqual(worker.serve(self.path, self.path, self.path, self.path, None), int(bool(error)))
                state = self.handoff.snapshot()
                self.assertEqual(publish.call_args_list[0].kwargs['progress'], closing)
                self.assertEqual((state['status'], state['error']), (phase, error))
                self.assertEqual(state['progress'], None if error else finished)
                self.assertIsNone(self.handoff.public_round)

    def test_old_malformed_or_nonplaying_status_clears_admission(self):
        game = self.handoff
        for role, phase, value in [('public', 'playing', key) for key in
                                   (None, ['wrong', 1], [self.server, True], [self.server, 0],
                                    [self.server, 1, 2], [None, 2])] + [
                ('spectator', 'playing', [self.server, 1]), ('player', 'playing', [self.server, 1]),
                ('public', 'stopped', [self.server, 1]), ('public', 'starting', [self.server, 1])]:
            game.public_round = (self.server, 1)
            game.role = role
            worker.status(self.path, phase, public_round=value)
            game.snapshot()
            self.assertIsNone(game.public_round)

    def test_live_roster_uses_worker_admission_and_leaves_travel_to_worker(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent / 'experimental/direct-hosting/src'))
        from direct_client import PublicCTFPanel
        game = self.handoff
        worker.status(self.path, 'playing', public_round=(self.server, 4))
        game.snapshot()
        p = PublicCTFPanel.__new__(PublicCTFPanel)
        p.desktop = SimpleNamespace(game=game, game_status='playing', room=None, lobby_start=None, watch_id=None,
                                    current_panel='public', closing=False, schedule_ui=Mock())
        p.state = dict(id=self.server, round=4, phase='playing', team='red')
        self.assertTrue(p.live_roster())
        p.state['round'] = 5
        self.assertFalse(p.live_roster())
        p.results, p.pending, p.between, p.queued = queue.Queue(), set(), None, None
        p.cancel_pickup, p.poll_at, p.leave, p.submit = None, float('inf'), Mock(), Mock()
        p.render_teams = p.refresh_ballot = Mock()
        p.tick()
        p.submit.assert_not_called()
