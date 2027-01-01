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
    def base_lights(self, mode):
        lua = LuaRuntime()
        start = CLIENT.index('local configure_base_lighting=(function()')
        lighting = CLIENT[start:CLIENT.index('local configure_water=', start)]
        lua.globals().mode = mode
        lua.execute(ENGINE + shared_check() + lighting + r'''
            mapDefinitions={}
            function report() end
            function Obj:GetAddress() return self.addr end
            local world=make(1,'World /Game/Test')
            function Obj:GetWorld() return world end
            gen=make(2,'Generator /Game/Test:PersistentLevel.Gen')
            gen.r_TeamId,gen.online=1,mode~='blink'
            function gen:IsOnline() return self.online end
            local gs=make(3,'State /Game/Test:PersistentLevel.GS')
            gs.r_Generators={{Get=function() return gen end},GetArrayNum=function() return 1 end}
            function gs:GetServerWorldTimeSeconds() return now end
            writes,scans={},0
            function light(addr)
                local actor=make(addr,'PointLight /Game/Test:PersistentLevel.Light_'..addr)
                function actor:ActorHasTag(tag)
                    return tag==(mode=='normal' and 'CwPwr_T1_Normal' or 'CwPwr_T1_Alarm')
                        or mode=='blink' and tag=='CwBlink'
                end
                function actor:SetActorHiddenInGame(v) slots[self.addr].hidden=v end
                actor.LightComponent=make(addr+1,'LightComponent /Game/Test:PersistentLevel.Bulb_'..addr)
                function actor.LightComponent:GetOwner() return actor end
                function actor.LightComponent:SetVisibility(v)
                    writes[self.addr]=(writes[self.addr] or 0)+1
                    slots[self.addr].visible=v
                end
                return actor
            end
            lamp,other=light(4),light(6)
            function FindAllOf() scans=scans+1;return {lamp,other} end
            function tick() configure_base_lighting(gs) end
            tick()
            assert(slots[4].hidden~=nil and slots[5].visible~=nil)
            now=3
            gen.online=false
        ''')
        return lua

    def test_guard_base_lights_skip_reused_slots_between_ticks(self):
        for mode in ('normal', 'alarm', 'blink'):
            with self.subTest(mode=mode):
                self.base_lights(mode).execute(r'''
                    local before=slots[6].hidden
                    mark();purge({4,5})
                    make(4,'Actor /Game/Test:PersistentLevel.Other')
                    make(5,'LightComponent /Game/Test:PersistentLevel.Other.Bulb')
                    now=3.5;tick()
                    assert(slots[6].hidden~=before and slots[7].visible==before)
                    assert(slots[4].hidden==nil and slots[5].visible==nil)
                ''')

    def test_guard_base_lights_recheck_membership_and_owner(self):
        for action in ('slots[4]=nil', "make(4,'OtherActor')", 'slots[5]=nil', "make(5,'OtherComponent')",
                       'lamp.LightComponent=nil', 'lamp.LightComponent=other.LightComponent',
                       'function lamp.LightComponent:GetOwner() return other end',
                       'function lamp:GetWorld() return make(9,"Other world") end'):
            with self.subTest(action=action):
                self.base_lights('normal').execute('mark();purge();' + action + r'''
                    now=19; tick()
                    assert((not slots[4] or not slots[4].hidden) and (not slots[5] or slots[5].visible~=false))
                    assert(slots[6].hidden and slots[7].visible==false)
                ''')

    def test_guard_base_lights_skip_unchanged_ticks_and_recheck_after_hiding(self):
        lua = self.base_lights('normal')
        lua.execute(r'''
            local nameReads=reads[4]+reads[5]
            local calls=0
            function lamp.LightComponent:GetOwner() calls=calls+1; return lamp end
            gen.online=true
            for i=1,30 do now=now+1; tick() end
            assert(reads[4]+reads[5]==nameReads and calls==0 and scans==1)
            function lamp:SetActorHiddenInGame() self.LightComponent=other.LightComponent end
            gen.online=false; tick()
            assert(slots[5].visible and slots[7].visible==false and writes[7]==2)
            assert(calls<=2 and scans==1)
        ''')

    def test_guard_base_light_owner_change_during_update_spares_neighbor(self):
        for mode in ('normal', 'alarm', 'blink'):
            for action in ("error('during travel')",
                           "function lamp:GetWorld() return make(9,'Other world') end; return lamp"):
                with self.subTest(mode=mode, action=action):
                    self.base_lights(mode).execute('function lamp.LightComponent:GetOwner() ' + action + r''' end
                        local before,visible=slots[4].hidden,slots[5].visible
                        now=3.5;tick()
                        assert(slots[4].hidden==before and slots[5].visible==visible)
                        assert(slots[6].hidden~=before and slots[7].visible~=visible)
                    ''')

    def test_light_ownership_warning_is_once_per_light_and_power_changes_can_retry(self):
        self.base_lights('normal').execute(r'''
            local count,owner=0,lamp.LightComponent.GetOwner
            function report(line) if line=='BASE_LIGHTING|unavailable' then count=count+1 end end
            function lamp.LightComponent:GetOwner() error('during travel') end
            now=3.5;tick()
            gen.online=true;now=4;tick()
            assert(count==1 and slots[5].visible and slots[7].visible)
            lamp.LightComponent.GetOwner=owner
            gen.online=false;now=4.5;tick()
            assert(count==1 and not slots[5].visible and not slots[7].visible)
        ''')

    def test_guard_base_light_removed_by_visibility_change_stops_before_component(self):
        self.base_lights('normal').execute(r'''
            function lamp:SetActorHiddenInGame() slots[self.addr]=nil end
            now=3.5;tick()
            assert(slots[5].visible==true and slots[7].visible==false)
        ''')

    def test_guard_a_failed_first_keep_retires_only_that_wrapper(self):
        for fault in ('nil', 'error', 'blank', 'spaces', 'number', 'gone'):
            with self.subTest(fault=fault):
                result = runtime().execute('''
                    local fault = ...
                    local held = make('slot1', 'Actor A')
                    if fault == 'gone' then purge({'slot1'}) end
                    function held:GetFullName()
                        if fault == 'error' then error('missing') end
                        return ({blank='', spaces='  ', number=1})[fault]
                    end
                    local refused = kept_keep(held) == nil
                    held.GetFullName = nil
                    local fresh = make('slot1', 'Actor B')
                    return refused, kept_valid(held), kept_keep(held) == nil, kept_valid(kept_keep(fresh))
                ''', fault)
                self.assertEqual(result, (True, False, True, True))

    def test_guard_loop_rechecks_the_bound_component_before_play_and_rate_changes(self):
        for mode in ('missing', 'reused', 'during_read', 'stop'):
            with self.subTest(mode=mode):
                lua = runtime()
                lua.globals().create_loop = lua.execute((ROOT / 'runtime-fixes/objective_anim.lua').read_text('utf-8'))
                result = lua.execute('''
                    local mode = ...
                    local c = make('component', mode ~= 'missing' and 'Component A' or nil)
                    local service = create_loop({valid=kept_valid, keep=kept_keep, report=function() end,
                        load=function() return make('clip', 'AnimSequence X') end})
                    local loop = {asset='X', full_when={'alive'}, otherwise=0, full=1, interp_speed=2, rate=1}
                    local writes = 0
                    local function write() writes = writes + 1 end
                    c.SetAnimationMode, c.SetAnimation, c.SetPlayRate, c.SetPosition, c.Play = write,write,write,write,write
                    c.Stop = write
                    local function replace()
                        mark(); purge({'component'}); make('component', 'Effect B')
                        now = 3
                    end
                    local bound = service.bind('a', c, loop, function()
                        if mode == 'during_read' then replace() end
                        if mode == 'stop' then service.stop() end
                        return false
                    end)
                    service.tick(.1)
                    local before = writes
                    if mode ~= 'during_read' then replace() end
                    service.tick(.1)
                    return bound, before, writes, service.scale('a') == nil
                ''', mode)
                expected = {'missing': (False, 0, 0, True), 'reused': (True, 6, 6, True),
                            'during_read': (True, 5, 5, True), 'stop': (True, 5, 5, True)}
                self.assertEqual(result, expected[mode])

    def interrupted_bind(self, stage, action):
        lua = runtime()
        lua.globals().create_loop = lua.execute((ROOT / 'runtime-fixes/objective_anim.lua').read_text('utf-8'))
        return lua.execute('''
            local stage,action=...
            local c=make('component','Component A')
            local service,entered,after,stale=nil,false,false,0
            local loop={asset='X',full_when={'alive'},otherwise=0,full=1,interp_speed=2,rate=1}
            local function start(alive) return service.bind('a',c,loop,function() return alive end) end
            local function interrupt(at)
                if entered or stage~=at then return end
                entered=true
                if action=='stop' then service.stop()
                elseif action=='reuse' then
                    mark(); purge({'component'}); make('component','Effect B'); now=3
                else
                    assert(start(true))  -- The newer loop uses the same id and the same component.
                end
                after=true
                if action=='rebind_error' then error('old setter failed') end
            end
            for _,method in ipairs({'SetAnimationMode','SetAnimation','SetPlayRate','SetPosition','Play',
                                     'Stop','SetSkinnedAssetAndUpdate'}) do
                c[method]=function()
                    if after then stale=stale+1 end
                    interrupt(method)
                end
            end
            function c:GetSkeletalMeshAsset() interrupt('mesh'); return {} end
            service=create_loop({valid=kept_valid,report=function()end,
                keep=function(o) local held=kept_keep(o); interrupt('keep'); return held end,
                load=function()
                    if not entered and (stage=='Stop' or stage=='mesh') then return nil end
                    interrupt('load')
                    return make('clip','AnimSequence X')
                end})
            local bound=start(false)
            if stage=='normal' then assert(bound and start(true)); after=true end
            service.tick(.1)
            return bound,after,stale,service.scale('a'),c.bForceRefpose
        ''', stage, action)

    def test_guard_stop_or_component_reuse_interrupts_loop_setup(self):
        for stage in ('load', 'SetAnimationMode', 'SetAnimation', 'SetPlayRate', 'SetPosition', 'Play'):
            for action in ('stop', 'reuse'):
                with self.subTest(stage=stage, action=action):
                    self.assertEqual(self.interrupted_bind(stage, action)[:4], (False, True, 0, None))

    def test_guard_rebinding_the_same_mesh_retires_old_setup_and_cleanup(self):
        self.assertEqual(self.interrupted_bind('normal', 'rebind'), (True, True, 0, 1, False))
        for stage in ('keep', 'load', 'SetAnimation', 'Play', 'Stop', 'mesh'):
            with self.subTest(stage=stage):
                self.assertEqual(self.interrupted_bind(stage, 'rebind'), (False, True, 0, 1, False))
        self.assertEqual(self.interrupted_bind('SetAnimation', 'rebind_error'), (False, True, 0, 1, False))

    def test_guard_sensor_reads_power_only_from_its_current_component(self):
        lua = runtime()
        start = CLIENT.index(' local function objective_holds(actor)')
        lua.execute('local valid, keep = kept_valid, kept_keep\n' +
                    CLIENT[start:CLIENT.index(' -- Every pack placement', start)] + '\nwatch = objective_holds')
        self.assertEqual(lua.execute('''
            local sensor = kept_keep(make('sensor', 'Radar A'))
            local old = make('power', 'PoweredComponent A')
            sensor.PoweredComp = old
            local holds = watch(sensor)
            local first = holds('powered')
            mark(); purge({'power'}); make('power', 'Effect B')
            now = 3
            sensor.PoweredComp = make('other', 'PoweredComponent C')
            sensor.PoweredComp.r_bGeneratorPowered = false
            local off = holds('powered')
            sensor.PoweredComp.r_bGeneratorPowered = true
            return first, off, holds('powered')
        '''), (True, False, True))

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
        undone = CLIENT.replace('local held=keep(o)', 'local held=o')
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
        'local held=group and keep(actor)',
        'local light=hasLight and keep(component)',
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
        'local id=flag:GetAddress()\n  pending[id],placing[id]=nil,nil',
        'pending[id]={flag=keep(flag),root=keep(root),',
    ],
    'runtime-fixes/flag_release_handoff.lua': [
        'local id=flag:GetAddress()\n  pending[id],placing[id]=nil,nil',
        'pending[id]={flag=keep(flag),root=keep(root),',
        'mesh=keep(mesh),home=home',
    ],
    'runtime-fixes/turret_anim.lua': ['item.pose=keep(p)', 'item.fireAnims[index]=keep(anim)',
                                      'source=keep(source),owner=keep(owner)'],
    'runtime-fixes/objective_anim.lua': ['local item={component=keep(component),', 'items[id]=item'],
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

    def test_guard_both_release_copies_pin_the_flag_and_its_root(self):
        store = 'pending[id]={flag=keep(flag),root=keep(root),'
        for path in ('lua/client.lua', 'runtime-fixes/flag_release_handoff.lua'):
            for obj in ('flag', 'root'):
                with self.subTest(path=path, obj=obj):
                    original = (ROOT / path).read_text(encoding='utf-8')
                    self.assertEqual(original.count(store), 1)
                    changed = original.replace(store, store.replace(f'keep({obj})', obj))
                    def read(name):
                        return changed if name == path else (ROOT / name).read_text(encoding='utf-8')
                    self.assertEqual(missing_stores(read), [f'{path}: {store}'])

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
    start = MENU.index('local function hint_label(')
    block = MENU[start:MENU.index('\nend\n', start) + 5]
    lua = LuaRuntime()
    lua.execute(ENGINE + 'local function valid(o) return o ~= nil and o:IsValid() end\n' + block
                + '\nhint = hint_label\n')
    return lua


class HintLabelTests(unittest.TestCase):
    def test_guard_vote_rechecks_the_match_player_and_label_after_text_conversion(self):
        self.check_vote_writes(('none', 'leave', 'restart', 'gone', 'pawn', 'world', 'owner', 'label', 'detached'))

    def test_guard_vote_rechecks_the_label_after_parent_and_player_reads(self):
        self.check_vote_writes(('none', 'parent_read', 'owner_read', 'return_during_name'))

    def check_vote_writes(self, changes):
        start = MENU.index('local function hint_label(')
        source = MENU[start:MENU.index('local function restart_match_world', start)]
        for change in changes:
            with self.subTest(change=change):
                result = LuaRuntime().execute(r'''
                    local change = ...
                    local converted, ownerRead = false, false
                    local pc, overlay, child, canvas, world, label = {}, {}, {}, {}, {}, {}
                    local match = {id='abc', hintLabel=label, hintName='TextBlock A'}
                    local retailMatch, owner, parent, name, count = match, pc, canvas, match.hintName, 0
                    local function valid(o) return o ~= nil end
                    local function menu_step() end  -- the callback record; not part of this test
                    local function read() return 'abc|open|' .. (os.time()+10) .. '\n' end
                    function StaticFindObject() return canvas end
                    function FindAllOf() return {overlay} end
                    pc.Pawn, pc.world = {}, world
                    function pc:GetAddress() return self end
                    function pc:GetWorld() return self.world end
                    pc.Pawn.GetAddress, canvas.GetAddress, world.GetAddress = pc.GetAddress, pc.GetAddress, pc.GetAddress
                    overlay.Players = child
                    function overlay:GetFullName() return '/Engine/Transient.Overlay' end
                    function overlay:GetWorld() return world end
                    function overlay:GetOwningPlayer()
                        if converted then
                            ownerRead = true
                            if change == 'owner_read' then name = 'Other B' end
                        end
                        return owner
                    end
                    function child:GetParent() return canvas end
                    function canvas:IsA(other) return other == self end
                    function label:GetParent()
                        assert(name == 'TextBlock A', 'read parent on a replacement label')
                        if converted and change == 'parent_read' then name = 'Other B' end
                        return parent
                    end
                    function label:GetFullName()
                        if ownerRead and change == 'return_during_name' then match.returning = true end
                        return name
                    end
                    function label:SetText() count=count+1 end
                    function FText(text)
                        converted = true
                        if change == 'leave' then match.returning=true end
                        if change == 'restart' then retailMatch={} end
                        if change == 'gone' then match.worldGone='load_map' end
                        if change == 'pawn' then pc.Pawn={GetAddress=pc.GetAddress} end
                        if change == 'world' then pc.world={GetAddress=pc.GetAddress} end
                        if change == 'owner' then owner={GetAddress=pc.GetAddress} end
                        if change == 'label' then name='Other B' end
                        if change == 'detached' then parent=nil end
                        return text
                    end
                ''' + source + '\nmode_hint(pc, match); return count', change)
                self.assertEqual(result, int(change == 'none'))

    def test_guard_a_new_hint_is_checked_before_its_first_use(self):
        for name in (None, ' ', 3, 'TextBlock A'):
            with self.subTest(name=name):
                result = hint_runtime().execute('''
                    local label = make('hint', ...)
                    local match = {}
                    local first = hint(match, label)
                    return first == label, hint(match) == label
                ''', name)
                self.assertEqual(result, (name == 'TextBlock A',) * 2)

    def test_guard_a_hint_needs_a_real_name_and_cannot_revive_after_loss(self):
        for fault in ('nil', 'blank', 'number', 'gone', 'error', 'changed'):
            with self.subTest(fault=fault):
                result = hint_runtime().execute('''
                    local fault = ...
                    local label = make('hint', 'TextBlock A')
                    local match = {hintLabel=label, hintName='TextBlock A'}
                    if fault == 'gone' then purge({'hint'})
                    elseif fault == 'changed' then make('hint', 'Other B')
                    elseif fault == 'error' then function label:GetFullName() error('missing') end
                    else
                        match.hintName = ({blank=' ', number=42})[fault]
                        slots.hint.name = match.hintName
                    end
                    local rejected = hint(match) == nil
                    label.GetFullName = nil
                    make('hint', 'TextBlock A')
                    return rejected, hint(match) == nil, match.hintLabel == nil
                ''', fault)
                self.assertEqual(result, (True, True, True))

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
        start = MENU.index('local function hint_label(')
        block = MENU[start:MENU.index('\nend\n', start) + 5]
        undone = block.replace(' and (fresh or name == match.hintName)', '')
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
        self.assertEqual(code, ['local label = fresh or match.hintLabel',
                                'if fresh then match.hintLabel, match.hintName = label, name end',
                                'match.hintLabel, match.hintName = nil, nil',
                                'match.hintLabel, match.hintName = nil, nil'])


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
        self.addCleanup(lua.execute, 'if trailFile then trailFile:close() end')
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

    def test_guard_teardown_records_the_phase_before_each_operation(self):
        for path in ('leave', 'gone', 'cancel', 'restart'):
            with self.subTest(path=path):
                lua = self.lua()
                (self.folder / f'match-{self.ID}.lua').write_text(TWO_PARTS + '''
                    function PhoenixStopPlayerRoll() capture('roll') end
                    function PhoenixStopVehicleExit() capture('input') end
                    RegisterHook('example', function() end)
                ''', encoding='utf-8')
                records = []
                lua.globals().capture = lambda phase: records.append((phase, self.trail()))
                lua.execute(r'''
                    local id = ...
                    function UnregisterHook() capture('hooks') end
                    function read() return id .. '\n' end
                    function open_menu() capture('menu') end
                    join(id); run_timers()
                ''', self.ID)
                if path in ('gone', 'restart'):
                    lua.execute('stop("load_map")')
                if path == 'cancel':
                    lua.execute('poll(false)')
                    self.assertEqual(records, [('roll', 'match cleanup roll'), ('input', 'match cleanup input'),
                                               ('menu', 'match return menu')])
                    records.clear()
                if path == 'restart':
                    lua.execute('poll(false)')
                    self.assertEqual(self.trail(), 'match restart')
                else:
                    lua.execute('leave()')
                    self.assertEqual(self.trail(), 'home')
                phases = ['input', 'hooks'] if path in ('gone', 'restart') else ['roll', 'input', 'hooks']
                self.assertEqual(records, [(phase, 'match cleanup ' + phase) for phase in phases])

    def test_guard_a_failed_trail_write_cannot_block_teardown(self):
        lua = self.lua()
        (self.folder / f'match-{self.ID}.lua').write_text('''
            function PhoenixStopPlayerRoll() hits.roll = true end
            function PhoenixStopVehicleExit() hits.input = true end
            RegisterHook('example', function() end)
        ''', encoding='utf-8')
        self.assertEqual(lua.execute('''
            join(...)
            io.open = function() error('unavailable') end
            local clean = pcall(leave)
            return clean, hits.roll, hits.input, unregistered
        ''', self.ID), (True, True, True, 1))


# A vehicle-like timer whose trace call fires the match's own trace hook three times inside it, a frame chain, and a
# timer that fails inside its nested hook (#1130).
TRACE = '/Script/Engine.KismetSystemLibrary:LineTraceMultiForObjects'
NESTED = r"""
RegisterHook(PATH, function() end, function() if fail_hook then error('hook failed') end; hits.n = hits.n + 1 end)
ExecuteInGameThreadWithDelay(1, function() for _ = 1, 3 do nativeHooks[PATH].post() end end)
ExecuteInGameThreadAfterFrames(1, function() hits.n = hits.n + 1 end)
"""


class OutermostPartTrailTests(unittest.TestCase):
    """#1130: the record names the outermost recorded part that is running, with no write for a nested one."""
    ID = 'c' * 32

    def lua(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        (self.folder / f'match-{self.ID}.lua').write_text(f'local PATH = {TRACE!r}' + NESTED, encoding='utf-8')
        lua = LuaRuntime()
        lua.execute(FAKES)
        lua.execute('hits = {n=0}\nfunction read() end\nfunction open_menu() end\nfunction valid(o) return o ~= nil end\n'
                    'STARTER_PANELS = true\nfunction publish_panel_page() end\nfunction FindAllOf() return {} end\n')
        # The menu timer runs the match check inside its own part, as schedule() does.
        lua.execute(bridge(self.folder.as_posix()) + r"""
function menu_poll(pc)
    menuPart = true
    local ok, why = pcall(run_part, TRAIL_MENU, check_retail_match, pc, false, "k")
    menuPart = false
    assert(ok, why)
end
""")
        lua.execute(r"""
            writes = 0
            local real = io.open
            io.open = function(path, mode)
                local f = real(path, mode)
                if not f or not path:find('last%-callback') then return f end
                return setmetatable({}, {__index=function(_, key)
                    return function(_, ...)
                        if key == 'write' then writes = writes + 1 end
                        return f[key](f, ...)
                    end
                end})
            end
        """)
        lua.execute(f'join("{self.ID}")')
        return lua

    def trail(self):
        return (self.folder / 'last-callback.txt').read_bytes().decode('ascii').rstrip()

    def test_guard_a_nested_hook_keeps_the_outer_part(self):
        lua = self.lua()
        lua.execute('run_timers()')
        self.assertEqual(lua.globals().hits.n, 3)
        self.assertEqual(self.trail(), 'match client.lua:3 timer')

    def test_guard_driving_writes_no_more_than_one_record_per_part_change(self):
        # Before #1130 every tick wrote twice: the timer, then its first trace hook. Now the hook writes nothing.
        lua = self.lua()
        lua.execute('local t = timers[1]; for _ = 1, 100 do t() end')
        self.assertEqual(lua.globals().hits.n, 300)
        self.assertEqual(lua.globals().writes, 1)
        lua.execute('run_frames(1); local t = timers[1]; for _ = 1, 100 do t() end')
        self.assertEqual(lua.globals().writes, 3)
        self.assertEqual(self.trail(), 'match client.lua:3 timer')

    def test_guard_a_part_that_fails_leaves_a_correct_state(self):
        lua = self.lua()
        ok, why = lua.execute('fail_hook = true; return pcall(timers[1])')
        self.assertFalse(ok)
        self.assertIn('hook failed', why)
        self.assertEqual(self.trail(), 'match client.lua:3 timer')
        # The failed part ended its turn: the next outermost part writes, and a hook on its own writes too.
        lua.execute('fail_hook = false; run_frames(1)')
        self.assertEqual(self.trail(), 'match client.lua:4 frame')
        lua.execute('nativeHooks[PATH_HOOK].post()'.replace('PATH_HOOK', repr(TRACE)))
        self.assertEqual(self.trail(), 'match client.lua:2 hook')

    def test_guard_the_pause_check_writes_only_while_the_cursor_shows(self):
        lua = self.lua()
        lua.execute('run_frames(1); menu_poll({bShowMouseCursor=false})')
        self.assertEqual(self.trail(), 'menu tick')
        self.assertEqual(lua.globals().writes, 2)
        lua.execute('run_frames(1); menu_poll({bShowMouseCursor=false})')
        self.assertEqual(lua.globals().writes, 2)
        lua.execute('menu_poll({bShowMouseCursor=true})')
        self.assertEqual(self.trail(), 'menu pause_roster')
        # A match hook that fires during the pause check does not hide it (it would name client.lua:2 hook).
        lua.execute('FindAllOf = function() nativeHooks[' + repr(TRACE) + '].post(); return {} end')
        lua.execute('run_timers()')
        self.assertEqual(self.trail(), 'match client.lua:3 timer')
        lua.execute('menu_poll({bShowMouseCursor=true})')
        self.assertEqual(self.trail(), 'menu pause_roster')
        self.assertEqual(lua.globals().hits.n, 5)

    def test_guard_the_menu_timer_has_its_own_record(self):
        source = MENU[MENU.index('local function schedule()'):]
        source = source[:source.index('\nend\n')]
        self.assertIn('pcall(run_part, TRAIL_MENU, tick)', source)
        self.assertIn('local TRAIL_MENU = trail_record("menu tick")', MENU)

    def test_the_hint_step_writes_nothing_without_a_hint_or_label(self):
        lua = self.lua()
        lua.execute('run_frames(1)')
        for second in range(3):
            lua.execute(f'os.time = function() return {100 + second} end; poll(false, {{bShowMouseCursor=false}}, "k")')
        self.assertEqual(lua.globals().writes, 1)
        self.assertEqual(self.trail(), 'match client.lua:4 frame')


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
