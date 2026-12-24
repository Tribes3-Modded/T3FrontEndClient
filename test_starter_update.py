import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import ast
from base64 import b64decode, b64encode, b85decode
import json
import os
import re
from pathlib import Path
import tempfile
import time
import unittest
import zlib
from unittest import mock
from unittest.mock import patch

from direct_update_contract import LINUX_INDEX
from starter_update import (CHANNEL, DIRECT_CHANNEL, LINUX_CHANNEL, LINUX_CHUNK_BYTES,
                            INDEX, INVENTORY, accept, decode_index,
                            MAX_FILE, UPDATE_CHANNELS, encoded, prepare, recover, run_startup, sha)


from tools.build_starter_update import add_payload, bundled_boundary_launcher, bundled_client_entry, source_payload


def envelope(files, revision=1, issued=None, channel=CHANNEL):
    issued = int(time.time()) if issued is None else issued
    payload = encoded({'channel': channel, 'revision': revision, 'issued': issued, 'expires': issued + 86400,
                       'files': {name: {'bytes': len(raw), 'sha256': sha(raw)} for name, raw in files.items()}})
    return encoded({'payload': b64encode(payload).decode(), 'signature': b64encode(payload).decode()})


def verify_fixture(payload, signature):
    return payload == signature


class StarterUpdateTest(unittest.TestCase):
    def test_signed_launcher_includes_boundary_controls_without_a_new_update_path(self):
        root = Path(__file__).resolve().parent
        launcher = bundled_boundary_launcher((root / 'desktop_launcher.py').read_bytes(), root)
        self.assertNotIn(b'from boundary_controls import', launcher)
        self.assertIn(b'class BoundaryDialog:', launcher)
        self.assertIn(b'class GameplayDialog:', launcher)
        self.assertIn(b'boundary_summary = summary', launcher)
        compile(launcher, 'desktop_launcher.py', 'exec')


    def test_signed_direct_payload_keeps_released_skins_and_armor_viewer(self):
        root = Path(__file__).resolve().parent
        launcher = source_payload(root, 'desktop_launcher.py')
        profile = source_payload(root, 'player_profile.py')
        direct = source_payload(root, 'direct_client.py')
        for name, payload in [('desktop_launcher.py', launcher), ('player_profile.py', profile),
                              ('direct_client.py', direct)]:
            for channel in (DIRECT_CHANNEL, LINUX_CHANNEL):
                add_payload(name, payload, {}, {}, channel=channel)

        def literal(raw, name):
            assignment, = (node for node in ast.parse(raw).body if isinstance(node, ast.Assign)
                           and isinstance(node.targets[0], ast.Name) and node.targets[0].id == name)
            return ast.literal_eval(assignment.value)

        artwork = {**literal(source_payload(root, 'startup_paths.py'), 'LAUNCHER_ART'),
                   **literal(profile, 'STARTER_SKIN_ART')}
        self.assertEqual(len(artwork), 9)
        for skin in ('phoenix', 'blood-eagle', 'blood-eagle-2', 'diamond-sword'):
            for kind in ('world', 'emblem'):
                name = f'{skin}-{kind}.png'
                self.assertEqual(b85decode(artwork[name]), (root / 'branding' / name).read_bytes())
        self.assertIn(b'class ArmorViewport:', direct)
        self.assertNotIn(b'from armor_viewport import', direct)
        models = literal(direct, 'ARMOR_MODEL_BLOBS')
        self.assertTrue(all((weight, 'default') in models for weight in ('Light', 'Medium', 'Heavy')))
        self.assertIn(b'class LocalHostSession:', direct)
        self.assertIn(b'class BoundaryDialog:', launcher)
        self.assertIn(b'def show_projectile_settings(', launcher)

    def test_launcher_artwork_rides_in_small_carriers_old_updaters_accept(self):
        """#345: the signed launcher was 157 bytes under the 1 MiB limit with its artwork embedded."""
        from tools.build_starter_update import (ICON_CARRIER, LAUNCHER_ART, LAUNCHER_CARRIERS, ART_CARRIER,
                                                with_launcher_carriers)
        root = Path(__file__).resolve().parent
        launcher = source_payload(root, 'desktop_launcher.py')
        self.assertLess(len(launcher), 400 * 1024)  # Its artwork alone would add about 850 KiB.
        self.assertNotIn(b'PHOENIX_ART', launcher)
        for name in LAUNCHER_CARRIERS:
            payload = source_payload(root, name)
            self.assertLess(len(payload), 0.9 * MAX_FILE, name)
            for channel, (_, allowed) in UPDATE_CHANNELS.items():
                self.assertIn(name, allowed, channel)  # every installed updater accepts the carrier path
                add_payload(name, payload, {}, {}, channel=channel)
        self.assertLessEqual(with_launcher_carriers({'desktop_launcher.py'}),
                             {'desktop_launcher.py', *LAUNCHER_CARRIERS})
        self.assertEqual(with_launcher_carriers({'client.py'}), {'client.py'})

        def literal(raw, name):
            assignment, = (node for node in ast.parse(raw).body if isinstance(node, ast.Assign)
                           and isinstance(node.targets[0], ast.Name) and node.targets[0].id == name)
            return ast.literal_eval(assignment.value)

        art = literal(source_payload(root, ART_CARRIER), 'LAUNCHER_ART')
        self.assertEqual(sorted(art), sorted(LAUNCHER_ART))
        for name in LAUNCHER_ART:
            self.assertEqual(b85decode(art[name]), (root / 'branding' / name).read_bytes())
        icon = literal(source_payload(root, ICON_CARRIER), 'LAUNCHER_ICON_DEFLATE')
        self.assertEqual(zlib.decompress(b85decode(icon)), (root / 'branding' / 'phoenix.ico').read_bytes())

    def test_every_launcher_art_name_resolves_from_a_built_package(self):
        import desktop_launcher
        import startup_paths
        import startup_timing
        root = Path(__file__).resolve().parent
        names = set(re.findall(rb"art_(?:bytes|photo)\([^'\"]*['\"]([A-Za-z][A-Za-z0-9_.-]*\.(?:png|ico))['\"]",
                               (root / 'desktop_launcher.py').read_bytes()))
        names |= {f'{skin}-{kind}.png'.encode() for skin in desktop_launcher.SKIN_NAMES for kind in ('world', 'emblem')}
        self.assertIn(b'phoenix.ico', names)

        def literal(raw, name):
            assignment, = (node for node in ast.parse(raw).body if isinstance(node, ast.Assign)
                           and isinstance(node.targets[0], ast.Name) and node.targets[0].id == name)
            return ast.literal_eval(assignment.value)

        built = {'LAUNCHER_ART': literal(source_payload(root, 'startup_paths.py'), 'LAUNCHER_ART'),
                 'LAUNCHER_ICON_DEFLATE': literal(source_payload(root, 'startup_timing.py'), 'LAUNCHER_ICON_DEFLATE'),
                 'STARTER_SKIN_ART': literal(source_payload(root, 'player_profile.py'), 'STARTER_SKIN_ART')}
        import player_profile
        with (mock.patch.object(startup_paths, 'LAUNCHER_ART', built['LAUNCHER_ART'], create=True),
              mock.patch.object(startup_timing, 'LAUNCHER_ICON_DEFLATE', built['LAUNCHER_ICON_DEFLATE'], create=True),
              mock.patch.object(player_profile, 'STARTER_SKIN_ART', built['STARTER_SKIN_ART']),
              mock.patch.object(Path, 'read_bytes', side_effect=AssertionError('read from disk'))):
            for name in sorted(names):
                self.assertTrue(desktop_launcher.art_bytes(name.decode()), name)

    def test_carriers_are_byte_identical_across_builds(self):
        from tools.build_starter_update import LAUNCHER_CARRIERS
        root = Path(__file__).resolve().parent
        for name in LAUNCHER_CARRIERS:
            self.assertEqual(sha(source_payload(root, name)), sha(source_payload(root, name)), name)

    def test_large_signed_files_warn_at_ninety_percent_and_fail_over_the_limit(self):
        logged = []
        add_payload('desktop_launcher.py', b'#' * int(0.95 * MAX_FILE), {}, {}, channel=DIRECT_CHANNEL,
                    log=logged.append)
        self.assertRegex(logged[0], r'desktop_launcher.py is [0-9,]+ bytes, 95% of the 1,048,576-byte')
        add_payload('desktop_launcher.py', b'#' * 1000, {}, {}, channel=DIRECT_CHANNEL, log=logged.append)
        self.assertEqual(len(logged), 1)
        with self.assertRaisesRegex(ValueError, r'desktop_launcher.py is 1,048,577 bytes'):
            add_payload('desktop_launcher.py', b'#' * (MAX_FILE + 1), {}, {}, channel=DIRECT_CHANNEL)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.state = self.root / '.starter-update'
        self.state.mkdir()
        self.files = {'lua/client.lua': b'-- old Lua\n', 'desktop_launcher.py': b'print("old")\n',
                      'lua/community_maps.lua': b'-- frozen\n', 'client-settings.json': b'{"private": true}'}
        for name, raw in self.files.items():
            path = self.root / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(raw)
        self.manifest = {'map_runtime': {'Katabatic': ['lua/community_maps.lua']},
                         'files': [{'path': n, 'bytes': len(raw), 'sha256': sha(raw)} for n, raw in self.files.items()]}
        self.inventory = self.root / INVENTORY
        self.inventory.write_bytes(encoded(self.manifest))
        self.requests = []

    def stage(self, files, *, revision=1, signed=None, replacement=None):
        blobs = {'starter-file-' + sha(raw) + '.bin': raw for raw in files.values()}

        def fetch(name, limit):
            self.requests.append(name)
            if name == INDEX:
                return signed if signed is not None else envelope(files, revision)
            return replacement if replacement is not None else blobs[name]

        return prepare(self.root, self.state, fetch=fetch, verifier=verify_fixture)

    def test_signed_client_payload_carries_weather_without_a_new_inventory_path(self):
        root = Path(__file__).resolve().parent
        weather = (root / 'lua/weather.lua').read_bytes()
        raw = bundled_client_entry((root / 'client_entry.py').read_bytes(), weather)
        assignment, = (node for node in ast.parse(raw).body if isinstance(node, ast.Assign)
                       and any(isinstance(target, ast.Name) and target.id == '_SIGNED_WEATHER_MODULE'
                               for target in node.targets))
        self.assertEqual(ast.literal_eval(assignment.value), weather)

    def test_bad_index_cannot_repair_or_overwrite_saved_state(self):
        path = self.state / 'rejected.json'
        path.write_bytes(b'{')
        original = self.inventory.read_bytes()
        with self.assertRaisesRegex(ValueError, 'update index'):
            self.stage({'lua/client.lua': b'-- new'}, signed=b'')
        self.assertEqual(path.read_bytes(), b'{')
        self.assertEqual(self.inventory.read_bytes(), original)
        with patch('builtins.print') as log:
            self.assertTrue(self.stage({'lua/client.lua': b'-- new'}))
        self.assertIn('rejected.json', str(log.call_args))
        self.assertEqual(json.loads(path.read_bytes()), 0)

    def test_only_changed_files_download_and_inventory_remains_consistent(self):
        new = b'-- fixed Lua\n'
        self.assertTrue(self.stage({'lua/client.lua': new, 'desktop_launcher.py': self.files['desktop_launcher.py']}))
        self.assertEqual(self.requests, [INDEX, 'starter-file-' + sha(new) + '.bin'])
        accept(self.state)
        self.assertFalse(recover(self.root, self.state))
        self.assertEqual((self.root / 'lua/client.lua').read_bytes(), new)
        self.assertEqual((self.root / 'client-settings.json').read_bytes(), self.files['client-settings.json'])
        after = json.loads(self.inventory.read_bytes())
        self.assertEqual(after['map_runtime'], self.manifest['map_runtime'])
        self.assertEqual(after['starter_update_revision'], 1)
        self.assertEqual((self.state / 'previous/lua/client.lua').read_bytes(), self.files['lua/client.lua'])
        self.assertFalse(self.stage({'lua/client.lua': b'-- replay'}))

    def test_interrupted_start_restores_previous_files_and_skips_failed_revision(self):
        new = {'lua/client.lua': b'-- broken Lua\n', 'desktop_launcher.py': b'print("new")\n'}
        self.assertTrue(self.stage(new))
        self.assertTrue(recover(self.root, self.state))
        self.assertEqual(json.loads(self.inventory.read_bytes()), self.manifest)
        self.assertEqual((self.root / 'lua/client.lua').read_bytes(), self.files['lua/client.lua'])
        self.assertFalse(self.stage(new))
        self.assertTrue(self.stage({'lua/client.lua': b'-- fixed startup\n'}, revision=2))
        accept(self.state)

    def test_mid_install_failure_rolls_back_all_files(self):
        from starter_update import atomic_write

        def fail_once(path, raw):
            if path == self.inventory and raw != encoded(self.manifest):
                raise OSError('simulated failed manifest replacement')
            atomic_write(path, raw)

        with patch('starter_update.atomic_write', side_effect=fail_once), self.assertRaises(OSError):
            self.stage({'lua/client.lua': b'-- new\n'})
        self.assertEqual((self.root / 'lua/client.lua').read_bytes(), self.files['lua/client.lua'])
        self.assertEqual(json.loads(self.inventory.read_bytes()), self.manifest)
        self.assertFalse((self.state / 'pending').exists())

    def test_invalid_signature_path_expiry_and_payload_are_refused(self):
        new = {'lua/client.lua': b'-- new\n'}
        with self.assertRaisesRegex(ValueError, 'signature'):
            decode_index(envelope(new), verifier=lambda *_: False)
        for path in ('../desktop_launcher.py', 'client-settings.json', 'lua/community_maps.lua', 'starter_update.py'):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, 'file path'):
                self.stage({path: b'-- unexpected\n'})
        with self.assertRaisesRegex(ValueError, 'validity period'):
            self.stage(new, signed=envelope(new, issued=1))
        with self.assertRaisesRegex(ValueError, 'failed verification'):
            self.stage(new, replacement=b'-- modified\n')
        self.assertEqual(json.loads(self.inventory.read_bytes()), self.manifest)

    def test_cumulative_update_cannot_drop_a_previous_path(self):
        self.assertTrue(self.stage({'lua/client.lua': b'-- first\n'}))
        accept(self.state)
        with self.assertRaisesRegex(ValueError, 'previous revision'):
            self.stage({'desktop_launcher.py': b'print("second")\n'}, revision=2)

    def configure_direct(self):
        self.invitation = self.root / 'group-invitation.json'
        self.invitation.write_bytes(b'local invitation')
        self.direct = self.root / 'direct_client.py'
        self.original = b'print("original direct client")\n'
        self.direct.write_bytes(self.original)
        self.manifest['direct_host_contract'] = 'authenticated-udp-v1'
        self.manifest['files'].append({'path': self.direct.name, 'bytes': len(self.original),
                                       'sha256': sha(self.original)})
        self.inventory.write_bytes(encoded(self.manifest))

    def test_signed_indexes_are_bound_to_their_channel(self):
        raw = b'# update\n'
        regular = envelope({'lua/client.lua': raw})
        direct = envelope({'lua/client.lua': raw}, channel=DIRECT_CHANNEL)
        for index, channel in ((regular, DIRECT_CHANNEL), (direct, CHANNEL)):
            with self.assertRaisesRegex(ValueError, 'update channel'):
                decode_index(index, channel=channel, verifier=verify_fixture)
        for path in ('group-invitation.json', 'connection-policy.json', 'direct_starter.pyw'):
            with self.assertRaisesRegex(ValueError, 'unsupported file path'):
                decode_index(envelope({path: raw}, channel=DIRECT_CHANNEL),
                             channel=DIRECT_CHANNEL, verifier=verify_fixture)
        self.configure_direct()
        with self.assertRaisesRegex(ValueError, 'does not match this Starter package'):
            self.stage({'lua/client.lua': raw})

    def test_linux_update_uses_its_own_index_and_revision(self):
        self.configure_direct()
        files = {'desktop_launcher.py': b'print("Linux update")\n'}
        direct = envelope(files, channel=DIRECT_CHANNEL)
        with self.assertRaisesRegex(ValueError, 'update channel'):
            decode_index(direct, channel=LINUX_CHANNEL, verifier=verify_fixture)

        self.manifest.update(linux_starter_update_channel=LINUX_CHANNEL, starter_update_revision=74)
        self.inventory.write_bytes(encoded(self.manifest))
        linux = envelope(files, channel=LINUX_CHANNEL)

        def fetch(name, limit):
            self.requests.append(name)
            return linux if name == LINUX_INDEX else files['desktop_launcher.py']

        args = {'channel': LINUX_CHANNEL, 'fetch': fetch, 'verifier': verify_fixture}
        self.assertTrue(prepare(self.root, self.state, **args))
        after = json.loads(self.inventory.read_bytes())
        self.assertEqual(after['starter_update_revision'], 74)
        self.assertEqual(after['linux_starter_update_revision'], 1)
        self.assertEqual(self.requests, [LINUX_INDEX, 'starter-file-' + sha(files['desktop_launcher.py']) + '.bin'])
        self.assertTrue(recover(self.root, self.state, channel=LINUX_CHANNEL))
        self.assertEqual(json.loads(self.inventory.read_bytes()), self.manifest)
        self.assertFalse(prepare(self.root, self.state, **args))

    def test_linux_checks_individual_chunks_then_checks_the_reassembled_file(self):
        self.configure_direct()
        self.manifest['linux_starter_update_channel'] = LINUX_CHANNEL
        self.inventory.write_bytes(encoded(self.manifest))
        name = 'desktop_launcher.py'
        chunks = (b'#' * LINUX_CHUNK_BYTES, b'\nprint("new")\n')
        payload = json.loads(b64decode(json.loads(envelope({name: b''.join(chunks)}))['payload']))
        payload['channel'] = LINUX_CHANNEL
        row = payload['files'][name]
        row['chunks'] = [sha(part) for part in chunks]
        blobs = {f'starter-file-{sha(part)}.bin': part for part in chunks}

        def fetch(name, limit):
            if name != LINUX_INDEX:
                return blobs[name]
            raw = b64encode(encoded(payload)).decode()
            return encoded({'payload': raw, 'signature': raw})

        args = {'channel': LINUX_CHANNEL, 'fetch': fetch, 'verifier': verify_fixture}
        row['chunks'].reverse()
        with self.assertRaisesRegex(ValueError, 'failed verification'):
            prepare(self.root, self.state, **args)
        self.assertEqual(json.loads(self.inventory.read_bytes()), self.manifest)
        row['chunks'].reverse()
        row['sha256'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'failed verification'):
            prepare(self.root, self.state, **args)
        row['sha256'] = sha(b''.join(chunks))
        self.assertTrue(prepare(self.root, self.state, **args))
        self.assertEqual((self.root/name).read_bytes(), b''.join(chunks))
        row = next(file for file in json.loads(self.inventory.read_bytes())['files'] if file['path'] == name)
        self.assertNotIn('chunks', row)

    @unittest.skipUnless(os.name == 'nt', 'Windows package lock required')
    def test_direct_launch_applies_before_import_and_recovers_a_failed_start(self):
        self.configure_direct()
        new = b'print("updated direct client")\n'
        signed = envelope({self.direct.name: new}, channel=DIRECT_CHANNEL)
        self.requested_revision = 1

        def fetch(name, _limit):
            self.requests.append(name)
            if name == INDEX:
                if self.requested_revision == 1:
                    return signed
                return envelope({self.direct.name: new}, revision=2, channel=DIRECT_CHANNEL)
            self.assertEqual(name, 'starter-file-' + sha(new) + '.bin')
            return new

        def decode(raw, *, channel, verifier):
            return decode_index(raw, channel=channel, verifier=verify_fixture)

        def fail_before_ready(on_ready):
            self.assertIsNotNone(on_ready)
            self.assertEqual(self.direct.read_bytes(), new)
            self.assertTrue((self.state / 'pending').is_dir())
            raise ImportError('simulated Direct startup failure')

        def accept_after_ready(on_ready):
            self.assertIsNotNone(on_ready)
            self.assertEqual(self.direct.read_bytes(), new)
            on_ready()

        with (patch('starter_update.fetcher', return_value=fetch) as downloader,
              patch('starter_update.decode_index', side_effect=decode)):
            with self.assertRaisesRegex(RuntimeError, 'previous Starter was restored'):
                run_startup(self.root, fail_before_ready, channel=DIRECT_CHANNEL)
            self.assertEqual(self.direct.read_bytes(), self.original)
            self.assertEqual(json.loads(self.inventory.read_bytes()), self.manifest)
            self.requested_revision = 2
            run_startup(self.root, accept_after_ready, channel=DIRECT_CHANNEL)
        downloader.assert_called_with(channel=DIRECT_CHANNEL, ssl_context=None, root=self.root)
        self.assertEqual(self.direct.read_bytes(), new)
        self.assertEqual(self.invitation.read_bytes(), b'local invitation')
        self.assertEqual((self.state / 'previous/direct_client.py').read_bytes(), self.original)
        self.assertFalse((self.state / 'pending').exists())


if __name__ == '__main__':
    unittest.main()
