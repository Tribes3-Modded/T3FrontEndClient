"""T3FrontEndClient#1016: every pack socket (pad cue, gun flash, turret part) is the pack's row on a bone, placed by
one helper (vehicle_anim.lua place/relative); the gun flash sits on the seat's GunSocket, where the shot leaves.
Guards run on the published TA-VEH 2026.12.29.004 rows."""
import copy
import json
import math
import types
import unittest
from pathlib import Path

from lupa.lua54 import LuaRuntime

import asset_pack_contract as apc
import asset_packs
import test_turret_turns as turrets

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'testdata/asset_packs/ta-veh-2026.12.29.004-guns.json'
ANIM = ROOT / 'runtime-fixes/vehicle_anim.lua'
MOUNTS = ROOT / 'runtime-fixes/vehicle_mounts.lua'
TURRET = ROOT / 'runtime-fixes/turret_anim.lua'
# Each gun (role, pack seat, projected seat) and the vehicle_mounts.lua row its shot leaves from.
GUNS = {('grav_cycle', 'driver', 'driver'): 'grav_cycle', ('scout_flier', 'driver', 'driver'): 'scout_flier',
        ('assault_tank', 'driver', 'driver'): 'assault_tank', ('assault_tank', 'gunner:1', 'gunner'): 'gunner'}
# The bone's world scale carries the client's source-to-cm factor (the Map Tool imports at scale 1); a different
# value on each axis shows the row's offset is scaled per axis before the bone's turn.
BONE_SCALE = (1.92, 1.9, 1.88)


def pack():
    return json.loads(DATA.read_text(encoding='utf-8'))


def art(module, document, role, emit=None):
    return module._weapon_art(document['roles'][role]['model'], document['asset_root'], emit, role)


def module_from(source, name):
    """asset_packs run from ``source``: an undo proof's changed copy of the real module."""
    out = types.ModuleType(name)
    out.__file__ = asset_packs.__file__
    exec(compile(source, asset_packs.__file__, 'exec'), out.__dict__)
    return out


def shot_starts():
    """vehicle_mounts.lua's model-space muzzle rows, the points every shot starts from."""
    text = MOUNTS.read_text(encoding='utf-8')
    start = text.index('local mounts={')
    lua = LuaRuntime()
    rows = lua.execute(text[start:text.index('\n}\n', start) + 3] + ' return mounts')
    out = {}
    for key in ('grav_cycle', 'scout_flier', 'assault_tank', 'gunner'):
        row = rows[key]
        out[key] = [tuple(row[i][j] for j in (1, 2, 3)) for i in range(1, len(row) + 1)]
    return out, text


def fold(gameplay, row):
    """Model-space point of a projected socket row at the skeleton's reference pose."""
    bones = {bone['name']: bone for bone in gameplay['skeleton']}
    point, name = tuple(row['location']), row['bone']
    while name is not None:
        bone = bones[name]
        point = tuple(a + b for a, b in zip(apc._rotate(apc._rotator_quat(bone['rotation']), point), bone['location']))
        name = bone['parent']
    return point


def sockets_lua(source=None):
    lua = LuaRuntime(unpack_returned_tuples=True)
    lua.execute('function FName(s) return s end')
    helper = lua.execute(source or ANIM.read_text(encoding='utf-8'))(lua.table_from({'socketsOnly': True}))
    return lua, helper


BONE = """
local q,s,at=...
mesh={}
function mesh:GetBoneIndex(b) return b==want and 3 or -1 end
function mesh:GetSocketTransform(b,space)
 assert(b==want and space==0)
 return {Translation={X=at[1],Y=at[2],Z=at[3]},Rotation={X=q[1],Y=q[2],Z=q[3],W=q[4]},Scale3D={X=s[1],Y=s[2],Z=s[3]}}
end
"""


def place(row, q, at, source=None):
    """vehicle_anim place() for a projected row on a bone at ``at`` turned ``q`` with BONE_SCALE; (t, why)."""
    lua, helper = sockets_lua(source)
    lua.globals().want = 'turretAim'
    lua.execute('return function(...) ' + BONE + ' end')(
        lua.table_from(q), lua.table_from(BONE_SCALE), lua.table_from(at))
    out = helper.place(lua.globals().mesh, lua.execute('return ' + apc.lua_value(row)))
    t, why = out if isinstance(out, tuple) else (out, None)
    if t is None:
        return None, why
    return ((t.Translation.X, t.Translation.Y, t.Translation.Z),
            (t.Rotation.X, t.Rotation.Y, t.Rotation.Z, t.Rotation.W)), None


def expected(row, q, at):
    scaled = tuple(v * s for v, s in zip(row['location'], BONE_SCALE))
    return (tuple(a + b for a, b in zip(at, apc._rotate(q, scaled))), apc._quat_mul(q, tuple(row['rotation'])))


class PackSocketPlaceTest(unittest.TestCase):
    def assertClose(self, got, want, places=4):
        self.assertEqual(len(got), len(want))
        for a, b in zip(got, want):
            self.assertAlmostEqual(a, b, places=places, msg=(got, want))

    # FIX(pack-socket-place) guards: the published rows, the shot's start and the helper's math.
    def check_flash_on_shot_start(self, packs=asset_packs):
        document = pack()
        starts, text = shot_starts()
        self.assertIn(f"local digest='{document['pack_json_sha256']}'", text)
        self.assertEqual(apc.TA_VEHICLE_PACK, (document['version'], document['pack_json_sha256']))
        for (role, seat, shown), key in GUNS.items():
            gun = art(packs, document, role)[shown]
            self.assertNotIn('offset', gun)
            self.assertNotIn('scale', gun)
            rows = gun['sockets']
            self.assertEqual([r['name'] for r in rows],
                             document['roles'][role]['model']['weapons'][seat]['gun_sockets'])
            for row, start in zip(rows, starts[key]):
                self.assertClose(fold(document['roles'][role]['gameplay'], row), start, places=3)

    def test_the_flash_sits_where_the_shot_leaves(self):
        self.check_flash_on_shot_start()

    def test_grav_cycle_loop_ends_after_one_firing_interval(self):
        document = pack()
        model = document['roles']['grav_cycle']['model']
        weapon = model['weapons']['driver']
        template = model['effects'][weapon['muzzle']]
        self.assertIs(template['one_shot'], False)
        flash = art(asset_packs, document, 'grav_cycle')['driver']['muzzle']
        self.assertIs(flash['one_shot'], True)
        self.assertEqual(flash['duration_s'], weapon['refire_s'])
        self.assertIs(template['one_shot'], False)
        self.assertNotIn('duration_s', template)

    def test_real_rows_carry_their_bone_offset_and_turn(self):
        document = pack()
        tank = art(asset_packs, document, 'assault_tank')
        self.assertEqual(tank['driver']['sockets'], [dict(name='PilotGun', bone='turretAim',
                                                          location=[-216.2601, -0.749, 6.0],
                                                          rotation=[0.0, 0.0, 0.0, 1.0])])
        # The one TA-VEH .004 gun-side row with a turn: WSO_Emit01, yaw 180 on turretAim.
        row, why = asset_packs._socket_find(document['roles']['assault_tank']['model'], 'WSO_Emit01')
        self.assertIsNone(why)
        self.assertClose(row['rotation'], (0.0, 0.0, 1.0, 0.0), places=6)

    def check_place(self, source=None):
        document = pack()
        model = document['roles']['assault_tank']['model']
        q = apc._rotator_quat([10.0, 90.0, 5.0])
        at = (100.0, -250.0, 75.0)
        for name in ('PilotGun', 'WSO_Emit01'):
            row, _ = asset_packs._socket_find(model, name)
            got, why = place(row, q, at, source)
            self.assertIsNone(why)
            want = expected(row, q, at)
            self.assertClose(got[0], want[0])
            self.assertClose(got[1], want[1], places=6)

    def test_the_offset_follows_the_bone_scale_and_turn(self):
        self.check_place()

    def test_a_missing_bone_is_named(self):
        row, _ = asset_packs._socket_find(pack()['roles']['grav_cycle']['model'], 'PilotGun01')
        self.assertEqual(place(row, (0, 0, 0, 1), (0, 0, 0)), (None, 'bone=Root'))
        self.assertEqual(place(dict(row, bone=None), (0, 0, 0, 1), (0, 0, 0)), (None, 'socket_row'))

    def check_dropped_cues(self, packs=asset_packs):
        document = pack()
        model = document['roles']['grav_cycle']['model']
        model['sockets'] = [row for row in model['sockets'] if row['name'] != 'PilotGun02']
        events = []
        self.assertNotIn('muzzle', art(packs, document, 'grav_cycle', events.append)['driver'])
        self.assertEqual(events, ['ASSET_PACK_CUE_DROPPED|role=grav_cycle|cue=VEH_GravCycle.Effects.P_MuzzleFlash'
                                  '|socket=PilotGun02|reason=no_row'])
        del model['weapons']['driver']['gun_sockets']
        events.clear()
        self.assertNotIn('muzzle', art(packs, document, 'grav_cycle', events.append)['driver'])
        self.assertEqual(events, ['ASSET_PACK_CUE_DROPPED|role=grav_cycle|cue=VEH_GravCycle.Effects.P_MuzzleFlash'
                                  '|socket=gun_sockets|reason=no_gun_socket'])

    def test_a_cue_dropped_at_projection_is_reported(self):
        self.check_dropped_cues()

    def test_socket_lookup_names_each_reason(self):
        model = dict(sockets=[dict(name='A', bone='B', location=[0, 0, 0], rotation=[0, 0, 0]),
                              dict(name='Twice', bone='B', location=[0, 0, 0], rotation=[0, 0, 0]),
                              dict(name='twice', bone='B', location=[0, 0, 0], rotation=[0, 0, 0]),
                              dict(name='Bone', bone='../x', location=[0, 0, 0], rotation=[0, 0, 0]),
                              dict(name='Where', bone='B', location=[0, 'x', 0], rotation=[0, 0, 0]),
                              dict(name='Turn', bone='B', location=[0, 0, 0], rotation=[0, 0, 999])])
        reasons = {name: asset_packs._socket_find(model, name)[1]
                   for name in ('A', 'Twice', 'Missing', 'Bone', 'Where', 'Turn')}
        self.assertEqual(reasons, dict(A=None, Twice='ambiguous', Missing='no_row', Bone='bad_bone',
                                       Where='bad_offset', Turn='bad_turn'))
        self.assertEqual(asset_packs._socket_find({}, 'A'), (None, 'no_socket_rows'))

    def bind_turret(self, source=None, row=True):
        """A T2-style turret whose barrel mount is only a pack socket row (the cooked mesh has no sockets)."""
        entry = copy.deepcopy(turrets.T2_TURRET)
        if row:
            entry['model']['sockets'] = [dict(name='Mount0', bone='DumElevate', location=[10.0, 0.0, 5.0],
                                              rotation=[0.0, 90.0, 0.0])]
        lua = LuaRuntime(unpack_returned_tuples=True)
        shapes = lua.execute(turrets.SHAPES.read_text(encoding='utf-8'))
        world = turrets.WORLD.replace("function c:DoesSocketExist(s) return s=='Mount0' end",
                                      "function c:DoesSocketExist(s) return false end")
        world = world.replace("function c:K2_SetRelativeTransform() end",
                              "function c:K2_SetRelativeTransform(t) self.relative=t end")
        self.assertNotEqual(world, turrets.WORLD)
        lua.execute(world + '\nevents={}')
        helper = lua.execute(ANIM.read_text(encoding='utf-8'))(lua.table_from({'socketsOnly': True}))
        env = lua.table_from({'valid': lua.eval('function(x) return x~=nil and not x.destroyed end'),
                              'report': lua.eval('function(line) events[#events+1]=line end'),
                              'rotator_quat': shapes.rotator_quat, 'quat_mul': shapes.quat_mul,
                              'rotate': shapes.rotate, 'load_asset': lua.eval('function(path) return {path=path} end'),
                              'pack_socket': helper})
        module = lua.execute(source or TURRET.read_text(encoding='utf-8'))(env)
        spec = lua.execute('return ' + apc.lua_value(asset_packs.turret_turns(entry, turrets.PACK_ROOT)))
        g = lua.globals()
        module.bind_turns('t1', g.source, g.owner, spec, 'base_turret', lua.table_from({'barrel': 'barrel_aa'}))
        events = [g.events[i] for i in range(1, len(g.events) + 1)]
        return events, [g.added[i] for i in range(1, len(g.added) + 1)]

    def check_turret_part(self, source=None):
        events, added = self.bind_turret(source)
        self.assertTrue(any('ASSET_PACK_TURRET_BIND' in e and '|part=barrel_aa' in e for e in events), events)
        part = added[-1]
        self.assertEqual(part.attached, 'DumElevate')
        t = part.relative
        self.assertClose((t.Translation.X, t.Translation.Y, t.Translation.Z), (10.0, 0.0, 5.0))
        self.assertClose((t.Rotation.X, t.Rotation.Y, t.Rotation.Z, t.Rotation.W),
                         apc._rotator_quat([0.0, 90.0, 0.0]), places=6)

    def test_a_turret_part_mounts_on_a_pack_socket_row(self):
        self.check_turret_part()

    def test_a_turret_mount_with_neither_row_nor_socket_is_named(self):
        events, _ = self.bind_turret(row=False)
        self.assertTrue(any('part_socket=Mount0' in e for e in events), events)

    def test_guards_fail_without_the_fix(self):
        # Undo proofs for pack-socket-place: each piece put back as it was makes its guard fail.
        source = Path(asset_packs.__file__).read_text(encoding='utf-8')
        undone = source.replace("sockets = weapon.get('gun_sockets')", "sockets = weapon.get('sockets')")
        self.assertNotEqual(undone, source)
        with self.assertRaises(AssertionError):
            self.check_flash_on_shot_start(module_from(undone, 'asset_packs_wfx_socket'))
        undone = source.replace("                    _dropped(emit, role, weapon.get('muzzle'), *bad)\n", '')
        self.assertNotEqual(undone, source)
        with self.assertRaises(AssertionError):
            self.check_dropped_cues(module_from(undone, 'asset_packs_silent'))
        lua = ANIM.read_text(encoding='utf-8')
        for old, new in (("{l[1]*s.X,l[2]*s.Y,l[3]*s.Z}", "{l[1],l[2],l[3]}"),
                         ("Rotation=qmul(q,{X=r[1],Y=r[2],Z=r[3],W=r[4]})}", "Rotation=q}")):
            undone = lua.replace(old, new)
            self.assertNotEqual(undone, lua)
            with self.assertRaises(AssertionError):
                self.check_place(undone)
        turret = TURRET.read_text(encoding='utf-8')
        undone = turret.replace("local row=not item.ref[at] and part.parent_row", "local row=nil")
        self.assertNotEqual(undone, turret)
        with self.assertRaises(AssertionError):
            self.check_turret_part(undone)


if __name__ == '__main__':
    unittest.main()
