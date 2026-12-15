"""Exercise the retail settings import with private Windows profile fixtures."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import player_profile as profiles


class RetailSettingsImportTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        local = Path(folder.name)
        self.root = local / 'Tribes3CommunityStarter/player-settings'
        self.retail = local / 'Topaz' / profiles.CONFIG_DIRECTORY
        self.profile = self.root / 'profile' / profiles.CONFIG_DIRECTORY
        self.retail.mkdir(parents=True)
        self.game = self.enterContext(patch('client_support.running_image', return_value=False))
        self.retail_input = (
            '[Unrelated]\r\nCustomActionKeyMappings=Ignore\r\n'
            '[/Script/Valhalla.ValPlayerInput]\r\n!CustomActionKeyMappings=ClearArray\r\n'
            '+CustomActionKeyMappings=(Ski,LeftShift)\r\n'
            '+CustomActionKeyMappings=(Jet,RightMouseButton)\r\n'
            'SavedSettingsConfig=(Sensitivity=0.8)\r\nUnrelatedRetail=Ignore\r\n'
        ).encode()
        self.retail_game = (
            '[ScalabilityGroups]\nsg.TextureQuality=2\n'
            '[/Script/Valhalla.ValGameUserSettings]\nDesiredFOV=105\nVolume=0.5\n'
            '[Other]\nOnlyInRetail=Ignore\n'
        ).encode()
        (self.retail / 'Input.ini').write_bytes(self.retail_input)
        (self.retail / 'GameUserSettings.ini').write_bytes(self.retail_game)

    def existing(self):
        self.profile.mkdir(parents=True)
        retail_section = profiles.RETAIL_INPUT_SECTION
        game_section = profiles.RETAIL_GAME_SECTIONS[0]
        old_input = (f'[{retail_section}]; custom\r\n+CustomActionKeyMappings=(Old,Ski)\r\n'
                     'SavedSettingsConfig=Old\r\nCommunityKey=Keep\r\n'
                     f'[{retail_section.lower()}]\r\n.CustomActionKeyMappings=(Old,Jet)\r\n'
                     '[Other]\r\nCustomActionKeyMappings=Keep\r\n')
        old_game = f'[{game_section}]\r\nDesiredFOV=90\r\n[Other]\r\nUnicode=Déjà\r\n'
        originals = {'Input.ini': old_input.encode('utf-8-sig'),
                     'GameUserSettings.ini': old_game.encode('utf-16'),
                     'Engine.ini': b'[Engine]\r\nKeep=1\r\n'}
        for name, raw in originals.items():
            (self.profile / name).write_bytes(raw)
        return originals

    def test_merges_only_requested_sections_and_backs_up_changed_files(self):
        original = self.existing()
        result = profiles.import_retail_settings(root=self.root)
        self.assertEqual(result, ('Input.ini', 'GameUserSettings.ini'))
        imported_input = (self.profile / 'Input.ini').read_bytes()
        self.assertTrue(imported_input.startswith(b'\xef\xbb\xbf'))
        text = imported_input.decode('utf-8-sig')
        self.assertIn('!CustomActionKeyMappings=ClearArray\r\n'
                      '+CustomActionKeyMappings=(Ski,LeftShift)\r\n'
                      '+CustomActionKeyMappings=(Jet,RightMouseButton)\r\n', text)
        self.assertIn('SavedSettingsConfig=(Sensitivity=0.8)\r\n', text)
        self.assertIn('CommunityKey=Keep\r\n', text)
        self.assertIn('[Other]\r\nCustomActionKeyMappings=Keep\r\n', text)
        self.assertNotIn('Ignore', text)
        self.assertNotIn('Old', text)
        game = (self.profile / 'GameUserSettings.ini').read_bytes().decode('utf-16')
        self.assertIn('DesiredFOV=105\r\nVolume=0.5\r\n', game)
        self.assertIn('[ScalabilityGroups]\r\nsg.TextureQuality=2\r\n', game)
        self.assertIn('[Other]\r\nUnicode=Déjà\r\n', game)
        self.assertNotIn('OnlyInRetail', game)
        self.assertEqual((self.profile / 'Engine.ini').read_bytes(), original['Engine.ini'])
        backups = list((self.root / 'backups').glob('*.bak'))
        self.assertEqual(len(backups), 2)
        for backup in backups:
            self.assertEqual(backup.read_bytes(), original[backup.name.rsplit('.', 2)[0]])
        self.assertEqual((self.retail / 'Input.ini').read_bytes(), self.retail_input)
        self.assertEqual((self.retail / 'GameUserSettings.ini').read_bytes(), self.retail_game)
        self.assertEqual(profiles.import_retail_settings(root=self.root), ())
        self.assertEqual(len(list((self.root / 'backups').glob('*.bak'))), 2)

    def test_first_run_preserves_missing_settings_and_never_creates_engine_config(self):
        (self.retail / 'GameUserSettings.ini').unlink()
        self.assertEqual(profiles.import_retail_settings(root=self.root), ('Input.ini',))
        self.assertEqual({path.name for path in self.profile.iterdir()}, {'Input.ini'})
        self.assertFalse((self.root / 'backups').exists())

    def test_refuses_running_game_or_another_starter_holding_the_native_lock(self):
        self.game.return_value = True
        with self.assertRaisesRegex(profiles.ProfileBusy, 'Close TRIBES 3'):
            profiles.import_retail_settings(root=self.root)
        self.assertFalse(self.root.exists())
        self.game.return_value = False
        lock = profiles._acquire_profile_lock(self.root)
        try:
            with self.assertRaisesRegex(profiles.ProfileBusy, 'community game'):
                profiles.import_retail_settings(root=self.root)
            with self.assertRaises(profiles.ProfileBusy), profiles.ProfileSession(mode='', root=self.root):
                self.fail('Startup must respect the other owner')
        finally:
            profiles._unlock_profile(lock)
        self.assertFalse((self.profile / 'Input.ini').exists())

    def test_startup_seeds_each_missing_or_default_file_once(self):
        self.profile.mkdir(parents=True)
        saved = b'[ScalabilityGroups]\nsg.TextureQuality=4\n'
        (self.profile / 'GameUserSettings.ini').write_bytes(saved)
        (self.profile / 'Input.ini').write_bytes(b'\r\n')
        (self.profile / 'EnhancedInput.ini').write_bytes(b'\n')
        extra = {'EnhancedInput.ini': b'[/Script/EnhancedInput.EnhancedInputUserSettings]\nBinding=A\n',
                 'Scalability.ini': b'[ShadowQuality@1]\nr.ShadowQuality=2\n'}
        for name, raw in extra.items():
            (self.retail / name).write_bytes(raw)
        (self.retail / 'Engine.ini').write_bytes(b'[Core.Log]\nRetail=1\n')
        original = {path.name: path.read_bytes() for path in self.retail.iterdir()}
        with profiles.ProfileSession(mode='', root=self.root) as session:
            self.assertFalse(session.fullscreen_default)
        self.assertEqual({path.name: path.read_bytes() for path in self.retail.iterdir()}, original)
        self.assertEqual((self.profile / 'GameUserSettings.ini').read_bytes(), saved)
        self.assertIn(b'SavedSettingsConfig=', (self.profile / 'Input.ini').read_bytes())
        self.assertNotIn(b'UnrelatedRetail', (self.profile / 'Input.ini').read_bytes())
        self.assertNotIn(b'Retail=1', (self.profile / 'Engine.ini').read_bytes())
        for name, raw in extra.items():
            self.assertEqual((self.profile / name).read_bytes(), raw)
        before = {name: (self.profile / name).stat().st_mtime_ns for name in profiles.MIGRATE_FILES}
        (self.retail / 'Scalability.ini').write_bytes(b'[ShadowQuality@1]\nr.ShadowQuality=4\n')
        with profiles.ProfileSession(mode='', root=self.root):
            pass
        self.assertEqual(before, {name: (self.profile / name).stat().st_mtime_ns for name in before})
        self.assertIn('Scalability.ini', profiles.import_retail_settings(root=self.root))
        self.assertIn(b'r.ShadowQuality=4', (self.profile / 'Scalability.ini').read_bytes())

    def test_startup_isolates_bad_retail_and_recovers_saved_file_first(self):
        (self.retail / 'Input.ini').write_bytes(b'\0\0')
        with profiles.ProfileSession(mode='', root=self.root) as session:
            self.assertFalse(session.fullscreen_default)
        self.assertFalse((self.profile / 'Input.ini').exists())
        saved = (self.profile / 'GameUserSettings.ini').read_bytes()
        (self.profile / 'GameUserSettings.ini').write_bytes(b'')
        (self.retail / 'GameUserSettings.ini').write_bytes(b'[ScalabilityGroups]\nsg.TextureQuality=4\n')
        (self.retail / 'Input.ini').write_bytes(self.retail_input)
        with profiles.ProfileSession(mode='', root=self.root):
            pass
        self.assertEqual((self.profile / 'GameUserSettings.ini').read_bytes(), saved)
        self.assertTrue((self.profile / 'Input.ini').exists())

    def test_steam_handoff_skips_ambiguous_retail_users(self):
        from ubuntu_join_worker import steam_retail_local_data
        prefix = self.root.parents[1] / 'steam'
        users = prefix / 'pfx/drive_c/users'
        self.assertIsNone(steam_retail_local_data(None))
        self.assertIsNone(steam_retail_local_data('relative'))
        for user in ('steamuser', 'another'):
            local = users / user / 'AppData/Local'
            config = local / 'Topaz' / profiles.CONFIG_DIRECTORY
            config.mkdir(parents=True)
            (config / 'EnhancedInput.ini').write_bytes(b'[Bindings]\nKey=Value\n')
            self.assertEqual(steam_retail_local_data(prefix), local if user == 'steamuser' else None)

    def test_queued_import_uses_final_settings_once_and_keeps_backups(self):
        self.existing()
        with patch.object(profiles, 'user_profile_root', return_value=self.root):
            self.game.return_value = True
            profiles.queue_retail_import(True)
            game = self.profile / 'GameUserSettings.ini'
            self.assertIn('DesiredFOV=90', game.read_text(encoding='utf-16'))
            with self.assertRaises(profiles.ProfileBusy):
                profiles.apply_queued_retail_import()
            self.assertTrue(profiles.retail_import_queued())
            final = game.read_bytes() + 'AfterExit=1\n'.encode('utf-16-le')
            game.write_bytes(final)
            self.game.return_value = False
            profiles.apply_queued_retail_import()
            self.assertFalse(profiles.retail_import_queued())
            self.assertIn('DesiredFOV=105', game.read_text(encoding='utf-16'))
            self.assertIn('AfterExit=1', game.read_text(encoding='utf-16'))
            self.assertTrue(any(p.read_bytes() == final for p in (self.root/'backups').rglob('*') if p.is_file()))
            game.write_bytes(final)
            profiles.apply_queued_retail_import()
            self.assertEqual(game.read_bytes(), final)

    def test_missing_retail_cannot_block_repeated_launches(self):
        with patch.object(profiles, 'user_profile_root', return_value=self.root):
            profiles.queue_retail_import(True)
            for path in self.retail.iterdir():
                path.unlink()
            with self.assertRaisesRegex(profiles.ProfileError, 'No saved retail'):
                profiles.apply_queued_retail_import()
            self.assertFalse(profiles.retail_import_queued())
            profiles.apply_queued_retail_import()

    def test_running_game_blocks_automatic_writes(self):
        self.game.return_value = True
        with self.assertRaises(profiles.ProfileBusy), profiles.ProfileSession(mode='', root=self.root):
            self.fail('Import while playing')
        self.assertFalse((self.profile / 'Input.ini').exists())

    def test_proton_uses_mapped_retail_source_without_touching_it(self):
        target = self.root.parent / 'isolated' / 'Tribes3CommunityStarter/player-settings'
        with patch.object(profiles, 'user_profile_root', return_value=target), \
                patch.dict('os.environ', T3_RETAIL_LOCAL_APP_DATA=str(self.root.parents[1])):
            with profiles.ProfileSession(mode=''):
                pass
            self.assertEqual(profiles.import_retail_settings(), ())
        self.assertIn(b'DesiredFOV=105', (target / 'profile' / profiles.CONFIG_DIRECTORY /
                                        'GameUserSettings.ini').read_bytes())
        self.assertEqual((self.retail / 'GameUserSettings.ini').read_bytes(), self.retail_game)

    def test_malformed_retail_and_second_write_failure_preserve_originals(self):
        original = self.existing()
        settings = self.retail / 'GameUserSettings.ini'
        settings.write_bytes(b'invalid')
        with self.assertRaises(profiles.ProfileError):
            profiles.import_retail_settings(root=self.root)
        settings.write_bytes(self.retail_game)
        atomic = profiles._atomic

        def fail_second(path, raw):
            if path.name == 'GameUserSettings.ini':
                raise OSError('fixture could not publish')
            atomic(path, raw)

        with patch.object(profiles, '_atomic', side_effect=fail_second):
            with self.assertRaisesRegex(OSError, 'fixture could not publish'):
                profiles.import_retail_settings(root=self.root)
        for name, raw in original.items():
            self.assertEqual((self.profile / name).read_bytes(), raw)


if __name__ == '__main__':
    unittest.main()
