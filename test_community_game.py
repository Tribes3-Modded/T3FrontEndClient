import json
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from community_game import CommunityGame
from community_transport import CommunityError


class FakeLobby:
    test_source = None
    def __init__(self):
        self.calls = 0
        self.endpoint = '100.80.168.96:18818'
        self.match_id = 'fixture'
    def match_target(self):
        self.calls += 1
        if self.endpoint is None:
            raise CommunityError('The match is not ready yet.')
        return {'endpoint':self.endpoint,'map':'Katabatic','contentHash':'a'*64,'matchId':self.match_id}


class CommunityGameTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='tribes-community-game-')
        root = Path(self.temp.name)
        package, source = root/'package', root/'source'
        (package/'lib').mkdir(parents=True)
        (package/'lib/owned_native_session.py').write_text('def run_owned_job(*args, **kwargs): return {}\n')
        source.mkdir()
        self.lobby = FakeLobby()
        self.game = CommunityGame(self.lobby, package, source, root/'workspace', root/'artifacts',
                                  catalog_loader=lambda _: {'Katabatic':'a'*64})

    def tearDown(self):
        self.temp.cleanup()

    def test_stalled_public_connect_requests_cancellation_and_can_retry(self):
        artifacts=Path(self.temp.name)/'public-fixture'
        artifacts.mkdir()
        (artifacts/'events.txt').write_text('JOIN_REQUESTED\n')
        self.game.status, self.game.role = 'starting', 'public'
        self.game.current_artifacts = artifacts
        with (patch.object(self.game, '_session', return_value=artifacts),
              patch.object(self.game, '_request_cancel') as cancel,
              patch('community_game.time.monotonic', side_effect=(10, 200))):
            self.assertEqual(self.game.snapshot()['status'], 'starting')
            result = self.game.snapshot()
        self.assertEqual(result['status'], 'stopping')
        self.assertIn('try again', result['error'])
        cancel.assert_called_once()

    def test_archive_read_progress_reaches_preparation_and_match(self):
        artifacts = self.game.artifacts / 'archive'
        (artifacts / 'owner').mkdir(parents=True)
        log = artifacts / 'owner/stdout.log'
        lines = 'CLIENT_STARTUP|phase=verifying_game\nGAME_ARCHIVE_PROGRESS|42\nGAME_ARCHIVE_PROGRESS|101\n'
        log.write_text(lines)
        self.game.preparation_artifacts = artifacts
        self.game.preparation_status = 'preparing'
        self.game.status = 'starting'
        self.game.startup_phase = 'preparing_client'
        self.assertEqual(self.game.snapshot()['progress'], 'Checking game archive (42%)')
        self.game.current_artifacts = artifacts
        self.game._session(artifacts)
        self.assertEqual(self.game.snapshot()['progress'], 'Checking game archive (42%)')
        log.write_text(lines + 'CLIENT_STARTUP|phase=staging_game\n')
        self.assertEqual(self.game.snapshot()['progress'], 'Preparing your isolated game session…')

    def test_file_progress_reaches_join_status_and_invalid_counts_are_ignored(self):
        artifacts=self.game.artifacts/'prepare';(artifacts/'owner').mkdir(parents=True)
        log=artifacts/'owner/stdout.log'
        log.write_text('CLIENT_STARTUP|phase=staging_game\nCLIENT_PREPARATION_PROGRESS|128/512\nCLIENT_PREPARATION_PROGRESS|999/512\n')
        self.game.preparation_artifacts=artifacts;self.game.preparation_status='preparing'
        self.game.status='starting';self.game.startup_phase='preparing_client'
        state=self.game.snapshot();self.assertEqual(state['progress'],'Preparing game files: 128 / 512 files…')
        self.assertEqual(state['preparation']['progress'],state['progress'])
        log.write_text('CLIENT_STARTUP|phase=staging_game\nCLIENT_PREPARATION_PROGRESS|1/0\n')
        self.assertEqual(self.game.snapshot()['progress'],'Preparing your isolated game session…')

    def test_preparation_permission_error_only_retries_after_confirmed_job_cleanup(self):
        game = self.game
        (game.package/'package-manifest.json').write_text(json.dumps({'startup_contract':'prepared-client-v1'}))
        argv = ['client.py', '--prepare-only']
        for status, active, receipt_argv, cancelled in (
            ('stopped', 0, argv, True),
            ('quarantined', 0, argv, False),
            ('quarantined', 1, argv, True),
            ('quarantined', None, argv, True),
            ('quarantined', 0, ['unrelated.py'], True),
        ):
            with self.subTest(status=status, active=active, cancelled=cancelled, receipt_argv=receipt_argv):
                with tempfile.TemporaryDirectory() as folder:
                    artifacts = Path(folder)

                    def fail(_argv, _cwd, _env, owner, **_options):
                        owner.mkdir()
                        record = dict(status='supervisor_error', assigned_suspended=True, argv=receipt_argv)
                        if active is not None:
                            record['job_active_processes_after_cleanup'] = active
                        (owner/'execution.json').write_text(json.dumps(record), encoding='utf-8')
                        raise PermissionError(13, 'Permission denied', str(artifacts/'stop.json'))

                    game.preparation_stop_requested = cancelled
                    game.owner.run_owned_job = fail
                    game._prepare(argv, artifacts)
                    self.assertEqual(game.preparation_status, status)
                    if status == 'stopped':
                        self.assertIsNone(game.preparation_error)
                    else:
                        self.assertIn('Permission denied', game.preparation_error)
                    with patch.object(game, '_prepare') as retry:
                        self.assertEqual(game.prepare(for_start=True), status != 'quarantined')
                        if game.preparation_thread is not None:
                            game.preparation_thread.join(5)
                        self.assertEqual(retry.called, status != 'quarantined')

    def test_only_fresh_lobby_endpoint_and_owned_stop(self):
        event = threading.Event()
        captured = {}
        self.lobby.match_server_label = 'Palo Alto (US West)'
        self.lobby.announced_server_label = 'Old name (US West)'
        def run(argv, cwd, env, artifacts, budget, cancellation_path):
            captured['argv'] = argv
            event.wait(5)
            return {'status':'cancelled_by_owner_request','job_active_processes_at_parent_exit':0}
        self.game.owner.run_owned_job = run
        self.assertEqual(self.game.start(), 'starting')
        self.assertEqual(self.lobby.calls, 2)
        with self.assertRaises(CommunityError):
            self.game.start()
        self.game.stop()
        event.set()
        self.assertEqual(self.game.wait(5)['status'], 'stopped')
        self.assertIn('100.80.168.96:18818', captured['argv'])
        self.assertIn('--match-server-label=Palo Alto (US West)', captured['argv'])
        self.assertNotIn('-server', captured['argv'])
        self.assertNotIn('--speed-caps', captured['argv'])

    def network_retry(self, public, before, after):
        from unittest.mock import Mock
        game, lobby = self.game, self.lobby
        (game.package/'package-manifest.json').write_text(json.dumps({'startup_contract': 'prepared-client-v1'}))
        game.map_sync = Mock(session_enabled=True)
        game._prepared_for_join = Mock(return_value={'path': 'prepared', 'sha256': 'a'*64})
        game._retire_payload = Mock()
        argv = []
        game._run = lambda args, artifacts: argv.extend(args)
        base = dict(lobby.match_target(), manifestHash='b'*64, grant='same')
        if public:
            base['publicRound'] = ('arena', 3)
            lobby.public_map = lambda: dict(base, manifestHash='a'*64)
            lobby.public_join = Mock()
            lobby.public_leave = Mock()
        targets = Mock(side_effect=[dict(base, **before), dict(base, **after)])
        if public:
            lobby.public_target = targets
        else:
            lobby.match_target = targets
        self.assertEqual(game._start(public_name='Player' if public else None), 'starting')
        game.thread.join(3)
        self.assertEqual(targets.call_count, 2)
        self.assertEqual(game._prepared_for_join.call_count, 2 if public else 1)
        return argv

    def test_network_retry_private_consumes_latest_grant_rate(self):
        argv = self.network_retry(False, {}, dict(networkBudget=500000))
        self.assertEqual(argv[argv.index('--match-network-rate') + 1], '500000')

    def test_network_retry_public_remap_consumes_latest_grant_rate(self):
        argv = self.network_retry(True, {}, dict(networkBudget=500000))
        self.assertEqual(argv[argv.index('--match-network-rate') + 1], '500000')

    def test_network_retry_public_remap_drops_unconfirmed_rate(self):
        self.assertNotIn('--match-network-rate', self.network_retry(True, dict(networkBudget=750000), {}))

    def test_network_retry_private_does_not_ignore_grant_change(self):
        with self.assertRaisesRegex(CommunityError, 'match changed'):
            self.network_retry(False, {}, dict(grant='replacement', networkBudget=500000))

    def test_network_retry_public_keeps_endpoint_identity(self):
        with self.assertRaisesRegex(CommunityError, 'round changed'):
            self.network_retry(True, {}, dict(endpoint='another', networkBudget=500000))

    def test_network_retry_public_keeps_round_identity(self):
        with self.assertRaisesRegex(CommunityError, 'round changed'):
            self.network_retry(True, {}, dict(publicRound=('arena', 4), networkBudget=500000))

    def test_prepared_private_join_uses_verified_speed_caps(self):
        game = self.game
        (game.package/'package-manifest.json').write_text(json.dumps({'startup_contract': 'prepared-client-v1'}))
        caps = {'light': 210, 'medium': 0, 'heavy': 135}
        target = dict(self.lobby.match_target(), speedCaps=caps)
        argv = []
        game._prepared_for_join = lambda revision: {'path': 'prepared', 'sha256': 'a'*64}
        game._run = lambda args, artifacts: argv.extend(args)
        with patch.object(self.lobby, 'match_target', side_effect=[target, dict(target, endpoint='100.80.168.96:18819')]):
            self.assertEqual(game.start(), 'starting')
            game.thread.join(3)
        self.assertIn('--prepared', argv)
        self.assertIn('100.80.168.96:18819', argv)
        self.assertEqual(json.loads(argv[argv.index('--speed-caps')+1]), caps)

    def private_match_rules(self, **extra):
        game, argv = self.game, []
        (game.package/'package-manifest.json').write_text(json.dumps({'startup_contract': 'prepared-client-v1'}))
        target = dict(self.lobby.match_target(), **extra)
        game._prepared_for_join = lambda revision: {'path': 'prepared', 'sha256': 'a'*64}
        game._run = lambda args, artifacts: argv.extend(args)
        with patch.object(self.lobby, 'match_target', return_value=target):
            self.assertEqual(game.start(), 'starting')
            game.thread.join(3)
        self.assertIn('--expected-map', argv)
        return json.loads(argv[argv.index('--client-rules')+1]) if '--client-rules' in argv else None

    def test_a_private_match_passes_the_settings_its_game_script_needs(self):
        # client-rules (T3BackEndServer#992)
        rules = {'vehicle': {'tilt_control': 'mouse', 'tilt_damping': 0.15}}
        self.assertEqual(self.private_match_rules(clientRules=rules), rules)

    def test_a_default_match_passes_no_settings_to_the_game_script(self):
        self.assertIsNone(self.private_match_rules())

    def test_vehicle_pins_replace_ordinary_preparation_even_on_the_same_map_revision(self):
        from unittest.mock import Mock
        from vehicle_assets import BASE_PACK, PACK

        game = self.game
        (game.package/'package-manifest.json').write_text('{"startup_contract":"prepared-client-v1"}')
        run = game.workspace/'client-0123456789ab'
        run.mkdir()
        packs = dict(style='source_game_default', packs=[BASE_PACK, PACK])
        target = dict(self.lobby.match_target(), assetPacks=packs)
        self.lobby.match_target = lambda: target.copy()
        self.lobby.vehicle_sender = lambda target: lambda *args: True
        game.retail_session = Mock(stable=None)
        game.map_sync = Mock()
        game.map_sync.revision_for.return_value = 'r'
        game.preparation_revision = 'r'
        game.preparation_status = 'ready'
        game.preparation_descriptor = {'path': str(run/'old.json'), 'sha256': '0'*64}
        game._retire_payload = Mock()
        game._run = Mock()
        seen = []

        def prepare(argv, _):
            seen.append((game.map_sync.fetch_asset_packs.call_count, argv))
            game.preparation_descriptor = {'path': str(run/'prepared.json'), 'sha256': 'a'*64}
            game.preparation_status = 'ready'

        game._prepare = prepare
        self.assertEqual(game.start(), 'starting')
        game.thread.join(3)
        game.map_sync.fetch_asset_packs.assert_called_once_with(packs)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][0], 1)
        for argv in (seen[0][1], game._run.call_args.args[0]):
            self.assertEqual(json.loads(argv[argv.index('--asset-packs')+1]), packs)
        self.assertIn(str(run/'prepared.json'), game._run.call_args.args[0])
        self.assertIs(game.vehicle_actions.retail_session, game.retail_session)

    def test_speed_cap_change_during_verification_never_starts_game(self):
        target = self.lobby.match_target()
        changed = dict(target, speedCaps={'light': 210, 'medium': 0, 'heavy': 135})
        with patch.object(self.lobby, 'match_target', side_effect=[target, changed]):
            with self.assertRaisesRegex(CommunityError, 'match changed'):
                self.game.start()
        self.assertIsNone(self.game.thread)

    def test_retail_join_clears_legacy_weapon_overrides(self):
        from unittest.mock import Mock
        target = dict(self.lobby.match_target(), projectileSettings=True)
        self.lobby.match_target = lambda: target.copy()
        self.game.retail_session = Mock(stable=None)
        self.game._run = Mock()
        self.lobby.projectile_settings = Mock(return_value={})
        with patch('player_profile.load_projectile_settings', side_effect=AssertionError('legacy read')):
            self.game.start()
        self.game.thread.join(2)
        self.lobby.projectile_settings.assert_called_once_with('fixture', {})
        self.assertNotIn('--projectile-inheritance', self.game._run.call_args.args[0])

    def test_retail_rejoin_keeps_profile_already_accepted_for_this_match(self):
        from unittest.mock import Mock
        target = dict(self.lobby.match_target(), projectileSettings=True)
        self.lobby.match_target = lambda: target.copy()
        self.game.retail_session = Mock(stable=None)
        self.game._run = Mock()
        accepted = {'lightspinfusor': [35, 8]}
        self.lobby.projectile_settings = Mock(return_value=accepted)
        with patch('player_profile.load_projectile_settings', side_effect=AssertionError('legacy read')):
            self.assertEqual(self.game.start(), 'starting')
        self.game.thread.join(2)
        self.lobby.projectile_settings.assert_called_once_with('fixture', {})
        argv = self.game._run.call_args.args[0]
        self.assertEqual(json.loads(argv[argv.index('--projectile-inheritance') + 1]), accepted)

    def test_projectile_settings_launch_uses_the_authenticated_host_response(self):
        import json

        target = self.lobby.match_target()
        target['projectileSettings'] = True
        self.lobby.match_target = lambda: target.copy()
        proposed = {'lightspinfusor': [0, 100]}
        accepted = {'lightspinfusor': [35, 8]}
        event = threading.Event()
        captured = {}

        def register(ident, profile):
            self.assertEqual((ident, profile), ('fixture', proposed))
            captured['registered'] = True
            return accepted

        def run(argv, cwd, env, artifacts, budget, cancellation_path):
            captured['argv'] = argv
            event.wait(5)
            return {'status': 'cancelled_by_owner_request', 'job_active_processes_at_parent_exit': 0}

        self.lobby.projectile_settings = register
        self.game.owner.run_owned_job = run
        with patch('player_profile.load_projectile_settings', return_value=proposed):
            self.assertEqual(self.game.start(), 'starting')
        self.assertTrue(captured['registered'])
        self.game.stop()
        event.set()
        self.assertEqual(self.game.wait(5)['status'], 'stopped')
        argv = captured['argv']
        self.assertEqual(json.loads(argv[argv.index('--projectile-inheritance') + 1]), accepted)


    def test_lobby_restart_closes_only_the_replaced_owned_player_session(self):
        self.game.status = 'playing'
        self.game.match_id = 'expected'
        self.game.role = 'spectator'
        self.assertFalse(self.game.stop_replaced_match('expected'))
        self.game.role = 'public'
        self.assertFalse(self.game.stop_replaced_match('expected'))
        self.game.role = 'player'
        self.assertFalse(self.game.stop_replaced_match('another'))
        self.assertEqual(self.game.snapshot()['status'], 'playing')
        self.assertTrue(self.game.stop_replaced_match('expected'))
        self.assertEqual(self.game.snapshot()['status'], 'stopping')

    def test_direct_reconnect_retires_only_the_disconnected_game(self):
        self.lobby.reconnect_requires_new_game = True
        game = self.game
        game.status = 'playing'
        game.current_artifacts = game.artifacts / 'attempt'
        game.current_artifacts.mkdir()
        game.run = game.workspace / 'client-attempt'
        game.run.mkdir()
        events = game.run / 'events.txt'
        events.write_text('REMOTE_PAWN_READY|role=client\nRECONNECTING_TO_FIXED_SERVER\n'
                          'REMOTE_PAWN_READY|role=client\n')
        self.assertEqual(game.snapshot()['status'], 'playing')
        with events.open('a') as stream:
            stream.write('RECONNECTING_TO_FIXED_SERVER\nJOIN_REQUESTED\n')
        state = game.snapshot()
        self.assertEqual(state['status'], 'stopping')
        self.assertIn('Join game', state['error'])
        self.assertTrue((game.current_artifacts / 'stop.json').is_file())
        self.assertEqual(self.lobby.calls, 0)

    def test_cancel_permission_error_preserves_disconnect_only_after_verified_cleanup(self):
        game = self.game
        argv = ['client.py', '--join']
        reason = 'Disconnected from the match. Use Join game to reconnect.'
        cases = (
            ('failed', {'job_active_processes_after_cleanup': 0}, True, 'stop.json', reason),
            ('stopped', {'job_active_processes_after_cleanup': 0}, True, 'stop.json', None),
            ('quarantined', {'job_active_processes_after_cleanup': 1}, True, 'stop.json', reason),
            ('quarantined', {'job_active_processes_at_parent_exit': 0}, True, 'stop.json', reason),
            ('quarantined', {'job_active_processes_after_cleanup': 0, 'argv': ['unrelated']}, True,
             'stop.json', reason),
            ('quarantined', {'job_active_processes_after_cleanup': 0}, False, 'stop.json', reason),
            ('quarantined', {'job_active_processes_after_cleanup': 0}, True, 'unrelated.json', reason),
        )
        for index, (status, evidence, requested, filename, failure) in enumerate(cases):
            with self.subTest(status=status, evidence=evidence, requested=requested, filename=filename):
                artifacts = game.artifacts / f'cancel-{index}'

                def run(_argv, _cwd, _env, owner, **_options):
                    owner.mkdir(parents=True)
                    receipt = dict(status='supervisor_error', assigned_suspended=True, argv=argv)
                    receipt.update(evidence)
                    (owner / 'execution.json').write_text(json.dumps(receipt), encoding='utf-8')
                    raise PermissionError(13, 'Permission denied', str(artifacts / filename))

                game.owner.run_owned_job = run
                game.status, game.error = 'stopping', None
                game.failure_reason = failure
                game.stop_requested = failure is None
                game.cancellation_written = requested
                game._run(argv, artifacts)
                self.assertEqual(game.status, status)
                if status == 'quarantined':
                    self.assertIn('cleanup failed', game.error)
                else:
                    self.assertEqual(game.error, failure)

    def test_ranked_game_uses_the_fixed_room_target_and_owned_stop(self):
        metadata = {'map': 'Katabatic', 'matchId': 'a'*32, 'contentHash': 'a'*64}
        calls = []

        def target(room, game):
            calls.append((room, game))
            return dict(metadata, endpoint=self.lobby.endpoint)

        self.lobby.pug_target = target
        self.assertEqual(self.game.start_pug('room', metadata), 'starting')
        self.game.wait(5)
        self.assertEqual(calls, [('room', metadata)])
        self.assertEqual(self.lobby.calls, 0)

    def test_ranked_game_refuses_a_changed_match(self):
        metadata = {'map': 'Katabatic', 'matchId': 'a'*32, 'contentHash': 'a'*64}
        self.lobby.pug_target = lambda *args: dict(metadata, matchId='b'*32, endpoint=self.lobby.endpoint)
        with self.assertRaisesRegex(CommunityError, 'ranked match changed'):
            self.game.start_pug('room', metadata)
        self.assertIsNone(self.game.thread)

    def test_unready_lobby_does_not_start(self):
        self.lobby.endpoint = None
        with self.assertRaises(CommunityError):
            self.game.start()
        self.assertEqual(self.game.snapshot()['status'], 'failed')

    def test_public_join_stages_files_before_reserving_a_bot_slot(self):
        import json
        game, lobby = self.game, self.lobby
        (game.package/'package-manifest.json').write_text(json.dumps({'startup_contract':'prepared-client-v1'}))
        steps = []
        target = dict(lobby.match_target(), speedCaps={'light': 210, 'medium': 0, 'heavy': 135})
        lobby.public_map = lambda: target
        lobby.public_join = lambda name: steps.append(('reserve', name))
        lobby.public_target = lambda **_: target
        game._prepared_for_join = lambda revision: steps.append('prepare') or {'path':'prepared', 'sha256':'a'*64}
        game._run = lambda argv, artifacts: steps.append(argv)
        self.assertEqual(game._start(public_name='Player'), 'starting')
        game.thread.join(3)
        self.assertEqual(steps[:2], ['prepare', ('reserve', 'Player')])
        self.assertIn('--public-session', steps[2])
        self.assertNotIn('--speed-caps', steps[2])

    def test_selected_ui_map_cannot_launch_a_different_server_target(self):
        with patch.object(self.game.owner,'run_owned_job') as owner:
            with self.assertRaisesRegex(CommunityError,'selected map changed'):
                self.game.start(expected_map='Drydock')
            owner.assert_not_called()
        self.assertEqual(self.game.snapshot()['status'],'failed')

    def test_staging_failure_reports_child_reason_without_native_process(self):
        reason = 'Insufficient staging storage: need file bytes=8452589081 plus 2 GiB reserve; free=6568361984.'
        def run(argv, cwd, env, artifacts, budget, cancellation_path):
            artifacts.mkdir(parents=True)
            (artifacts/'stdout.log').write_text('CLIENT_STARTUP|phase=staging_game\nUnable to join: '+reason+'\n')
            return {'status':'terminal','exit_code':1,'job_active_processes_at_parent_exit':0}
        self.game.owner.run_owned_job = run
        self.game.start()
        result = self.game.wait(5)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['error'], reason)

    def test_startup_reason_does_not_hide_unknown_process_cleanup(self):
        def run(argv, cwd, env, artifacts, budget, cancellation_path):
            artifacts.mkdir(parents=True)
            (artifacts/'stdout.log').write_text('Unable to join: staging failed\n')
            return {'status':'terminal','exit_code':1}
        self.game.owner.run_owned_job = run
        self.game.start()
        result = self.game.wait(5)
        self.assertEqual(result['status'], 'quarantined')
        self.assertIn('cleanup',result['error'])

    def test_mismatched_map_never_starts_game(self):
        self.game.catalog_loader=lambda _: {'Katabatic':'b'*64}
        with self.assertRaises(CommunityError): self.game.start()
        self.assertEqual(self.game.snapshot()['status'],'failed')
        self.assertIsNone(self.game.thread)

    def test_changed_match_during_map_verification_never_starts_game(self):
        def load(_):
            self.lobby.match_id='replacement'
            return {'Katabatic':'a'*64}
        self.game.catalog_loader=load
        with self.assertRaises(CommunityError): self.game.start()
        self.assertEqual(self.game.snapshot()['status'],'failed')
        self.assertIsNone(self.game.thread)

    def test_a_new_endpoint_for_the_same_match_joins_through_it(self):
        # A direct host's endpoint is a local proxy for the current UDP grant; a long map preparation can
        # outlive it (GameServer01, Dec 3). The same match joins through the fresh endpoint.
        event = threading.Event()
        captured = {}
        def load(_):
            self.lobby.endpoint='100.80.168.96:18819'
            return {'Katabatic':'a'*64}
        def run(argv, cwd, env, artifacts, budget, cancellation_path):
            captured['argv'] = argv
            event.wait(5)
            return {'status':'cancelled_by_owner_request','job_active_processes_at_parent_exit':0}
        self.game.catalog_loader=load
        self.game.owner.run_owned_job = run
        self.assertEqual(self.game.start(), 'starting')
        self.game.stop()
        event.set()
        self.assertEqual(self.game.wait(5)['status'], 'stopped')
        self.assertIn('100.80.168.96:18819', captured['argv'])
        self.assertNotIn('100.80.168.96:18818', captured['argv'])

    def test_verification_does_not_block_snapshots_and_stop_prevents_launch(self):
        entered, release = threading.Event(), threading.Event()
        called = []
        def load(_):
            entered.set()
            release.wait(5)
            return {'Katabatic':'a'*64}
        self.game.catalog_loader = load
        self.game.owner.run_owned_job = lambda *a, **k: called.append(True)
        thread = threading.Thread(target=self.game.start)
        thread.start()
        try:
            self.assertTrue(entered.wait(2))
            snapshot_done = threading.Event()
            states = []
            def read():
                states.append(self.game.snapshot())
                snapshot_done.set()
            reader = threading.Thread(target=read)
            reader.start()
            self.assertTrue(snapshot_done.wait(1), 'verification held the UI snapshot lock')
            reader.join(1)
            self.assertEqual(states[0]['status'], 'starting')
            self.assertEqual(states[0]['progress'], 'Checking map files…')
            self.game.stop()
        finally:
            release.set()
            thread.join(3)
        self.assertEqual(self.game.snapshot()['status'], 'stopped')
        self.assertEqual(called, [])

    def test_new_contract_delegates_authenticated_selected_map_to_owned_child(self):
        import json
        (self.game.package/'package-manifest.json').write_text(json.dumps({'startup_contract':'verified-child-map-v1'}))
        def unexpected(_): raise AssertionError('duplicate parent hash')
        self.game.catalog_loader = unexpected
        done = threading.Event()
        captured = []
        def run(argv, *a, **k):
            captured.extend(argv)
            done.set()
            return {'status':'terminal','exit_code':1,'job_active_processes_after_cleanup':0}
        self.game.owner.run_owned_job = run
        target = self.lobby.match_target()
        self.lobby.match_target = lambda: dict(target, weather=False)
        self.game.start()
        self.assertTrue(done.wait(2))
        self.assertIn('--no-weather', captured)
        self.game.wait(2)
        self.assertEqual(captured[captured.index('--expected-map')+1], 'Katabatic')
        self.assertEqual(captured[captured.index('--expected-content-hash')+1], 'a'*64)

    def test_saved_weapon_loadout_is_passed_into_the_owned_player_launch(self):
        from player_profile import WEAPON_LOADOUT_FILE

        argv = []
        self.game.weapon_state = self.game.workspace/'starter-state'
        self.game.weapon_state.mkdir()
        choice = {'loadout': 531, 'slots': {'1': 380}}
        (self.game.weapon_state/WEAPON_LOADOUT_FILE).write_text(json.dumps(choice), encoding='utf-8')

        def owner(command, *args, **kwargs):
            argv.extend(command)
            return {'status': 'cancelled_by_owner_request', 'job_active_processes_after_cleanup': 0}

        self.game.owner.run_owned_job = owner
        self.game.start()
        self.game.wait(5)
        self.assertEqual(json.loads(argv[argv.index('--weapon-loadout')+1]), choice)

    def test_custom_skin_reaches_the_owned_player_client_when_its_library_is_available(self):
        state = self.game.workspace/'starter-state'
        self.game.weapon_state = state
        library = self.game.package/'weapon-library'
        skin = 'PandaMonium_Gilded_Fang'
        materials = library/'skins'/skin
        materials.mkdir(parents=True)
        state.mkdir()
        choice = {'loadout': 527, 'slots': {'1': 1}, 'skin': skin}
        (state/'weapon-loadout.json').write_text(json.dumps(choice), encoding='utf-8')
        for part in ('Body', 'Chamber'):
            (materials/f'MI_{part}.uasset').touch()
        argv = []

        def owner(command, *args, **kwargs):
            argv.extend(command)
            return {'status': 'cancelled_by_owner_request', 'job_active_processes_after_cleanup': 0}

        self.game.owner.run_owned_job = owner
        self.game.start()
        self.game.wait(5)
        self.assertEqual(json.loads(argv[argv.index('--weapon-loadout')+1]), choice)
        self.assertEqual(Path(argv[argv.index('--weapon-library')+1]), library)

    def test_player_and_spectator_targets_validate_host_minimap_policy(self):
        from community_transport import CommunityClient

        client = CommunityClient('community.test', 18443, '100.101.0.1', {})
        match = {'id': 'a' * 32, 'map': 'Katabatic', 'contentHash': 'b' * 64,
                 'address': '100.80.168.96', 'port': 18818, 'role': 'spectator'}
        with patch('community_transport.destination', return_value=self.lobby.endpoint):
            for observer in (False, True):
                with self.subTest(observer=observer):
                    legacy = client._validated_target(match, 'Katabatic', spectator=observer)
                    self.assertNotIn('minimapVisibility', legacy)
                    self.assertNotIn('boundaryWall', legacy)
                    for block in (True, False):
                        target = client._validated_target(dict(match, boundaryWall=block), 'Katabatic', spectator=observer)
                        self.assertIs(target['boundaryWall'], block)
                    with self.assertRaisesRegex(CommunityError, 'Invalid boundary wall'):
                        client._validated_target(dict(match, boundaryWall=1), 'Katabatic', spectator=observer)
                    hidden = client._validated_target(dict(match, minimapVisibility='hidden'), 'Katabatic',
                                                      spectator=observer)
                    self.assertEqual(hidden['minimapVisibility'], 'hidden')
                    with self.assertRaisesRegex(CommunityError, 'Invalid match minimap policy'):
                        client._validated_target(dict(match, minimapVisibility='yes'), 'Katabatic',
                                                 spectator=observer)

    def test_host_minimap_policy_reaches_the_game_client(self):
        manifest = self.game.package / 'package-manifest.json'
        manifest.write_text(json.dumps({'startup_contract': 'verified-child-map-v1'}))
        target = dict(self.lobby.match_target(), minimapVisibility='hidden_if_sensorless')
        self.lobby.match_target = lambda: dict(target)
        captured = []

        def run(argv, *args, **kwargs):
            captured.extend(argv)
            return {'status': 'terminal', 'exit_code': 1, 'job_active_processes_after_cleanup': 0}

        self.game.owner.run_owned_job = run
        self.game.start()
        self.game.wait(3)
        self.assertEqual(captured[captured.index('--minimap-visibility') + 1], 'hidden_if_sensorless')

    def test_lobby_boundary_warning_off_reaches_the_game_client(self):
        import json
        (self.game.package/'package-manifest.json').write_text(json.dumps({'startup_contract':'verified-child-map-v1'}))
        self.game.catalog_loader = lambda _: (_ for _ in ()).throw(AssertionError('duplicate parent hash'))
        for boundary, expected in (({'warn_players': False}, True), ({'warn_players': True}, False), (None, False)):
            with self.subTest(boundary=boundary):
                done, captured = threading.Event(), []

                def run(argv, *a, **k):
                    captured.extend(argv)
                    done.set()
                    return {'status':'terminal','exit_code':1,'job_active_processes_after_cleanup':0}
                self.game.owner.run_owned_job = run
                target = dict(self.lobby.match_target())
                target.pop('boundary', None)
                target.pop('boundaryWall', None)
                if boundary is not None:
                    target['boundary'] = boundary
                    target['boundaryWall'] = expected
                self.lobby.match_target = lambda target=target: dict(target)
                self.game.start()
                self.assertTrue(done.wait(2))
                self.game.wait(2)
                self.assertEqual('--no-boundary-warning' in captured, expected)
                if boundary is None:
                    self.assertNotIn('--boundary-wall', captured)
                else:
                    self.assertEqual(captured[captured.index('--boundary-wall') + 1], 'block' if expected else 'ignore')

    def test_unconfirmed_cleanup_is_quarantined(self):
        self.game.owner.run_owned_job = lambda *a,**k: {'status':'terminal','exit_code':0,'job_active_processes_at_parent_exit':1}
        self.game.start()
        self.assertEqual(self.game.wait(5)['status'], 'quarantined')
        with self.assertRaises(CommunityError):
            self.game.start()

    def test_runtime_failure_after_spawn_stops_owned_client_and_reports_failure(self):
        gate=threading.Event()
        def owner(*args,**kwargs):
            if not gate.wait(5): raise RuntimeError('test timed out')
            return {'status':'cancelled_by_owner_request','job_active_processes_after_cleanup':0}
        self.game.owner.run_owned_job=owner
        self.game.start()
        try:
            run=self.game.workspace/'client-000000000001';run.mkdir()
            owner_dir=self.game.current_artifacts/'owner';owner_dir.mkdir(exist_ok=True)
            (owner_dir/'stdout.log').write_text('Session: '+str(run)+'\n')
            events=run/'events.txt'
            events.write_text('REMOTE_PAWN_READY|role=client-extra\n')
            self.assertEqual(self.game.snapshot()['status'],'starting')
            events.write_text('REMOTE_PAWN_READY|role=client\n')
            self.assertEqual(self.game.snapshot()['status'],'playing')
            events.write_text(events.read_text()+'JETPACK_INPUT_ERROR|failure after spawn\n')
            with patch('community_game.os.replace',side_effect=OSError('busy')):
                with self.assertRaises(CommunityError): self.game.snapshot()
            self.assertEqual(self.game.status,'stopping')
            self.assertFalse(self.game.cancellation_written)
            self.assertEqual(self.game.snapshot()['status'],'stopping')
            self.assertTrue((self.game.current_artifacts/'stop.json').is_file())
        finally:
            gate.set()
        state=self.game.wait(5)
        self.assertEqual(state['status'],'failed')
        self.assertIn('runtime',state['error'])

    def test_final_scoreboard_closes_only_owned_game_and_returns_to_lobby(self):
        released = threading.Event()
        launched = threading.Event()
        argv = []
        match_target = self.lobby.match_target
        self.lobby.match_target = lambda: dict(match_target(), flagIndicators=True)
        self.game.flag_marker_percent = 100
        self.lobby.reconnect_requires_new_game = True

        def owner(command, *args, **kwargs):
            argv.extend(command)
            launched.set()
            if not released.wait(5):
                raise RuntimeError('test timed out')
            return {'status':'cancelled_by_owner_request', 'job_active_processes_after_cleanup':0}

        self.game.owner.run_owned_job = owner
        self.game.start()
        try:
            self.assertTrue(launched.wait(2))
            self.assertIn('--show-flag-indicators', argv)
            self.assertEqual(argv[argv.index('--flag-marker-percent') + 1], '100')
            from client_preparation import stable_lobby_path
            run = stable_lobby_path(self.game.workspace, self.game.package)
            run.mkdir()
            owner_dir = self.game.current_artifacts/'owner'
            owner_dir.mkdir(exist_ok=True)
            (owner_dir/'stdout.log').write_text('Session: '+str(run)+'\n')
            events = run/'events.txt'
            lines = 'REMOTE_PAWN_READY|role=client\nPOST_MATCH_SCOREBOARD_VISIBLE\n'
            events.write_text(lines)
            self.assertEqual(self.game.snapshot()['status'], 'playing')
            events.write_text(lines+'RECONNECTING_TO_FIXED_SERVER\n')
            self.assertEqual(self.game.snapshot()['status'], 'playing')
            self.assertFalse((self.game.current_artifacts/'stop.json').exists())
            events.write_text(lines+'POST_MATCH_RETURN_READY\n')
            closing = self.game.snapshot()
            self.assertEqual(closing['status'], 'stopping')
            self.assertEqual(closing['progress'], 'Match ended. The Starter is closing TRIBES 3 to return you to the lobby.')
            self.assertEqual(json.loads((self.game.current_artifacts/'stop.json').read_text()),
                             {'cancel': True, 'reason': 'Returning to the lobby after the results screen.'})
        finally:
            released.set()
        state = self.game.wait(5)
        self.assertEqual(state['status'], 'finished')
        self.assertEqual(state['progress'], 'Match ended. The Starter closed TRIBES 3 automatically. Back in the lobby.')
        self.assertIsNone(state['error'])

    def test_results_do_not_hide_a_failed_client_or_claim_a_natural_exit(self):
        game = self.game
        for outer, inner, active, status in ((3, 0, 0, 'failed'), (0, 3, 0, 'failed'), (None, 3, 0, 'failed'),
                                             (0, 0, 1, 'quarantined'), (0, 0, 0, 'finished')):
            with self.subTest(outer=outer, inner=inner, active=active):
                game.run = game.workspace / f'run-{outer}-{inner}-{active}'
                (game.run / 'execution').mkdir(parents=True)
                (game.run / 'execution/execution.json').write_text(json.dumps(dict(status='terminal', exit_code=inner)))
                (game.run / 'events.txt').write_text('POST_MATCH_SCOREBOARD_VISIBLE\nPOST_MATCH_RETURN_READY\n')
                game.current_artifacts = game.artifacts
                game.status, game.error, game.cancellation_written = 'playing', None, False
                game.stop_requested = game.scoreboard_return = False
                self.assertEqual(game.snapshot()['status'], 'stopping')
                outcome = 'cancelled_by_owner_request' if outer is None else 'terminal'
                game.owner.run_owned_job = lambda *a, **k: dict(status=outcome, exit_code=outer,
                                                               job_active_processes_after_cleanup=active)
                game._run([], game.artifacts)
                state = game.snapshot()
                self.assertEqual(state['status'], status)
                self.assertEqual(bool(state['error']), status != 'finished')
                self.assertNotIn('automatically', state['progress'] or '')

    def test_results_in_the_retail_menu_return_without_closing_the_game(self):
        from unittest.mock import Mock
        game = self.game
        game.retail_session = Mock(stopped=threading.Event())
        game.run = game.workspace / 'run'
        game.run.mkdir()
        (game.run / 'events.txt').write_text('POST_MATCH_SCOREBOARD_VISIBLE\nPOST_MATCH_RETURN_READY\n')
        game.current_artifacts = game.artifacts
        game.status = 'playing'
        self.assertEqual(game.snapshot()['progress'], 'Match ended. Returning to the lobby.')
        with patch('community_game.staged_session', return_value=game.run), patch.object(game, '_retire_payload'):
            for stopped in (False, True):
                game.retail_session.join.return_value = 'stopped'
                if stopped:
                    game.retail_session.stopped.set()
                game._run(['--prepared', 'prepared.json'], game.artifacts)
                state = game.snapshot()
                self.assertEqual(state['status'], 'stopped' if stopped else 'finished')
                self.assertEqual(state['progress'], None if stopped else 'Match ended. Back in the lobby.')

    def test_results_cancel_cannot_mask_a_launcher_error_that_won_the_race(self):
        game = self.game
        game.run = game.workspace / 'run'
        (game.run / 'execution').mkdir(parents=True)
        (game.run / 'execution/execution.json').write_text(json.dumps({'status': 'running'}))
        for code, expected in ((130, 'finished'), (3, 'failed')):
            with self.subTest(code=code):
                game.status, game.error = 'stopping', None
                game.scoreboard_return = game.stop_requested = game.cancellation_written = True
                game.owner.run_owned_job = lambda *a, **k: dict(status='cancelled_by_owner_request', exit_code=code,
                                                               job_active_processes_after_cleanup=0)
                game._run([], game.artifacts)
                state = game.snapshot()
                self.assertEqual(state['status'], expected)
                self.assertEqual('automatically' in (state['progress'] or ''), code == 130)

    def test_only_a_player_result_return_announces_an_automatic_close(self):
        game = self.game
        game.run = game.workspace / 'run'
        game.run.mkdir()
        game.current_artifacts = game.artifacts
        game.status = 'playing'
        for role, events in (('player', 'PAWN_DIED\nPOST_MATCH_SCOREBOARD_VISIBLE\n'),
                             ('spectator', 'POST_MATCH_RETURN_READY\n'), ('public', 'POST_MATCH_RETURN_READY\n'),
                             ('player', 'POST_MATCH_RETURN_READY\nRUNTIME_ERROR|failed\n')):
            with self.subTest(role=role, events=events):
                game.role = role
                (game.run / 'events.txt').write_text(events)
                state = game.snapshot()
                self.assertFalse(game.scoreboard_return)
                self.assertIsNone(state['progress'])
                if 'RUNTIME_ERROR' in events:
                    self.assertEqual(state['status'], 'stopping')
                    self.assertIn('runtime', state['error'])
                else:
                    self.assertEqual(state['status'], 'playing')
                    self.assertFalse((game.artifacts / 'stop.json').exists())

    def test_missing_playing_evidence_does_not_report_connected(self):
        gate=threading.Event()
        def owner(*args,**kwargs):
            gate.wait(5)
            return {'status':'terminal','exit_code':1,'job_active_processes_after_cleanup':0}
        self.game.owner.run_owned_job=owner;self.game.start()
        try:
            run=self.game.workspace/'client-000000000001';run.mkdir()
            owner_dir=self.game.current_artifacts/'owner';owner_dir.mkdir(exist_ok=True)
            (owner_dir/'stdout.log').write_text('Session: '+str(run)+'\n')
            events=run/'events.txt';events.write_text('REMOTE_PAWN_READY|role=client\n')
            self.assertEqual(self.game.snapshot()['status'],'playing')
            events.unlink()
            with self.assertRaises(CommunityError): self.game.snapshot()
        finally:
            gate.set();self.game.wait(5)


if __name__ == '__main__':
    unittest.main(verbosity=2)
