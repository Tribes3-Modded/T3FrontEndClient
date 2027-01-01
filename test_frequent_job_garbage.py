"""The client's frequent jobs make little Lua garbage, and Lua frees it in small steps (#1059).

A timing run on Torment found one Lua collection about 3.5 times a second, each freeing about 7 MB in a single frame
that then took 3 to 6 ms. These guards count the bytes each frequent job allocates per call with the fakes the other
tests use, and check the collector mode the client sets. The fakes allocate too, so a limit is the job's count with
the fix plus a margin, well under its count without the fix.
"""
from pathlib import Path
import unittest

from lupa.lua54 import LuaRuntime

import test_flag_marker_projection as markers
import test_radar_projection as radar

ROOT = Path(__file__).resolve().parent
CLIENT = ROOT / 'lua/client.lua'
CALLS = 200


def client_source():
    return CLIENT.read_text(encoding='utf-8')


def between(source, start, end):
    first = source.index(start)
    return source[first:source.index(end, first)]


class ScopeTest(unittest.TestCase):
    """client-scope-once: the 500-character command line is read and checked once, not on every call."""

    def scope(self, thread=True, command='"exact" -args'):
        lua = LuaRuntime(unpack_returned_tuples=True)
        f = lua.execute(r'''
local f={reads=0,thread=true}
local sys={}
function sys:IsValid() return true end
function sys:GetFullName() return 'KismetSystemLibrary /Script/Engine.Default__KismetSystemLibrary' end
function sys:GetCommandLine() f.reads=f.reads+1;return f.command end
function IsInGameThread() return f.thread end
function StaticFindObject(path) assert(path=='/Script/Engine.Default__KismetSystemLibrary');return sys end
return f
''')
        f.command = command
        code = between(client_source(), '-- FIX(client-scope-once)', '-- FIX(test-logging-channel)')
        f.scope = lua.execute('local EXPECTED=\'"exact" -args\'\n'
                              'local function valid(o) return o~=nil and o:IsValid() end\n'
                              'local function loaded(path,identity)\n'
                              '    local o=StaticFindObject(path);assert(valid(o) and o:GetFullName()==identity);return o\n'
                              'end\n' + code + '\nreturn scope')
        return lua, f

    def test_guard_the_command_line_is_read_once(self):
        lua, f = self.scope()
        for _ in range(CALLS):
            f.scope()
        self.assertEqual(f.reads, 1)
        measure = lua.eval('''function(scope,n)
collectgarbage('collect');collectgarbage('stop')
local before=collectgarbage('count')
for _=1,n do scope() end
local bytes=(collectgarbage('count')-before)*1024/n
collectgarbage('restart')
return bytes
end''')
        self.assertLess(measure(f.scope, CALLS), 8, 'scope() allocates per call')

    def test_every_call_still_requires_the_game_thread(self):
        _, f = self.scope()
        f.scope()
        f.thread = False
        with self.assertRaisesRegex(Exception, 'game_thread_required'):
            f.scope()

    def test_another_command_line_is_still_refused(self):
        _, f = self.scope(command='"other" -args')
        with self.assertRaisesRegex(Exception, 'exact_owned_command_required'):
            f.scope()
        with self.assertRaisesRegex(Exception, 'exact_owned_command_required'):
            f.scope()


class CollectorTest(unittest.TestCase):
    """client-lua-generational-gc: Lua frees garbage in small steps, and the heap stays bounded."""

    SIMULATION = r'''
local setting=...
local live={}
for i=1,30000 do live[i]={i,tostring(i),{x=i}} end   -- a live heap of about 7 MB, as in the run
collectgarbage('collect')
setting()
local base=collectgarbage('count')
local last,biggest,peak=base,0,base
for frame=1,3000 do
    for j=1,500 do local t={j,j+1,x=j};local s='name'..j..frame end   -- about 80 KB of garbage a frame
    local kb=collectgarbage('count')
    biggest=math.max(biggest,last-kb);peak=math.max(peak,kb);last=kb
end
return base,biggest,peak
'''

    def collector(self):
        code = between(client_source(), '-- FIX(client-lua-generational-gc)', 'local function loaded(path,identity)')
        return 'local reports={}\nlocal function report(line) reports[#reports+1]=line end\n' + code

    def test_guard_the_client_sets_generational_mode(self):
        lua = LuaRuntime(unpack_returned_tuples=True)
        lua.execute(self.collector() + '\n_G.reported=reports[1]')
        self.assertEqual(lua.eval("collectgarbage('incremental')"), 'generational')
        self.assertEqual(lua.globals().reported, 'LUA_GC|mode=generational|minor=10|major=100|previous=incremental')

    def test_guard_no_frame_frees_the_whole_heap_and_the_heap_stays_bounded(self):
        lua = LuaRuntime(unpack_returned_tuples=True)
        setting = lua.execute('return function()\n' + self.collector() + '\nend')
        base, biggest, peak = lua.execute(self.SIMULATION, setting)
        self.assertLess(biggest, base * 0.25, f'one frame freed {biggest:.0f} KB of a {base:.0f} KB heap')
        self.assertLess(peak, base * 2.5, 'the heap kept growing')

    def test_the_default_mode_frees_about_the_whole_heap_in_one_frame(self):
        # What the run measured, and why the guard above exists.
        lua = LuaRuntime(unpack_returned_tuples=True)
        base, biggest, _ = lua.execute(self.SIMULATION, lua.eval("function() collectgarbage('incremental') end"))
        self.assertGreater(biggest, base * 0.6)


class FlagMarkerHookGarbageTest(unittest.TestCase):
    """flag-marker-hook-garbage: bytes per native placement, two to three a frame in a match."""

    def per_call(self):
        source = client_source()
        adapter = between(source, 'local function flag_hud_holder(flag,info,previousAttachment)', '\nlocal ')
        adapter += '\n' + between(source, 'local function flag_marker_placement(env)', 'local shockLanceVisualFailed')
        case = r'''
local errors={}
f.reports={}
local observe=flag_marker_policy({enabled=true,placement='hook',scope=function() end,valid=valid,signature=function() end,
    flag_holder=flag_hud_holder,register=function(path,pre,post) f.hooks[path]=post end,
    report=function(line) f.reports[#f.reports+1]=line end})
f.now=1;observe(pc,ps,gs)
f.view,f.dpi={W=2560,H=1440},1.0
local flag,target=home({X=4200,Y=300,Z=-150})
local function measure(widget)
    local context,location={get=function() return widget end},{get=function() return target end}
    local placement=f.hooks[root..'UpdatePosition_Vector']
    for _=1,3 do native_write(widget,target);placement(context,{},location) end
    local names=f.classNames or 0
    collectgarbage('collect');collectgarbage('stop')
    local before=collectgarbage('count')
    for _=1,@@CALLS@@ do placement(context,{},location) end
    local bytes=(collectgarbage('count')-before)*1024/@@CALLS@@
    collectgarbage('restart')
    return bytes,(f.classNames or 0)-names
end
local standBytes,standNames=measure(placed_widget('UI_Game_Overlay_FlagBase',flag))
local flagBytes,flagNames=measure(placed_widget('UI_Game_Overlay_FlagObjective',flag))
assert(#f.reports>0 and #errors==0)
return standBytes,flagBytes,standNames+flagNames
'''.replace('@@CALLS@@', str(CALLS))
        return LuaRuntime(unpack_returned_tuples=True).execute(markers.FIXTURE + adapter + markers.PLACEMENT + case)

    def test_guard_placement_allocates_little_and_reads_no_class_name(self):
        stand, flag, names = self.per_call()
        # With the fix about 2,130 and 440 bytes; without it about 4,570 and 1,510, and a class name on every call.
        self.assertLess(stand, 3000, 'home stand placement')
        self.assertLess(flag, 800, 'moving flag placement')
        self.assertEqual(names, 0, 'the class name is read on every placement')


class FlagStandLiftGarbageTest(unittest.TestCase):
    """flag-stand-lift-on-state (#1072): bytes of the once-a-second pass, of the frame step that reads the edge of a
    lifted stand icon, and of one stand flag event. The placement hook it replaces ran two to three times a frame and
    allocated about 2,130 bytes a call (FlagMarkerHookGarbageTest)."""

    CASE = r'''
local errors={}
f.reports={}
local queue={}
local observe=flag_marker_policy({enabled=true,placement=@@MODE@@,scope=function() end,valid=valid,
    signature=function() end,flag_holder=flag_hud_holder,register=function(path,pre,post) f.hooks[path]=post end,
    after_frames=function(n,fn) queue[#queue+1]=fn end,clock=function() return 0 end,
    report=function(line)
        f.reports[#f.reports+1]=line
        if line:find('OPTIONAL_FLAG_MARKER_ERROR',1,true) then errors[#errors+1]=line end
    end})
f.overlay()
f.now=1;observe(pc,ps,gs)
f.view,f.dpi={W=2560,H=1440},1.0
local overlay=f.overlays[1]
local stands,flags={},{}
for team,at in ipairs({{X=2000,Y=300,Z=-150},{X=30000,Y=-900,Z=100}}) do
    local flag=world_flag(at)
    local widget=placed_widget('UI_Game_Overlay_FlagBase',flag)
    local stand={at=at,K2_GetActorLocation=function(self) return {X=self.at.X,Y=self.at.Y,Z=self.at.Z} end,
        GetAddress=function(self) return self end}
    rawset(widget,'CachedTopFlagStandActor',stand)
    overlay.FlagStands.items[#overlay.FlagStands.items+1]=widget
    overlay.Flags.items[#overlay.Flags.items+1]=placed_widget('UI_Game_Overlay_FlagObjective',flag)
    stands[team],flags[team]=stand,flag
end
for second=2,4 do f.now=second;observe(pc,ps,gs) end
local function bytes(n,call)
    collectgarbage('collect');collectgarbage('stop')
    local before=collectgarbage('count')
    for _=1,n do call() end
    local b=(collectgarbage('count')-before)*1024/n
    collectgarbage('restart')
    return b
end
local pass=bytes(@@CALLS@@,function() observe(pc,ps,gs) end)
local queued=#queue
-- One game frame: the queued step runs and queues itself again while a stand icon is lifted.
local function frame()
    local fn=queue[1]
    if not fn then return end
    queue[1]=queue[#queue];queue[#queue]=nil
    fn()
end
local frameBytes=queued>0 and bytes(@@CALLS@@,frame) or -1
local event=flagStandEvents[flags[1]:GetAddress()]
local eventBytes=event and bytes(@@CALLS@@,function() event(flags[1]:GetAddress()) end) or -1
assert(#errors==0,errors[1])
return pass,frameBytes,eventBytes,f.hooks[root..'UpdatePosition_Vector']~=nil
'''

    def run_case(self, mode):
        source = client_source()
        adapter = between(source, 'local function flag_hud_holder(flag,info,previousAttachment)', '\nlocal ')
        adapter += '\n' + between(source, 'local function flag_marker_placement(env)', 'local shockLanceVisualFailed')
        case = self.CASE.replace('@@CALLS@@', str(CALLS)).replace('@@MODE@@', mode)
        return LuaRuntime(unpack_returned_tuples=True).execute(markers.FIXTURE + adapter + markers.PLACEMENT + case)

    def test_guard_the_frame_step_and_the_flag_event_allocate_little(self):
        pass_bytes, frame_bytes, event_bytes, placement_hook = self.run_case('nil')
        self.assertFalse(placement_hook, 'a hook runs on every native placement')
        # The whole marker tick once a second, lift pass included: about 2,870 bytes with the fixture's fakes, against
        # about 2,650 for the same tick with the placement hook instead, which also ran about 2,130 bytes per stand
        # placement, two to three times a frame.
        self.assertLess(pass_bytes, 4000, 'the once-a-second marker tick')
        # Each frame while a stand icon is lifted: one edge read per lifted icon, nothing written.
        self.assertGreaterEqual(frame_bytes, 0, 'no frame step while the stand icons are lifted')
        self.assertLess(frame_bytes, 100, 'the frame step')
        # A stand flag's replication: its state read and the stand set, the window's row kept.
        self.assertGreaterEqual(event_bytes, 0, 'the stand flag has no event handler')
        self.assertLess(event_bytes, 500, 'one stand flag event')

    def test_the_hook_mode_tick_for_comparison(self):
        pass_bytes, frame_bytes, event_bytes, placement_hook = self.run_case("'hook'")
        self.assertTrue(placement_hook)
        self.assertLess(pass_bytes, 4000)
        self.assertEqual((frame_bytes, event_bytes), (-1, -1), 'the placement hook mode also runs the frame step')


class MinimapFollowGarbageTest(unittest.TestCase):
    """minimap-follow-garbage: bytes per step of the HUD minimap follow, with pinned sensor icons. Since #1072 a step
    runs 15 times a second (minimap-follow-on-change), where it ran every frame."""

    def per_frame(self):
        test = radar.RadarProjectionTest('test_sensor_icons_stay_on_their_sensors_while_the_hud_minimap_follows')
        f = test.fixture(*radar.MAPS[-1], minimap="{center={1500,-4000},extent={90000,60000}}")
        test.lua.eval(test.STATIC_LAYER_TREE)(f, False, False)
        f.add_teams()
        f.add_radars()
        f.set_pawn(10000, 2000)
        self.assertTrue(f.tick())
        for step in range(1, 4):
            f.set_pawn(10000 + 3000 * step, 2000)
            f.next_frame()
        modes = [r for r in f.reports.values() if str(r).startswith('MINIMAP_STATIC_LAYER|')]
        self.assertEqual(modes, [f'MINIMAP_STATIC_LAYER|layer=RadarSensors|mode=pin|map={radar.MAPS[-1][0]}'])
        count = test.lua.eval('function() return collectgarbage("count") end')
        gc = test.lua.eval('function(x) return collectgarbage(x) end')

        def run(move):
            total = 0.0
            gc('collect')
            gc('stop')
            for i in range(CALLS):
                if move:
                    f.set_pawn(20000 + 30 * (i % 50), 2000)
                before = count()
                self.assertEqual(f.next_frame(), 1)
                total += count() - before
            gc('restart')
            return total * 1024 / CALLS
        return run(False), run(True)

    def fixed_view(self):
        """The HUD minimap fixed on the playfield, with the map picture: bytes per step between service ticks."""
        import tempfile
        from unittest.mock import patch
        import player_profile
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch('player_profile.user_profile_root', return_value=Path(folder)))
        test = radar.RadarProjectionTest('test_sensor_icons_stay_on_their_sensors_while_the_hud_minimap_follows')
        test.preference = player_profile.minimap_center_path()
        player_profile.save_minimap_center('playfield')
        f = test.fixture(*radar.MAPS[-1], minimap=(
            "{center={1500,-4000},extent={60000,100000},image_file='valid.png',"
            "image_bounds={{-28500,-54000},{31500,46000}}}"))
        f.set_pawn(10000, 2000)
        self.assertTrue(f.tick())
        f.next_frame()
        self.assertTrue(f.tick())
        count = test.lua.eval('function() return collectgarbage("count") end')
        gc = test.lua.eval('function(x) return collectgarbage(x) end')
        total, steps = 0.0, 0
        gc('collect')
        gc('stop')
        for i in range(CALLS):
            f.set_pawn(20000 + 30 * (i % 50), 2000)
            before = count()
            steps += f.next_frame()
            total += count() - before
        gc('restart')
        return total * 1024 / CALLS, steps

    def test_guard_a_fixed_view_step_only_checks_its_picture(self):
        # minimap-fixed-picture-check (#1072): a fixed view's step reads what the map shows and writes nothing.
        # About 90 bytes a step here, 56 of them the fixture's own queue table; before, about 390 every frame.
        per_step, steps = self.fixed_view()
        self.assertEqual(steps, CALLS)
        self.assertLess(per_step, 200)

    def test_guard_the_follow_allocates_little_per_frame(self):
        still, moving = self.per_frame()
        # About 250 bytes standing still and 1,820 moving a step. #1059's per-frame follow: about 490 and 1,800 a frame,
        # and without #1059 about 2,410 and 3,040.
        self.assertLess(still, 600, 'standing still')
        self.assertLess(moving, 2400, 'moving')


WEAPON = r'''
local f={queue={},releases={},events={},pressed=true,selected=16,masterNames=0,reloadChecks=0,cancels=0}
local id=0
local function obj(name)
    id=id+1;local a={name=name,id=id}
    function a:IsValid() return true end
    function a:GetAddress() return self.id end
    function a:GetFullName() return self.name end
    function a:GetWorld() return f.world end
    return a
end
f.world=obj('World');f.pc=obj('PC');f.ps=obj('PS');f.pawn=obj('Pawn');f.asc=obj('ASC')
f.pc.Pawn=f.pawn;f.pawn.Controller=f.pc;f.pawn.PlayerState=f.ps;f.pawn.bInitialized=true;f.pawn.AbilitySystemComponent=f.asc
function f.pc:IsLocalPlayerController() return true end
function f.pc:HasAuthority() return false end
function f.asc:GetOwner() return f.pawn end
local selected={Handle=16}
function f.pawn:GetActiveEquippedAbility() selected.Handle=f.selected;return selected end
local master=obj('BlueprintGeneratedClass /Game/Abilities/Devices/Gun/GA_Gun_Master.GA_Gun_Master_C')
function master:GetFullName() f.masterNames=f.masterNames+1;return self.name end
local reload=obj('BlueprintGeneratedClass /Game/Abilities/Devices/Gun/GA_Gun_Master_Reload.GA_Gun_Master_Reload_C')
function StaticFindObject(path) if path:find('_Reload',1,true) then return reload else return master end end
local function ability(class)
    local a=obj('Ability')
    function a:IsA(c) if c==reload then f.reloadChecks=f.reloadChecks+1 end;return c==class end
    return a
end
local gun=ability(master)
gun.SourceCharacter=f.pawn;gun.bServerRespectsRemoteAbilityCancellation=true
function gun:K2_CancelAbility() f.cancels=f.cancels+1 end
function gun:GetClass() return obj('BlueprintGeneratedClass Gun') end
local reloading=ability(reload)
reloading.OwningCharacter=f.pawn;reloading.GA_Gun=gun;reloading.bServerRespectsRemoteAbilityCancellation=true
function reloading:K2_CancelAbility() f.cancels=f.cancels+1 end
local function instances(list)
    local params={}
    for i,a in ipairs(list) do params[i]={get=function() return a end} end
    return {ForEach=function(_,cb) for i,p in ipairs(params) do cb(i,p) end end}
end
local none=instances({})
local specs={
    {InputID=5,Ability=gun,Handle={Handle=16},ActiveCount=1,NonReplicatedInstances=instances({gun}),ReplicatedInstances=none},
    {InputID=5,Ability=obj('Other gun'),Handle={Handle=17},ActiveCount=0,NonReplicatedInstances=none,ReplicatedInstances=none},
    {InputID=-1,Ability=reloading,Handle={Handle=30},ActiveCount=1,NonReplicatedInstances=instances({reloading}),ReplicatedInstances=none},
}
specs[2].Ability.IsA=function(self,c) return c==master end
for i=4,12 do specs[i]={InputID=i,Ability=ability(nil),Handle={Handle=i},ActiveCount=0} end
local params={}
for i,spec in ipairs(specs) do params[i]={get=function() spec.InputPressed=(spec.InputID==5 and f.pressed);return spec end} end
f.asc.ActivatableAbilities={Items={}}
function f.asc.ActivatableAbilities.Items:ForEach(cb) for i,p in ipairs(params) do cb(i,p) end end
function f.asc:ServerSetInputReleased(handle) f.releases[#f.releases+1]=handle.Handle end
function ExecuteInGameThreadWithDelay(ms,callback) assert(ms==25);f.queue[#f.queue+1]=callback end
f.env={valid=function(o) return o~=nil and o:IsValid() end,scope=function() end,signature=function() end,
    report=function(s) f.events[#f.events+1]=s end}
function f.tick() local callback=table.remove(f.queue,1);assert(callback);callback() end
function f.measure(n)
    collectgarbage('collect');collectgarbage('stop')
    local before=collectgarbage('count')
    for _=1,n do f.tick() end
    local bytes=(collectgarbage('count')-before)*1024/n
    collectgarbage('restart')
    return bytes
end
return f
'''

class WeaponInputGarbageTest(unittest.TestCase):
    """weapon-input-garbage: the 40-a-second pulse, run from the module and from client.lua's copy."""

    def fixture(self, module):
        lua = LuaRuntime(unpack_returned_tuples=True)
        f = lua.execute(WEAPON)
        f.observe = lua.execute(module)(f.env)
        f.observe(f.pc, f.ps)
        return f

    def modules(self):
        source = client_source()
        start = source.index('local weaponInputFactory=(function()\n') + len('local weaponInputFactory=(function()\n')
        return {'module': (ROOT / 'runtime-fixes/weapon_input.lua').read_text(encoding='utf-8'),
                'client.lua': source[start:source.index('end)()', start)]}

    def test_client_embeds_the_module(self):
        # As tools/check_source.py reads it: the module byte for byte, two blank lines, end)().
        modules = self.modules()
        self.assertEqual(modules['client.lua'], modules['module'] + '\n\n')

    def test_guard_a_steady_pulse_reads_no_names_and_checks_no_reloads(self):
        for name, module in self.modules().items():
            with self.subTest(name):
                f = self.fixture(module)
                for _ in range(3):
                    f.tick()
                names, checks = f.masterNames, f.reloadChecks
                bytes_per_pulse = f.measure(CALLS)
                self.assertEqual(f.masterNames - names, 0, 'the gun class is named on every pulse')
                self.assertEqual(f.reloadChecks - checks, 0, 'reload grants are listed on every pulse')
                # With the fix about 1 byte; without it about 780, a gun name and 11 reload checks a pulse.
                self.assertLess(bytes_per_pulse, 100)

    def test_release_and_weapon_swap_still_work(self):
        for name, module in self.modules().items():
            with self.subTest(name):
                f = self.fixture(module)
                f.tick()
                f.pressed = False
                f.tick()
                self.assertEqual(list(f.releases.values()), [16, 17], 'the release reaches both gun grants')
                f.selected = 17
                f.tick()
                self.assertEqual(f.cancels, 2, 'the old gun and its reload are cancelled')
                self.assertGreater(f.reloadChecks, 0)
                events = list(f.events.values())
                self.assertTrue(any(e.startswith('WEAPON_INPUT_SWAP_CANCEL|oldHandle=16|newHandle=17') for e in events))
                self.assertTrue(any(e.startswith('WEAPON_INPUT_OLD_RELOAD_CANCEL|oldHandle=16|newHandle=17') for e in events))
                self.assertFalse(any('WEAPON_INPUT_ERROR' in e for e in events))


if __name__ == '__main__':
    unittest.main()
