"""Verify the native Starter does not run Steam during startup."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
from pathlib import Path
from hashlib import sha256
import json
import os
import runpy
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from player_profile import VEHICLE_KEYS
from ubuntu_join_worker import serve, status, voice_preferences


class VoicePreferencesTest(unittest.TestCase):
    def test_live_poll_keeps_mute_through_read_failures(self):
        previous = {'enabled': False, 'key': 75}
        with patch.dict(sys.modules, {'direct_network': SimpleNamespace(read_json=Mock())}):
            read = sys.modules['direct_network'].read_json
            for error in (OSError('busy'), ValueError('invalid'), FileNotFoundError()):
                read.side_effect = error
                self.assertEqual(voice_preferences('voice', previous), previous)
            self.assertEqual(voice_preferences('voice'), {})
            read.side_effect = None
            read.return_value = {'key': 74}
            self.assertEqual(voice_preferences('voice', previous), {'enabled': False, 'key': 74})
            for bad in ([], {}, {'enabled': 'false'}):
                read.return_value = bad
                self.assertEqual(voice_preferences('voice', previous), previous)
                self.assertFalse(voice_preferences('voice')['enabled'])
            read.return_value = {'enabled': True, 'key': 74}
            self.assertEqual(voice_preferences('voice', previous), read.return_value)

if sys.platform == 'linux':
    from ubuntu_starter import (APP_ID, HANDOFF_WAIT, MARKER, SNAP_LOCK, GameHandoff, deferred_release_offer, dispatch,
                                main, steam_persona)
    from ubuntu_startup import StarterBusy, exclusive


@unittest.skipUnless(sys.platform == 'linux', 'Uses the Linux Starter lock')
class UbuntuStartupReleaseTests(unittest.TestCase):
    def test_before_game_switch_waits_for_steam_to_release_the_dispatcher(self):
        import ubuntu_starter
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp)
            with exclusive(state / 'steam-session.lock'):
                with self.assertRaisesRegex(StarterBusy, 'still closing'):
                    ubuntu_starter.wait_for_menu_exit(state, timeout=0)
            ubuntu_starter.wait_for_menu_exit(state, timeout=0)

    def test_failed_prelaunch_install_retries_current_menu_only_once(self):
        import ubuntu_starter
        with (tempfile.TemporaryDirectory() as temp,
              patch.dict(sys.modules, direct_client=SimpleNamespace(), tkinter=SimpleNamespace(messagebox=Mock())),
              patch('code_sets.running_release', return_value={'channel': 'test'}),
              patch.object(ubuntu_starter, 'open_menu', side_effect=[
                  ('retry', 'Update unavailable'), ('closed', None)]) as menu):
            self.assertEqual(main([], owned_state=Path(temp)), 0)
            self.assertEqual(menu.call_count, 2)

    def test_not_now_starts_the_current_release_without_a_second_window(self):
        import ubuntu_starter
        warning = Mock()
        with (tempfile.TemporaryDirectory() as temp,
              patch.dict(sys.modules, direct_client=SimpleNamespace(),
                         tkinter=SimpleNamespace(messagebox=SimpleNamespace(showwarning=warning))),
              patch('code_sets.running_release', return_value={'channel': 'test'}),
              patch.object(ubuntu_starter, 'open_menu', side_effect=[('retry', None), ('closed', None)]) as menu):
            self.assertEqual(main([], owned_state=Path(temp)), 0)
            self.assertEqual(menu.call_count, 2)
        warning.assert_not_called()

    def test_channel_restart_releases_the_starter_lock_before_exec(self):
        import ubuntu_startup

        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary) / 'base'
            state = Path(temporary) / 'state'
            selected = base / '.phoenix-linux-releases' / 'releases' / 'test-v2026.12.02.009'
            base.mkdir()
            state.mkdir()
            (base / 'linux-support.json').touch()
            (base / 'linux_release.py').touch()

            def native(_args, *, owned_state):
                self.assertEqual(owned_state, state)
                with self.assertRaises(StarterBusy), exclusive(state / 'starter.lock'):
                    self.fail('The running Starter should own the lock.')
                return 0

            def restart(folder, arguments):
                with exclusive(state / 'starter.lock'):
                    self.assertEqual((folder, arguments), (selected, []))

            with (patch.object(sys, 'path', sys.path.copy()),
                  patch.object(ubuntu_startup, 'ROOT', base),
                  patch.object(ubuntu_startup, 'private_area', return_value=state),
                  patch.object(ubuntu_startup, 'launch_release', side_effect=restart) as launch,
                  patch('linux_release.active_folder', side_effect=(base, selected)),
                  patch('ubuntu_starter.main', side_effect=native)):
                self.assertEqual(ubuntu_startup.main([]), 0)
            launch.assert_called_once()


class UbuntuJoinWorkerTest(unittest.TestCase):
    def check_cancelled_offer(self, *, during_setup):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root/'joins'/'fixture'
            directory.mkdir(parents=True)
            request = dict(connection={}, code=None, token=None, player=None, role='public',
                           queued_offer=True, direct_session='c'*32, team='auto', name='Pilot')
            (directory/'claimed.json').write_text(json.dumps(request), encoding='utf-8')
            cancel = directory/'cancel'
            if not during_setup:
                cancel.touch()

            leave, close = Mock(), Mock()

            class Lobby:
                def __init__(self, *_args, **_kwargs):
                    self.public_leave, self.close = leave, close

                def capabilities(self):
                    cancel.touch()
                    return {}

            def start(name, *, team, cancel):
                self.assertTrue(cancel.is_set())
                leave()  # DirectGame releases the stopped attempt.
                return 'stopped'

            game = SimpleNamespace(start_public=Mock(side_effect=start), snapshot=lambda: {'status': 'idle'},
                                   thread=None, stop=Mock())
            sync = SimpleNamespace(start=Mock(), cancelled=threading.Event())
            direct = SimpleNamespace(DirectClient=Lobby, DirectGame=Mock(return_value=game))
            with patch.dict(sys.modules, direct_client=direct, map_sync=SimpleNamespace(MapSync=Mock(return_value=sync))):
                self.assertEqual(serve(directory, root, root, root, None), 0)
            self.assertEqual(game.start_public.call_count, int(during_setup))
            leave.assert_called_once_with()
            close.assert_called_once_with()
            self.assertEqual(json.loads((directory/'status.json').read_bytes())['status'], 'stopped')

    def test_cancelled_offer_after_steam_claim_releases_before_launch(self):
        self.check_cancelled_offer(during_setup=False)

    def test_cancelled_offer_after_setup_reaches_game_as_stopped(self):
        self.check_cancelled_offer(during_setup=True)

    def join(self, sync, caps, *, session=None, through_bridge=False, spectator=False,
             public=False, team=None, flag_marker_percent=None, server_label=None, vehicle_key=None, budget=None, seat_keys=None):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            directory = root/'joins'/'fixture'
            directory.mkdir(parents=True)
            workspace = root/'game files'
            game_dir = root/'Steam Library' if through_bridge else root
            package = root
            request = {
                'connection': {}, 'issued': time.time(), 'code': 'TEST', 'token': 'fixture',
                'player': 'player', 'role': 'player', 'map': 'Stonehenge2026', 'match': 'match',
            }
            if session is not None:
                request['direct_session'] = session
            if flag_marker_percent is not None:
                request['flag_marker_percent'] = flag_marker_percent
            if budget is not None:
                request['network_budget'] = budget
            if vehicle_key is not None:
                request['vehicle_key'] = vehicle_key
            if seat_keys is not None:
                request['vehicle_seat_keys'] = seat_keys
            if server_label is not None:
                request['match_server_label'] = server_label
            watch_id, watch_token = 'fixture-watch-id', 'T' * 32
            if spectator:
                request.update(role='spectator', watch_id=watch_id, watch_token=watch_token)
            if public:
                request.update(role='public', name='Pilot')
                if team is not None:
                    request['team'] = team
            (directory/'claimed.json').write_text(json.dumps(request), encoding='utf-8')
            observed = []

            class Lobby:
                def __init__(self, *_args, **_kwargs):
                    self.lock = threading.RLock()
                    self._watch_tokens = {}
                    self.direct_session = 'a'*32
                    self.close = Mock()

                def capabilities(self):
                    observed.append(self.direct_session)
                    return caps

                def begin_game_attempt(self):
                    self.direct_session = 'b'*32

            def start(**_kwargs):
                lobby = direct.DirectGame.call_args.args[0]
                if budget is not None:
                    expected = budget if type(budget) is int and budget in (500000, 750000) and not spectator else 0
                    self.assertEqual(lobby.network_budget, expected)
                    lobby.network_budget = -1
                lobby.begin_game_attempt()
                if budget is not None:
                    self.assertEqual(lobby.network_budget, expected)
                observed.append(lobby.direct_session)

            game = SimpleNamespace(start=Mock(side_effect=start), snapshot=lambda: {'status': 'finished'},
                                   thread=None, stop=Mock())
            def spectate(value):
                self.assertEqual(value, watch_id)
                lobby = direct.DirectGame.call_args.args[0]
                self.assertEqual(lobby._watch_tokens.pop(watch_id), watch_token)
                start()
            game.start_spectating = Mock(side_effect=spectate)
            game.stop_spectating = Mock()
            game.start_public = Mock(side_effect=lambda *args, **kwargs: start())
            direct = SimpleNamespace(DirectClient=Lobby, DirectGame=Mock(return_value=game))
            map_sync = Mock(return_value=sync)
            with patch.dict(sys.modules, direct_client=direct, map_sync=SimpleNamespace(MapSync=map_sync)):
                if through_bridge:
                    bridge = Path(__file__).with_name('linux_bootstrap.pyw')
                    package = bridge.resolve().parent
                    main = runpy.run_path(str(bridge))['main']
                    launch_dir = root/'launch'
                    launch_dir.mkdir()
                    ca = b'fixture certificate'
                    (launch_dir/'ca-bundle.pem').write_bytes(ca)
                    args = [str(bridge), '--game-dir', str(game_dir), '--workspace', str(workspace),
                            '--launch-dir', str(launch_dir), '--ca-sha256', sha256(ca).hexdigest(),
                            '--ubuntu-join', str(directory)]
                    context = SimpleNamespace(check_hostname=True, verify_mode=ssl.CERT_REQUIRED)
                    with patch.object(sys, 'argv', args), patch.dict(os.environ), \
                            patch.object(ssl, 'create_default_context', return_value=context), \
                            patch.dict(main.__globals__, check_proton=Mock(return_value='fixture'),
                                       check_owned_jobs=Mock()):
                        self.assertEqual(main(), 0, (launch_dir/'bridge.log').read_text(encoding='utf-8'))
                else:
                    self.assertEqual(serve(directory, package, game_dir, workspace, None), 0)
            lobby = direct.DirectGame.call_args.args[0]
            self.assertEqual(lobby.match_server_label, server_label)
            map_sync.assert_called_once_with(lobby, package, workspace)
            direct.DirectGame.assert_called_once_with(
                lobby, package, game_dir, workspace, workspace/'direct-desktop-control', map_sync=sync,
                flag_marker_percent=flag_marker_percent or 100, weapon_state=directory.parent.parent,
                vehicle_key=vehicle_key if vehicle_key in VEHICLE_KEYS else 'G',
                vehicle_seat_keys=('J', 'H') if seat_keys == ['J', 'H'] else ('F1', 'F2'))
            outcome = json.loads((directory/'status.json').read_bytes())
            if spectator:
                game.start_spectating.assert_called_once_with(watch_id)
                game.start.assert_not_called()
                self.assertTrue(outcome['watch_released'])
            elif public:
                if team is None or team == 'auto':
                    game.start_public.assert_called_once_with('Pilot')
                else:
                    game.start_public.assert_called_once_with('Pilot', team=team)
                game.start.assert_not_called()
                game.start_spectating.assert_not_called()
            else:
                game.start.assert_called_once_with(expected_map='Stonehenge2026', expected_match_id='match')
            self.assertEqual(outcome['status'], 'finished')
            lobby.close.assert_called_once()
            return observed

    def test_proton_handoff_enables_the_advertised_per_match_sync(self):
        sync = SimpleNamespace(session_enabled=False, start=Mock(), cancelled=threading.Event())
        self.join(sync, {'mapFileSync': 2, 'mapSessionSync': 3})
        sync.start.assert_called_once_with(2, session_version=3)

    def test_worker_keeps_the_legacy_client_signature(self):
        sync = SimpleNamespace(start=Mock(), cancelled=threading.Event())
        self.join(sync, {'mapFileSync': 2, 'mapSessionSync': 3})
        sync.start.assert_called_once_with(2)

    def test_worker_uses_the_gui_network_budget_after_reset(self):
        for rate in (500000, 750000, 0, '500000', 500000.0, -1):
            with self.subTest(rate=rate):
                sync = SimpleNamespace(session_enabled=False, start=Mock(), cancelled=threading.Event())
                observed = self.join(sync, {'mapFileSync': 2}, session='c'*32, budget=rate)
                # The worker catches launch failures. Demand the observation after both rate checks.
                self.assertEqual(observed, ['c'*32, 'c'*32])

    def test_worker_keeps_the_gui_admission_through_game_start(self):
        sync = SimpleNamespace(session_enabled=False, start=Mock(), cancelled=threading.Event())
        session = 'c'*32
        observed = self.join(sync, {'mapFileSync': 2, 'mapSessionSync': 3}, session=session)
        self.assertEqual(observed, [session, session])

    def test_proton_bridge_passes_cli_paths_and_flag_size_to_the_join_worker(self):
        sync = SimpleNamespace(session_enabled=False, start=Mock(), cancelled=threading.Event())
        self.join(sync, {'mapFileSync': 2, 'mapSessionSync': 3}, through_bridge=True, flag_marker_percent=75,
                  server_label='Palo Alto (US West)', vehicle_key='H')

    def test_guard_worker_accepts_only_two_distinct_supported_seat_keys(self):
        for keys in (['J', 'H'], ['H', 'H'], ['W', 'H'], ['J'], 3, {}):
            with self.subTest(keys=keys):
                sync = SimpleNamespace(session_enabled=False, start=Mock(), cancelled=threading.Event())
                self.join(sync, {'mapFileSync': 2, 'mapSessionSync': 3}, through_bridge=True, seat_keys=keys)

    def test_worker_passes_the_starters_vehicle_key_and_plays_an_unknown_one_with_g(self):
        # T3FrontEndClient#859
        for key in ('ThumbMouseButton', 'W', 7):
            with self.subTest(key=key):
                sync = SimpleNamespace(session_enabled=False, start=Mock(), cancelled=threading.Event())
                self.join(sync, {'mapFileSync': 2, 'mapSessionSync': 3}, through_bridge=True, vehicle_key=key)

    def test_proton_worker_preserves_public_team_or_defaults_to_auto(self):
        for team in ('blue', 'red', 'auto', None):
            with self.subTest(team=team):
                sync = SimpleNamespace(session_enabled=False, start=Mock(), cancelled=threading.Event())
                session = 'c'*32
                observed = self.join(sync, {'mapFileSync': 2, 'mapSessionSync': 3},
                                     through_bridge=True, session=session, public=True, team=team)
                self.assertEqual(observed, [session, session])

    def test_proton_worker_uses_reserved_spectator_grant_and_session(self):
        session = 'c' * 32
        sync = SimpleNamespace(session_enabled=False, start=Mock(), cancelled=threading.Event())
        observed = self.join(sync, {'mapFileSync': 2, 'mapSessionSync': 3}, session=session,
                             through_bridge=True, spectator=True)
        self.assertEqual(observed, [session, session])


@unittest.skipUnless(sys.platform == 'linux', 'Native Ubuntu tests run on Linux')
class UbuntuHandoffTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.state = Path(self.home.name)/'ClanWarsUbuntuStarter'
        self.state.mkdir(mode=0o700)
        self.lobby = SimpleNamespace(lock=threading.RLock(),connection={'access_token':'fixture'},
                                     code='TEST',token='fixture',player_id='player',direct_session='a'*32)
        self.lobby.begin_game_attempt = lambda: setattr(self.lobby, 'direct_session', 'b'*32)

    def test_native_probe_never_calls_steam(self):
        fixture = SimpleNamespace(capabilities=lambda:{'publicCTF':True},live_matches=lambda:[],
                                  close=lambda:None,server_maps={'Test':{}})
        direct = SimpleNamespace(DirectClient=lambda *a:fixture,group_connection=lambda *a:{})
        with patch.dict(sys.modules, direct_client=direct),                 patch.dict(os.environ, XDG_DATA_HOME=str(self.state.parent)),                 patch('ubuntu_starter.subprocess.Popen') as launch:
            self.assertEqual(main(['--check-lobby']),0)
            launch.assert_not_called()

    def test_explicit_join_is_claimed_once_and_uses_separate_prefix(self):
        calls = []
        self.lobby.match_server_label = 'Palo Alto (US West)'
        self.lobby.network_budget = 500000
        handoff = GameHandoff(self.lobby,self.state,launch=lambda argv,**_:calls.append(argv))
        self.assertEqual(handoff.snapshot()['status'],'idle')
        self.assertFalse(calls)
        with (patch('ubuntu_starter.shutil.which',return_value='/usr/bin/steam'),
              patch('player_profile.load_flag_marker_percent', return_value=75),
              patch('player_profile.load_vehicle_seat_keys', return_value=('K', 'L'))):
            self.assertEqual(handoff.start(expected_map='Stonehenge2026',expected_match_id='match'),'starting')
        request = handoff.directory
        self.assertEqual((request/'request.json').stat().st_mode & 0o777,0o600)
        details = json.loads((request/'request.json').read_bytes())
        self.assertEqual(details['direct_session'], self.lobby.direct_session)
        self.assertEqual(details['flag_marker_percent'], 75)
        self.assertEqual(details['vehicle_seat_keys'], ['K', 'L'])
        self.assertEqual(details['network_budget'], 500000)
        self.assertEqual(details['match_server_label'], 'Palo Alto (US West)')
        self.assertEqual(self.lobby.direct_session, 'b'*32)
        argv = ['proton', 'run', 'original.exe', calls[0][-1]]
        self.assertEqual(calls[0][:3],['/usr/bin/steam','-applaunch',APP_ID])
        self.assertTrue(calls[0][-1].startswith(MARKER))

        def launch(_root, full, env, **kwargs):
            self.assertEqual(full,argv[:-1])
            self.assertTrue((request/'claimed.json').is_file())
            self.assertEqual(env['STEAM_COMPAT_DATA_PATH'],str(self.state/'compatdata'))
            self.assertEqual(kwargs['workspace'],self.state/'game-files')
            self.assertEqual(kwargs['join_directory'], request)
            return ['proton','run','--launch-dir','Z:\\dummy','--ubuntu-join','S:\\request'],env,None

        def run(command, *_):
            self.assertEqual(command[-2:], ['--ubuntu-join', 'S:\\request'])
            status(request,'finished')
            return 0

        with patch.dict(os.environ, XDG_DATA_HOME=str(self.state.parent)),                 patch('ubuntu_starter.prepare_launch',side_effect=launch) as prep,                 patch('ubuntu_starter.run_in_terminal',side_effect=run):
            self.assertEqual(dispatch(argv),0)
            with self.assertRaisesRegex(ValueError,'expired'):
                dispatch(argv)
            prep.assert_called_once()
        self.assertEqual(handoff.snapshot()['status'],'finished')
        self.assertFalse((request/'claimed.json').exists())

    def test_public_team_passes_through_the_native_steam_handoff(self):
        for team in ('blue', 'red', 'auto'):
            with self.subTest(team=team):
                launch = Mock()
                handoff = GameHandoff(self.lobby, self.state, launch=launch)
                with patch('ubuntu_starter.shutil.which', return_value='/usr/bin/steam'):
                    self.assertEqual(handoff.start_public('Pilot', team=team), 'starting')
                request = handoff.directory
                command = ['proton', 'run', 'original.exe', launch.call_args.args[0][-1]]

                def run(*_args):
                    details = json.loads((request/'claimed.json').read_bytes())
                    self.assertEqual((details['role'], details['name'], details['team']),
                                     ('public', 'Pilot', team))
                    self.assertEqual(details['direct_session'], self.lobby.direct_session)
                    status(request, 'finished')
                    return 0

                with patch.dict(os.environ, XDG_DATA_HOME=str(self.state.parent)), \
                        patch('ubuntu_starter.prepare_launch', return_value=([], {}, None)), \
                        patch('ubuntu_starter.run_in_terminal', side_effect=run):
                    self.assertEqual(dispatch(command), 0)
                self.assertEqual(handoff.snapshot()['status'], 'finished')

    def test_a_menu_start_hands_its_times_to_proton_and_says_when_the_game_was_closed(self):
        import ubuntu_menu
        from release_installs import START_TIMES_ENV

        def handed(last):
            request = self.state/'joins'/os.urandom(16).hex()
            request.mkdir(parents=True)
            (request/'request.json').write_text(json.dumps(ubuntu_menu.menu_request({})), encoding='utf-8')
            seen = {}

            def run(_argv, env, *_):
                seen['times'] = env[START_TIMES_ENV]
                status(request, last)  # Proton ends without a final report
                return 0

            with patch.dict(os.environ, XDG_DATA_HOME=str(self.state.parent)), \
                    patch('ubuntu_starter.prepare_launch', return_value=([], {}, self.state)), \
                    patch('ubuntu_starter.run_in_terminal', side_effect=run):
                self.assertEqual(dispatch(['proton', 'run', 'original.exe', MARKER + request.name]), 0)
            return seen['times'], json.loads((request/'status.json').read_bytes())

        times, outcome = handed('playing')
        stages = [item.partition('=') for item in times.split(';')]
        self.assertEqual([name for name, _, _ in stages], ['asked-steam', 'steam-handed-over', 'proton-paths-ready'])
        self.assertEqual(sorted(float(moment) for _, _, moment in stages), [float(moment) for _, _, moment in stages])
        self.assertEqual(outcome['status'], 'failed')
        self.assertTrue(outcome['error'].startswith('The game was closed while the menu was open. Log: '))
        _, outcome = handed('starting')
        self.assertTrue(outcome['error'].startswith('Proton exited with code 0 before reporting game status.'))

    def test_ordinary_steam_play_preserves_its_command(self):
        command = ['steam-runtime','proton','run','ordinary-game.exe','-argument']
        with patch('ubuntu_starter.os.execvp',side_effect=OSError) as execute, self.assertRaises(OSError):
            dispatch(command)
        execute.assert_called_once_with(command[0],command)

    def test_spectator_handoff_retains_the_admission_and_releases_a_cancelled_request(self):
        watch_id, watch_token = 'fixture-watch-id', 'T' * 32
        self.lobby._watch_tokens = {watch_id: watch_token}
        self.lobby.release_spectator = Mock()
        launch = Mock()
        handoff = GameHandoff(self.lobby, self.state, launch=launch)
        with patch('ubuntu_starter.shutil.which', return_value='/usr/bin/steam'):
            self.assertEqual(handoff.start_spectating(watch_id), 'starting')
        request = json.loads((handoff.directory/'request.json').read_bytes())
        self.assertEqual((request['watch_id'], request['watch_token']), (watch_id, watch_token))
        self.assertEqual(request['direct_session'], 'a' * 32)
        self.assertNotIn(watch_token, launch.call_args.args[0])
        handoff.stop_spectating()
        self.assertFalse((handoff.directory/'request.json').exists())
        self.lobby.release_spectator.assert_called_once_with(watch_id)

    def test_snap_dispatch_finds_the_host_request_after_shaders_and_shares_its_game_lock(self):
        home = Path(self.home.name)
        common = home/'snap/steam/common'
        calls = []
        handoff = GameHandoff(self.lobby, self.state, launch=lambda argv, **_: calls.append(argv))
        with patch('ubuntu_starter.shutil.which', return_value='/snap/bin/steam'), patch.dict(os.environ, HOME=str(home)):
            self.assertEqual(handoff.start(expected_match_id='match'), 'starting')
        request = handoff.directory
        snap_state = common/'.local/share/ClanWarsUbuntuStarter'
        self.assertEqual(request.parent, snap_state/'joins')
        self.assertTrue((snap_state/SNAP_LOCK).samefile(self.state/'steam-session.lock'))
        stamp = time.time() - 240
        os.utime(request/'request.json', (stamp, stamp))
        self.assertGreater(HANDOFF_WAIT, 240)
        argv = ['proton', 'run', 'original.exe', calls[0][-1]]

        def launch(_root, full, env, **kwargs):
            self.assertEqual(full, argv[:-1])
            self.assertEqual(kwargs['workspace'], snap_state/'game-files')
            self.assertEqual(kwargs['join_directory'], request)
            self.assertEqual(env['STEAM_COMPAT_DATA_PATH'], str(snap_state/'compatdata'))
            self.assertGreater((request/'claimed.json').stat().st_mtime, stamp + 200)
            return ['proton','run','--launch-dir','Z:\\dummy','--ubuntu-join','S:\\request'], env, None

        def run(*_args):
            status(request, 'finished')
            return 0

        snap_env = {'SNAP_NAME': 'steam', 'SNAP_USER_COMMON': str(common),
                    'HOME': str(common/'revision'), 'XDG_DATA_HOME': str(common/'unrelated')}
        with patch.dict(os.environ, snap_env), patch('ubuntu_starter.prepare_launch', side_effect=launch), \
                patch('ubuntu_starter.run_in_terminal', side_effect=run):
            with exclusive(self.state/'steam-session.lock'), self.assertRaises(StarterBusy):
                dispatch(argv)
            self.assertTrue((request/'request.json').is_file())
            self.assertEqual(dispatch(argv), 0)
        self.assertEqual(handoff.snapshot()['status'], 'finished')

    def test_snap_and_native_personas_select_the_selected_steam_install(self):
        home = Path(self.home.name)
        native = home/'.steam/root/config'
        snap = home/'snap/steam/common/.local/share/Steam/config'
        def vdf(folder, name, recent='1'):
            folder.mkdir(parents=True, exist_ok=True)
            (folder/'loginusers.vdf').write_text(
                '"users"\n{\n"76561198000000001"\n{\n"PersonaName" "Previous"\n"MostRecent" "0"\n}\n'
                f'"76561198000000002"\n{{\n"PersonaName" "{name}"\n"MostRecent" "{recent}"\n}}\n}}\n',
                encoding='utf-8')
        vdf(native, 'Native Pilot')
        vdf(snap, r'Snap \"Pilot\" {CTF}')
        with patch.dict(os.environ, XDG_DATA_HOME=str(home/'xdg')):
            self.assertEqual(steam_persona('/usr/bin/steam', home), 'Native Pilot')
            self.assertEqual(steam_persona('/snap/bin/steam', home), 'Snap "Pilot" {CTF}')
            vdf(snap, 'Previous', recent='0')
            self.assertIsNone(steam_persona('/snap/bin/steam', home))

    def test_snap_persona_falls_back_to_the_single_account_in_an_alternate_config(self):
        home = Path(self.home.name)
        config = home/'snap/steam/current/.steam/root/config'
        config.mkdir(parents=True)
        (config/'loginusers.vdf').write_text(
            r'''
            // account data written by Steam
            "Users"
            {
                "76561198000000001" // account comment
                {
                    "PersonaName" "Pilot \"One\" {CTF}"
                    "Extra" { "Nested" "value" }
                }
            }
            ''', encoding='utf-8-sig')
        self.assertEqual(steam_persona('/snap/bin/steam', home), 'Pilot "One" {CTF}')


def linux_starter_module():
    """ubuntu_starter, importable on the Windows CI runner too (its terminal modules are only used later)."""
    import types
    stubs = {name: types.ModuleType(name) for name in ('pty', 'termios', 'fcntl') if name not in sys.modules}
    with patch.dict(sys.modules, stubs):
        sys.modules.pop('ubuntu_starter', None)
        import ubuntu_starter
    return ubuntu_starter


class UbuntuUnreachableServerTest(unittest.TestCase):
    """#249: the Linux Starter explains an unreachable server in the branded window, not only on stderr."""

    def setUp(self):
        self.starter = linux_starter_module()
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.state = Path(self.home.name)

    def direct(self, error):
        class CommunityError(Exception):
            pass

        def walk(root, *, profile, report):
            raise error
        return SimpleNamespace(ConnectReport=Mock(return_value=SimpleNamespace(channel=None)),
                               CommunityError=CommunityError, preferred_group_lobby=Mock(side_effect=walk))

    def run_main(self, direct, args=(), recovered=None):
        on_ready = Mock()
        with (patch.dict(sys.modules, direct_client=direct),
              patch('code_sets.running_release', return_value={'channel': 'stable', 'version': '2026.12.04.001'}),
              patch.object(self.starter, 'recover_unreachable', return_value=recovered) as recover,
              patch.object(self.starter, 'show_starter', return_value=None) as show,
              patch.object(self.starter.os, 'umask', create=True)):
            code = self.starter.main(list(args), owned_state=self.state, on_ready=on_ready)
        return code, recover, show, on_ready

    def test_failed_sign_in_shows_the_window_and_quit_exits_cleanly(self):
        direct = self.direct(TimeoutError('timed out'))
        code, recover, show, on_ready = self.run_main(direct)
        self.assertEqual(code, 0)
        recover.assert_called_once_with(direct.ConnectReport.return_value, self.state)
        self.assertIs(direct.preferred_group_lobby.call_args.kwargs['report'], direct.ConnectReport.return_value)
        show.assert_not_called()
        on_ready.assert_called_once()  # the verified update stays

    def test_retry_that_connects_opens_the_starter(self):
        lobby = Mock()
        code, recover, show, _ready = self.run_main(self.direct(TimeoutError()), recovered=(lobby, ('id', 'Atlanta')))
        self.assertEqual(code, 0)
        self.assertIs(show.call_args.args[0], lobby)
        self.assertEqual(show.call_args.kwargs['selected'], ('id', 'Atlanta'))
        lobby.close.assert_called()

    def test_check_lobby_keeps_the_console_error(self):
        with self.assertRaises(TimeoutError):
            self.run_main(self.direct(TimeoutError('timed out')), args=['--check-lobby'])

    def test_window_has_no_invitation_or_offline_and_no_display_falls_back_to_the_console(self):
        import tkinter
        report = SimpleNamespace(headline=lambda: "Can't reach the server", summary=lambda: 'Starter tried Atlanta.')
        recover = Mock(return_value=('quit', None))
        with (patch('tkinter.Tk') as tk_root,
              patch.dict(sys.modules, direct_client=SimpleNamespace(recover_from_connect_failure=recover))):
            self.assertIsNone(self.starter.recover_unreachable(report, self.state))
        kwargs = recover.call_args.kwargs
        self.assertEqual((kwargs['saved'], kwargs['local_available'], kwargs['voice']), (None, False, False))
        tk_root.return_value.destroy.assert_called_once()
        with (patch('tkinter.Tk', side_effect=tkinter.TclError('no display')),
              patch.dict(sys.modules, direct_client=SimpleNamespace(recover_from_connect_failure=recover))):
            with self.assertRaisesRegex(RuntimeError, "Can't reach the server. Starter tried Atlanta."):
                self.starter.recover_unreachable(report, self.state)


class UbuntuShortcutChannelTest(unittest.TestCase):
    """The Linux menu entries pass --channel stable|test to the base install (#154)."""

    def startup(self):
        import types
        stubs = {name: types.ModuleType(name) for name in ('fcntl',) if name not in sys.modules}
        with patch.dict(sys.modules, stubs):
            sys.modules.pop('ubuntu_startup', None)
            import ubuntu_startup
        return ubuntu_startup

    def test_a_leading_channel_picks_this_launchs_release_and_is_removed(self):
        startup = self.startup()
        with (patch('linux_release.shortcut_folder', return_value=Path('beta')) as pick,
              patch('linux_release.write_menu_entries') as menu, patch('sys.stderr')):
            self.assertEqual(startup.shortcut_channel(['--channel', 'test']), ([], Path('beta')))
            pick.assert_called_once_with(startup.ROOT, 'test')
            menu.assert_called_once_with(startup.ROOT)
            self.assertEqual(startup.shortcut_channel(['--channel=stable']), ([], Path('beta')))
            self.assertEqual(pick.call_args.args, (startup.ROOT, 'stable'))

    def test_other_arguments_are_left_alone_and_a_bad_channel_never_stops_the_starter(self):
        startup = self.startup()
        with (patch('linux_release.shortcut_folder') as pick, patch('linux_release.write_menu_entries') as menu):
            self.assertEqual(startup.shortcut_channel(['--dispatch', '--channel', 'test']),
                             (['--dispatch', '--channel', 'test'], None))
            menu.assert_not_called()  # a dispatch is not a player's launch
            with patch('sys.stderr'):
                self.assertEqual(startup.shortcut_channel(['--channel', 'beta']), ([], None))
            pick.assert_not_called()


if __name__ == '__main__':
    unittest.main()


@unittest.skipUnless(sys.platform == 'linux', 'Imports the Linux Starter')
class DeferredReleaseOfferTests(unittest.TestCase):
    def test_a_release_held_in_a_lobby_or_match_is_offered_once_the_player_is_out(self):
        held = ('test-v2026.12.11.004', 'This server runs the test release 2026.12.11.004.')
        self.assertIsNone(deferred_release_offer(held, held[0], {'code': 'ABC'}, 'idle'))
        self.assertIsNone(deferred_release_offer(held, held[0], None, 'playing'))
        self.assertIsNone(deferred_release_offer(held, held[0], None, 'idle', closing=True))
        self.assertEqual(deferred_release_offer(held, held[0], None, 'finished'), held[1])

    def test_a_held_offer_for_an_older_server_release_is_dropped(self):
        held = ('test-v2026.12.11.003', 'old')
        self.assertIsNone(deferred_release_offer(held, 'test-v2026.12.11.004', None, 'idle'))
        self.assertIsNone(deferred_release_offer(held, None, None, 'idle'))
        self.assertIsNone(deferred_release_offer(None, 'test-v2026.12.11.004', None, 'idle'))
