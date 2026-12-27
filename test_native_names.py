"""Every /Script/ member path in the Starter's Lua is a checked retail name (T3BackEndServer#740)."""
import sys
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'tools'))
import check_native_names as names  # noqa: E402


class NativeNamesTests(unittest.TestCase):
    def test_guard_every_native_path_in_the_lua_is_a_checked_retail_name(self):
        paths, dynamic = names.collect()
        self.assertEqual(names.problems(paths, dynamic, names.load_names()), [])
        # The module this guard was made for asks for the eye by a retail name.
        self.assertIn('/Script/Engine.Actor:GetActorEyesViewPoint', paths)
        self.assertNotIn('/Script/Engine.Pawn:GetPawnViewLocation', paths)

    def test_guard_catches_a_path_the_retail_build_lacks(self):
        # CAUGHT (#740, #1279): both were asked for in a match and failed with loaded_identity_required.
        listed = dict(names.load_names(), built_at_run_time={})
        for line in ("signature('/Script/Engine.Pawn:GetPawnViewLocation',{{'ReturnValue','StructProperty',0}})",
                     "env.signature('/Script/Engine.PlayerController:ClientSetRotation',{})"):
            with self.subTest(line=line):
                paths, dynamic = names.collect_text('x.lua', line)
                found = names.problems(paths, dynamic, listed)
                self.assertEqual(len(found), 1, found)
                self.assertIn('is not in the retail build', found[0])

    def test_guard_catches_an_unchecked_path_and_an_unlisted_run_time_path(self):
        listed = dict(names.load_names(), built_at_run_time={})
        paths, dynamic = names.collect_text('x.lua', "signature('/Script/Engine.Pawn:NotChecked',{})")
        self.assertIn('has not been checked', names.problems(paths, dynamic, listed)[0])
        paths, dynamic = names.collect_text('x.lua', "signature('/Script/Engine.Pawn:'..what,{})")
        self.assertEqual(dynamic, ['x.lua: /Script/Engine.Pawn:..what'])
        self.assertIn('builds a native path at run time', names.problems(paths, dynamic, listed)[0])

    def test_paths_built_from_prefixes_and_name_loops_are_found(self):
        text = '\n'.join([
            "local prefix='/Script/Engine.PrimitiveComponent:'",
            "signature(prefix..'GetCollisionEnabled',{})",
            "for _,method in ipairs({'K2_SetWorldLocation','K2_SetRelativeLocation'}) do",
            " signature('/Script/Engine.SceneComponent:'..method,{})",
            "end",
            "local prefix='/Game/Maps/'",
            "local path=prefix..'Level'",
        ])
        paths, dynamic = names.collect_text('x.lua', text)
        self.assertEqual(sorted(paths), ['/Script/Engine.PrimitiveComponent:GetCollisionEnabled',
                                         '/Script/Engine.SceneComponent:K2_SetRelativeLocation',
                                         '/Script/Engine.SceneComponent:K2_SetWorldLocation'])
        self.assertEqual(dynamic, [])

    # #957: a function parameter named like a prefix variable hides that prefix, as in the backend's collector.
    PARAMETER_TEXT = '\n'.join([
        "local prefix='/Script/Engine.PrimitiveComponent:'",
        "signature(prefix..'GetCollisionEnabled',{})",
        "local function path_of(prefix,name) return prefix..name end",
    ])

    def test_guard_a_parameter_hides_a_prefix_of_the_same_name(self):
        paths, dynamic = names.collect_text('x.lua', self.PARAMETER_TEXT)
        self.assertEqual(sorted(paths), ['/Script/Engine.PrimitiveComponent:GetCollisionEnabled'])
        self.assertEqual(dynamic, [])

    def test_the_parameter_guard_fails_without_the_rule(self):
        # What the proof takes out: the parameter rule, so prefix..name reads as an open run-time path.
        saved = names.PARAMS
        names.PARAMS = re.compile(r'(?!)')
        try:
            paths, dynamic = names.collect_text('x.lua', self.PARAMETER_TEXT)
        finally:
            names.PARAMS = saved
        self.assertEqual(dynamic, ['x.lua: /Script/Engine.PrimitiveComponent:..name'])

    def test_run_time_names_are_checked_like_the_rest(self):
        listed = names.load_names()
        site = 'lua/spectator_client.lua: /Script/Valhalla.ValCharacter:..name'
        expanded = names.expand({}, [site], listed)
        self.assertIn('/Script/Valhalla.ValCharacter:ThirdPersonCameraBoom', expanded)
        for path in expanded:
            self.assertIn(path, listed['paths'])


if __name__ == '__main__':
    unittest.main()
