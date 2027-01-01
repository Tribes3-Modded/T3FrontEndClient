"""An engine object kept from one callback to a later one is used only while it is still that object (#1252).

A Lua reference keeps nothing alive: once the engine's garbage collector frees an object, its slot can come back as
another object that IsValid() accepts. client.lua's keep() records the full name of what it keeps, and valid() on a
kept reference is then true only while the object is valid and still has that name. The name is read again only
after a collection (a marker object of our own is collected by the same pass), so a frame with no collection reads
no names. The tests run the real Lua with a fake engine whose slots can be freed and reused.

The retail home names the part of the match runtime that started last in one small file, and the Starter keeps the
match's events when the game ends with an error, so the next report of a crash can say where it was (#1537, #1538).
"""
import hidden_windows  # noqa: F401  Keeps test windows off the screen (#825).
from pathlib import Path
import re
import tempfile
import unittest
from unittest import mock

from lupa.lua54 import LuaRuntime

import phoenix_retail_start
from test_retail_match_callbacks import FAKES, bridge

ROOT = Path(__file__).parent
CLIENT = (ROOT / 'lua/client.lua').read_text(encoding='utf-8')
MENU = (ROOT / 'lua/phoenix_retail_menu.lua').read_text(encoding='utf-8')
OLD_VALID = 'local function valid(o) return o~=nil and o:IsValid() end\n'

# A fake engine. Each Lua reference is a wrapper of a slot address, as UE4SS gives it; a collection frees slots, and
# a later object can take a freed slot. GetFullName counts its reads per slot.
ENGINE = r'''
slots, reads, constructed = {}, {}, 0
local Obj = {}
Obj.__index = Obj
function Obj:IsValid() return slots[self.addr] ~= nil end
function Obj:GetFullName()
    reads[self.addr] = (reads[self.addr] or 0) + 1
    local slot = assert(slots[self.addr], 'freed')
    return slot.name
end
function Obj:HasAnyInternalFlags(flag) return slots[self.addr].unreachable == true end
function wrap(addr) return setmetatable({addr=addr}, Obj) end
function make(addr, name) slots[addr] = {name=name}; return wrap(addr) end
EInternalObjectFlags = {Unreachable=1}
now = 0
os.clock = function() return now end
FName = function(s) return s end
makeMarker = true
function StaticFindObject(path) return make(path, 'Class ' .. path) end
function StaticConstructObject(class, outer, name)
    assert(makeMarker, 'no marker')
    constructed = constructed + 1
    marker = 'marker' .. constructed
    return make(marker, 'TextBlock /Engine/Transient.' .. name)
end
-- A collection: the marker becomes unreachable, then the purge frees it and every slot named in freed.
function mark() if marker and slots[marker] then slots[marker].unreachable = true end end
function purge(freed)
    if marker then slots[marker] = nil end
    for _, addr in ipairs(freed or {}) do slots[addr] = nil end
end
function marker_reads() local n = 0; for addr, count in pairs(reads) do if addr:find('^marker') then n = n + count end end; return n end
'''


def shared_check(source=CLIENT):
    """client.lua's keep() and valid(), cut from the file as the game loads it."""
    start = source.index('local valid,keep,shared_searches=(function()')
    return source[start:source.index('-- FIX(vehicle-pawn-team)', start)]


def runtime(source=CLIENT):
    lua = LuaRuntime()
    lua.execute(ENGINE)
    lua.execute(shared_check(source) + '\nkept_valid, kept_keep = valid, keep\n')
    return lua


def reused_slot(source=CLIENT):
    """What valid() says of a kept object whose slot a collection gave to another object."""
    lua = runtime(source)
    return lua.execute(r'''
        local held = kept_keep(make('slot1', 'Actor /Game/Map.Map:PersistentLevel.Generator_1'))
        now = 3
        assert(kept_valid(held))
        mark(); purge({'slot1'})
        make('slot1', 'ParticleSystemComponent /Engine/Transient.Effect_9')
        now = 3.016
        return kept_valid(held)
    ''')


class SharedCheckTests(unittest.TestCase):
    def test_guard_a_slot_reused_after_a_collection_is_not_the_kept_object(self):
        self.assertFalse(reused_slot())

    def test_guard_a_purge_spread_over_frames_is_checked_until_it_settles(self):
        # The marker is unreachable but not yet freed; this frame's purge frees the kept slot and it is reused.
        lua = runtime()
        self.assertEqual(list(lua.execute(r'''
            local held = kept_keep(make('slot1', 'Pawn A'))
            now = 3; assert(kept_valid(held))
            mark()
            now = 3.010; local first = kept_valid(held)
            purge({'slot1'}); make('slot1', 'Pawn B')
            now = 3.020; local second = kept_valid(held)
            -- Gone stays gone, even if the slot later holds an object with the old name.
            purge({'slot1'}); make('slot1', 'Pawn A')
            now = 9; return first, second, kept_valid(held)
        ''')), [True, False, False])

    def test_guard_an_observed_gap_retires_the_reference_even_in_one_epoch(self):
        for observe in ('kept_valid', 'kept_keep'):
            for name in ('Pawn A', 'Effect B'):
                with self.subTest(observe=observe, name=name):
                    result = runtime().execute('''
                        local observe, name = ...
                        local held = kept_keep(make('slot1', 'Pawn A'))
                        now = 3
                        assert(kept_valid(held))
                        mark()
                        purge({'slot1'})
                        assert(not _G[observe](held))
                        local fresh = make('slot1', name)
                        local same_tick = kept_valid(held)
                        now = 4
                        return same_tick, kept_valid(held), kept_keep(held) == nil, kept_valid(kept_keep(fresh))
                    ''', observe, name)
                    self.assertEqual(result, (False, False, True, True))

    def test_guard_keeping_a_reference_again_cannot_change_its_identity(self):
        for fault in ('changed', 'already_rejected', 'nil', 'error'):
            with self.subTest(fault=fault):
                result = runtime().execute('''
                    local fault = ...
                    local held = kept_keep(make('slot1', 'Pawn A'))
                    assert(kept_keep(held) == held)
                    mark()
                    purge({'slot1'})
                    local fresh = make('slot1', 'Effect B')
                    now = 3
                    if fault == 'already_rejected' then assert(not kept_valid(held)) end
                    if fault == 'nil' then function held:GetFullName() return nil end end
                    if fault == 'error' then function held:GetFullName() error('missing') end end
                    local rejected = kept_keep(held) == nil
                    held.GetFullName = nil
                    return rejected, kept_valid(held), kept_keep(held) == nil, kept_valid(kept_keep(fresh))
                ''', fault)
                self.assertEqual(result, (True, False, True, True))

    def test_guard_no_name_is_read_per_kept_object_while_nothing_is_collected(self):
        lua = runtime()
        g = lua.globals()
        lua.execute(r'''
            held = {}
            for i = 1, 50 do held[i] = kept_keep(make('obj' .. i, 'Actor A' .. i)) end
            now = 3; for i = 1, 50 do assert(kept_valid(held[i])) end
            reads = {}
            for frame = 1, 600 do
                now = 3 + frame * 0.016
                for i = 1, 50 do assert(kept_valid(held[i])) end
            end
        ''')
        kept = sum(count for addr, count in g.reads.items() if addr.startswith('obj'))
        self.assertEqual(kept, 0)
        # The marker is read once per clock tick in all (one per frame here), never once per kept object.
        self.assertEqual(lua.execute('return marker_reads()'), 600)

    def test_objects_that_were_never_kept_are_checked_as_before(self):
        lua = runtime()
        self.assertEqual(list(lua.execute(r'''
            local loose = make('loose', 'Actor L')
            local a = kept_valid(loose)
            purge({'loose'}); make('loose', 'Actor M')
            return kept_valid(nil), kept_valid(false), a, kept_valid(loose), reads.loose == nil
        ''')), [False, False, True, True, True])

    def test_without_a_marker_each_use_is_checked_by_name(self):
        lua = runtime()
        self.assertEqual(list(lua.execute(r'''
            makeMarker = false
            local held = kept_keep(make('slot1', 'Pawn A'))
            now = 5; local first = kept_valid(held)
            slots.slot1 = nil; make('slot1', 'Pawn B')
            now = 5.001; return first, kept_valid(held), constructed
        ''')), [True, False, 0])

    def test_keep_returns_nothing_for_a_gone_object_and_the_object_otherwise(self):
        lua = runtime()
        self.assertEqual(list(lua.execute(r'''
            local o = make('slot1', 'Pawn A')
            local gone = wrap('nowhere')
            return kept_keep(o) == o, kept_keep(gone) == nil, kept_keep(nil) == nil
        ''')), [True, True, True])

    def shared_round(self, mode, source=CLIENT):
        lua = LuaRuntime()
        lua.execute(ENGINE + """
            calls = 0
            function FindAllOf(name)
                assert(name == 'TeamState')
                calls = calls + 1
                return {good, candidate, other}
            end
        """ + shared_check(source) + "\nrun_stage = shared_searches")
        return lua.execute("""
            good = make('a', 'TeamState A')
            candidate = make('b', 'TeamState B')
            other = make('c', 'TeamState C')
            local mode = ...
            function candidate:GetFullName()
                if mode == 'throw' then error('read') end
                if mode == 'blank' then return '' end
                if mode == 'spaces' then return ' ' end
                return nil
            end
            local function search(fresh)
                local result
                run_stage(function() result = FindAllOf('TeamState') end, fresh)
                return result
            end
            local first = search(true)
            if mode ~= 'blank' and mode ~= 'spaces' then candidate.GetFullName = nil end
            mark()
            purge({'b'})
            make('b', 'ParticleSystemComponent P')
            now = 0.016
            local later = search(false)
            candidate = make('d', 'TeamState D')
            local fresh = search(true)
            return #first, #later, later[1] == good and later[2] == other,
                   #fresh, fresh[2] == candidate, calls
        """, mode)

    def test_guard_shared_search_keeps_named_neighbors_on_nil(self):
        self.assertEqual(self.shared_round('nil'), (2, 2, True, 3, True, 2))

    def test_guard_shared_search_keeps_named_neighbors_on_error(self):
        self.assertEqual(self.shared_round('throw'), (2, 2, True, 3, True, 2))

    def test_guard_shared_search_rejects_blank_names(self):
        for mode in ('blank', 'spaces'):
            with self.subTest(mode=mode):
                self.assertEqual(self.shared_round(mode), (2, 2, True, 3, True, 2))

    def test_proof_shared_search_guards_require_recorded_names(self):
        undone = CLIENT.replace("if identity and identity.name:find('%S') then", 'if held then')
        self.assertNotEqual(undone, CLIENT)
        for mode in ('nil', 'throw', 'blank', 'spaces'):
            self.assertEqual(self.shared_round(mode, undone), (3, 3, False, 3, True, 2))

    def test_proof_the_guards_fail_without_the_name_check(self):
        start = CLIENT.index('local function valid(o)\n')
        end = CLIENT.index('-- Keep an engine object for a later callback', start)
        undone = CLIENT[:start] + OLD_VALID + CLIENT[end:]
        self.assertTrue(reused_slot(undone))


# Where an engine object is kept for later callbacks, in every runtime copy. Each line must keep it through keep().
KEPT_STORES = {
    'lua/client.lua': [
        'state.texture=keep(texture_from_png(pc))',
        'record.terrain=keep(terrain)',
        'texture=keep(',
        'watchState.pawn,watchState.gun,watchState.mesh=keep(pawn),keep(gun),keep(mesh)',
        'stationHealth[station.id]=keep(radar)',
        'fallback[team]=keep(w)',
        'localStands={world=keep(world),byTeam={},checkAt=nil}',
        'local watchState={controller=keep(pc),world=keep(pc:GetWorld())}',
        'posing[#posing+1]={component=keep(component),owner=keep(actor),',
        'sharedWorld,sharedPaint=keep(world),{}',
        'fadedMap=keep(pc)',
        'mesh=keep(mesh)',
        'pending[flag:GetAddress()]={flag=keep(flag),root=keep(root),',
    ],
    'runtime-fixes/flag_release_handoff.lua': [
        'pending[flag:GetAddress()]={flag=keep(flag),root=keep(root),',
        'mesh=keep(mesh),home=home',
    ],
    'runtime-fixes/turret_anim.lua': ['item.pose=keep(p)', 'item.fireAnims[index]=keep(anim)',
                                      'source=keep(source),owner=keep(owner)'],
    'runtime-fixes/objective_anim.lua': ['items[id]={component=keep(component),'],
    'runtime-fixes/objective_bars.lua': ['actor=keep(actor),components=held', 'panel,overlay=keep(parent),keep(candidate)',
                                         'widgets[key]={widget=keep(widget),slot=keep(slot)}',
                                         'loop.pc,loop.cm,loop.kept=keep(pc),'],
    'lua/weather.lua': ['clouds[#clouds+1]={actor=keep(actor),', 'keep=env.keep or keep'],
    'lua/skin_studio.lua': ['materials[name]=keep(parent)', 'component=keep(part),pawn=keep(pawn),mesh=keep(mesh)',
                            'entry.stock=keep(', 'entry.mid=keep('],
}
# The modules get the same keep/valid pair as client.lua.
PASSED = ['keep=keep,report=report,rotator_quat', 'valid=valid,keep=keep,report=report,load=env.load_asset',
          'valid=valid,keep=keep,report=report,schedule=schedule', 'valid=valid,keep=keep,report=report,scope=scope',
          'controller=pc,valid=valid,keep=keep,scope=scope', 'starterWeaponSkin.view,keep)', 'keep=keep']


def missing_stores(read=lambda path: (ROOT / path).read_text(encoding='utf-8')):
    missing = []
    for path, lines in KEPT_STORES.items():
        text = read(path)
        missing += [f'{path}: {line}' for line in lines if line not in text]
    client = read('lua/client.lua')
    missing += [f'lua/client.lua passes {line}' for line in PASSED if line not in client]
    return missing


class KeptStoreTests(unittest.TestCase):
    def test_guard_every_kept_engine_object_is_kept_through_keep(self):
        self.assertEqual(missing_stores(), [])

    def test_proof_the_store_guard_fails_when_one_store_goes_back(self):
        def read(path):
            text = (ROOT / path).read_text(encoding='utf-8')
            return text.replace('record.terrain=keep(terrain)', 'record.terrain=terrain') if path == 'lua/client.lua' else text
        self.assertEqual(missing_stores(read), ['lua/client.lua: record.terrain=keep(terrain)'])

    def test_guard_every_block_with_a_plain_fallback_sees_client_luas_keep(self):
        # In the game each `local keep=keep or ...` reads client.lua's keep, defined above all of them; the plain
        # fallback only serves tests that cut one block out. Seven blocks carry it.
        defined = CLIENT.index('\nlocal function keep(o)\n')
        uses = [m.start() for m in re.finditer(r'local keep=keep or function\(o\) return o end', CLIENT)]
        self.assertEqual(len(uses), 7)
        self.assertTrue(all(use > defined for use in uses))

    def test_the_mission_boundary_label_and_pawn_team_copies_are_unchanged(self):
        # Both are shared byte for byte with the host; check_source compares them. Nothing here kept their objects.
        self.assertIn('-- BEGIN SHARED mission_boundary_warning.lua', CLIENT)


def hint_runtime():
    start = MENU.index('local function hint_label(match)')
    block = MENU[start:MENU.index('\nend\n', start) + 5]
    lua = LuaRuntime()
    lua.execute(ENGINE + 'local function valid(o) return o ~= nil and o:IsValid() end\n' + block
                + '\nhint = hint_label\n')
    return lua


class HintLabelTests(unittest.TestCase):
    def test_guard_the_vote_hint_label_is_used_only_while_it_has_its_name(self):
        lua = hint_runtime()
        self.assertEqual(list(lua.execute(r'''
            local label = make('slot1', 'TextBlock /Engine/Transient.UI_Game_Overlays_C_0.TextBlock_3')
            local match = {hintLabel=label, hintName=label:GetFullName()}
            local same = hint(match) == label
            slots.slot1 = nil; make('slot1', 'StaticMeshComponent /Engine/Transient.Other_1')
            return same, hint(match) == nil, hint({}) == nil
        ''')), [True, True, True])

    def test_proof_the_hint_guard_fails_without_the_name_check(self):
        start = MENU.index('local function hint_label(match)')
        block = MENU[start:MENU.index('\nend\n', start) + 5]
        undone = block.replace('if ok and name == match.hintName then return label end', 'return label')
        self.assertNotEqual(undone, block)
        lua = LuaRuntime()
        lua.execute(ENGINE + 'local function valid(o) return o ~= nil and o:IsValid() end\n' + undone
                    + '\nhint = hint_label\n')
        self.assertTrue(lua.execute(r'''
            local label = make('slot1', 'TextBlock A')
            local match = {hintLabel=label, hintName='TextBlock A'}
            slots.slot1 = nil; make('slot1', 'Other B')
            return hint(match) == label
        '''))

    def test_every_use_of_the_hint_label_goes_through_the_name_check(self):
        # The label is read in one place, hint_label itself; everything else only sets it with its name or clears it.
        code = [line.strip() for line in MENU.splitlines() if 'match.hintLabel' in line and not line.strip().startswith('--')]
        self.assertEqual(code, ['local label = match.hintLabel', 'match.hintLabel, match.hintName = nil, nil',
                                'match.hintLabel, match.hintName = label, label:GetFullName()'])


# A match runtime with two callbacks: a timer that runs again and a frame call.
TWO_PARTS = r'''
ExecuteInGameThreadWithDelay(1000, function() hits.n = hits.n + 1 end)
ExecuteInGameThreadAfterFrames(1, function() hits.n = hits.n + 1 end)
'''


class CallbackTrailTests(unittest.TestCase):
    ID = 'a' * 32

    def lua(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        (self.folder / f'match-{self.ID}.lua').write_text(TWO_PARTS, encoding='utf-8')
        lua = LuaRuntime()
        lua.execute(FAKES)
        lua.execute('hits = {n=0}\nfunction read() end\nfunction open_menu() end\nfunction valid(o) return o ~= nil end\n')
        lua.execute(bridge(self.folder.as_posix()))
        # Count the writes the trail makes, through the file it opens.
        lua.execute(r'''
            writes = 0
            local real = io.open
            io.open = function(path, mode)
                local f = real(path, mode)
                if not f or not path:find('last%-callback') then return f end
                trailFile = f
                return setmetatable({}, {__index=function(_, key)
                    return function(_, ...)
                        if key == 'write' then writes = writes + 1 end
                        return f[key](f, ...)
                    end
                end})
            end
        ''')
        return lua

    def trail(self):
        data = (self.folder / 'last-callback.txt').read_bytes()
        self.assertEqual(len(data), 128)
        return data.decode('ascii').rstrip()

    def test_guard_the_part_that_started_last_is_on_disk(self):
        lua = self.lua()
        lua.execute(f'join("{self.ID}"); run_timers()')
        self.assertRegex(self.trail(), r'^match client\.lua:2 timer$')
        lua.execute('run_frames(1)')
        self.assertRegex(self.trail(), r'^match client\.lua:3 frame$')
        lua.execute('leave()')
        self.assertEqual(self.trail(), 'home')

    def test_guard_a_part_that_runs_again_writes_nothing(self):
        lua = self.lua()
        lua.execute(f'join("{self.ID}")')
        lua.execute('ExecuteInGameThreadWithDelay = nil')
        lua.execute('local t = timers[1]; for _ = 1, 100 do t() end')
        self.assertEqual(lua.globals().writes, 1)
        self.assertEqual(lua.globals().hits.n, 100)

    def test_a_stopped_world_names_its_reason(self):
        lua = self.lua()
        lua.execute(f'join("{self.ID}"); run_timers(); stop("load_map")')
        self.assertEqual(self.trail(), 'match stopped load_map')


class KeptMatchEventsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.run_folder, self.artifact = self.root / 'lobby', self.root / 'run'
        self.run_folder.mkdir()
        self.artifact.mkdir()

    def test_guard_the_match_events_are_kept_beside_the_run(self):
        (self.run_folder / 'events.txt').write_bytes(b'x' * 10 + b'MATCH_LINE\n')
        self.assertTrue(phoenix_retail_start.keep_match_events(self.artifact, self.run_folder))
        self.assertEqual((self.artifact / phoenix_retail_start.MATCH_EVENTS).read_bytes(), b'x' * 10 + b'MATCH_LINE\n')

    def test_nothing_is_kept_without_a_match_or_its_events(self):
        self.assertFalse(phoenix_retail_start.keep_match_events(self.artifact, None))
        self.assertFalse(phoenix_retail_start.keep_match_events(self.artifact, self.run_folder))
        self.assertFalse((self.artifact / phoenix_retail_start.MATCH_EVENTS).exists())

    def finished(self, status, code):
        (self.run_folder / 'events.txt').write_bytes(b'LAST\n')
        game = self.root / 'game'
        game.mkdir(exist_ok=True)

        def host(run, command, root, env, artifact, menu_workdir=None, retail_session=None):
            retail_session.last_match = self.run_folder
            return {'status': status, 'exit_code': code}

        with mock.patch.object(phoenix_retail_start, 'window_commands', return_value=''):
            result, _ = phoenix_retail_start._start_game(self.root, game, '/Game/Map', self.root / 'profile',
                                                         self.artifact, self.root / 'exchange', host)
        self.assertEqual(result['exit_code'], code)
        return (self.artifact / phoenix_retail_start.MATCH_EVENTS).is_file()

    def test_guard_a_game_that_ends_with_an_error_keeps_them(self):
        self.assertTrue(self.finished('terminal', 3221225477))

    def test_a_clean_exit_keeps_nothing(self):
        self.assertFalse(self.finished('terminal', 0))


if __name__ == '__main__':
    unittest.main()
