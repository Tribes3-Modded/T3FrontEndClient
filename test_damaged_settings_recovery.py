"""A crash can leave a Starter-owned settings file empty, truncated or zero-filled (#427).

Every such file is written as temporary, flush, fsync, replace, so a crash leaves the old bytes or the new
ones. A file damaged anyway (by the game, the disk or an older Starter) is restored from its one last good
copy, or rebuilt when there is none: it never blocks every start."""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import player_profile as profiles

ENGINE = 'Saved/Config/Windows/Engine.ini'
GAME_SETTINGS = 'Saved/Config/Windows/GameUserSettings.ini'
MAP = '/Game/Maps/Active/Drydock/Arena_Drydock_P'


class DamagedSettingsRecoveryTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / 'Tribes3CommunityStarter/player-settings'
        self.profile = self.root / 'profile'

    def session(self):
        log = io.StringIO()
        with contextlib.redirect_stdout(log), \
                profiles.ProfileSession(mode='/Script/Engine.GameModeBase', root=self.root) as session:
            pass
        return session, log.getvalue()

    def write(self, relative, raw):
        path = self.profile / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return path

    def quarantine(self, path):
        return self.root / 'backups' / f'{path.name}.damaged'

    def last_good(self, name):
        return self.root / profiles.LAST_GOOD_DIRECTORY / name

    def backups(self):
        folder = self.root / 'backups'
        return sorted(item.name for item in folder.iterdir()) if folder.exists() else []

    def test_a_zero_filled_engine_ini_is_backed_up_and_rebuilt_with_only_the_starter_keys(self):
        damaged = b'\0' * 4096
        engine = self.write(ENGINE, damaged)
        _, log = self.session()
        text = engine.read_text(encoding='utf-8')
        self.assertEqual(text, f'[{profiles.BOOTSTRAP_SECTION}]\nGameDefaultMap={MAP}\n'
                               'GlobalDefaultGameMode=/Script/Engine.GameModeBase\n'
                               'LocalMapOptions=?game=/Script/Engine.GameModeBase\n')
        self.assertEqual(self.quarantine(engine).read_bytes(), damaged)
        lines = [line for line in log.splitlines() if 'Player settings repair' in line]
        self.assertEqual(len(lines), 1, log)
        self.assertIn('Engine.ini was unreadable (Player settings contain unexpected NUL text)', lines[0])
        self.assertIn('rebuilt with the Starter settings only', lines[0])
        # The next start reads the rebuilt file and repairs nothing.
        _, log = self.session()
        self.assertNotIn('repair', log)
        self.assertEqual(engine.read_text(encoding='utf-8'), text)

    def test_an_engine_ini_with_an_unknown_encoding_is_rebuilt(self):
        damaged = b'\xff\xfe\x00'  # odd-length UTF-16
        engine = self.write(ENGINE, damaged)
        self.session()
        self.assertIn('GameDefaultMap=', engine.read_text(encoding='utf-8'))
        self.assertEqual(self.quarantine(engine).read_bytes(), damaged)

    def test_a_zero_filled_engine_ini_gets_the_last_good_copy_back(self):
        engine = self.write(ENGINE, b'[Core.Log]\nLogNet=Verbose\n')
        self.session()
        good = engine.read_bytes()
        self.assertEqual(self.last_good('Engine.ini').read_bytes(), good)
        engine.write_bytes(b'\0' * len(good))
        _, log = self.session()
        self.assertIn('Engine.ini was unreadable', log)
        self.assertIn('Restored the last good copy.', log)
        self.assertEqual(engine.read_bytes(), good)  # the player's own lines survive
        engine.write_bytes(b'')  # a crash can also leave it empty
        self.session()
        self.assertEqual(engine.read_bytes(), good)
        self.assertEqual(self.backups(), ['Engine.ini.damaged'])  # one quarantine copy, overwritten

    def test_game_default_line_breaks_survive_repeated_starts(self):
        for newline in (b'\r\n', b'\n'):
            with self.subTest(newline=newline):
                paths = [self.write(f'{profiles.CONFIG_DIRECTORY}/{name}', newline)
                         for name in profiles.MIGRATE_FILES]
                for _ in range(2):
                    session, log = self.session()
                    self.assertNotIn('repair', log)
                    self.assertTrue(session.fullscreen_default)
                    self.assertFalse(profiles._profile_has_game_settings(self.profile))
                    for path in paths:
                        self.assertEqual(path.read_bytes(), newline)
                        self.assertFalse(self.quarantine(path).exists())

    def test_reset_to_defaults_does_not_restore_old_settings_after_a_crash(self):
        path = self.write(GAME_SETTINGS, b'[ScalabilityGroups]\nsg.ShadowQuality=2\n')
        self.session()
        path.write_bytes(b'\r\n')
        self.session()
        path.write_bytes(b'')
        session, log = self.session()
        self.assertIn('Restored the last good copy.', log)
        self.assertEqual(path.read_bytes(), b'\r\n')
        self.assertEqual(self.quarantine(path).read_bytes(), b'')
        self.assertTrue(session.fullscreen_default)

    def test_line_break_exception_does_not_mask_engine_or_invalid_game_files(self):
        engine = self.write(ENGINE, b'\r\n')
        bad = [self.write(f'{profiles.CONFIG_DIRECTORY}/{name}', raw)
               for name, raw in zip(profiles.MIGRATE_FILES, (b'', b' \t', b'\0\n', b'not an ini'))]
        self.session()
        for path in [engine, *bad]:
            self.assertTrue(self.quarantine(path).exists(), path.name)

    def test_the_game_settings_files_get_their_last_good_copies_back(self):
        files = {name: f'[{profiles.RETAIL_GAME_SECTIONS[0]}]\nSetting{index}=1\n'.encode()
                 for index, name in enumerate(profiles.MIGRATE_FILES)}
        for name, raw in files.items():
            self.write(f'{profiles.CONFIG_DIRECTORY}/{name}', raw)
        self.session()
        for name, raw in files.items():
            self.assertEqual(self.last_good(name).read_bytes(), raw)
            self.write(f'{profiles.CONFIG_DIRECTORY}/{name}', b'\0' * 512)
        session, log = self.session()
        self.assertFalse(session.fullscreen_default)  # the player's graphics settings are back
        for name, raw in files.items():
            self.assertEqual((self.profile / profiles.CONFIG_DIRECTORY / name).read_bytes(), raw)
            self.assertIn(f'{name} was unreadable', log)
        self.assertEqual(log.count('Restored the last good copy.'), len(files))

    def test_starts_keep_one_good_copy_per_file_and_add_no_backups(self):
        engine = self.write(ENGINE, b'[Core.Log]\nLogNet=Verbose\n')
        for map_name in (MAP, '/Game/Maps/Community/Other/Other_P', MAP):
            log = io.StringIO()
            with contextlib.redirect_stdout(log), profiles.ProfileSession(
                    mode='/Script/Engine.GameModeBase', root=self.root, bootstrap_map=map_name):
                pass
            self.assertEqual(self.last_good('Engine.ini').read_bytes(), engine.read_bytes())
        self.assertEqual(sorted(p.name for p in (self.root / profiles.LAST_GOOD_DIRECTORY).iterdir()),
                         ['Engine.ini'])
        self.assertEqual(self.backups(), [])

    def test_a_readable_engine_ini_keeps_every_other_line(self):
        engine = self.write(ENGINE, b'[Core.Log]\r\nLogNet=Verbose\r\n')
        _, log = self.session()
        self.assertNotIn('repair', log)
        self.assertTrue(engine.read_bytes().startswith(b'[Core.Log]\r\nLogNet=Verbose\r\n'))

    def test_a_zero_filled_game_settings_file_is_kept_aside_for_the_game_to_rewrite(self):
        damaged = b'\0' * 1024
        settings = self.write(GAME_SETTINGS, damaged)
        session, log = self.session()
        self.assertFalse(settings.exists())  # no good copy yet: the game writes its defaults again
        self.assertTrue(session.fullscreen_default)
        self.assertEqual(self.quarantine(settings).read_bytes(), damaged)
        self.assertIn('GameUserSettings.ini was unreadable', log)
        self.assertIn('The game writes its defaults for this file.', log)
        self.assertIn('GameDefaultMap=', (self.profile / ENGINE).read_text(encoding='utf-8'))

    def test_the_slate_restore_leaves_a_file_the_game_damaged_for_the_next_start(self):
        self.session()
        restore = profiles.retail_slate_override(self.profile)
        engine = self.profile / ENGINE
        engine.write_bytes(b'\0' * 64)
        restore()  # no exception after the game ended
        self.session()
        self.assertIn('GameDefaultMap=', engine.read_text(encoding='utf-8'))

    def test_damaged_community_files_neither_block_the_retail_offer_nor_the_import(self):
        retail = self.root.parents[1] / 'Topaz' / profiles.CONFIG_DIRECTORY
        retail.mkdir(parents=True)
        (retail / 'Input.ini').write_bytes(f'[{profiles.RETAIL_INPUT_SECTION}]\n'
                                           'SavedSettingsConfig=(Sensitivity=0.8)\n'.encode())
        damaged = b'\0' * 32
        current = self.write(f'{profiles.CONFIG_DIRECTORY}/Input.ini', damaged)
        self.assertFalse(profiles.community_has_saved_settings(self.root))
        with patch('client_support.running_image', return_value=False):
            self.assertEqual(profiles.import_retail_settings(root=self.root), ('Input.ini',))
        self.assertIn('Sensitivity=0.8', current.read_text(encoding='utf-8'))

    def test_an_unreadable_retail_prompt_answer_only_asks_again(self):
        self.root.mkdir(parents=True)
        for raw in (b'', b'\0' * 40, b'{"retailImportPrompt": "dis'):
            (self.root / profiles.RETAIL_PROMPT_FILE).write_bytes(raw)
            self.assertTrue(profiles.retail_import_prompt_pending(self.root))


class DamagedProjectileSettingsTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.enterContext(patch('player_profile.user_profile_root', return_value=self.root))
        self.path = self.root / 'projectile-inheritance.json'

    def test_empty_zero_filled_and_truncated_json_use_the_server_defaults_without_a_good_copy(self):
        for raw in (b'', b'\0' * 100, b'{"spinfusor": [30,'):
            with self.subTest(raw=raw[:12]):
                (self.root / profiles.LAST_GOOD_DIRECTORY / self.path.name).unlink(missing_ok=True)
                self.path.write_bytes(raw)
                log = io.StringIO()
                with contextlib.redirect_stdout(log):
                    self.assertEqual(profiles.load_projectile_settings(), {})
                self.assertIn('projectile-inheritance.json was unreadable', log.getvalue())
                self.assertEqual((self.root / 'backups' / f'{self.path.name}.damaged').read_bytes(), raw)
                self.assertEqual(self.path.read_bytes(), raw)  # an unlocked read never rewrites it
                # Saving a choice under the projectile lock replaces the damaged file.
                with contextlib.redirect_stdout(io.StringIO()):
                    profiles.update_projectile_settings('spinfusor', [30, 70])
                self.assertEqual(json.loads(self.path.read_bytes()), {'spinfusor': [30, 70]})

    def test_a_damaged_file_uses_the_last_saved_choices(self):
        with contextlib.redirect_stdout(io.StringIO()):
            profiles.update_projectile_settings('spinfusor', [30, 70])
            self.path.write_bytes(b'\0' * 40)
            self.assertEqual(profiles.load_projectile_settings(), {'spinfusor': [30, 70]})
            profiles.update_projectile_settings('grenadelauncher', [40, 15])
        self.assertEqual(json.loads(self.path.read_bytes()), {'spinfusor': [30, 70], 'grenadelauncher': [40, 15]})


class StableStarterAfterRepairTests(unittest.TestCase):
    """The affected player starts the Beta Starter once, then returns to Stable on the same folder (#427)."""

    # The stable release players had when #427 was reported, which still had the NUL lockout. Pinned to its tag:
    # origin/production moved on and now has the fix, so the lockout assertion below no longer held there.
    LOCKED_OUT_STABLE = 'v2026.12.11.017'

    # FIX(stable-recovery-ci) #730
    # Depends on: the Windows checks job fetching the affected tag before discovery.
    LOCKED_OUT_COMMIT = '8d5530ce0e166d584afc8569c88de51483288844'

    def test_ci_rejects_a_missing_or_moved_recovery_tag(self):
        with patch.dict(os.environ, REQUIRE_STABLE_RECOVERY='1'):
            with patch.object(subprocess, 'run', side_effect=subprocess.CalledProcessError(1, 'git')):
                with self.assertRaisesRegex(AssertionError, 'CI requires the historical tag'):
                    self.stable_profiles()
            with patch.object(subprocess, 'run') as git:
                git.return_value.stdout = '0' * 40
                with self.assertRaises(AssertionError):
                    self.stable_profiles()
                git.assert_called_once()

    def stable_profiles(self):
        try:
            revision = subprocess.run(
                ['git', 'rev-parse', '--verify', f'refs/tags/{self.LOCKED_OUT_STABLE}^{{commit}}'],
                capture_output=True, cwd=Path(__file__).parent, check=True, text=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            if os.environ.get('REQUIRE_STABLE_RECOVERY') == '1':
                self.fail(f'CI requires the historical tag {self.LOCKED_OUT_STABLE}.')
            self.skipTest(f'Tag {self.LOCKED_OUT_STABLE} is not available in this checkout.')
        self.assertEqual(revision, self.LOCKED_OUT_COMMIT)
        source = subprocess.run(['git', 'show', f'{revision}:player_profile.py'],
                                capture_output=True, cwd=Path(__file__).parent, check=True).stdout
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / 'stable_player_profile.py'
        path.write_bytes(source)
        spec = importlib.util.spec_from_file_location('stable_player_profile', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_a_zero_filled_engine_ini_is_repaired_by_beta_and_then_accepted_by_stable(self):
        stable = self.stable_profiles()
        with TemporaryDirectory() as folder:
            root = Path(folder) / 'Tribes3CommunityStarter/player-settings'
            engine = root / 'profile' / ENGINE
            engine.parent.mkdir(parents=True)
            engine.write_bytes(b'\0' * 2048)
            with contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(stable.ProfileError, 'unexpected NUL'):  # the lockout, as reported
                    with stable.ProfileSession(mode='/Script/Engine.GameModeBase', root=root):
                        pass
                with profiles.ProfileSession(mode='/Script/Engine.GameModeBase', root=root):
                    pass
                with stable.ProfileSession(mode='/Script/Engine.GameModeBase', root=root):
                    pass
            self.assertIn('GameDefaultMap=', engine.read_text(encoding='utf-8'))


class InterruptedWriteTests(unittest.TestCase):
    """Each Starter-owned record keeps its old bytes when a write stops before the rename."""

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def assert_interrupted(self, path, write):
        path.write_bytes(b'{"old": true}\n')
        with patch('os.fsync', side_effect=OSError('power lost')), self.assertRaises(OSError):
            write()
        self.assertEqual(path.read_bytes(), b'{"old": true}\n')
        self.assertEqual(sorted(item.name for item in self.folder.iterdir()), [path.name])

    def test_player_settings(self):
        path = self.folder / 'flag-marker-size.json'
        self.assert_interrupted(path, lambda: profiles._atomic(path, b'4'))

    def test_client_support_records(self):
        import client_support
        path = self.folder / 'verified-source.json'
        self.assert_interrupted(path, lambda: client_support.save(path, {'new': True}))

    def test_release_objects(self):
        import release_installs
        path = self.folder / 'stored.json'
        self.assert_interrupted(path, lambda: release_installs.store_object(self.folder, 'stored.json', b'new'))

    def test_shortcut_answers(self):
        import starter_shortcut
        path = self.folder / starter_shortcut.ANSWERS
        self.assert_interrupted(path, lambda: starter_shortcut.remember(self.folder, self.folder, True))

    def test_sound_pack_records(self):
        import sound_packs
        path = self.folder / 'receipt.json'
        self.assert_interrupted(path, lambda: sound_packs._atomic_write(path, b'{}'))

    def test_the_data_is_synced_before_the_rename(self):
        events = []
        real_fsync, real_replace = os.fsync, os.replace
        path = self.folder / 'Engine.ini'

        def fsync(descriptor):
            events.append('fsync')
            real_fsync(descriptor)

        def replace(source, target):
            events.append('replace')
            real_replace(source, target)

        with patch('os.fsync', side_effect=fsync), patch('os.replace', side_effect=replace):
            profiles._atomic(path, b'[Core.Log]\n')
        self.assertEqual(events[:2], ['fsync', 'replace'])
        self.assertEqual(path.read_bytes(), b'[Core.Log]\n')


class MenuFallbackNoticeTests(unittest.TestCase):
    def test_the_windows_starter_says_why_the_menu_fell_back(self):
        root = Path(__file__).parent
        starter = (root / 'branding/clan_wars_windows.pyw').read_text(encoding='utf-8')
        fallback = starter.index("print(f'The in-game menu could not start, so the classic launcher opens")
        self.assertIn("os.environ['PHOENIX_STARTER_NOTICE']", starter[fallback:fallback + 400])
        branding = (root / 'clan_wars.py').read_text(encoding='utf-8')
        self.assertIn('os.environ.pop(NOTICE_ENV', branding)
        self.assertIn('self.show_release_progress(notice)', branding)


if __name__ == '__main__':
    unittest.main()
