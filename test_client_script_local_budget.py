"""Compile the Starter's finished join scripts with twenty spare locals (T3BackEndServer#1181).

The Starter ships without the host's store list. Set T3_STORE_MAPS to the host's store-maps.json to
exercise every listed identity too. Store identities change the bootstrap strings, not the script
parts. CI always covers the community bootstrap as well as every retail identity.
"""
import hidden_windows  # noqa: F401 - client_entry imports player_profile.
from contextlib import nullcontext, redirect_stdout
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from lupa.lua54 import LuaRuntime, LuaSyntaxError

import client_bootstrap
import client_entry
from community_maps import BY_ID

ROOT = Path(__file__).resolve().parent
RESERVE = 'local ' + ','.join(f'_reserve{i}' for i in range(20)) + '\n'


class ScriptReady(Exception):
    pass


def scripts(menu):
    """Stop at the match script handoff. Never launch a game or execute the generated code."""
    store = os.environ.get('T3_STORE_MAPS')
    names = [row['id'] for row in json.loads(Path(store).read_text(encoding='utf-8'))['maps']] if store else []
    custom = {name: dict(label='Community', asset_group=name, level=name + '_P') for name in names or ['CommunityMap']}
    package = dict(build_id='fixture', files=[], spectator_contract=client_entry.SPECTATOR_CONTRACT,
                   client_bootstrap_contract=client_bootstrap.CONTRACT, map_definitions=custom)
    projectile = ['--projectile-inheritance', '{"thumper":[30,70]}']
    private = ['--speed-caps', '{"light":210,"medium":0,"heavy":135}', '--client-rules',
               '{"vehicle":{"tilt_control":"throttle","tilt_damping":0.15,"tilt_free":true}}',
               '--show-flag-indicators', '--flag-marker-percent', '75', '--boundary-wall', 'block']
    options = [[], private, projectile, private + projectile, ['--public-session'], ['--public-session'] + projectile,
               ['--spectate', '--match-id', 'a' * 32, '--watch-id', 'b' * 16]]
    if not menu:
        options.append(['--headless'] + projectile)

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        (root / 'package-manifest.json').write_text(json.dumps(package))
        (root / 'connection-policy.json').write_text('{}')
        for folder, files in (('lua', ('client', 'damnation_water', 'spectator_client', 'spectator_materials')),
                              ('runtime-fixes', ('projectile_inheritance', 'launchers', 'lift_zones',
                                                 'lightning_client', 'movement_limits', 'asset_pack_shapes'))):
            (root / folder).mkdir()
            for script in files:
                path = Path(folder) / (script + '.lua')
                (root / path).write_bytes((ROOT / path).read_bytes())
        profile = SimpleNamespace(expected='fixture', fullscreen_default=False, directory=lambda run: run / 'profile',
                                  game=root / 'game', mount_match=lambda game, outputs: None,
                                  travel=lambda destination, code, run, spectate: code)
        prepared = dict(verification='fixture', private_executable_sha256='a' * 64, game_outputs=[])
        with (patch.object(client_entry, 'ROOT', root),
              patch.object(client_entry, 'installation_options', return_value=('fixture', root / 'workspace')),
              patch.object(client_entry, 'discover_game', return_value=root / 'source'),
              patch.object(client_entry, 'running_image', return_value=True),
              patch.object(client_entry, 'validate_destination', return_value='127.0.0.1:7777'),
              patch('player_profile.user_profile_root', return_value=root / 'profile'),
              patch('player_profile.ProfileSession', return_value=nullcontext(profile)),
              patch('local_http_proxy.loopback_http_failure_preflight'),
              patch('client_preparation.lock_stable_game', return_value=nullcontext()),
              patch('client_preparation.consume', return_value=prepared),
              patch.object(client_entry, 'write_launcher_script', side_effect=ScriptReady) as writer):
            for map_index, name in enumerate((*BY_ID, *custom)):
                for index, extra in enumerate(options):
                    run = root / f'{map_index}-{index}'
                    run.mkdir()
                    prepared['run'] = str(run)
                    args = ['--endpoint', '127.0.0.1:7777', '--expected-map', name, '--expected-content-hash',
                            'a' * 64, '--prepared', 'fixture', '--prepared-sha256', 'a' * 64, *extra]
                    with redirect_stdout(io.StringIO()):
                        if menu:
                            body = client_entry.main(args, retail_join=profile)
                        else:
                            writer.reset_mock()
                            try:
                                client_entry.main(args)
                            except ScriptReady:
                                writer.assert_called_once()
                                body = writer.call_args.args[1]
                            else:
                                raise AssertionError('No launcher script')
                    yield name, extra, body


class ClientScriptBudget(unittest.TestCase):
    def check_scripts(self, menu):
        compile_lua = LuaRuntime().compile
        seen = set()
        for name, extra, body in scripts(menu):
            self.assertNotIn('@@', body)
            self.assertEqual('local externalTravel=true' in body, menu)
            self.assertEqual('local applyProjectileInheritance=' in body, '--projectile-inheritance' in extra)
            seen.add(name)
            try:
                compile_lua(RESERVE + body)
            except LuaSyntaxError as exc:
                self.fail(f'{name} {extra} with 20 reserved locals: {exc}')
        self.assertTrue(seen > set(BY_ID))

    def test_launcher_scripts(self):
        self.check_scripts(False)

    def test_menu_scripts(self):
        self.check_scripts(True)

    def test_compiler_boundary(self):
        compile_lua = LuaRuntime().compile
        compile_lua(RESERVE + 'local x\n' * 180)
        with self.assertRaisesRegex(LuaSyntaxError, 'too many local variables'):
            compile_lua(RESERVE + 'local x\n' * 181)
