"""Starter #1172. Two players cross the same surface as one character loads."""

from pathlib import Path
import unittest

try:
    from lupa.lua54 import LuaRuntime
except ImportError:
    LuaRuntime = None


# Drive the real scheduler, profile, crossing, sound and splash code. A frame is 50 ms.
SCENE = """
local factory,kind,initial=...
local now,scheduled,warning,reads=0,nil,0,0
local sounds,splashes={},{}
local world={GetAddress=function()return 1 end,GetFullName=function()return 'World Test' end}
local function get_world()return world end
local function noop()end
local function yes()return true end
local function player(x)
    local pawn={bInitialized=true,IsA=yes}
    function pawn:GetAddress()return self.fault=='address' and 0/0 or x end
    function pawn:K2_GetActorLocation()
        if self.fault=='location' then error('location unavailable') end
        if self.fault=='incomplete' then return {X=x,Y=0} end
        return {X=x,Y=0,Z=self.z+20}
    end
    pawn.capsule={GetScaledCapsuleHalfHeight=function()
        if pawn.fault=='height' then error('height unavailable') end
        if pawn.fault=='zero' then return 0 end
        return 20
    end}
    local state={GetWorld=get_world,GetPawn=function()
        if pawn.fault=='pawn' then error('pawn unavailable') end
        return pawn
    end}
    function pawn:get()reads=reads+1;return state end
    return pawn
end
local first,second=player(10),player(20)
local gs={GetWorld=get_world,GetFullName=function()return 'Test:State' end,
          PlayerArray={ForEach=function(_,visit)visit(1,first);visit(2,second)end}}
local pc={PlayerCameraManager={GetCameraLocation=function()return {X=0,Y=0,Z=50} end}}
local gameplay={GetTimeSeconds=function()return now end}
function gameplay:SpawnSoundAtLocation(_,asset,p)
    sounds[#sounds+1]=math.tointeger(p.X)..':'..asset.name
    return {}
end
local material={GetFullName=function()return 'Material Test' end,SetScalarParameterValue=noop}
local tag={get=function()return {ToString=function()return 'Pool' end}end}
local slot={GetWorld=get_world,GetFullName=function()return 'Mesh Test' end,
    StaticMeshComponent={GetCollisionEnabled=function()return 0 end,GetMaterial=noop,SetMaterial=noop},
    Tags={ForEach=function(_,visit)visit(1,tag)end},SetActorScale3D=noop,SetActorHiddenInGame=noop,
    K2_TeleportTo=function(_,p)splashes[#splashes+1]=math.tointeger(p.X) end}
function FindAllOf()return {slot} end
function FName(name)return name end
function StaticFindObject(path)
    if path:find('GameplayStatics') then return gameplay end
    if path:find('KismetMaterialLibrary') then return {CreateDynamicMaterialInstance=function()return material end} end
    if path:match('^liquid%.') then return {name=path,IsA=yes} end
    return {}
end
function ExecuteInGameThreadWithDelay(delay,callback)
    assert(delay==50 and not scheduled)
    scheduled=callback
end
local row={name='Test',world='Test:',sound_set='TA',liquids={{id='Pool',liquid_type=kind,splash_pool_tag='Pool',
           box_min_cm={-100,-100,-100},box_max_cm={100,100,0},surface_z_cm=0}},
           resolve_sound=function(event)return {{asset=event,pitch=1,volume=1}} end}
local configure=factory({valid=function(o)return o~=nil end,descriptors={row},report=function(line)
    if line:find('LIQUID_SAMPLE_SKIPPED',1,true) then warning=warning+1 end
end})
local function frame(z1,z2,fault)
    first.z,second.z,first.fault=z1,z2,fault
    first.CapsuleComponent,second.CapsuleComponent=first.capsule,second.capsule
    if fault=='absent' then first.CapsuleComponent=nil end
    now=now+.05
    configure(gs,pc)
    local run=assert(scheduled,'missing timer')
    scheduled=nil
    run()
    assert(scheduled,'liquid timer stopped')
    return table.concat(sounds,','),table.concat(splashes,','),warning,reads
end
frame(initial,initial)
return frame
"""


@unittest.skipUnless(LuaRuntime, "Lua 5.4 test runtime required")
class LiquidPlayerTests(unittest.TestCase):
    def scene(self, kind, initial=35):
        lua = LuaRuntime()
        source = Path(__file__).parent / 'lua' / 'damnation_water.lua'
        factory, *_ = lua.execute(source.read_text(encoding='utf-8'))
        return lua.execute(SCENE, factory, kind, initial)

    def test_guard_one_loading_player_keeps_the_other_players_effects(self):
        for kind, cue in (('river_water', 'water'), ('lava', 'lava')):
            for fault in ('absent', 'height', 'location', 'pawn', 'zero', 'incomplete', 'address'):
                with self.subTest(kind=kind, fault=fault):
                    frame = self.scene(kind)
                    entry = f'20:liquid.{cue}.enter.medium'
                    self.assertEqual(frame(-35, -35, fault)[:2], (entry, '20'))
                    for _ in range(4):
                        self.assertEqual(frame(-35, -35)[:2], (entry, '20'))
                    self.assertEqual(frame(35, 35)[:2],
                                     (f'{entry},10:liquid.{cue}.exit,20:liquid.{cue}.exit', '20,10,20'))

    def test_guard_recovery_never_replays_a_missed_exit(self):
        frame = self.scene('river_water', -35)
        self.assertEqual(frame(35, -35, 'absent')[:2], ('', ''))
        self.assertEqual(frame(35, -35)[:2], ('', ''))
        self.assertEqual(frame(-35, -35)[:2], ('10:liquid.water.enter.medium', '10'))

    def test_guard_repeated_fault_warns_once_without_extra_polls(self):
        frame = self.scene('lava')
        for i in range(12):
            sounds, splashes, warnings, reads = frame(-35, -35, 'height')
            self.assertEqual((sounds, splashes), ('20:liquid.lava.enter.medium', '20'))
            self.assertEqual((warnings, reads), (1, 2 * (i + 2)))
        frame(-35, -35)
        self.assertEqual(frame(35, -35)[1:], ('20,10', 1, 30))
