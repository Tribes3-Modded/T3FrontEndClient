"""A base turret's starting part reaches the client from its layout entry (#661, Tribes3MapTool#430).

T2's initialBarrel is written on the turret's layout entry (editor_layout layout.entries, ``parts = {barrel = ...}``,
T3BackEndServer docs/ASSET_PACKS.md "Starting parts"), not on a pack_actors row. This runs such an export, written
the way the Map Tool writes objectives.lua, through the readers the host and Starter share
(asset_pack_contract.py and runtime-fixes/asset_pack_shapes.lua, both kept byte-identical with T3BackEndServer by
shared-contracts.json), through the Starter's own objectives sandbox, and into turret_anim.lua's part choice."""
import json
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

import asset_pack_contract as apc

ROOT = Path(__file__).resolve().parent
SHAPES = ROOT / 'runtime-fixes/asset_pack_shapes.lua'
TURRETS = ROOT / 'runtime-fixes/turret_anim.lua'


def lua_data(value):
    """The Map Tool's layout writer (tools/attach_t2_equipment.py lua_data): bracketed keys, JSON scalars. The
    editor_layout line itself is laid out as the shared station_pairs reader takes it (backend
    test_asset_pack_dressing_pad.py)."""
    if isinstance(value, dict):
        return '{' + ','.join('[' + lua_data(key) + ']=' + lua_data(item) for key, item in value.items()) + '}'
    if isinstance(value, list):
        return '{' + ','.join(map(lua_data, value)) + '}'
    return json.dumps(value, allow_nan=False)


PLACEMENT = {'position_cm': [1000, 2000, 300], 'rotation_xyzw': [0, 0, 0, 1]}


def objectives(parts):
    turret = {'id': 'turret_1', 'role': 'turret', 'team': 1, 'anchor_position_cm': [1000, 2000, 300],
              'source_transform': PLACEMENT}
    if parts is not None:
        turret['parts'] = parts
    station = {'id': 'station_1', 'role': 'vehicle_station', 'team': 1, 'source_transform': PLACEMENT,
               'linked': 'pad_1'}
    pad = {'id': 'pad_1', 'role': 'vehicle_pad', 'team': 1, 'source_transform': PLACEMENT, 'linked': 'station_1'}
    layout = {'format': 1, 'map_id': 'M', 'layout': {'entries': [turret], 'turrets_per_team': 1,
                                                     'pack_actors': [station, pad]}}
    return ('local bind=(function()\nreturn function() end\nend)()\n'
            'return setmetatable({\n asset_packs={"T2-BASE"},\n source_units_per_metre=52.5,\n editor_layout=' + lua_data(layout) + '},\n'
            ' {__call=function(_,factory) return bind(factory) end})\n')


class StartingPartsTest(unittest.TestCase):
    def setUp(self):
        self.lua = LuaRuntime(unpack_returned_tuples=True)

    def starter_entries(self, text):
        # The Starter's objectives sandbox (client_entry.py apply_weather): the same env, the same read.
        load = self.lua.eval(r"""function(text)
         local env={assert=assert,type=type,ipairs=ipairs,pairs=pairs,setmetatable=setmetatable,
                    string={format=string.format}}
         local adapter=assert(load(text,'objectives','t',env))()
         return adapter.editor_layout.layout.entries,adapter.editor_layout.layout.pack_actors
        end""")
        return load(text)

    def test_the_shared_python_readers_read_the_map_alike_with_parts(self):
        # FIX(turret-pack-turns) guard: a turret entry's nested parts table changes nothing the shared readers see.
        plain, chosen = objectives(None), objectives({'barrel': 'barrel_aa'})
        self.assertEqual(apc.requested(chosen), apc.requested(plain))
        self.assertEqual(apc.station_pairs(chosen), apc.station_pairs(plain))
        self.assertTrue(apc.station_pairs(chosen))

    def test_a_pack_actors_row_with_parts_keeps_the_pair(self):
        # Since T3BackEndServer#1189 (station-pairs-nested-table) station_pairs reads a pack_actors row's parts
        # table instead of refusing the map; the turret's starting part is still taken from its layout entry.
        text = objectives(None).replace('["linked"]="pad_1"', '["linked"]="pad_1",["parts"]={["barrel"]="barrel_aa"}')
        self.assertIn('["parts"]', text)
        self.assertEqual(apc.station_pairs(text), apc.station_pairs(objectives(None)))
        # Parts on the pack_actors row never choose the barrel: the Starter reads them only from the layout entry.
        entries, _ = self.starter_entries(text)
        self.assertIsNone(entries[1].parts)

    def test_the_starter_keeps_the_entrys_parts(self):
        entries, actors = self.starter_entries(objectives({'barrel': 'barrel_aa'}))
        self.assertEqual(entries[1].parts.barrel, 'barrel_aa')
        self.assertEqual(len(actors), 2)

    def test_the_shared_placement_readers_count_and_place_the_turret(self):
        shapes = self.lua.execute(SHAPES.read_text(encoding='utf-8'))
        entries, actors = self.starter_entries(objectives({'barrel': 'barrel_aa'}))
        rows = self.lua.execute('return {cm_per_unit=1,roles={base_turret={}}}')
        roles = self.lua.table_from([entries[1].role])
        count, why = shapes.pack_placements(rows, roles, None)
        self.assertEqual((count, why), (1, None))
        self.assertIsNotNone(shapes.source_transform(entries[1].source_transform))

    def test_turret_anim_mounts_the_barrel_the_entry_names(self):
        shapes = self.lua.execute(SHAPES.read_text(encoding='utf-8'))
        env = self.lua.table_from({'valid': self.lua.eval('function(x) return x~=nil end'),
                                   'report': self.lua.eval('function() end'),
                                   'rotator_quat': shapes.rotator_quat, 'quat_mul': shapes.quat_mul,
                                   'rotate': shapes.rotate})
        module = self.lua.execute(TURRETS.read_text(encoding='utf-8'))(env)
        spec = self.lua.execute('return {parts={{id="barrel_plasma",swap_group="barrel"},'
                                '{id="barrel_aa",swap_group="barrel"}}}')
        entries, _ = self.starter_entries(objectives({'barrel': 'barrel_aa'}))
        chosen = module.chosen_parts(spec, entries[1].parts)
        self.assertEqual([chosen[i].id for i in range(1, len(chosen) + 1)], ['barrel_aa'])


CLIENT = ROOT / 'lua/client.lua'
ROWS = ('return {roles={base_turret={parts={barrel_aa={swap_group="barrel"},barrel_elf={swap_group="barrel"},'
        'sight={}}}}}')


class TurretChoiceTest(unittest.TestCase):
    """The Starter checks a turret's starting parts as the host does (T3BackEndServer#1189)."""

    def setUp(self):
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        text = CLIENT.read_text(encoding='utf-8')
        start = text.index(' local function turret_choice(item)')
        source = text[start:text.index('\n end\n', start) + len('\n end\n')]
        self.lines = self.lua.table()
        shapes = self.lua.execute(SHAPES.read_text(encoding='utf-8'))
        make = self.lua.eval("""function(source,shapes,lines)
         local function module() return shapes end
         local function report(text) lines[#lines+1]=text end
         return assert(load(source..' return turret_choice','turret_choice','t',
                            setmetatable({module=module,report=report},{__index=_G})))()
        end""")
        self.choice = make(source, shapes, self.lines)
        self.rows = self.lua.execute(ROWS)
        spec = self.lua.execute('return {parts={{id="barrel_aa",swap_group="barrel"},'
                                '{id="barrel_elf",swap_group="barrel"},{id="sight"}}}')
        env = self.lua.table_from({'valid': self.lua.eval('function(x) return x~=nil end'),
                                   'report': self.lua.eval('function() end'),
                                   'rotator_quat': shapes.rotator_quat, 'quat_mul': shapes.quat_mul,
                                   'rotate': shapes.rotate})
        self.mounted = lambda choice: [part.id for part in
                                       self.lua.execute(TURRETS.read_text(encoding='utf-8'))(env)
                                       .chosen_parts(spec, choice).values()]

    def run_choice(self, parts, ident='turret_1', role='base_turret'):
        before = len(self.lines)
        item = self.lua.table_from({'id': ident, 'role': role, 'gameplay': self.rows})
        if parts is not None:
            item['parts'] = self.lua.table_from(parts) if isinstance(parts, dict) else parts
        chosen = self.choice(item)
        kept = None if chosen is None else dict(chosen.items())
        return kept, list(self.lines.values())[before:], self.mounted(chosen)

    def test_guard_a_good_choice_is_mounted(self):
        # FIX(turret-starting-parts) guard: the choice the host keeps is the one turret_anim.lua mounts.
        self.assertEqual(self.run_choice({'barrel': 'barrel_elf'}), ({'barrel': 'barrel_elf'}, [], ['barrel_elf', 'sight']))

    def test_guard_a_bad_or_missing_choice_leaves_only_that_part_off(self):
        # FIX(turret-starting-parts) guard: logged with the host's line; parts outside a swap group still mount.
        self.assertEqual(self.run_choice({'barrel': 'sight'}),
                         (None, ['ASSET_PACK_PART_SKIPPED|id=turret_1|group=barrel|reason=not_in_group'], ['sight']))
        self.assertEqual(self.run_choice(None),
                         (None, ['ASSET_PACK_PART_SKIPPED|id=turret_1|group=barrel|reason=missing'], ['sight']))
        self.assertEqual(self.run_choice('barrel_aa'),
                         (None, ['ASSET_PACK_PART_SKIPPED|id=turret_1|group=barrel|reason=bad_parts'], ['sight']))
        kept, lines, mounted = self.run_choice({'barrel': 'barrel_aa', 'Bad|x': 'y'})
        self.assertEqual((kept, mounted), ({'barrel': 'barrel_aa'}, ['barrel_aa', 'sight']))
        self.assertEqual(lines, ['ASSET_PACK_PART_SKIPPED|id=turret_1|group=?|reason=unknown_group'])

    def test_guard_an_id_never_adds_a_field_to_the_line(self):
        _, lines, _ = self.run_choice({'barrel': 'nope'}, ident='t|reason=x')
        self.assertEqual(lines, ['ASSET_PACK_PART_SKIPPED|id=?|group=barrel|reason=not_in_group'])

    def test_guard_the_starter_binds_the_checked_choice(self):
        client = CLIENT.read_text(encoding='utf-8')
        self.assertIn('item.model.turns,item.role,turret_choice(item))', client)
        self.assertNotIn('item.model.turns,item.role,item.parts)', client)
        self.assertIn('parts=parts,\n                     gameplay=gameplay}', client.replace('\r\n', '\n'))


if __name__ == '__main__':
    unittest.main()
