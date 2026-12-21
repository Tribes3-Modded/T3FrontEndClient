import unittest

from community_transport import (
    DEFAULT_HEALTH_RECOVERY,
    HEALTH_RECOVERY_MODES,
    resolve_health_recovery,
    validated_health_recovery,
    validated_match_rule_preset,
)
from desktop_launcher import (
    HEALTH_RECOVERY_CHOICES,
    HEALTH_RECOVERY_LABELS,
    lobby_health_recovery,
    lobby_rule_snapshot,
)


class HealthRecoveryClientContractTests(unittest.TestCase):
    def test_modes_and_labels_cover_all_contract_values(self):
        self.assertEqual(tuple(key for key, _ in HEALTH_RECOVERY_CHOICES), HEALTH_RECOVERY_MODES)
        for mode in HEALTH_RECOVERY_MODES:
            self.assertEqual(validated_health_recovery(mode), mode)
            self.assertIn(mode, HEALTH_RECOVERY_LABELS)

    def test_lobby_health_recovery_and_snapshot(self):
        room = {'healthRecovery': 't2_kits_and_patches', 'matchMode': 'ctf'}
        self.assertEqual(lobby_health_recovery(room), 't2_kits_and_patches')
        self.assertIsNone(lobby_health_recovery({}))
        self.assertIsNone(lobby_health_recovery({'healthRecovery': 'bogus'}))

        snap = lobby_rule_snapshot(room, {})
        self.assertEqual(snap['healthRecovery'], 't2_kits_and_patches')
        defaults = lobby_rule_snapshot(room, {}, defaults=True)
        self.assertEqual(defaults['healthRecovery'], DEFAULT_HEALTH_RECOVERY)

    def test_preset_and_resolution(self):
        preset = validated_match_rule_preset({'version': 1, 'healthRecovery': 'ta_regen'})
        self.assertEqual(preset['healthRecovery'], 'ta_regen')
        self.assertEqual(resolve_health_recovery(DEFAULT_HEALTH_RECOVERY, 'T2'), 't2_kits_and_patches')


if __name__ == '__main__':
    unittest.main()
